import asyncio
import difflib
import json
import queue
import re
import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.orchestrator import CodebaseUnderstandingOrchestrator, _build_llm_client
from app.config import RuntimeLLMConfig, get_llm_config, settings, update_llm_config
from app.db.database import db_session, row_to_dict, utc_now_iso
from app.db.vector_store import ProjectVectorStore
from app.indexer.index_builder import CodebaseIndexBuilder
from app.ingestion.repo_manager import clone_git_repository, extract_zip_safely, get_git_head_commit
from app.schemas.models import (
    AgentAnalysisResponse,
    ChatQueryRequest,
    PreviewDiffRequest,
    PreviewDiffResponse,
    ProjectCreateGitRequest,
    ProjectCreateLocalRequest,
)
from app.tools.code_tools import CodebaseToolkit

router = APIRouter(prefix="/api")


def _format_project_record(proj: Dict[str, Any]) -> Dict[str, Any]:
    root = Path(proj["root_path"])
    live_commit = get_git_head_commit(root) if root.exists() else None
    indexed_commit = proj.get("last_indexed_commit")
    has_new_commits = bool(live_commit and indexed_commit and live_commit != indexed_commit)
    return {
        **proj,
        "live_git_commit": live_commit,
        "has_unindexed_commits": has_new_commits,
        "effective_status": "stale" if has_new_commits else proj.get("index_status", "pending"),
    }


@router.get("/health")
def health_check() -> Dict[str, Any]:
    cfg = get_llm_config()
    return {
        "status": "ok",
        "app": settings.app_name,
        "llm_configured": bool(cfg.gemini_api_key or cfg.openai_api_key),
    }


@router.get("/settings/llm")
def get_llm_settings() -> Dict[str, Any]:
    cfg = get_llm_config()
    return {
        "provider": cfg.provider,
        "gemini_configured": bool(cfg.gemini_api_key),
        "gemini_model": cfg.gemini_model,
        "openai_configured": bool(cfg.openai_api_key),
        "openai_base_url": cfg.openai_base_url or "",
        "openai_model": cfg.openai_model,
    }


@router.put("/settings/llm")
def put_llm_settings(payload: RuntimeLLMConfig) -> Dict[str, Any]:
    cfg = update_llm_config(payload)
    return {
        "provider": cfg.provider,
        "gemini_configured": bool(cfg.gemini_api_key),
        "gemini_model": cfg.gemini_model,
        "openai_configured": bool(cfg.openai_api_key),
        "openai_base_url": cfg.openai_base_url or "",
        "openai_model": cfg.openai_model,
    }


@router.get("/projects")
def list_projects() -> Dict[str, Any]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        projects = [_format_project_record(row_to_dict(r)) for r in rows if r]
    return {"projects": projects}


@router.get("/projects/{project_id}")
def get_project(project_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Project not found")
        proj = _format_project_record(row_to_dict(row))
        stale_flows = conn.execute(
            "SELECT COUNT(*) AS cnt FROM verified_flows WHERE project_id = ? AND is_stale = 1",
            (project_id,),
        ).fetchone()["cnt"]
        verified_flows = conn.execute(
            "SELECT COUNT(*) AS cnt FROM verified_flows WHERE project_id = ? AND is_stale = 0",
            (project_id,),
        ).fetchone()["cnt"]
        proj["cached_flows"] = {"verified": verified_flows, "stale": stale_flows}
    return proj


@router.post("/projects/sample")
def import_sample_project() -> Dict[str, Any]:
    sample_dir = settings.sample_app_dir.resolve()
    if not sample_dir.exists():
        raise HTTPException(status_code=404, detail=f"Sample app directory not found at {sample_dir}")

    with db_session() as conn:
        existing = conn.execute(
            "SELECT id FROM projects WHERE root_path = ? LIMIT 1", (str(sample_dir),)
        ).fetchone()
        if existing:
            project_id = existing["id"]
        else:
            project_id = f"proj_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO projects (id, name, source_type, root_path, index_status, updated_at)
                VALUES (?, ?, 'local', ?, 'pending', ?)
                """,
                (project_id, "ShopFlow Commerce (Sample Fullstack)", str(sample_dir), utc_now_iso()),
            )

    builder = CodebaseIndexBuilder()
    index_summary = builder.index_project(project_id)
    return {"project": get_project(project_id), "index_summary": index_summary}


@router.post("/projects/local")
def create_local_project(req: ProjectCreateLocalRequest) -> Dict[str, Any]:
    target_dir = Path(req.local_path).expanduser().resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"Directory does not exist: {req.local_path}")

    project_id = f"proj_{uuid.uuid4().hex[:10]}"
    proj_name = req.name.strip() or target_dir.name
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, source_type, root_path, index_status, updated_at)
            VALUES (?, ?, 'local', ?, 'pending', ?)
            """,
            (project_id, proj_name, str(target_dir), utc_now_iso()),
        )

    try:
        index_summary = CodebaseIndexBuilder().index_project(project_id)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Indexing failed: {exc}") from exc

    return {"project": get_project(project_id), "index_summary": index_summary}


