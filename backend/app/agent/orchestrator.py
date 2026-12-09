import hashlib
import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Set, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, StateGraph

from app.agent.mermaid_compiler import compile_mermaid_diagram
from app.config import get_llm_config, settings
from app.db.database import db_session, row_to_dict, utc_now_iso
from app.db.vector_store import preprocess_semantic_tokens
from app.schemas.models import (
    AgentAnalysisResponse,
    ChangeImpactItem,
    ChangeImpactReport,
    ExecutionFlowGraph,
    FlowEdge,
    FlowNode,
    PlanStep,
    SourceCitation,
    ToolExecutionRecord,
)
from app.tools.code_tools import CodebaseToolkit

IntentType = Literal[
    "FLOW_TRACE",
    "FEATURE_MODIFICATION",
    "IMPACT_ANALYSIS",
    "ARCHITECTURE_OVERVIEW",
    "CONVERSATIONAL",
]
EventCallback = Optional[Callable[[Dict[str, Any]], None]]


class AgentGraphState(TypedDict, total=False):
    project_id: str
    conversation_id: str
    query: str
    history_context: str
    intent: IntentType
    focus_terms: str
    explicit_identifiers: List[str]
    feature_key: str
    reused_cached_flow: bool
    plan: List[Dict[str, Any]]
    iteration: int
    max_iterations: int
    needs_more_evidence: bool
    discovered_symbols: List[Dict[str, Any]]
    discovered_files: List[Dict[str, Any]]
    traversed_edges: List[Dict[str, Any]]
    upstream_edges: List[Dict[str, Any]]
    read_snippets: Dict[str, Dict[str, Any]]
    git_insights: Dict[str, Any]
    llm_custom_plan: List[Dict[str, Any]]
    llm_direct_answer: Optional[str]
    llm_flow_graph: Optional[Dict[str, Any]]
    execution_flow: Dict[str, Any]
    change_impact: Optional[Dict[str, Any]]
    citations: List[Dict[str, Any]]
    answer_markdown: str
    llm_mode: str


def _strip_vi(text: str) -> str:
    n = unicodedata.normalize("NFD", text)
    s = "".join(c for c in n if unicodedata.category(c) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").lower()


def _extract_code_identifiers(query: str) -> List[str]:
    """Extracts PascalCase, camelCase, snake_case, or file-like identifiers explicitly mentioned by the user."""
    candidates: List[str] = []
    for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_./]*", query):
        if (
            ("_" in tok and len(tok) > 3)
            or (re.search(r"[a-z][A-Z]", tok))
            or (re.match(r"^[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*$", tok))
            or tok.endswith((".py", ".ts", ".tsx", ".js"))
        ):
            candidates.append(tok)
    return list(dict.fromkeys(candidates))


def classify_developer_intent(query: str) -> IntentType:
    q = _strip_vi(query).strip()
    q_clean = re.sub(r"[!?.,:;]+", "", q).strip()

    # Conversational greetings / short acknowledgements
    greetings = {
        "hi", "hello", "hey", "yo", "alo", "xin chao", "chao", "chao ban",
        "chao ad", "hi agent", "hello agent", "thanks", "thank you", "cam on",
        "ok", "oke", "okay", "test", "ping",
    }
    if q_clean in greetings or (len(q_clean.split()) <= 2 and any(q_clean.startswith(g) for g in ("hi ", "hello ", "chao "))):
        return "CONVERSATIONAL"

    # Use Case 2: New feature / modification location
    mod_patterns = [
        "bo sung", "them chuc nang", "chinh sua nhung file", "sua nhung file",
        "can sua", "sua o dau", "trien khai", "khoa tai khoan", "implement",
        "add feature", "which files to modify", "where to change", "cap nhat chuc nang",
        "muon them", "muon bo sung",
    ]
    if any(p in q for p in mod_patterns):
        return "FEATURE_MODIFICATION"

    # Use Case 4: Impact analysis of changing a specific module/class/service
    impact_patterns = [
        "anh huong", "tac dong", "phu thuoc", "neu thay doi", "neu sua",
        "impact", "affected", "who calls", "where is used", "depend on",
    ]
    if any(p in q for p in impact_patterns):
        return "IMPACT_ANALYSIS"

    # Architecture & Project Overview ("what does this project do?", "project structure", etc.)
    arch_patterns = [
        "kien truc tong the", "tong quan du an", "cau truc du an",
        "du an nay lam ve", "du an nay la gi", "du an lam ve", "du an nay dung de",
        "du an nay dang lam", "du an dang lam", "du an la gi", "du an dung de",
        "codebase nay", "he thong nay lam", "he thong dang lam", "mo ta du an",
        "gioi thieu du an", "project nay", "what does this project", "what is this project",
        "what is the project", "about this project", "explain this codebase",
        "summarize this project", "overall architecture", "project structure", "tech stack",
    ]
    if any(p in q for p in arch_patterns) and not _extract_code_identifiers(query):
        return "ARCHITECTURE_OVERVIEW"

    # Default: Use Case 1 & 3 (Execution & Data Flow Tracing)
    return "FLOW_TRACE"


def _build_llm_client() -> tuple[Optional[Any], str]:
    """Returns an active LangChain ChatModel (Gemini or OpenAI) if an API key is configured."""
    cfg = get_llm_config()
    provider = (cfg.provider or "auto").lower()

    if provider in {"auto", "gemini"} and cfg.gemini_api_key:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            model = ChatGoogleGenerativeAI(
                model=cfg.gemini_model,
                google_api_key=cfg.gemini_api_key,
                temperature=0.1,
            )
            return model, f"gemini:{cfg.gemini_model}"
        except Exception:
            pass

    if provider in {"auto", "openai"} and cfg.openai_api_key:
        try:
            from langchain_openai import ChatOpenAI

            kwargs: Dict[str, Any] = {
                "model": cfg.openai_model,
                "api_key": cfg.openai_api_key,
                "temperature": 0.1,
            }
            if cfg.openai_base_url:
                kwargs["base_url"] = cfg.openai_base_url
            model = ChatOpenAI(**kwargs)
            return model, f"openai:{cfg.openai_model}"
        except Exception:
            pass

    return None, "graph_deterministic"


def _compute_feature_key(intent: str, query: str) -> str:
    tokens = sorted(set(t for t in preprocess_semantic_tokens(query) if not t.startswith("#")))
    key_basis = f"{intent}::{'_'.join(tokens[:10])}"
    return hashlib.sha1(key_basis.encode("utf-8")).hexdigest()[:16]


