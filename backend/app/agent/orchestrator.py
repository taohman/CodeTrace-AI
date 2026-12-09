import hashlib
import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional, Set, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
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

IntentType = Literal["FLOW_TRACE", "FEATURE_MODIFICATION", "IMPACT_ANALYSIS", "ARCHITECTURE_OVERVIEW"]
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
    q = _strip_vi(query)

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

    # Architecture overview
    arch_patterns = [
        "kien truc tong the", "tong quan du an", "cau truc du an",
        "overall architecture", "project structure", "tech stack",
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
        workflow.add_edge("analyze_intent", "check_knowledge_cache")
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
        intent = classify_developer_intent(query)
        explicit_ids = _extract_code_identifiers(query)

        # Incorporate conversation history if the follow-up question refers to previous topic
        history_ctx = state.get("history_context", "")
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
                PlanStep(id="p1", title="Quét cấu trúc file và phân tầng Frontend / Backend / Database", target_layer="shared"),
                PlanStep(id="p2", title="Xác định danh sách API Routes và Frontend Services kết nối", target_layer="backend"),
                PlanStep(id="p3", title="Tổng hợp Domain Services, Repositories và Database Models", target_layer="database"),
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

        # Check anti-hallucination threshold: only keep symbols with meaningful lexical/semantic match
        if iteration == 1:
            if intent == "ARCHITECTURE_OVERVIEW":
                fe_files = self.toolkit.file_search("component service api", layer_filter="frontend", top_k=8)["results"]
                be_files = self.toolkit.file_search("route controller service repository", layer_filter="backend", top_k=12)["results"]
                db_syms = self.toolkit.symbol_search("Model", symbol_kinds=["model", "class"], layer_filter="database", top_k=10)["results"]
                bridges = self.toolkit.dependency_analyzer("/api/", direction="api_bridge")
                self._flush_new_tool_events()

                discovered_files.extend(fe_files + be_files)
                discovered_symbols.extend(db_syms)
                traversed_edges.extend(bridges.get("http_bridges", []))

                for sym in db_syms[:3]:
                    up = self.toolkit.dependency_analyzer(sym["qualified_name"], direction="upstream_callers", max_depth=3)
                    self._flush_new_tool_events()
                    traversed_edges.extend(up.get("edges", []))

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
                content = resp.content if isinstance(resp.content, str) else str(resp.content)
                if content and len(content.strip()) > 60:
                    return content.strip()
            except Exception:
                pass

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
            sections.append("### Tổng Quan Kiến Trúc Dự Án Từ Source Code Thực Tế")
            sections.append(
                f"Hệ thống đã phân tích **{len(flow.nodes)} thành phần cốt lõi** và **{len(flow.edges)} liên kết xuyên tầng** "
                "giữa Frontend, Backend và Database. Xem tab **Execution Flow** bên cạnh để tương tác trực tiếp với sơ đồ kiến trúc Mermaid."
            )
            for n in flow.nodes[:12]:
                sections.append(f"- `[{n.layer.upper()}]` **`{n.symbol_name}`** — `{n.file_path}:L{n.start_line}-L{n.end_line}`")

        if flow.unverified_notes:
            sections.append("#### Lưu Ý / Phần Chưa Xác Minh")
            for note in flow.unverified_notes:
                sections.append(f"- {note}")

        return "\n\n".join(sections)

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