@router.post("/projects/git")
def create_git_project(req: ProjectCreateGitRequest) -> Dict[str, Any]:
    project_id = f"proj_{uuid.uuid4().hex[:10]}"
    dest_dir = settings.repos_dir / project_id
    inferred_name = req.name or req.git_url.rstrip("/").split("/")[-1].removesuffix(".git") or "Git Project"

    try:
        cloned_root = clone_git_repository(req.git_url.strip(), dest_dir, branch=req.branch)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to clone Git repository: {exc}") from exc

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, source_type, root_path, git_url, index_status, updated_at)
            VALUES (?, ?, 'git', ?, ?, 'pending', ?)
            """,
            (project_id, inferred_name, str(cloned_root.resolve()), req.git_url.strip(), utc_now_iso()),
        )

    index_summary = CodebaseIndexBuilder().index_project(project_id)
    return {"project": get_project(project_id), "index_summary": index_summary}


@router.post("/projects/upload-zip")
async def create_zip_project(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
) -> Dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="Please upload a valid .zip archive")

    project_id = f"proj_{uuid.uuid4().hex[:10]}"
    dest_dir = settings.repos_dir / project_id
    proj_name = (name or Path(file.filename).stem).strip() or "Uploaded ZIP Project"

    with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        tmp_path = Path(tmp.name)
        content = await file.read()
        tmp.write(content)

    try:
        extracted_root = extract_zip_safely(tmp_path, dest_dir)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to extract ZIP archive: {exc}") from exc
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, source_type, root_path, index_status, updated_at)
            VALUES (?, ?, 'zip', ?, 'pending', ?)
            """,
            (project_id, proj_name, str(extracted_root.resolve()), utc_now_iso()),
        )

    index_summary = CodebaseIndexBuilder().index_project(project_id)
    return {"project": get_project(project_id), "index_summary": index_summary}