class CodebaseUnderstandingOrchestrator:
    """LangGraph State Machine orchestrating intent analysis, planning, multi-tool code tracing, and impact synthesis."""

    def __init__(
        self,
        project_id: str,
        db_path: Optional[Path] = None,
        vectors_dir: Optional[Path] = None,
        event_callback: EventCallback = None,
    ):
        self.project_id = project_id
        self.db_path = db_path
        self.vectors_dir = vectors_dir
        self.event_callback = event_callback
        self.toolkit = CodebaseToolkit(project_id, db_path=db_path, vectors_dir=vectors_dir)
        self._last_emitted_tool_idx = 0
        self.graph = self._compile_graph()

    def _emit(self, event_type: str, payload: Dict[str, Any]) -> None:
        if self.event_callback:
            self.event_callback({"type": event_type, **payload})

    def _flush_new_tool_events(self) -> None:
        while self._last_emitted_tool_idx < len(self.toolkit.execution_log):
            rec = self.toolkit.execution_log[self._last_emitted_tool_idx]
            self._last_emitted_tool_idx += 1
            self._emit("tool_call", {"tool_call": rec})

    def _compile_graph(self):
        workflow = StateGraph(AgentGraphState)
        workflow.add_node("analyze_intent", self._node_analyze_intent)
        workflow.add_node("check_knowledge_cache", self._node_check_cache)
        workflow.add_node("build_plan", self._node_build_plan)
        workflow.add_node("investigate_with_tools", self._node_investigate)
        workflow.add_node("verify_completeness", self._node_verify)
        workflow.add_node("synthesize_output", self._node_synthesize)

        workflow.set_entry_point("analyze_intent")
        workflow.add_conditional_edges(
            "analyze_intent",
            lambda s: "synthesize_output" if s.get("intent") == "CONVERSATIONAL" else "check_knowledge_cache",
            {
                "synthesize_output": "synthesize_output",
                "check_knowledge_cache": "check_knowledge_cache",
            },
        )
        workflow.add_conditional_edges(
            "check_knowledge_cache",
            lambda s: "synthesize_output" if s.get("reused_cached_flow") else "build_plan",
            {
                "synthesize_output": "synthesize_output",
                "build_plan": "build_plan",
            },
        )
        workflow.add_edge("build_plan", "investigate_with_tools")
        workflow.add_edge("investigate_with_tools", "verify_completeness")
        workflow.add_conditional_edges(
            "verify_completeness",
            lambda s: "investigate_with_tools" if s.get("needs_more_evidence") else "synthesize_output",
            {
                "investigate_with_tools": "investigate_with_tools",
                "synthesize_output": "synthesize_output",
            },
        )
        workflow.add_edge("synthesize_output", END)
        return workflow.compile()

    # -------------------------------------------------------------------------
    # NODE 1: ANALYZE INTENT & CONVERSATION CONTEXT
    # -------------------------------------------------------------------------
    def _node_analyze_intent(self, state: AgentGraphState) -> Dict[str, Any]:
        query = state["query"]
        explicit_ids = _extract_code_identifiers(query)
        history_ctx = state.get("history_context", "")

        intent = classify_developer_intent(query)
        llm_custom_plan: List[Dict[str, Any]] = []
        llm, _ = _build_llm_client()

        if llm is not None:
            try:
                cls_prompt = (
                    "You are an AI Codebase Architect. Classify the developer's message into ONE intent:\n"
                    "- CONVERSATIONAL: greetings, thanks, casual chat not asking about the codebase\n"
                    "- ARCHITECTURE_OVERVIEW: asking what the project does, overall architecture, tech stack, or structure\n"
                    "- FLOW_TRACE: asking how an existing feature or data flow works across layers\n"
                    "- FEATURE_MODIFICATION: asking which files/functions to edit to add or change a feature\n"
                    "- IMPACT_ANALYSIS: asking what modules/callers are affected if a class/function/file changes\n\n"
                    "Return ONLY valid JSON: "
                    '{"intent": "...", "plan_steps": ["step 1 in Vietnamese", "step 2", "step 3"]}'
                )
                cls_resp = llm.invoke(
                    [
                        SystemMessage(content=cls_prompt),
                        HumanMessage(content=f"Message: {query}\nRecent context: {history_ctx[:200]}"),
                    ]
                )
                raw = cls_resp.content
                txt = (
                    "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in raw)
                    if isinstance(raw, list)
                    else str(raw or "")
                )
                m = re.search(r"\{.*\}", txt, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    cand_intent = parsed.get("intent")
                    if cand_intent in {
                        "CONVERSATIONAL",
                        "ARCHITECTURE_OVERVIEW",
                        "FLOW_TRACE",
                        "FEATURE_MODIFICATION",
                        "IMPACT_ANALYSIS",
                    }:
                        intent = cand_intent
                    raw_steps = parsed.get("plan_steps") or []
                    for idx, st in enumerate(raw_steps[:4], 1):
                        if isinstance(st, str) and st.strip():
                            llm_custom_plan.append(
                                PlanStep(id=f"p{idx}", title=st.strip(), status="pending").model_dump()
                            )
            except Exception:
                pass

        focus_terms = query
        if len(query.split()) <= 9 and history_ctx and not explicit_ids:
            focus_terms = f"{query} ({history_ctx[:140]})"

        feature_key = _compute_feature_key(intent, focus_terms)
        self._emit("status", {"stage": "analyze_intent", "intent": intent, "message": f"Classified intent: {intent}"})
        return {
            "intent": intent,
            "explicit_identifiers": explicit_ids,
            "focus_terms": focus_terms,
            "feature_key": feature_key,
            "iteration": 0,
            "max_iterations": 2,
            "reused_cached_flow": False,
            "llm_custom_plan": llm_custom_plan,
            "llm_direct_answer": None,
            "llm_flow_graph": None,
            "discovered_symbols": [],
            "discovered_files": [],
            "traversed_edges": [],
            "upstream_edges": [],
            "read_snippets": {},
            "git_insights": {},
        }

    # -------------------------------------------------------------------------
    # NODE 2: CHECK VERIFIED FLOW KNOWLEDGE CACHE
    # -------------------------------------------------------------------------
    def _node_check_cache(self, state: AgentGraphState) -> Dict[str, Any]:
        if state["intent"] != "FLOW_TRACE":
            return {"reused_cached_flow": False}

        with db_session(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT * FROM verified_flows
                WHERE project_id = ? AND feature_key = ? AND is_stale = 0
                ORDER BY updated_at DESC LIMIT 1
                """,
                (self.project_id, state["feature_key"]),
            ).fetchone()

            if row:
                cached = row_to_dict(row)
                if cached and cached.get("flow_graph_json") and cached.get("summary"):
                    flow_json = cached["flow_graph_json"]
                    plan = [
                        PlanStep(
                            id="cache_1",
                            title="Kiểm tra Knowledge Index & Verified Flow Cache ở commit hiện tại",
                            status="verified",
                            notes=f"Tái sử dụng luồng đã xác minh (commit {str(cached.get('commit_hash') or '')[:8]})",
                        ).model_dump()
                    ]
                    self._emit("plan", {"plan": plan})
                    return {
                        "reused_cached_flow": True,
                        "plan": plan,
                        "execution_flow": flow_json,
                        "answer_markdown": cached["summary"],
                    }

        return {"reused_cached_flow": False}

    # -------------------------------------------------------------------------
    # NODE 3: DYNAMIC INVESTIGATION PLANNER
    # -------------------------------------------------------------------------
    def _node_build_plan(self, state: AgentGraphState) -> Dict[str, Any]:
        if state.get("llm_custom_plan"):
            plan_dicts = [dict(p) for p in state["llm_custom_plan"]]
            self._emit("plan", {"plan": plan_dicts})
            return {"plan": plan_dicts}

        intent = state["intent"]
        if intent == "FLOW_TRACE":
            steps = [
                PlanStep(id="p1", title="Tìm Entry Component & API Service ở tầng Frontend", target_layer="frontend"),
                PlanStep(id="p2", title="Đối chiếu cầu nối HTTP API sang Backend Route & Controller", target_layer="backend"),
                PlanStep(id="p3", title="Truy vết Call Graph qua Business Service & Repository", target_layer="backend"),
                PlanStep(id="p4", title="Xác minh ORM Query, Database Model/Schema và dữ liệu trả về", target_layer="database"),
            ]
        elif intent == "FEATURE_MODIFICATION":
            steps = [
                PlanStep(id="p1", title="Định vị luồng nghiệp vụ hiện tại từ Frontend → Backend → Database", target_layer="backend"),
                PlanStep(id="p2", title="Đọc source code chi tiết tại Service & DB Model để phân tích Gap", target_layer="database"),
                PlanStep(id="p3", title="Quét ngược Call Graph & Frontend UI xử lý response/error liên đới", target_layer="frontend"),
                PlanStep(id="p4", title="Kiểm tra lịch sử Git co-change và các file Unit/Integration Test", target_layer="test"),
            ]
        elif intent == "IMPACT_ANALYSIS":
            target_lbl = ", ".join(state.get("explicit_identifiers") or []) or "module mục tiêu"
            steps = [
                PlanStep(id="p1", title=f"Định vị khai báo và các method của {target_lbl}", target_layer="backend"),
                PlanStep(id="p2", title="Quét ngược đồ thị phụ thuộc đa tầng (Upstream Callers & Importers)", target_layer="backend"),
                PlanStep(id="p3", title="Truy vết ảnh hưởng lan truyền tới API Endpoints & Frontend Components", target_layer="frontend"),
                PlanStep(id="p4", title="Phân tích lịch sử Git commit & danh sách Test cần kiểm tra", target_layer="test"),
            ]
        else:
            steps = [
                PlanStep(id="p1", title="Đọc README & cấu hình để xác định mục tiêu và Tech Stack dự án", target_layer="config"),
                PlanStep(id="p2", title="Quét cấu trúc module theo tầng & các API Endpoints chính", target_layer="backend"),
                PlanStep(id="p3", title="Tổng hợp các thành phần xử lý cốt lõi trong source code", target_layer="shared"),
            ]

        plan_dicts = [s.model_dump() for s in steps]
        self._emit("plan", {"plan": plan_dicts})
        return {"plan": plan_dicts}

    # -------------------------------------------------------------------------
    # NODE 4: MULTI-TOOL CODEBASE INVESTIGATOR
    # -------------------------------------------------------------------------
    def _node_investigate(self, state: AgentGraphState) -> Dict[str, Any]:
        iteration = state.get("iteration", 0) + 1
        intent = state["intent"]
        focus = state["focus_terms"]
        explicit_ids = state.get("explicit_identifiers", [])
        plan = [dict(p) for p in state.get("plan", [])]

        discovered_symbols = list(state.get("discovered_symbols", []))
        discovered_files = list(state.get("discovered_files", []))
        traversed_edges = list(state.get("traversed_edges", []))
        upstream_edges = list(state.get("upstream_edges", []))
        read_snippets = dict(state.get("read_snippets", {}))
        git_insights = dict(state.get("git_insights", {}))

        # True Autonomous LLM Tool-Calling Loop when an LLM (Gemini / OpenAI) is active
        llm, _ = _build_llm_client()
        if llm is not None and iteration == 1:
            llm_out = self._run_autonomous_llm_investigation(
                llm=llm,
                state=state,
                plan=plan,
                discovered_symbols=discovered_symbols,
                discovered_files=discovered_files,
                traversed_edges=traversed_edges,
                upstream_edges=upstream_edges,
                read_snippets=read_snippets,
                git_insights=git_insights,
            )
            if llm_out is not None:
                return llm_out

        # Deterministic AST-Graph Investigation fallback (used when no LLM key is configured)
        if iteration == 1:
            if intent == "ARCHITECTURE_OVERVIEW":
                readme_files = self.toolkit.file_search("README", mode="path", top_k=3)["results"]
                fe_files = self.toolkit.file_search("component service api", layer_filter="frontend", top_k=8)["results"]
                be_files = self.toolkit.file_search("route controller service app main graph", layer_filter="backend", top_k=12)["results"]
                core_syms = self.toolkit.symbol_search("app main router service model", top_k=12)["results"]
                bridges = self.toolkit.dependency_analyzer("/api/", direction="api_bridge")
                self._flush_new_tool_events()

                # Read README.md and top entrypoints to accurately summarize what the project does
                for rf in readme_files[:1]:
                    snip = self.toolkit.code_reader(rf["relative_path"], start_line=1, end_line=80)
                    self._flush_new_tool_events()
                    if "numbered_code" in snip:
                        read_snippets[rf["relative_path"]] = snip

                for bf in (be_files + fe_files)[:3]:
                    fp = bf["relative_path"]
                    if fp not in read_snippets:
                        snip = self.toolkit.code_reader(fp, start_line=1, end_line=60)
                        self._flush_new_tool_events()
                        if "numbered_code" in snip:
                            read_snippets[fp] = snip

                discovered_files.extend(readme_files + fe_files + be_files)
                discovered_symbols.extend(core_syms)
                traversed_edges.extend(bridges.get("http_bridges", []))

                for sym in core_syms[:3]:
                    down = self.toolkit.dependency_analyzer(sym["qualified_name"], direction="downstream_callees", max_depth=2)
                    self._flush_new_tool_events()
                    traversed_edges.extend(down.get("edges", []))

                for p in plan:
                    p["status"] = "verified"
                self._emit("plan", {"plan": plan})

            elif intent == "IMPACT_ANALYSIS":
                target_query = explicit_ids[0] if explicit_ids else focus
                sym_res = self.toolkit.symbol_search(target_query, top_k=8)["results"]
                self._flush_new_tool_events()

                # Guardrail: verify target actually exists when an explicit identifier was named
                if explicit_ids and not any(
                    explicit_ids[0].lower() in s["qualified_name"].lower() or explicit_ids[0].lower() in s["relative_path"].lower()
                    for s in sym_res
                ):
                    for p in plan:
                        p["status"] = "unverified"
                        p["notes"] = f"Không tìm thấy '{explicit_ids[0]}' trong codebase."
                    self._emit("plan", {"plan": plan})
                    return {
                        "iteration": iteration,
                        "plan": plan,
                        "discovered_symbols": [],
                    }

                discovered_symbols.extend(sym_res)
                if plan:
                    plan[0]["status"] = "verified"
                    self._emit("plan", {"plan": plan})

                primary_target = explicit_ids[0] if explicit_ids else (sym_res[0]["qualified_name"] if sym_res else focus)
                up_res = self.toolkit.dependency_analyzer(primary_target, direction="upstream_callers", max_depth=4)
                down_res = self.toolkit.dependency_analyzer(primary_target, direction="downstream_callees", max_depth=2)
                self._flush_new_tool_events()

                upstream_edges.extend(up_res.get("edges", []))
                traversed_edges.extend(down_res.get("edges", []))
                for seed in up_res.get("seed_symbols", []):
                    if not any(s.get("symbol_id") == seed["symbol_id"] for s in discovered_symbols):
                        discovered_symbols.append(seed)

                if len(plan) > 2:
                    plan[1]["status"] = "verified" if upstream_edges else "unverified"
                    plan[2]["status"] = "verified" if any(e.get("from_layer") == "frontend" for e in upstream_edges) else "verified"
                    self._emit("plan", {"plan": plan})

                # Read primary target file + inspect git history
                if sym_res:
                    primary_file = sym_res[0]["relative_path"]
                    ast_info = self.toolkit.ast_analyzer(primary_file)
                    code_snip = self.toolkit.code_reader(
                        primary_file,
                        start_line=sym_res[0]["start_line"],
                        end_line=sym_res[0]["end_line"],
                    )
                    git_info = self.toolkit.git_analyzer(primary_file, mode="co_changed_files")
                    self._flush_new_tool_events()
                    read_snippets[primary_file] = code_snip
                    git_insights = git_info
                    if len(plan) > 3:
                        plan[3]["status"] = "verified"
                        self._emit("plan", {"plan": plan})

            else:
                # FLOW_TRACE or FEATURE_MODIFICATION
                fe_syms = self.toolkit.symbol_search(focus, layer_filter="frontend", top_k=6)["results"]
                be_syms = self.toolkit.symbol_search(focus, layer_filter="backend", top_k=8)["results"]
                db_syms = self.toolkit.symbol_search(focus, layer_filter="database", top_k=4)["results"]
                matched_files = self.toolkit.file_search(focus, top_k=8)["results"]
                self._flush_new_tool_events()

                # Anti-hallucination check: if user asks about an alien domain keyword not in repo at all
                has_genuine_match = self._verify_query_relevance(focus, fe_syms + be_syms + db_syms, matched_files)
                if not has_genuine_match:
                    for p in plan:
                        p["status"] = "unverified"
                        p["notes"] = "Không tìm thấy file hoặc symbol nào khớp với nghiệp vụ này trong source code."
                    self._emit("plan", {"plan": plan})
                    return {
                        "iteration": iteration,
                        "plan": plan,
                        "discovered_symbols": [],
                        "discovered_files": [],
                        "traversed_edges": [],
                    }

                discovered_symbols.extend(fe_syms + be_syms + db_syms)
                discovered_files.extend(matched_files)

                # Prefer starting downstream trace from Frontend component/function if found
                fe_components = [s for s in fe_syms if s["kind"] == "component"] or fe_syms
                trace_seeds: List[Dict[str, Any]] = []
                if fe_components:
                    trace_seeds.append(fe_components[0])
                if be_syms:
                    trace_seeds.append(be_syms[0])

                seen_eids: Set[str] = set()
                for seed in trace_seeds:
                    down = self.toolkit.dependency_analyzer(
                        seed["qualified_name"],
                        direction="downstream_callees",
                        max_depth=6,
                    )
                    self._flush_new_tool_events()
                    for ed in down.get("edges", []):
                        if ed["id"] not in seen_eids:
                            seen_eids.add(ed["id"])
                            traversed_edges.append(ed)

                # If we started mid-stream in Backend, also trace upstream to reach Route & Frontend!
                if not any(e.get("from_layer") == "frontend" for e in traversed_edges) and be_syms:
                    up_to_fe = self.toolkit.dependency_analyzer(
                        be_syms[0]["qualified_name"],
                        direction="upstream_callers",
                        max_depth=4,
                    )
                    self._flush_new_tool_events()
                    for ed in up_to_fe.get("edges", []):
                        if ed["id"] not in seen_eids and ed["relation_type"] != "IMPORTS":
                            seen_eids.add(ed["id"])
                            traversed_edges.insert(0, ed)

                # Inspect AST of key frontend/backend entry file
                if trace_seeds:
                    self.toolkit.ast_analyzer(trace_seeds[0]["relative_path"])
                    self._flush_new_tool_events()

                if plan:
                    plan[0]["status"] = "verified" if (fe_syms or any(e.get("from_layer") == "frontend" for e in traversed_edges)) else "unverified"
                    if len(plan) > 1:
                        plan[1]["status"] = "verified" if any(e.get("relation_type") == "HTTP_CALLS" for e in traversed_edges) else ("verified" if be_syms else "unverified")
                    self._emit("plan", {"plan": plan})

        # Phase 2 / targeted deep reading of key files along the traced path
        files_to_read: List[tuple[str, Optional[int], Optional[int], Optional[str]]] = []
        for ed in traversed_edges[:10]:
            for f_key, sym_key, s_key, e_key in (
                ("from_file", "from_symbol", "from_start_line", "from_end_line"),
                ("to_file", "to_symbol", "to_start_line", "to_end_line"),
            ):
                fp = ed.get(f_key)
                if fp and fp not in read_snippets and len(files_to_read) < 6:
                    if not any(x[0] == fp for x in files_to_read):
                        files_to_read.append((fp, ed.get(s_key), ed.get(e_key), ed.get(sym_key)))

        for sym in discovered_symbols[:5]:
            fp = sym["relative_path"]
            if fp not in read_snippets and not any(x[0] == fp for x in files_to_read) and len(files_to_read) < 7:
                files_to_read.append((fp, sym["start_line"], sym["end_line"], sym["qualified_name"]))

        for fp, sl, el, sname in files_to_read:
            snip = self.toolkit.code_reader(fp, start_line=sl, end_line=el, symbol_name=sname)
            self._flush_new_tool_events()
            if "numbered_code" in snip:
                read_snippets[fp] = snip

        # For FEATURE_MODIFICATION, also run upstream dependency scan + test file discovery + git co-change
        if intent == "FEATURE_MODIFICATION" and iteration == 1 and discovered_symbols:
            core_be = next((s for s in discovered_symbols if s["layer"] == "backend" and "Service" in s["qualified_name"]), discovered_symbols[0])
            up_mod = self.toolkit.dependency_analyzer(core_be["qualified_name"], direction="upstream_callers", max_depth=3)
            test_files = self.toolkit.file_search(core_be["name"], layer_filter="test", top_k=5)["results"]
            git_info = self.toolkit.git_analyzer(core_be["relative_path"], mode="co_changed_files")
            self._flush_new_tool_events()
            upstream_edges.extend(up_mod.get("edges", []))
            discovered_files.extend(test_files)
            git_insights = git_info

        # Update remaining plan step statuses accurately based on actual evidence found
        has_be = any(s.get("layer") == "backend" for s in discovered_symbols) or any(e.get("to_layer") == "backend" for e in traversed_edges)
        has_db = any(s.get("layer") == "database" for s in discovered_symbols) or any(e.get("to_layer") == "database" or e.get("relation_type") == "USES_MODEL" for e in traversed_edges)
        if len(plan) >= 4 and intent in {"FLOW_TRACE", "FEATURE_MODIFICATION"}:
            if plan[2]["status"] == "pending":
                plan[2]["status"] = "verified" if has_be else "unverified"
            if plan[3]["status"] == "pending":
                plan[3]["status"] = "verified" if (has_db or intent == "FEATURE_MODIFICATION") else "unverified"
            self._emit("plan", {"plan": plan})

        return {
            "iteration": iteration,
            "plan": plan,
            "discovered_symbols": discovered_symbols,
            "discovered_files": discovered_files,
            "traversed_edges": traversed_edges,
            "upstream_edges": upstream_edges,
            "read_snippets": read_snippets,
            "git_insights": git_insights,
        }

    def _run_autonomous_llm_investigation(
        self,
        llm: Any,
        state: AgentGraphState,
        plan: List[Dict[str, Any]],
        discovered_symbols: List[Dict[str, Any]],
        discovered_files: List[Dict[str, Any]],
        traversed_edges: List[Dict[str, Any]],
        upstream_edges: List[Dict[str, Any]],
        read_snippets: Dict[str, Dict[str, Any]],
        git_insights: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """Executes a genuine multi-turn LLM Tool-Calling ReAct loop over the 6 codebase tools."""
        try:
            with db_session(self.db_path) as conn:
                proj = row_to_dict(
                    conn.execute("SELECT * FROM projects WHERE id = ?", (self.project_id,)).fetchone()
                )
                sample_files = [
                    f"{r['relative_path']} [{r['layer']}]"
                    for r in conn.execute(
                        "SELECT relative_path, layer FROM files WHERE project_id = ? ORDER BY relative_path LIMIT 45",
                        (self.project_id,),
                    ).fetchall()
                ]

            proj_name = proj["name"] if proj else self.project_id
            stats = proj.get("stats_json", {}) if proj else {}
            tech = proj.get("tech_stack_summary", {}) if proj else {}

            lc_tools = self.toolkit.as_langchain_tools()
            tool_map = {t.name: t for t in lc_tools}
            llm_with_tools = llm.bind_tools(lc_tools)

            sys_prompt = (
                "Bạn là Senior Software Architect & Autonomous Codebase Understanding Agent.\n"
                "Nhiệm vụ của bạn là chủ động sử dụng các công cụ được cung cấp để ĐỌC và PHÂN TÍCH codebase thực tế, "
                "sau đó trả lời chính xác câu hỏi của Developer bằng tiếng Việt.\n\n"
                "CHIẾN LƯỢC ĐIỀU TRA BẮT BUỘC:\n"
                "1. Nếu hỏi dự án làm về cái gì / tổng quan: hãy dùng `code_reader` đọc `README.md` (nếu có) và đọc các file entrypoint/route/agent chính để hiểu đúng nghiệp vụ.\n"
                "2. Nếu hỏi luồng xử lý: dùng `symbol_search` / `file_search` -> `dependency_analyzer(downstream_callees / api_bridge)` -> `code_reader` đọc từng hàm.\n"
                "3. Nếu hỏi vị trí cần sửa code hoặc phân tích tác động: dùng `dependency_analyzer(upstream_callers)` + `code_reader` + `git_analyzer` rồi phân loại rõ `MUST CHANGE`, `SHOULD CHECK`, `OPTIONAL`.\n"
                "4. TUYỆT ĐỐI KHÔNG tự bịa tên file, function hay hành vi không có trong kết quả tool. Mọi nhận định phải kèm trích dẫn `file_path:L<start>-L<end>`.\n"
                "5. Nếu tính năng được hỏi hoàn toàn không tồn tại trong codebase, hãy trả lời rõ trạng thái `UNVERIFIED / NOT PRESENT IN CODEBASE`.\n\n"
                f"Dự án hiện tại: {proj_name} | Stats: {json.dumps(stats, ensure_ascii=False)} | Tech: {json.dumps(tech, ensure_ascii=False)}\n"
                f"Danh sách file tiêu biểu trong repo:\n" + "\n".join(f"- {fp}" for fp in sample_files)
            )

            messages: List[Any] = [
                SystemMessage(content=sys_prompt),
                HumanMessage(
                    content=(
                        f"Câu hỏi của Developer: {state['query']}\n"
                        f"Intent dự kiến: {state['intent']}\n"
                        + (f"Ngữ cảnh trước đó: {state.get('history_context')}\n" if state.get("history_context") else "")
                    )
                ),
            ]

            def extract_delta(raw_content: Any) -> str:
                if isinstance(raw_content, list):
                    return "".join(
                        b.get("text", "") if isinstance(b, dict) else str(b)
                        for b in raw_content
                    )
                return str(raw_content or "")

            def extract_text(raw_content: Any) -> str:
                return extract_delta(raw_content).strip()

            final_answer = ""
            seen_sym_ids: Set[str] = set()
            seen_edge_ids: Set[str] = set()
            seen_up_ids: Set[str] = set()

            for round_idx in range(6):
                if round_idx < len(plan) and plan[round_idx]["status"] == "pending":
                    plan[round_idx]["status"] = "in_progress"
                    self._emit("plan", {"plan": plan})

                self._emit(
                    "status",
                    {
                        "stage": "llm_investigate",
                        "message": f"Đang suy luận & phân tích mã nguồn (bước {round_idx + 1})...",
                    },
                )

                acc_msg: Any = None
                streamed_chunks: List[str] = []
                for chunk in llm_with_tools.stream(messages):
                    acc_msg = chunk if acc_msg is None else acc_msg + chunk
                    has_tools_so_far = bool(
                        getattr(chunk, "tool_call_chunks", None)
                        or getattr(chunk, "tool_calls", None)
                        or getattr(acc_msg, "tool_calls", None)
                    )
                    delta_txt = extract_delta(chunk.content)
                    if delta_txt and not has_tools_so_far:
                        streamed_chunks.append(delta_txt)
                        self._emit("token", {"delta": delta_txt})

                if acc_msg is None:
                    break
                ai_msg = acc_msg
                messages.append(ai_msg)

                tool_calls = getattr(ai_msg, "tool_calls", None) or []
                if not tool_calls:
                    final_answer = "".join(streamed_chunks).strip() or extract_text(ai_msg.content)
                    break

                if round_idx < len(plan):
                    plan[round_idx]["status"] = "verified"
                    self._emit("plan", {"plan": plan})

                for tc in tool_calls:
                    t_name = tc.get("name", "")
                    t_args = tc.get("args", {}) or {}
                    t_id = tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"

                    # Emit human-friendly live tool activity status
                    status_label = {
                        "code_reader": f"Đang đọc {t_args.get('relative_path', 'source file')}...",
                        "file_search": f"Đang tìm kiếm file '{t_args.get('query', '')}'...",
                        "symbol_search": f"Đang tra cứu symbol '{t_args.get('query', '')}'...",
                        "dependency_analyzer": f"Đang truy vết phụ thuộc '{t_args.get('target', '')}'...",
                        "ast_analyzer": f"Đang phân tích AST {t_args.get('relative_path', '')}...",
                        "git_analyzer": "Đang phân tích lịch sử Git commit...",
                    }.get(t_name, f"Đang chạy công cụ {t_name}...")
                    self._emit("status", {"stage": "tool_exec", "message": status_label})

                    tool_obj = tool_map.get(t_name)
                    if tool_obj is None:
                        t_result: Any = {"error": f"Unknown tool: {t_name}"}
                    else:
                        try:
                            t_result = tool_obj.invoke(t_args)
                        except Exception as exc:
                            t_result = {"error": str(exc)}

                    self._flush_new_tool_events()

                    # Harvest structured graph evidence from tool outputs for Mermaid & Impact UI
                    if isinstance(t_result, dict):
                        if t_name == "file_search":
                            discovered_files.extend(t_result.get("results", []))
                        elif t_name == "symbol_search":
                            for s in t_result.get("results", []):
                                sid = s.get("symbol_id") or s.get("qualified_name")
                                if sid and sid not in seen_sym_ids:
                                    seen_sym_ids.add(sid)
                                    discovered_symbols.append(s)
                        elif t_name == "dependency_analyzer":
                            direction = t_result.get("direction")
                            for seed in t_result.get("seed_symbols", []):
                                sid = seed.get("symbol_id") or seed.get("qualified_name")
                                if sid and sid not in seen_sym_ids:
                                    seen_sym_ids.add(sid)
                                    discovered_symbols.append(seed)
                            for ed in t_result.get("edges", []):
                                eid = ed.get("id")
                                if direction == "upstream_callers":
                                    if eid and eid not in seen_up_ids:
                                        seen_up_ids.add(eid)
                                        upstream_edges.append(ed)
                                else:
                                    if eid and eid not in seen_edge_ids:
                                        seen_edge_ids.add(eid)
                                        traversed_edges.append(ed)
                            for hb in t_result.get("http_bridges", []):
                                traversed_edges.append(hb)
                        elif t_name == "code_reader" and "numbered_code" in t_result:
                            read_snippets[t_result["relative_path"]] = t_result
                        elif t_name == "git_analyzer" and t_result.get("commits"):
                            git_insights = t_result

                    messages.append(
                        ToolMessage(
                            content=json.dumps(t_result, ensure_ascii=False)[:10000],
                            tool_call_id=t_id,
                        )
                    )

            if not final_answer:
                self._emit("status", {"stage": "llm_synthesize", "message": "Đang tổng hợp báo cáo phân tích từ mã nguồn..."})
                synth_parts: List[str] = []
                for chunk in llm.stream(
                    messages
                    + [
                        HumanMessage(
                            content="Hãy tổng hợp ngay câu trả lời hoàn chỉnh bằng tiếng Việt dựa trên toàn bộ source code và kết quả tool bạn vừa đọc."
                        )
                    ]
                ):
                    delta = extract_delta(chunk.content)
                    if delta:
                        synth_parts.append(delta)
                        self._emit("token", {"delta": delta})
                final_answer = "".join(synth_parts).strip()

            if not final_answer:
                return None

            # Ensure Execution Flow & Dependency Graph tabs are populated even if LLM only used code_reader/file_search
            if state["intent"] in {"FLOW_TRACE", "FEATURE_MODIFICATION", "IMPACT_ANALYSIS", "ARCHITECTURE_OVERVIEW"} and "UNVERIFIED" not in final_answer:
                if not discovered_symbols:
                    search_q = "app main route service model" if state["intent"] == "ARCHITECTURE_OVERVIEW" else state["focus_terms"]
                    for layer in ("frontend", "backend", "database"):
                        discovered_symbols.extend(
                            self.toolkit.symbol_search(search_q, layer_filter=layer, top_k=4)["results"]
                        )
                    self._flush_new_tool_events()

                if state["intent"] == "ARCHITECTURE_OVERVIEW" and not traversed_edges:
                    bridges = self.toolkit.dependency_analyzer("/api/", direction="api_bridge")
                    self._flush_new_tool_events()
                    traversed_edges.extend(bridges.get("http_bridges", []))
                elif state["intent"] == "IMPACT_ANALYSIS" and not upstream_edges and discovered_symbols:
                    seed_name = (state.get("explicit_identifiers") or [discovered_symbols[0]["qualified_name"]])[0]
                    up_res = self.toolkit.dependency_analyzer(seed_name, direction="upstream_callers", max_depth=4)
                    self._flush_new_tool_events()
                    upstream_edges.extend(up_res.get("edges", []))
                elif not any(e.get("to_layer") == "database" or e.get("relation_type") == "USES_MODEL" for e in traversed_edges):
                    fe_seed = next(
                        (s for s in discovered_symbols if s.get("layer") == "frontend" and s.get("kind") == "component"),
                        next((s for s in discovered_symbols if s.get("layer") == "frontend"), discovered_symbols[0] if discovered_symbols else None),
                    )
                    if fe_seed:
                        down_res = self.toolkit.dependency_analyzer(
                            fe_seed["qualified_name"], direction="downstream_callees", max_depth=6
                        )
                        self._flush_new_tool_events()
                        for ed in down_res.get("edges", []):
                            if ed.get("id") not in seen_edge_ids:
                                seen_edge_ids.add(ed["id"])
                                traversed_edges.append(ed)

            is_unverified = "UNVERIFIED" in final_answer
            llm_flow_dict = None
            if not is_unverified and state["intent"] in {
                "FLOW_TRACE",
                "FEATURE_MODIFICATION",
                "IMPACT_ANALYSIS",
                "ARCHITECTURE_OVERVIEW",
            }:
                llm_flow_dict = self._build_llm_verified_flow_graph(
                    llm=llm,
                    state=state,
                    final_answer=final_answer,
                    discovered_symbols=discovered_symbols,
                    traversed_edges=traversed_edges,
                    upstream_edges=upstream_edges,
                    read_snippets=read_snippets,
                )

            for p in plan:
                p["status"] = "unverified" if is_unverified else "verified"
            self._emit("plan", {"plan": plan})

            return {
                "iteration": 1,
                "plan": plan,
                "discovered_symbols": discovered_symbols,
                "discovered_files": discovered_files,
                "traversed_edges": traversed_edges,
                "upstream_edges": upstream_edges,
                "read_snippets": read_snippets,
                "git_insights": git_insights,
                "llm_direct_answer": final_answer,
                "llm_flow_graph": llm_flow_dict,
            }
        except Exception:
            return None

    def _build_llm_verified_flow_graph(
        self,
        llm: Any,
        state: AgentGraphState,
        final_answer: str,
        discovered_symbols: List[Dict[str, Any]],
        traversed_edges: List[Dict[str, Any]],
        upstream_edges: List[Dict[str, Any]],
        read_snippets: Dict[str, Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """Asks the LLM to structure the exact verified flow from the code it read, strictly validated against SQLite files."""
        try:
            with db_session(self.db_path) as conn:
                file_rows = conn.execute(
                    "SELECT id, relative_path, layer FROM files WHERE project_id = ?",
                    (self.project_id,),
                ).fetchall()
                valid_files = {r["relative_path"]: r["layer"] for r in file_rows}
                sym_rows = conn.execute(
                    """
                    SELECT s.name, s.qualified_name, s.kind, s.start_line, s.end_line, f.relative_path
                    FROM symbols s JOIN files f ON f.id = s.file_id
                    WHERE s.project_id = ?
                    """,
                    (self.project_id,),
                ).fetchall()

            sym_lookup: Dict[tuple[str, str], Dict[str, Any]] = {}
            for sr in sym_rows:
                d = dict(sr)
                sym_lookup[(d["relative_path"], d["qualified_name"].lower())] = d
                sym_lookup[(d["relative_path"], d["name"].lower())] = d

            preferred_type = (
                "sequenceDiagram"
                if state["intent"] == "FLOW_TRACE"
                else ("dependency" if state["intent"] == "IMPACT_ANALYSIS" else "architecture")
            )

            graph_prompt = (
                "Based ONLY on your verified codebase analysis below, construct an accurate execution/architecture graph JSON "
                "showing how the project ACTUALLY works.\n"
                "RULES:\n"
                "1. Every node's `file_path` MUST be an exact path from the provided valid files list.\n"
                "2. Include 4 to 10 key nodes in true execution order (Frontend -> Backend Route/Controller -> Service/Agent -> Repo/Database) "
                "and ONLY real edges/interactions you observed in the code.\n"
                "3. Return ONLY valid JSON with schema:\n"
                '{"diagram_type": "' + preferred_type + '", '
                '"nodes": [{"id": "n1", "symbol_name": "LoginForm", "file_path": "exact/path", "layer": "frontend|backend|database|shared", "kind": "component|route|class|function|model", "start_line": 1}], '
                '"edges": [{"source_id": "n1", "target_id": "n2", "label": "POST /api/auth/login", "relation_type": "HTTP_CALLS|CALLS|USES_MODEL"}]}'
            )

            snippets_summary = "\n".join(
                f"- {fp}: L{sn.get('start_line', 1)}-L{sn.get('end_line', 1)}"
                for fp, sn in list(read_snippets.items())[:10]
            )
            valid_paths_sample = sorted(valid_files.keys())[:80]
            resp = llm.invoke(
                [
                    SystemMessage(content=graph_prompt),
                    HumanMessage(
                        content=(
                            f"Question: {state['query']}\n"
                            f"Verified Answer:\n{final_answer[:2800]}\n\n"
                            f"Files read:\n{snippets_summary}\n\n"
                            f"Valid file paths in repo:\n{json.dumps(valid_paths_sample)}"
                        )
                    ),
                ]
            )
            raw = resp.content
            txt = (
                "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in raw)
                if isinstance(raw, list)
                else str(raw or "")
            )
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if not m:
                return None
            parsed = json.loads(m.group(0))

            nodes_out: List[FlowNode] = []
            valid_ids: Set[str] = set()
            for raw_n in parsed.get("nodes", [])[:12]:
                fp_raw = str(raw_n.get("file_path", "")).strip().lstrip("/")
                if fp_raw.startswith("./"):
                    fp_raw = fp_raw[2:]
                fp = fp_raw if fp_raw in valid_files else next(
                    (k for k in valid_files if k.endswith("/" + fp_raw)),
                    None,
                )
                if not fp:
                    continue
                nid = str(raw_n.get("id") or f"n{len(nodes_out) + 1}")
                sname = str(raw_n.get("symbol_name") or Path(fp).stem).strip()
                db_sym = sym_lookup.get((fp, sname.lower()))
                raw_layer = str(raw_n.get("layer") or valid_files[fp])
                norm_layer = raw_layer if raw_layer in {"frontend", "backend", "database", "shared", "external"} else "backend"
                nodes_out.append(
                    FlowNode(
                        id=nid,
                        label=sname,
                        layer=norm_layer,  # type: ignore[arg-type]
                        file_path=fp,
                        symbol_name=db_sym["qualified_name"] if db_sym else sname,
                        kind=db_sym["kind"] if db_sym else str(raw_n.get("kind") or "function"),
                        start_line=db_sym["start_line"] if db_sym else int(raw_n.get("start_line") or 1),
                        end_line=db_sym["end_line"] if db_sym else int(raw_n.get("start_line") or 1),
                        verified=True,
                    )
                )
                valid_ids.add(nid)

            if len(nodes_out) < 2:
                return None

            edges_out: List[FlowEdge] = []
            node_file_by_id = {n.id: f"{n.file_path}:L{n.start_line}" for n in nodes_out}
            alias_to_id: Dict[str, str] = {}
            for n in nodes_out:
                alias_to_id[n.id] = n.id
                alias_to_id[n.symbol_name.lower()] = n.id
                alias_to_id[n.file_path.lower()] = n.id

            for raw_e in parsed.get("edges", [])[:20]:
                src_raw = str(raw_e.get("source_id", ""))
                tgt_raw = str(raw_e.get("target_id", ""))
                src = alias_to_id.get(src_raw) or alias_to_id.get(src_raw.lower(), "")
                tgt = alias_to_id.get(tgt_raw) or alias_to_id.get(tgt_raw.lower(), "")
                if src in valid_ids and tgt in valid_ids and src != tgt:
                    edges_out.append(
                        FlowEdge(
                            source_id=src,
                            target_id=tgt,
                            label=str(raw_e.get("label") or raw_e.get("relation_type") or "CALLS")[:60],
                            relation_type=str(raw_e.get("relation_type") or "CALLS"),
                            evidence_ref=node_file_by_id.get(src, ""),
                            verified=True,
                        )
                    )

            d_type = parsed.get("diagram_type")
            if d_type not in {"sequenceDiagram", "flowchart", "architecture", "dependency"}:
                d_type = preferred_type

            flow = ExecutionFlowGraph(
                title=f"Verified Flow: {state['query'][:70]}",
                diagram_type=d_type,  # type: ignore[arg-type]
                nodes=nodes_out,
                edges=edges_out,
                unverified_notes=[],
            )
            flow.mermaid_code = compile_mermaid_diagram(flow)
            return flow.model_dump()
        except Exception:
            return None

    def _verify_query_relevance(
        self,
        query: str,
        symbols: List[Dict[str, Any]],
        files: List[Dict[str, Any]],
    ) -> bool:
        """Prevents hallucinating flows when the user asks about a feature completely absent from the codebase."""
        if not symbols and not files:
            return False

        # Extract meaningful domain nouns (excluding generic words like luồng, hệ thống, file, function)
        generic_words = {
            "luong", "he", "thong", "hoat", "dong", "nhu", "the", "nao", "trong", "cua",
            "toi", "muon", "tim", "hieu", "chuc", "nang", "can", "chinh", "sua", "nhung",
            "file", "nao", "khi", "sau", "lan", "sai", "du", "lieu", "duoc", "lay", "tu",
            "va", "hien", "thi", "tren", "giao", "dien", "frontend", "backend", "database",
            "api", "flow", "how", "does", "work", "system", "what", "which", "files", "modify",
            "add", "feature", "create", "get", "update", "service", "controller", "model",
        }
        q_ascii = _strip_vi(query)
        raw_words = [w for w in re.findall(r"[a-z0-9_]{3,}", q_ascii) if w not in generic_words]
        expanded = [t for t in preprocess_semantic_tokens(query) if not t.startswith("#") and t not in generic_words]

        if not raw_words and not expanded:
            return bool(symbols)

        haystack = " ".join(
            [s["qualified_name"].lower() + " " + s["relative_path"].lower() + " " + s.get("docstring", "").lower() for s in symbols[:10]]
            + [f["relative_path"].lower() for f in files[:10]]
        )

        # At least one domain concept token must appear in actual matched symbols/paths!
        check_terms = set(expanded) | set(raw_words)
        if any(term in haystack for term in check_terms if len(term) >= 3):
            return True

        # Check top symbol RRF score
        top_score = symbols[0].get("score", 0.0) if symbols else 0.0
        return top_score >= 0.14

    # -------------------------------------------------------------------------
    # NODE 5: EVIDENCE & COMPLETENESS VERIFIER
    # -------------------------------------------------------------------------
    def _node_verify(self, state: AgentGraphState) -> Dict[str, Any]:
        if state.get("llm_direct_answer"):
            return {"needs_more_evidence": False}
        iteration = state.get("iteration", 1)
        max_iter = state.get("max_iterations", 2)
        edges = state.get("traversed_edges", [])
        syms = state.get("discovered_symbols", [])

        # If we found backend symbols on iteration 1 without reaching database yet, try 1 deeper hop
        has_db_edge = any(e.get("to_layer") == "database" or e.get("relation_type") == "USES_MODEL" for e in edges)
        if (
            state["intent"] in {"FLOW_TRACE", "FEATURE_MODIFICATION"}
            and syms
            and not has_db_edge
            and iteration < max_iter
        ):
            # Try expanding downstream from the deepest discovered symbol
            deep_candidates = [e.get("to_symbol") for e in edges if e.get("to_symbol")]
            for cand in deep_candidates[-2:]:
                if cand:
                    more = self.toolkit.dependency_analyzer(cand, direction="downstream_callees", max_depth=3)
                    self._flush_new_tool_events()
                    existing_ids = {x["id"] for x in edges}
                    for ne in more.get("edges", []):
                        if ne["id"] not in existing_ids:
                            edges.append(ne)
            return {"needs_more_evidence": False, "traversed_edges": edges}

        return {"needs_more_evidence": False}

    # -------------------------------------------------------------------------
    # NODE 6: SYNTHESIZER (Flow Graph + Mermaid + Change Impact + LLM/Evidence Report)
    # -------------------------------------------------------------------------
    def _node_synthesize(self, state: AgentGraphState) -> Dict[str, Any]:
        llm, llm_mode = _build_llm_client()

        if state.get("reused_cached_flow"):
            flow_dict = state["execution_flow"]
            citations = [
                SourceCitation(
                    file_path=n["file_path"],
                    symbol_name=n["symbol_name"],
                    start_line=n.get("start_line"),
                    end_line=n.get("end_line"),
                    evidence="Verified cached flow symbol",
                ).model_dump()
                for n in flow_dict.get("nodes", [])
            ]
            return {
                "citations": citations,
                "llm_mode": llm_mode,
            }

        intent = state["intent"]
        if intent == "CONVERSATIONAL":
            answer_md = self._build_conversational_reply(state["query"])
            return {
                "execution_flow": None,
                "change_impact": None,
                "citations": [],
                "answer_markdown": answer_md,
                "llm_mode": llm_mode,
            }

        if state.get("llm_flow_graph"):
            flow_graph = ExecutionFlowGraph(**state["llm_flow_graph"])
        else:
            flow_graph = self._assemble_execution_flow(state)
        citations = self._collect_verified_citations(state, flow_graph)
        impact_report: Optional[ChangeImpactReport] = None

        if intent in {"FEATURE_MODIFICATION", "IMPACT_ANALYSIS"}:
            impact_report = self._build_change_impact_report(state, flow_graph)

        # Synthesize final grounded Markdown explanation (LLM-enhanced if configured, else structured deterministic)
        answer_md = self._generate_grounded_markdown(state, flow_graph, impact_report, citations, llm)

        # Persist verified flow into Knowledge Cache if non-empty FLOW_TRACE
        if intent == "FLOW_TRACE" and len(flow_graph.nodes) >= 2:
            self._save_verified_flow(state["feature_key"], flow_graph, answer_md)

        return {
            "execution_flow": flow_graph.model_dump(),
            "change_impact": impact_report.model_dump() if impact_report else None,
            "citations": [c.model_dump() for c in citations],
            "answer_markdown": answer_md,
            "llm_mode": llm_mode,
        }

    def _assemble_execution_flow(self, state: AgentGraphState) -> ExecutionFlowGraph:
        intent = state["intent"]
        diagram_type: Literal["sequenceDiagram", "flowchart", "architecture", "dependency"] = "sequenceDiagram"
        if intent == "IMPACT_ANALYSIS":
            diagram_type = "dependency"
        elif intent == "ARCHITECTURE_OVERVIEW":
            diagram_type = "architecture"
        elif intent == "FEATURE_MODIFICATION":
            diagram_type = "flowchart"

        nodes_by_key: Dict[str, FlowNode] = {}
        edges_out: List[FlowEdge] = []
        seen_pairs: Set[tuple[str, str, str]] = set()

        def ensure_node(
            symbol_name: Optional[str],
            file_path: Optional[str],
            layer: Optional[str],
            kind: Optional[str],
            start_line: Optional[int],
            end_line: Optional[int],
        ) -> Optional[str]:
            if not file_path:
                return None
            sname = symbol_name or Path(file_path).stem
            key = f"{file_path}::{sname}"
            if key not in nodes_by_key:
                norm_layer = layer if layer in {"frontend", "backend", "database", "shared", "external"} else "backend"
                nodes_by_key[key] = FlowNode(
                    id=key,
                    label=sname,
                    layer=norm_layer,  # type: ignore[arg-type]
                    file_path=file_path,
                    symbol_name=sname,
                    kind=kind or "function",
                    start_line=start_line or 1,
                    end_line=end_line or (start_line or 1),
                    verified=True,
                )
            return key

        if intent == "IMPACT_ANALYSIS":
            for s in state.get("discovered_symbols", [])[:3]:
                ensure_node(s["qualified_name"], s["relative_path"], s["layer"], s["kind"], s["start_line"], s["end_line"])
            source_edges = state.get("upstream_edges", []) + state.get("traversed_edges", [])
        else:
            source_edges = state.get("traversed_edges", [])

        for ed in source_edges[:24]:
            if ed.get("relation_type") == "IMPORTS" and intent != "IMPACT_ANALYSIS":
                continue
            src_id = ensure_node(
                ed.get("from_symbol"),
                ed.get("from_file"),
                ed.get("from_layer"),
                ed.get("from_kind"),
                ed.get("from_start_line"),
                ed.get("from_end_line"),
            )
            tgt_id = ensure_node(
                ed.get("to_symbol"),
                ed.get("to_file"),
                ed.get("to_layer"),
                ed.get("to_kind"),
                ed.get("to_start_line"),
                ed.get("to_end_line"),
            )
            if src_id and tgt_id and src_id != tgt_id:
                rel = ed.get("relation_type", "CALLS")
                lbl = ed.get("raw_target_name") if rel == "HTTP_CALLS" else rel
                pair = (src_id, tgt_id, lbl)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    edges_out.append(
                        FlowEdge(
                            source_id=src_id,
                            target_id=tgt_id,
                            label=lbl,
                            relation_type=rel,
                            evidence_ref=f"{ed.get('from_file')}:L{ed.get('evidence_line', 1)}",
                            verified=True,
                        )
                    )

        if not nodes_by_key:
            for s in state.get("discovered_symbols", [])[:8]:
                ensure_node(s["qualified_name"], s["relative_path"], s["layer"], s["kind"], s["start_line"], s["end_line"])

        unverified_notes: List[str] = []
        present_layers = {n.layer for n in nodes_by_key.values()}
        if not nodes_by_key:
            unverified_notes.append(
                "Không tìm thấy symbol hoặc file nào trong codebase khớp với yêu cầu này (đã kiểm tra Index & AST)."
            )
        elif intent == "FLOW_TRACE":
            if "frontend" not in present_layers:
                unverified_notes.append("Chưa tìm thấy component Frontend gọi trực tiếp luồng này trong codebase.")
            if "database" not in present_layers:
                unverified_notes.append("Chưa phát hiện truy vấn ORM/Database Model trực tiếp trên nhánh thực thi này.")

        flow = ExecutionFlowGraph(
            title=f"Execution & Dependency Graph: {state['query'][:70]}",
            diagram_type=diagram_type,
            nodes=list(nodes_by_key.values()),
            edges=edges_out,
            unverified_notes=unverified_notes,
        )
        flow.mermaid_code = compile_mermaid_diagram(flow)
        return flow

    def _collect_verified_citations(
        self,
        state: AgentGraphState,
        flow: ExecutionFlowGraph,
    ) -> List[SourceCitation]:
        citations: List[SourceCitation] = []
        seen: Set[tuple[str, Optional[str]]] = set()

        for node in flow.nodes:
            key = (node.file_path, node.symbol_name)
            if key not in seen:
                seen.add(key)
                citations.append(
                    SourceCitation(
                        file_path=node.file_path,
                        symbol_name=node.symbol_name,
                        start_line=node.start_line,
                        end_line=node.end_line,
                        evidence=f"Verified [{node.layer}] {node.kind} in execution graph",
                    )
                )

        for sym in state.get("discovered_symbols", [])[:8]:
            key = (sym["relative_path"], sym["qualified_name"])
            if key not in seen:
                seen.add(key)
                citations.append(
                    SourceCitation(
                        file_path=sym["relative_path"],
                        symbol_name=sym["qualified_name"],
                        start_line=sym["start_line"],
                        end_line=sym["end_line"],
                        evidence=sym.get("signature", ""),
                    )
                )
        return citations[:16]

    def _build_change_impact_report(
        self,
        state: AgentGraphState,
        flow: ExecutionFlowGraph,
    ) -> ChangeImpactReport:
        intent = state["intent"]
        query = state["query"]
        items: List[ChangeImpactItem] = []
        seen_files: Set[str] = set()
        recommended_tests: List[str] = []
        risks: List[str] = list(flow.unverified_notes)

        if not flow.nodes and not state.get("discovered_symbols"):
            return ChangeImpactReport(
                requirement_summary=query,
                items=[],
                recommended_tests=[],
                risks_and_unverified=[
                    "Chưa đủ căn cứ trong source code hiện tại để đề xuất file chỉnh sửa (không tìm thấy module liên quan)."
                ],
            )

        if intent == "IMPACT_ANALYSIS":
            seeds = state.get("discovered_symbols", [])[:3]
            for seed in seeds:
                if seed["relative_path"] in seen_files:
                    continue
                seen_files.add(seed["relative_path"])
                items.append(
                    ChangeImpactItem(
                        category="MUST CHANGE",
                        file_path=seed["relative_path"],
                        symbol_name=seed["qualified_name"],
                        layer=seed["layer"],
                        start_line=seed["start_line"],
                        end_line=seed["end_line"],
                        reason=f"Module mục tiêu được yêu cầu thay đổi trực tiếp (`{seed['qualified_name']}`).",
                        proposed_change="Cập nhật chữ ký/nghiệp vụ và đảm bảo tương thích ngược với các caller bên dưới.",
                        affected_dependencies=[],
                        evidence_ref=f"{seed['relative_path']}:L{seed['start_line']}-L{seed['end_line']}",
                    )
                )

            for ed in state.get("upstream_edges", []):
                fp = ed.get("from_file")
                if not fp or fp in seen_files:
                    continue
                seen_files.add(fp)
                from_layer = ed.get("from_layer", "backend")
                from_sym = ed.get("from_symbol") or Path(fp).name
                to_sym = ed.get("to_symbol") or ed.get("raw_target_name")

                if from_layer == "test" or "test" in fp.lower():
                    recommended_tests.append(f"Chạy và cập nhật test tại `{fp}` (đang phụ thuộc vào `{to_sym}`).")
                    continue

                hop = ed.get("hop", 1)
                cat: Literal["MUST CHANGE", "SHOULD CHECK", "OPTIONAL", "NEW FILE"] = (
                    "SHOULD CHECK" if hop <= 3 else "OPTIONAL"
                )
                items.append(
                    ChangeImpactItem(
                        category=cat,
                        file_path=fp,
                        symbol_name=from_sym,
                        layer=from_layer,
                        start_line=ed.get("from_start_line") or ed.get("evidence_line"),
                        end_line=ed.get("from_end_line") or ed.get("evidence_line"),
                        reason=(
                            f"Phụ thuộc {ed['relation_type']} (khoảng cách hop={hop}) gọi tới `{to_sym}` "
                            f"tại dòng L{ed.get('evidence_line')}."
                        ),
                        proposed_change="Kiểm tra contract đầu vào/đầu ra và xử lý ngoại lệ nếu chữ ký hoặc DTO thay đổi.",
                        affected_dependencies=[str(to_sym)],
                        evidence_ref=f"{fp}:L{ed.get('evidence_line', 1)}",
                    )
                )

        else:
            # FEATURE_MODIFICATION: Classify layers along the traced baseline flow!
            for node in flow.nodes:
                if node.file_path in seen_files:
                    continue
                seen_files.add(node.file_path)

                if node.layer == "database" or node.kind == "model":
                    items.append(
                        ChangeImpactItem(
                            category="MUST CHANGE",
                            file_path=node.file_path,
                            symbol_name=node.symbol_name,
                            layer="database",
                            start_line=node.start_line,
                            end_line=node.end_line,
                            reason=f"Model/bảng dữ liệu `{node.symbol_name}` lưu trữ trạng thái thực thể của luồng nghiệp vụ này.",
                            proposed_change=(
                                "Bổ sung các trường trạng thái/bộ đếm cần thiết vào schema model để lưu trữ bền vững dữ liệu cho yêu cầu mới."
                            ),
                            affected_dependencies=[e.source_id.split("::")[-1] for e in flow.edges if e.target_id == node.id],
                            evidence_ref=f"{node.file_path}:L{node.start_line}-L{node.end_line}",
                        )
                    )
                elif node.layer == "backend" and (
                    "service" in node.file_path.lower() or "repository" in node.file_path.lower()
                ):
                    is_service = "service" in node.file_path.lower()
                    items.append(
                        ChangeImpactItem(
                            category="MUST CHANGE",
                            file_path=node.file_path,
                            symbol_name=node.symbol_name,
                            layer="backend",
                            start_line=node.start_line,
                            end_line=node.end_line,
                            reason=(
                                f"{'Business Service' if is_service else 'Repository'} `{node.symbol_name}` trực tiếp xử lý quy tắc nghiệp vụ và cập nhật trạng thái xuống Database."
                            ),
                            proposed_change=(
                                "Cập nhật điều kiện kiểm tra nghiệp vụ, cập nhật trạng thái/bộ đếm qua Repository và trả mã lỗi HTTP/thông điệp phù hợp."
                                if is_service
                                else "Thêm/cập nhật phương thức truy vấn và ghi nhận thay đổi trạng thái xuống Model."
                            ),
                            affected_dependencies=[e.target_id.split("::")[-1] for e in flow.edges if e.source_id == node.id],
                            evidence_ref=f"{node.file_path}:L{node.start_line}-L{node.end_line}",
                        )
                    )
                elif node.layer == "backend":
                    items.append(
                        ChangeImpactItem(
                            category="SHOULD CHECK",
                            file_path=node.file_path,
                            symbol_name=node.symbol_name,
                            layer="backend",
                            start_line=node.start_line,
                            end_line=node.end_line,
                            reason=f"Tầng Route/Controller `{node.symbol_name}` tiếp nhận request và ánh xạ response/HTTP status code.",
                            proposed_change="Kiểm tra schema request/response DTO và đảm bảo không nuốt mã lỗi nghiệp vụ mới từ Service.",
                            affected_dependencies=[],
                            evidence_ref=f"{node.file_path}:L{node.start_line}-L{node.end_line}",
                        )
                    )
                elif node.layer == "frontend":
                    items.append(
                        ChangeImpactItem(
                            category="SHOULD CHECK",
                            file_path=node.file_path,
                            symbol_name=node.symbol_name,
                            layer="frontend",
                            start_line=node.start_line,
                            end_line=node.end_line,
                            reason=f"Thành phần Frontend `{node.symbol_name}` gọi API và hiển thị trạng thái/thông báo lỗi cho người dùng.",
                            proposed_change="Kiểm tra cách hiển thị thông điệp lỗi/trạng thái mới từ response API trên giao diện người dùng.",
                            affected_dependencies=[],
                            evidence_ref=f"{node.file_path}:L{node.start_line}-L{node.end_line}",
                        )
                    )

            # Check cross-module upstream callers that also touch the modified entities/services
            for ed in state.get("upstream_edges", []):
                fp = ed.get("from_file")
                if not fp or fp in seen_files:
                    continue
                seen_files.add(fp)
                if ed.get("from_layer") == "test" or "test" in fp.lower():
                    recommended_tests.append(f"Bổ sung test case mới cho yêu cầu vào `{fp}`.")
                else:
                    items.append(
                        ChangeImpactItem(
                            category="OPTIONAL",
                            file_path=fp,
                            symbol_name=ed.get("from_symbol") or Path(fp).name,
                            layer=ed.get("from_layer", "backend"),
                            start_line=ed.get("evidence_line"),
                            end_line=ed.get("evidence_line"),
                            reason=f"Module liên đới có gọi/import thành phần đang chỉnh sửa (`{ed.get('raw_target_name')}`).",
                            proposed_change="Tuỳ phương án thiết kế (ví dụ thêm API mở khóa/cấu hình tham số hoặc đồng bộ trạng thái).",
                            affected_dependencies=[],
                            evidence_ref=f"{fp}:L{ed.get('evidence_line', 1)}",
                        )
                    )

            # Suggest DB migration if any database model is in MUST CHANGE
            if any(i.layer == "database" and i.category == "MUST CHANGE" for i in items):
                items.append(
                    ChangeImpactItem(
                        category="OPTIONAL",
                        file_path="backend/migrations/add_feature_columns.sql",
                        symbol_name="Database Schema Migration",
                        layer="database",
                        reason="Khi bổ sung cột mới vào ORM Model trên môi trường hiện hữu, cần script migration tương ứng.",
                        proposed_change="Tạo migration ALTER TABLE bổ sung các cột mới với giá trị mặc định an toàn.",
                        affected_dependencies=[],
                    )
                )

        # Include discovered test files & Git co-change hints
        for df in state.get("discovered_files", []):
            if df.get("layer") == "test":
                msg = f"Cập nhật và bổ sung unit/integration test trong `{df['relative_path']}`."
                if msg not in recommended_tests:
                    recommended_tests.append(msg)

        for co in state.get("git_insights", {}).get("co_changed_files", [])[:3]:
            co_fp = co["relative_path"]
            if "test" in co_fp.lower():
                msg = f"Kiểm tra bộ test `{co_fp}` (thường thay đổi cùng commit trong lịch sử Git)."
                if msg not in recommended_tests:
                    recommended_tests.append(msg)

        if not recommended_tests:
            recommended_tests.append(
                "Viết bổ sung Unit Test cho nhánh thành công, nhánh vi phạm ngưỡng giới hạn và Integration Test cho API endpoint liên quan."
            )

        # Order items: MUST CHANGE -> NEW FILE -> SHOULD CHECK -> OPTIONAL
        cat_rank = {"MUST CHANGE": 0, "NEW FILE": 1, "SHOULD CHECK": 2, "OPTIONAL": 3}
        items.sort(key=lambda x: cat_rank.get(x.category, 9))

        return ChangeImpactReport(
            requirement_summary=query,
            items=items,
            recommended_tests=recommended_tests,
            risks_and_unverified=risks,
        )

    def _generate_grounded_markdown(
        self,
        state: AgentGraphState,
        flow: ExecutionFlowGraph,
        impact: Optional[ChangeImpactReport],
        citations: List[SourceCitation],
        llm: Optional[Any],
    ) -> str:
        if state.get("llm_direct_answer"):
            return str(state["llm_direct_answer"])

        # Handle unverified / absent feature strictly without hallucination
        if not flow.nodes and not citations:
            return (
                "### Kết quả xác minh trên Source Code\n\n"
                "Agent đã thực hiện tìm kiếm trên **Codebase Knowledge Index** (FTS5, Semantic Vector và AST Symbol Graph) "
                f"nhưng **không tìm thấy file, class hay function nào** trong dự án khớp với yêu cầu: *\"{state['query']}\"*.\n\n"
                "- **Trạng thái:** `UNVERIFIED / NOT PRESENT IN CODEBASE`\n"
                "- **Cam kết chống suy diễn:** Agent không tự bịa ra tên file hoặc luồng xử lý không tồn tại. "
                "Nếu đây là một tính năng hoàn toàn mới chưa từng có module nền, vui lòng chỉ rõ module bạn muốn tích hợp vào."
            )

        # Build verified evidence digest from real AST edges & code snippets
        snippets_digest = []
        for fp, snip in list(state.get("read_snippets", {}).items())[:5]:
            snippets_digest.append(
                f"File `{fp}` (L{snip['start_line']}-L{snip['end_line']}):\n```\n{snip['numbered_code'][:900]}\n```"
            )

        edges_digest = [
            f"- `{e.source_id}` --[{e.label}]--> `{e.target_id}` (Evidence: `{e.evidence_ref}`)"
            for e in flow.edges
        ]

        # If an external LLM (Gemini / OpenAI) is configured, synthesize natural explanation strictly bound to evidence
        if llm is not None:
            try:
                with db_session(self.db_path) as conn:
                    valid_paths = {
                        r["relative_path"]
                        for r in conn.execute(
                            "SELECT relative_path FROM files WHERE project_id = ?", (self.project_id,)
                        ).fetchall()
                    }

                sys_prompt = (
                    "Bạn là Senior Software Architect & Codebase Investigator. "
                    "Hãy phân tích và trả lời câu hỏi của Developer bằng tiếng Việt rõ ràng, súc tích, chuyên sâu dựa TUYỆT ĐỐI vào bằng chứng source code được cung cấp.\n"
                    "QUY TẮC BẮT BUỘC:\n"
                    "1. Mọi khẳng định phải trích dẫn chính xác `file_path` và số dòng `L<start>-L<end>` từ dữ liệu đã cung cấp.\n"
                    "2. TUYỆT ĐỐI KHÔNG bịa đặt bất kỳ tên file, class, function hay bảng database nào không có trong danh sách bằng chứng.\n"
                    "3. Nếu có phần chưa xác minh được trong code, phải ghi rõ ở mục 'Điểm chưa xác minh'.\n"
                    f"Danh sách file hợp lệ duy nhất trong dự án: {sorted(valid_paths)}"
                )
                impact_txt = json.dumps(impact.model_dump(), ensure_ascii=False, indent=2) if impact else "N/A"
                user_ctx = (
                    f"Câu hỏi Developer: {state['query']}\n"
                    f"Loại phân tích (Intent): {state['intent']}\n\n"
                    f"Các Node đã xác minh:\n{json.dumps([n.model_dump() for n in flow.nodes], ensure_ascii=False)}\n\n"
                    f"Chuỗi quan hệ (Verified Edges):\n" + "\n".join(edges_digest) + "\n\n"
                    f"Phân tích Change Impact:\n{impact_txt}\n\n"
                    f"Trích đoạn Source Code thực tế:\n" + "\n\n".join(snippets_digest)
                )
                resp = llm.invoke([SystemMessage(content=sys_prompt), HumanMessage(content=user_ctx)])
                raw_content = resp.content
                if isinstance(raw_content, list):
                    content = "\n".join(
                        b.get("text", "") if isinstance(b, dict) else str(b)
                        for b in raw_content
                    )
                else:
                    content = str(raw_content or "")
                if content and len(content.strip()) > 60:
                    return content.strip()
            except Exception as exc:
                state["llm_mode"] = f"graph_deterministic (LLM error: {type(exc).__name__})"

        # Deterministic, citation-backed technical synthesis (100% grounded in AST & read code)
        sections: List[str] = []
        intent = state["intent"]

        if intent == "FLOW_TRACE":
            sections.append(f"### Phân Tích Luồng Xử Lý Xuyên Tầng: *{state['query']}*")
            by_layer: Dict[str, List[FlowNode]] = {"frontend": [], "backend": [], "database": []}
            for n in flow.nodes:
                by_layer.setdefault(n.layer, []).append(n)

            for layer_title, lkey in (
                ("1. Tầng Frontend (UI Component & API Service)", "frontend"),
                ("2. Tầng Backend (Route, Controller, Service & Repository)", "backend"),
                ("3. Tầng Database (ORM Model & Table Schema)", "database"),
            ):
                lnodes = by_layer.get(lkey, [])
                if lnodes:
                    sections.append(f"#### {layer_title}")
                    for n in lnodes:
                        out_calls = [e for e in flow.edges if e.source_id == n.id]
                        call_desc = (
                            "; ".join(
                                f"gọi `{e.target_id.split('::')[-1]}` qua `{e.label}` (bằng chứng `{e.evidence_ref}`)"
                                for e in out_calls
                            )
                            if out_calls
                            else "thực thi truy vấn/ánh xạ dữ liệu tại điểm cuối của tầng"
                        )
                        sections.append(
                            f"- **`{n.symbol_name}`** (`{n.file_path}:L{n.start_line}-L{n.end_line}`, loại `{n.kind}`): {call_desc}."
                        )

            if flow.edges:
                sections.append("#### 4. Trình Tự Luồng Dữ Liệu & Phản Hồi (End-to-End Evidence Chain)")
                for idx, e in enumerate(flow.edges, 1):
                    s_name = e.source_id.split("::")[-1]
                    t_name = e.target_id.split("::")[-1]
                    sections.append(
                        f"{idx}. `{s_name}` → **`{t_name}`** (`{e.relation_type}`: `{e.label}`) — *Source ref:* `{e.evidence_ref}`"
                    )

        elif intent == "FEATURE_MODIFICATION" and impact:
            sections.append(f"### Phân Tích Yêu Cầu & Đề Xuất Vị Trí Chỉnh Sửa Code")
            sections.append(
                f"Agent đã truy vết luồng hiện tại liên quan đến yêu cầu *\"{state['query']}\"* qua **{len(flow.nodes)} thành phần** "
                f"và đối chiếu trực tiếp mã nguồn để xác định các vị trí cần thay đổi:"
            )
            for cat in ("MUST CHANGE", "SHOULD CHECK", "OPTIONAL"):
                c_items = [i for i in impact.items if i.category == cat]
                if not c_items:
                    continue
                sections.append(f"#### [{cat}] ({len(c_items)} vị trí)")
                for it in c_items:
                    line_ref = f":L{it.start_line}-L{it.end_line}" if it.start_line else ""
                    sections.append(
                        f"- **`{it.file_path}{line_ref}`** (`{it.symbol_name or 'Module'}` — tầng `{it.layer}`)\n"
                        f"  - *Căn cứ trong source code:* {it.reason}\n"
                        f"  - *Hướng chỉnh sửa:* {it.proposed_change}"
                    )
            if impact.recommended_tests:
                sections.append("#### Kiểm Thử Cần Bổ Sung / Kiểm Tra")
                for t in impact.recommended_tests:
                    sections.append(f"- {t}")

        elif intent == "IMPACT_ANALYSIS" and impact:
            sections.append(f"### Phân Tích Tác Động Phụ Thuộc (Change Impact Analysis)")
            sections.append(
                f"Kết quả quét ngược đồ thị phụ thuộc (`upstream_callers` + `HTTP_CALLS` + `IMPORTS`) cho yêu cầu *\"{state['query']}\"*:"
            )
            for it in impact.items:
                line_ref = f":L{it.start_line}" if it.start_line else ""
                sections.append(
                    f"- **[{it.category}] `{it.file_path}{line_ref}`** (`{it.symbol_name}` — `{it.layer}`): {it.reason}"
                )
            if impact.recommended_tests:
                sections.append("#### Các Bộ Test Bị Ảnh Hưởng")
                for t in impact.recommended_tests:
                    sections.append(f"- {t}")

        else:
            with db_session(self.db_path) as conn:
                proj = row_to_dict(
                    conn.execute("SELECT * FROM projects WHERE id = ?", (self.project_id,)).fetchone()
                )
            proj_name = proj["name"] if proj else "Dự án hiện tại"
            stats = proj.get("stats_json", {}) if proj else {}
            tech = proj.get("tech_stack_summary", {}) if proj else {}
            langs = ", ".join(tech.get("primary_languages") or list((stats.get("languages") or {}).keys()))
            frameworks = ", ".join(tech.get("frameworks") or [])
            layers_map = stats.get("layers") or {}

            sections.append(f"### Tổng Quan Dự Án: {proj_name}")
            sections.append(
                f"- **Quy mô đã index:** `{stats.get('total_files', 0)}` files, `{stats.get('total_symbols', 0)}` symbols, "
                f"`{stats.get('total_edges', 0)}` graph edges.\n"
                f"- **Ngôn ngữ & Stack:** {langs or 'Đang phân tích'}"
                + (f" ({frameworks})" if frameworks else "")
                + f"\n- **Phân bổ tầng:** Frontend (`{layers_map.get('frontend', 0)}`), Backend (`{layers_map.get('backend', 0)}`), "
                f"Database (`{layers_map.get('database', 0)}`), Tests (`{layers_map.get('test', 0)}`)."
            )

            # Extract clean prose/bullet description from README (skip code blocks & Mermaid syntax)
            for fp, snip in state.get("read_snippets", {}).items():
                if fp.lower().endswith("readme.md"):
                    in_code_block = False
                    title_line = ""
                    prose_lines: List[str] = []
                    for raw_ln in snip.get("numbered_code", "").splitlines():
                        ln = re.sub(r"^L\d+\s*\|\s*", "", raw_ln).strip()
                        if ln.startswith("```"):
                            in_code_block = not in_code_block
                            continue
                        if in_code_block or not ln:
                            continue
                        if ln.startswith("![") or ln.startswith("---") or ln.startswith("<") or "-->" in ln:
                            continue
                        if ln.startswith("# "):
                            if not title_line:
                                title_line = ln.lstrip("# ").strip()
                            continue
                        if ln.startswith("#"):
                            low_h = ln.lower()
                            if prose_lines and any(k in low_h for k in ("setup", "install", "getting started", "usage", "cài đặt", "chạy")):
                                break
                            continue
                        prose_lines.append(ln)
                        if len(prose_lines) >= 4:
                            break
                    if title_line or prose_lines:
                        desc_block = []
                        if title_line:
                            desc_block.append(f"**{title_line}**")
                        desc_block.extend(prose_lines)
                        sections.append(f"#### Mục Tiêu Dự Án (theo `{fp}`)\n" + "\n".join(desc_block))
                    break

            # Show exposed API endpoints if present in index
            with db_session(self.db_path) as conn:
                api_rows = conn.execute(
                    """
                    SELECT a.http_method, a.raw_path, f.relative_path, a.line_number
                    FROM api_endpoints a
                    JOIN files f ON f.id = a.file_id
                    WHERE a.project_id = ? AND a.direction = 'EXPOSED_BACKEND'
                    ORDER BY f.relative_path, a.line_number
                    LIMIT 12
                    """,
                    (self.project_id,),
                ).fetchall()
                non_cfg_syms = conn.execute(
                    """
                    SELECT s.qualified_name, s.kind, s.start_line, s.end_line, s.docstring, f.relative_path, f.layer
                    FROM symbols s
                    JOIN files f ON f.id = s.file_id
                    WHERE s.project_id = ? AND f.layer IN ('frontend', 'backend', 'database')
                      AND f.relative_path NOT LIKE '%config%'
                    ORDER BY
                      CASE s.kind WHEN 'route' THEN 1 WHEN 'component' THEN 2 WHEN 'model' THEN 3 WHEN 'class' THEN 4 ELSE 5 END,
                      f.relative_path, s.start_line
                    LIMIT 12
                    """,
                    (self.project_id,),
                ).fetchall()

            if api_rows:
                sections.append("#### Các API Endpoints Chính")
                for ep in api_rows:
                    sections.append(
                        f"- `{ep['http_method']} {ep['raw_path']}` — `{ep['relative_path']}:L{ep['line_number']}`"
                    )

            sections.append("#### Các Thành Phần Xử Lý Cốt Lõi Trong Source Code")
            if non_cfg_syms:
                for s in non_cfg_syms:
                    doc = f" — {s['docstring'].splitlines()[0][:100]}" if s["docstring"] else ""
                    sections.append(
                        f"- `[{s['layer'].upper()}]` **`{s['qualified_name']}`** (`{s['kind']}` · `{s['relative_path']}:L{s['start_line']}-L{s['end_line']}`){doc}"
                    )
            else:
                for n in flow.nodes[:12]:
                    sections.append(f"- `[{n.layer.upper()}]` **`{n.symbol_name}`** — `{n.file_path}:L{n.start_line}-L{n.end_line}`")

        if flow.unverified_notes:
            sections.append("#### Lưu Ý / Phần Chưa Xác Minh")
            for note in flow.unverified_notes:
                sections.append(f"- {note}")

        return "\n\n".join(sections)

    def _build_conversational_reply(self, query: str) -> str:
        with db_session(self.db_path) as conn:
            proj = row_to_dict(
                conn.execute("SELECT * FROM projects WHERE id = ?", (self.project_id,)).fetchone()
            )
        proj_name = proj["name"] if proj else "dự án hiện tại"
        stats = proj.get("stats_json", {}) if proj else {}
        return (
            f"Chào bạn! Tôi là **CodeTrace AI Agent**, hiện đang kết nối với codebase **{proj_name}** "
            f"(`{stats.get('total_files', 0)}` files · `{stats.get('total_symbols', 0)}` symbols đã được lập chỉ mục).\n\n"
            "Bạn có thể hỏi tôi theo các tình huống thực tế như:\n"
            "- **Tổng quan kiến trúc:** *\"Dự án này đang làm về cái gì?\"* hoặc *\"Kiến trúc tổng thể của dự án như thế nào?\"*\n"
            "- **Truy vết luồng xử lý:** *\"Luồng đăng nhập / xử lý chính đang hoạt động như thế nào?\"*\n"
            "- **Tìm vị trí sửa code:** *\"Tôi muốn bổ sung chức năng X, cần chỉnh sửa những file nào?\"*\n"
            "- **Phân tích tác động:** *\"Nếu thay đổi `<TênClass/Function>` thì những module nào bị ảnh hưởng?\"*"
        )

    def _save_verified_flow(self, feature_key: str, flow: ExecutionFlowGraph, summary: str) -> None:
        with db_session(self.db_path) as conn:
            proj = conn.execute(
                "SELECT last_indexed_commit FROM projects WHERE id = ?", (self.project_id,)
            ).fetchone()
            commit_hash = proj["last_indexed_commit"] if proj else None

            rel_paths = list({n.file_path for n in flow.nodes})
            involved_ids: List[str] = []
            if rel_paths:
                placeholders = ",".join("?" for _ in rel_paths)
                frows = conn.execute(
                    f"SELECT id FROM files WHERE project_id = ? AND relative_path IN ({placeholders})",
                    [self.project_id, *rel_paths],
                ).fetchall()
                involved_ids = [r["id"] for r in frows]

            conn.execute(
                "DELETE FROM verified_flows WHERE project_id = ? AND feature_key = ?",
                (self.project_id, feature_key),
            )
            conn.execute(
                """
                INSERT INTO verified_flows (
                    id, project_id, feature_key, title, commit_hash, is_stale,
                    involved_file_ids, flow_graph_json, mermaid_diagram, summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
                """,
                (
                    f"flow_{uuid.uuid4().hex[:12]}",
                    self.project_id,
                    feature_key,
                    flow.title,
                    commit_hash,
                    json.dumps(involved_ids),
                    json.dumps(flow.model_dump(), ensure_ascii=False),
                    flow.mermaid_code,
                    summary,
                    utc_now_iso(),
                ),
            )

    def run_query(
        self,
        query: str,
        conversation_id: Optional[str] = None,
    ) -> AgentAnalysisResponse:
        self.toolkit.execution_log.clear()
        self._last_emitted_tool_idx = 0
        now = utc_now_iso()
        history_context = ""

        with db_session(self.db_path) as conn:
            if conversation_id:
                existing_conv = conn.execute(
                    "SELECT id FROM conversations WHERE id = ? AND project_id = ?",
                    (conversation_id, self.project_id),
                ).fetchone()
                if not existing_conv:
                    conversation_id = None

            if not conversation_id:
                conversation_id = f"conv_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO conversations (id, project_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (conversation_id, self.project_id, query[:80], now, now),
                )
            else:
                prev_msgs = conn.execute(
                    "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY created_at DESC LIMIT 2",
                    (conversation_id,),
                ).fetchall()
                history_context = " | ".join(r["content"] for r in prev_msgs)
                conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))

            conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content, agent_trace_json, created_at) VALUES (?, ?, 'user', ?, '{}', ?)",
                (f"msg_{uuid.uuid4().hex[:12]}", conversation_id, query, now),
            )

        final_state = self.graph.invoke(
            {
                "project_id": self.project_id,
                "conversation_id": conversation_id,
                "query": query,
                "history_context": history_context,
            }
        )

        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        tool_records = [ToolExecutionRecord(**rec) for rec in self.toolkit.execution_log]
        plan_steps = [PlanStep(**p) for p in final_state.get("plan", [])]
        citations = [SourceCitation(**c) for c in final_state.get("citations", [])]
        exec_flow = (
            ExecutionFlowGraph(**final_state["execution_flow"])
            if final_state.get("execution_flow")
            else None
        )
        impact = (
            ChangeImpactReport(**final_state["change_impact"])
            if final_state.get("change_impact")
            else None
        )

        response = AgentAnalysisResponse(
            conversation_id=conversation_id,
            message_id=msg_id,
            intent=final_state["intent"],
            reused_cached_flow=bool(final_state.get("reused_cached_flow", False)),
            plan=plan_steps,
            tool_calls=tool_records,
            answer_markdown=final_state.get("answer_markdown", ""),
            citations=citations,
            execution_flow=exec_flow,
            change_impact=impact,
            llm_mode=final_state.get("llm_mode", "graph_deterministic"),
        )

        with db_session(self.db_path) as conn:
            conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content, agent_trace_json, created_at) VALUES (?, ?, 'assistant', ?, ?, ?)",
                (
                    msg_id,
                    conversation_id,
                    response.answer_markdown,
                    json.dumps(response.model_dump(), ensure_ascii=False),
                    utc_now_iso(),
                ),
            )

        return response