@router.post("/projects/{project_id}/reindex")
def reindex_project(project_id: str, force_full: bool = Query(False)) -> Dict[str, Any]:
    summary = CodebaseIndexBuilder().index_project(project_id, force_full=force_full)
    return {"project": get_project(project_id), "index_summary": summary}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Project not found")
        proj = dict(row)
        conn.execute("DELETE FROM files_fts WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM symbols_fts WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    ProjectVectorStore(project_id).delete()
    managed_dir = (settings.repos_dir / project_id).resolve()
    if proj["source_type"] in {"zip", "git"} and managed_dir.exists():
        shutil.rmtree(managed_dir, ignore_errors=True)

    return {"deleted": project_id}


@router.get("/projects/{project_id}/tree")
def get_project_file_tree(project_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        files = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, relative_path, language, layer, line_count, size_bytes
                FROM files WHERE project_id = ?
                ORDER BY relative_path ASC
                """,
                (project_id,),
            ).fetchall()
        ]

    # Build nested folder tree for Code Explorer UI
    root_node: Dict[str, Any] = {"name": "", "path": "", "type": "folder", "children": {}}
    for f in files:
        parts = f["relative_path"].split("/")
        curr = root_node
        built_parts: List[str] = []
        for part in parts[:-1]:
            built_parts.append(part)
            children_map = curr["children"]
            if part not in children_map:
                children_map[part] = {
                    "name": part,
                    "path": "/".join(built_parts),
                    "type": "folder",
                    "children": {},
                }
            curr = children_map[part]
        fname = parts[-1]
        curr["children"][fname] = {
            "name": fname,
            "path": f["relative_path"],
            "type": "file",
            "language": f["language"],
            "layer": f["layer"],
            "line_count": f["line_count"],
        }

    def dict_tree_to_list(node: Dict[str, Any]) -> List[Dict[str, Any]]:
        items = list(node["children"].values())
        items.sort(key=lambda x: (0 if x["type"] == "folder" else 1, x["name"].lower()))
        out: List[Dict[str, Any]] = []
        for it in items:
            if it["type"] == "folder":
                out.append(
                    {
                        "name": it["name"],
                        "path": it["path"],
                        "type": "folder",
                        "children": dict_tree_to_list(it),
                    }
                )
            else:
                out.append(it)
        return out

    return {"files": files, "tree": dict_tree_to_list(root_node)}


@router.get("/projects/{project_id}/file")
def read_project_file(project_id: str, path: str = Query(...)) -> Dict[str, Any]:
    norm_path = path.strip().lstrip("/")
    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        frow = conn.execute(
            "SELECT * FROM files WHERE project_id = ? AND relative_path = ?",
            (project_id, norm_path),
        ).fetchone()
        if not frow:
            raise HTTPException(status_code=404, detail=f"File '{path}' not found in index")

        symbols = [
            dict(s)
            for s in conn.execute(
                """
                SELECT id, name, qualified_name, kind, start_line, end_line, signature, docstring
                FROM symbols WHERE file_id = ? ORDER BY start_line ASC
                """,
                (frow["id"],),
            ).fetchall()
        ]
        endpoints = [
            dict(ep)
            for ep in conn.execute(
                "SELECT direction, http_method, raw_path, normalized_path, line_number FROM api_endpoints WHERE file_id = ?",
                (frow["id"],),
            ).fetchall()
        ]

    root_path = Path(proj["root_path"]).resolve()
    abs_file = (root_path / frow["relative_path"]).resolve()
    if not str(abs_file).startswith(str(root_path)) or not abs_file.exists():
        raise HTTPException(status_code=404, detail="File missing on disk")

    content = abs_file.read_text(encoding="utf-8", errors="replace")
    return {
        "relative_path": frow["relative_path"],
        "language": frow["language"],
        "layer": frow["layer"],
        "line_count": frow["line_count"],
        "content": content,
        "symbols": symbols,
        "api_endpoints": endpoints,
    }


@router.get("/projects/{project_id}/search")
def search_project_codebase(
    project_id: str,
    q: str = Query(..., min_length=1),
    mode: str = Query("symbols"),
    layer: Optional[str] = Query(None),
) -> Dict[str, Any]:
    toolkit = CodebaseToolkit(project_id)
    if mode == "files":
        return toolkit.file_search(q, layer_filter=layer, top_k=20)
    return toolkit.symbol_search(q, layer_filter=layer, top_k=25)


@router.get("/projects/{project_id}/insights")
def get_project_insights(project_id: str) -> Dict[str, Any]:
    """Returns API endpoint catalog, high-blast-radius symbol hotspots, and recent Git activity."""
    with db_session() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        endpoints = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.id, a.direction, a.http_method, a.raw_path, a.normalized_path,
                       a.line_number, f.relative_path, f.layer,
                       s.qualified_name AS symbol_name
                FROM api_endpoints a
                JOIN files f ON f.id = a.file_id
                LEFT JOIN symbols s ON s.id = a.symbol_id
                WHERE a.project_id = ?
                ORDER BY a.direction, a.normalized_path, a.http_method
                """,
                (project_id,),
            ).fetchall()
        ]

        # Blast-radius hotspots: symbols with the most incoming dependency edges
        hotspots = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.qualified_name, s.kind, s.start_line, s.end_line,
                       f.relative_path, f.layer,
                       COUNT(e.id) AS incoming_refs
                FROM edges e
                JOIN symbols s ON s.id = e.target_symbol_id
                JOIN files f ON f.id = s.file_id
                WHERE e.project_id = ? AND e.relation_type != 'IMPORTS'
                GROUP BY s.id
                ORDER BY incoming_refs DESC
                LIMIT 12
                """,
                (project_id,),
            ).fetchall()
        ]

    # Mark which FE/BE endpoints are bridged across layers
    fe_norms = {(e["normalized_path"], e["http_method"]) for e in endpoints if e["direction"] == "CONSUMED_FRONTEND"}
    be_norms = {(e["normalized_path"], e["http_method"]) for e in endpoints if e["direction"] == "EXPOSED_BACKEND"}
    for ep in endpoints:
        key = (ep["normalized_path"], ep["http_method"])
        ep["is_bridged"] = (
            key in be_norms if ep["direction"] == "CONSUMED_FRONTEND" else key in fe_norms
        )

    git_info = CodebaseToolkit(project_id).git_analyzer(mode="recent_repo_changes", limit=8)

    return {
        "project_id": project_id,
        "endpoints": endpoints,
        "hotspots": hotspots,
        "recent_commits": git_info.get("commits", []),
    }


@router.get("/projects/{project_id}/conversations")
def list_project_conversations(project_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM conversations WHERE project_id = ? ORDER BY updated_at DESC LIMIT 30",
            (project_id,),
        ).fetchall()
    return {"conversations": [dict(r) for r in rows]}


@router.get("/conversations/{conversation_id}")
def get_conversation_detail(conversation_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        conv = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        msgs = [
            row_to_dict(m)
            for m in conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC",
                (conversation_id,),
            ).fetchall()
        ]
    return {"conversation": dict(conv), "messages": msgs}


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str) -> Dict[str, Any]:
    with db_session() as conn:
        conv = conn.execute("SELECT id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
    return {"deleted": conversation_id}


@router.post("/projects/{project_id}/preview-diff", response_model=PreviewDiffResponse)
def generate_patch_preview(project_id: str, req: PreviewDiffRequest) -> PreviewDiffResponse:
    """Generates a read-only Unified Diff preview for a proposed change without modifying disk files."""
    norm_path = req.file_path.strip().lstrip("/")
    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

    root_path = Path(proj["root_path"]).resolve()
    abs_file = (root_path / norm_path).resolve()
    if not str(abs_file).startswith(str(root_path)):
        raise HTTPException(status_code=400, detail="Invalid file path")

    is_new_file = not abs_file.exists()
    full_lines = [] if is_new_file else abs_file.read_text(encoding="utf-8", errors="replace").splitlines()

    if is_new_file:
        win_start, win_end = 1, 0
        orig_slice: List[str] = []
    else:
        s_line = max(1, (req.start_line or 1) - 4)
        e_line = min(len(full_lines), (req.end_line or min(len(full_lines), s_line + 45)) + 4)
        if e_line - s_line > 90:
            e_line = s_line + 90
        win_start, win_end = s_line, e_line
        orig_slice = full_lines[win_start - 1 : win_end]

    llm, llm_mode = _build_llm_client()
    proposed_slice: Optional[List[str]] = None
    explanation = f"Bản xem trước gợi ý chỉnh sửa cho `{norm_path}` (chế độ đọc an toàn — không ghi đè file gốc)."

    if llm is not None:
        try:
            sys_p = (
                "Bạn là Senior Software Engineer. Hãy viết đoạn code ĐÃ CHỈNH SỬA thay thế trực tiếp cho đoạn code gốc bên dưới "
                "để đáp ứng yêu cầu phát triển mới. Giữ nguyên style, thụt lề và ngôn ngữ lập trình của file.\n"
                "Trả về đúng định dạng:\n"
                "EXPLANATION: <1-2 câu giải thích ngắn gọn bằng tiếng Việt>\n"
                "```code\n<đoạn code mới hoàn chỉnh thay cho đoạn gốc>\n```"
            )
            usr_p = (
                f"File: {norm_path} ({'NEW FILE' if is_new_file else f'Lines {win_start}-{win_end}'})\n"
                f"Symbol: {req.symbol_name or 'N/A'}\n"
                f"Yêu cầu tổng thể: {req.requirement}\n"
                f"Hướng thay đổi tại file này: {req.proposed_change}\n\n"
                f"Đoạn code gốc hiện tại:\n```\n" + "\n".join(orig_slice) + "\n```"
            )
            resp = llm.invoke([SystemMessage(content=sys_p), HumanMessage(content=usr_p)])
            raw = resp.content
            txt = (
                "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in raw)
                if isinstance(raw, list)
                else str(raw or "")
            )
            exp_m = re.search(r"EXPLANATION:\s*(.+)", txt)
            if exp_m:
                explanation = exp_m.group(1).strip()
            code_m = re.search(r"```[A-Za-z0-9_-]*\n(.*?)```", txt, re.DOTALL)
            if code_m:
                proposed_slice = code_m.group(1).rstrip("\n").splitlines()
        except Exception as exc:
            llm_mode = f"graph_deterministic ({type(exc).__name__})"

    if proposed_slice is None:
        comment_prefix = "--" if norm_path.endswith(".sql") else ("//" if norm_path.endswith((".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".java")) else "#")
        if is_new_file:
            proposed_slice = [
                f"{comment_prefix} Proposed new file: {norm_path}",
                f"{comment_prefix} Requirement: {req.requirement[:100]}",
                f"{comment_prefix} Action: {req.proposed_change[:120]}",
            ]
        else:
            proposed_slice = list(orig_slice)
            insert_idx = min(1, len(proposed_slice))
            indent = re.match(r"^\s*", proposed_slice[insert_idx - 1] if proposed_slice else "").group(0)  # type: ignore[union-attr]
            proposed_slice.insert(
                insert_idx,
                f"{indent}{comment_prefix} [Proposed Change] {req.proposed_change[:110]}",
            )

    if is_new_file:
        new_full = proposed_slice
    else:
        new_full = full_lines[: win_start - 1] + proposed_slice + full_lines[win_end:]

    diff_lines = list(
        difflib.unified_diff(
            full_lines,
            new_full,
            fromfile="/dev/null" if is_new_file else f"a/{norm_path}",
            tofile=f"b/{norm_path}",
            n=3,
            lineterm="",
        )
    )
    diff_text = "\n".join(diff_lines) if diff_lines else f"--- a/{norm_path}\n+++ b/{norm_path}\n@@ No line changes generated @@"

    return PreviewDiffResponse(
        file_path=norm_path,
        is_new_file=is_new_file,
        diff_unified=diff_text,
        explanation=explanation,
        llm_mode=llm_mode,
    )


@router.post("/chat", response_model=AgentAnalysisResponse)
def analyze_codebase_query(req: ChatQueryRequest) -> AgentAnalysisResponse:
    try:
        orchestrator = CodebaseUnderstandingOrchestrator(req.project_id)
        return orchestrator.run_query(req.query, conversation_id=req.conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/chat/stream")
async def analyze_codebase_query_stream(req: ChatQueryRequest) -> StreamingResponse:
    event_queue: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

    def on_agent_event(evt: Dict[str, Any]) -> None:
        event_queue.put(evt)

    def worker() -> None:
        try:
            orchestrator = CodebaseUnderstandingOrchestrator(
                req.project_id,
                event_callback=on_agent_event,
            )
            result = orchestrator.run_query(req.query, conversation_id=req.conversation_id)
            event_queue.put({"type": "complete", "response": result.model_dump()})
        except Exception as exc:
            event_queue.put({"type": "error", "message": str(exc)})
        finally:
            event_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def sse_generator():
        while True:
            item = await asyncio.to_thread(event_queue.get)
            if item is None:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
