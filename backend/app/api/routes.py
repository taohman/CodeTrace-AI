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

        # Layer & language breakdown for architecture metrics
        layer_breakdown = [
            dict(r)
            for r in conn.execute(
                """
                SELECT layer, COUNT(*) AS file_count, COALESCE(SUM(line_count), 0) AS total_lines
                FROM files
                WHERE project_id = ?
                GROUP BY layer
                ORDER BY total_lines DESC
                """,
                (project_id,),
            ).fetchall()
        ]

        language_breakdown = [
            dict(r)
            for r in conn.execute(
                """
                SELECT language, COUNT(*) AS file_count, COALESCE(SUM(line_count), 0) AS total_lines
                FROM files
                WHERE project_id = ?
                GROUP BY language
                ORDER BY total_lines DESC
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
        "layer_breakdown": layer_breakdown,
        "language_breakdown": language_breakdown,
    }


@router.get("/projects/{project_id}/git-history")
def get_project_git_history(
    project_id: str,
    limit: int = Query(default=20, ge=1, le=50),
) -> Dict[str, Any]:
    """Returns detailed Git commit history with changed file stats for the project."""
    import git

    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"])

    if not root_path.exists():
        return {"is_git_repo": False, "commits": [], "branch": None}

    try:
        repo = git.Repo(str(root_path), search_parent_directories=True)
    except Exception:
        return {"is_git_repo": False, "commits": [], "branch": None}

    try:
        branch = repo.active_branch.name if not repo.head.is_detached else "HEAD (detached)"
    except Exception:
        branch = "HEAD"

    commits: List[Dict[str, Any]] = []
    try:
        for commit in repo.iter_commits(max_count=limit):
            stats_files = commit.stats.files if commit.stats else {}
            changed_files = [
                {
                    "path": fp.replace("\\", "/"),
                    "insertions": meta.get("insertions", 0),
                    "deletions": meta.get("deletions", 0),
                }
                for fp, meta in list(stats_files.items())[:25]
            ]
            commits.append(
                {
                    "sha": commit.hexsha,
                    "short_sha": commit.hexsha[:7],
                    "message": commit.message.strip(),
                    "author": getattr(commit.author, "name", "Unknown"),
                    "authored_at": commit.committed_datetime.isoformat(),
                    "files_changed": len(stats_files),
                    "insertions": commit.stats.total.get("insertions", 0) if commit.stats else 0,
                    "deletions": commit.stats.total.get("deletions", 0) if commit.stats else 0,
                    "changed_files": changed_files,
                }
            )
    except Exception:
        return {"is_git_repo": True, "branch": branch, "commits": []}

    return {
        "is_git_repo": True,
        "branch": branch,
        "commits": commits,
    }


@router.get("/projects/{project_id}/git-diff")
def get_project_git_diff(
    project_id: str,
    commit_sha: str = Query(..., min_length=4, max_length=64),
) -> Dict[str, Any]:
    """Returns unified diff for a specific Git commit in the project."""
    import git

    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"])

    try:
        repo = git.Repo(str(root_path), search_parent_directories=True)
        commit = repo.commit(commit_sha)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=f"Commit not found: {exc}")

    parent = commit.parents[0] if commit.parents else git.NULL_TREE
    diffs = commit.diff(parent, R=True, create_patch=True) if parent != git.NULL_TREE else commit.diff(git.NULL_TREE, create_patch=True)

    files: List[Dict[str, Any]] = []
    for d in diffs[:20]:
        file_path = (d.b_path or d.a_path or "unknown").replace("\\", "/")
        try:
            raw_patch = d.diff.decode("utf-8", errors="replace") if isinstance(d.diff, (bytes, bytearray)) else str(d.diff or "")
        except Exception:
            raw_patch = ""
        if len(raw_patch) > 12000:
            raw_patch = raw_patch[:12000] + "\n... [Diff truncated]"
        files.append(
            {
                "path": file_path,
                "change_type": d.change_type or "M",
                "patch": raw_patch,
            }
        )

    return {
        "sha": commit.hexsha,
        "short_sha": commit.hexsha[:7],
        "message": commit.message.strip(),
        "author": getattr(commit.author, "name", "Unknown"),
        "authored_at": commit.committed_datetime.isoformat(),
        "files": files,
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


@router.get("/projects/{project_id}/audit")
def audit_project_codebase(project_id: str) -> Dict[str, Any]:
    """Runs static security, quality, and architectural coupling audit on indexed project files."""
    with db_session() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"])

        file_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT relative_path, layer, language, line_count FROM files WHERE project_id = ?",
                (project_id,),
            ).fetchall()
        ]
        endpoints = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.direction, a.http_method, a.raw_path, a.normalized_path, a.line_number, f.relative_path
                FROM api_endpoints a
                JOIN files f ON f.id = a.file_id
                WHERE a.project_id = ?
                """,
                (project_id,),
            ).fetchall()
        ]
        hotspots = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.qualified_name, s.start_line, f.relative_path, COUNT(e.id) AS incoming_refs
                FROM edges e
                JOIN symbols s ON s.id = e.target_symbol_id
                JOIN files f ON f.id = s.file_id
                WHERE e.project_id = ? AND e.relation_type != 'IMPORTS'
                GROUP BY s.id
                HAVING incoming_refs >= 5
                ORDER BY incoming_refs DESC
                LIMIT 10
                """,
                (project_id,),
            ).fetchall()
        ]

    findings: List[Dict[str, Any]] = []
    secret_re = re.compile(
        r"""(?:api_key|secret_key|password|jwt_secret|private_key)\s*[:=]\s*["'][^"']{6,}["']""",
        re.IGNORECASE,
    )
    dangerous_re = re.compile(r"\b(eval|exec)\s*\(|dangerouslySetInnerHTML")
    todo_re = re.compile(r"\b(TODO|FIXME|HACK|XXX)\b[:\s]*(.*)")

    for f in file_rows:
        rel = f["relative_path"]
        loc = f["line_count"] or 0
        if loc > 400:
            findings.append(
                {
                    "id": f"loc_{rel}",
                    "severity": "WARNING",
                    "category": "Maintainability",
                    "title": f"File quá dài ({loc} dòng)",
                    "description": "Nên tách module thành các thành phần nhỏ hơn để dễ bảo trì và kiểm thử.",
                    "file_path": rel,
                    "line_number": 1,
                }
            )

        abs_file = root_path / rel
        if not abs_file.is_file():
            continue
        try:
            lines = abs_file.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            continue

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            if secret_re.search(stripped) and "example" not in rel.lower() and "test" not in rel.lower():
                findings.append(
                    {
                        "id": f"sec_{rel}_{idx}",
                        "severity": "CRITICAL",
                        "category": "Security",
                        "title": "Nghi ngờ hardcode thông tin nhạy cảm",
                        "description": "Phát hiện giá trị gán trực tiếp cho biến secret/password/key. Nên chuyển sang biến môi trường (.env).",
                        "file_path": rel,
                        "line_number": idx,
                    }
                )
            elif dangerous_re.search(stripped):
                findings.append(
                    {
                        "id": f"dng_{rel}_{idx}",
                        "severity": "CRITICAL",
                        "category": "Security",
                        "title": "Sử dụng hàm thực thi động rủi ro cao",
                        "description": f"Phát hiện lời gọi `{dangerous_re.search(stripped).group(0)}` có thể gây lỗ hổng XSS hoặc Code Injection.",
                        "file_path": rel,
                        "line_number": idx,
                    }
                )
            elif todo_re.search(stripped) and len(findings) < 60:
                m = todo_re.search(stripped)
                note = m.group(2).strip()[:90] if m else ""
                findings.append(
                    {
                        "id": f"todo_{rel}_{idx}",
                        "severity": "INFO",
                        "category": "Tech Debt",
                        "title": f"Đánh dấu {m.group(1) if m else 'TODO'}",
                        "description": note or "Cần rà soát lại ghi chú kỹ thuật tại dòng này.",
                        "file_path": rel,
                        "line_number": idx,
                    }
                )

    # Cross-layer API bridge check
    fe_keys = {(e["normalized_path"], e["http_method"]) for e in endpoints if e["direction"] == "CONSUMED_FRONTEND"}
    be_keys = {(e["normalized_path"], e["http_method"]) for e in endpoints if e["direction"] == "EXPOSED_BACKEND"}
    for ep in endpoints:
        key = (ep["normalized_path"], ep["http_method"])
        if ep["direction"] == "CONSUMED_FRONTEND" and key not in be_keys:
            findings.append(
                {
                    "id": f"unbridged_fe_{ep['relative_path']}_{ep['line_number']}",
                    "severity": "WARNING",
                    "category": "Architecture",
                    "title": f"Frontend gọi API chưa khớp Backend ({ep['http_method']} {ep['raw_path']})",
                    "description": "Không tìm thấy route Backend tương ứng trong AST index. Kiểm tra lại URL hoặc prefix router.",
                    "file_path": ep["relative_path"],
                    "line_number": ep["line_number"],
                }
            )

    for hs in hotspots:
        findings.append(
            {
                "id": f"hotspot_{hs['relative_path']}_{hs['qualified_name']}",
                "severity": "INFO",
                "category": "Coupling",
                "title": f"High Coupling: {hs['qualified_name']} ({hs['incoming_refs']} callers)",
                "description": "Symbol có mức độ phụ thuộc vào cao; mọi thay đổi cần chạy regression test kỹ lưỡng.",
                "file_path": hs["relative_path"],
                "line_number": hs["start_line"],
            }
        )

    sev_order = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    findings.sort(key=lambda x: sev_order.get(x["severity"], 3))

    critical_cnt = sum(1 for x in findings if x["severity"] == "CRITICAL")
    warning_cnt = sum(1 for x in findings if x["severity"] == "WARNING")
    info_cnt = sum(1 for x in findings if x["severity"] == "INFO")
    score = max(15, 100 - critical_cnt * 15 - warning_cnt * 5 - min(15, info_cnt * 1))

    return {
        "project_id": project_id,
        "health_score": score,
        "summary": {
            "critical": critical_cnt,
            "warning": warning_cnt,
            "info": info_cnt,
            "total_files_scanned": len(file_rows),
        },
        "findings": findings[:50],
    }


@router.post("/projects/{project_id}/generate-docs")
def generate_architecture_docs(project_id: str) -> Dict[str, Any]:
    """Generates a comprehensive ARCHITECTURE.md onboarding document from the AST & Graph index."""
    with db_session() as conn:
        proj = row_to_dict(
            conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        )
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        layers = [
            dict(r)
            for r in conn.execute(
                "SELECT layer, COUNT(*) AS file_count, COALESCE(SUM(line_count), 0) AS total_lines FROM files WHERE project_id = ? GROUP BY layer ORDER BY total_lines DESC",
                (project_id,),
            ).fetchall()
        ]
        endpoints = [
            dict(r)
            for r in conn.execute(
                """
                SELECT a.direction, a.http_method, a.raw_path, f.relative_path, a.line_number
                FROM api_endpoints a
                JOIN files f ON f.id = a.file_id
                WHERE a.project_id = ?
                ORDER BY a.direction, a.raw_path
                LIMIT 30
                """,
                (project_id,),
            ).fetchall()
        ]
        hotspots = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.qualified_name, f.relative_path, s.start_line, COUNT(e.id) AS incoming_refs
                FROM edges e
                JOIN symbols s ON s.id = e.target_symbol_id
                JOIN files f ON f.id = s.file_id
                WHERE e.project_id = ? AND e.relation_type != 'IMPORTS'
                GROUP BY s.id
                ORDER BY incoming_refs DESC
                LIMIT 8
                """,
                (project_id,),
            ).fetchall()
        ]

    stats = proj.get("stats_json") or {}
    lines: List[str] = [
        f"# Kiến trúc Hệ thống — {proj['name']}",
        "",
        f"> Tài liệu được sinh tự động từ **CodeTrace AI AST & Dependency Index** (`{utc_now_iso()}`).",
        "",
        "## 1. Tổng quan Dự án",
        f"- **Nguồn:** `{proj['source_type']}`",
        f"- **Tổng số file đã index:** `{stats.get('total_files', 0)}`",
        f"- **Tổng số symbols (Class/Function/Component):** `{stats.get('total_symbols', 0)}`",
        "",
        "## 2. Phân bổ theo Tầng Kiến trúc (Layers)",
        "| Layer | Số lượng File | Tổng dòng code (LOC) |",
        "| --- | ---: | ---: |",
    ]
    for l in layers:
        lines.append(f"| `{l['layer']}` | {l['file_count']} | {l['total_lines']:,} |")

    lines.extend(
        [
            "",
            "## 3. Sơ đồ Tương tác Xuyên tầng",
            "```mermaid",
            "flowchart LR",
            "  FE[Frontend Layer] -->|HTTP / REST| BE[Backend API & Services]",
            "  BE -->|ORM / Queries| DB[(Database / Models)]",
            "```",
            "",
            "## 4. Danh mục API Endpoints Chính",
        ]
    )
    if endpoints:
        for ep in endpoints:
            lines.append(
                f"- **[{ep['direction']}]** `{ep['http_method']} {ep['raw_path']}` — `{ep['relative_path']}:L{ep['line_number']}`"
            )
    else:
        lines.append("- *Chưa phát hiện HTTP endpoint nào trong AST index.*")

    lines.extend(["", "## 5. Các Module / Symbol Trọng yếu (High Blast-Radius)"])
    if hotspots:
        for hs in hotspots:
            lines.append(
                f"- `{hs['qualified_name']}` ({hs['incoming_refs']} callers) — `{hs['relative_path']}:L{hs['start_line']}`"
            )
    else:
        lines.append("- *Chưa có dữ liệu dependency hotspot.*")

    # Optional LLM executive summary enrichment if API key is configured
    llm_client, llm_mode = _build_llm_client()
    if llm_client is not None:
        try:
            prompt = (
                f"Viết một đoạn tóm tắt kiến trúc ngắn gọn (4-6 câu bằng tiếng Việt) cho dự án '{proj['name']}' "
                f"dựa trên các layer: {json.dumps(layers, ensure_ascii=False)} và top symbols: {json.dumps(hotspots[:5], ensure_ascii=False)}."
            )
            ai_msg = llm_client.invoke(
                [
                    SystemMessage(content="Bạn là Software Architect. Chỉ mô tả dựa trên dữ liệu được cung cấp, không bịa đặt."),
                    HumanMessage(content=prompt),
                ]
            )
            raw_doc = getattr(ai_msg, "content", None)
            doc_txt = (
                "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in raw_doc)
                if isinstance(raw_doc, list)
                else str(raw_doc or "")
            ).strip()
            if doc_txt:
                lines.insert(4, doc_txt)
                lines.insert(5, "")
        except Exception:
            pass

    return {
        "project_id": project_id,
        "filename": f"{proj['name'].lower().replace(' ', '-')}-ARCHITECTURE.md",
        "markdown": "\n".join(lines),
        "llm_mode": llm_mode,
    }


from pydantic import BaseModel


class GitCommitRequest(BaseModel):
    message: str
    files: Optional[List[str]] = None


class GenerateTestsRequest(BaseModel):
    file_path: str


@router.get("/projects/{project_id}/git-status")
def get_project_git_status(project_id: str) -> Dict[str, Any]:
    """Returns modified, staged, and untracked files in the project's Git working tree."""
    import git

    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"])

    if not root_path.exists():
        return {"is_git_repo": False, "changes": []}

    try:
        repo = git.Repo(str(root_path), search_parent_directories=True)
    except Exception:
        return {"is_git_repo": False, "changes": []}

    changes: List[Dict[str, str]] = []
    seen: set[str] = set()

    try:
        for item in repo.index.diff(None):
            fp = (item.b_path or item.a_path or "").replace("\\", "/")
            if fp and fp not in seen:
                seen.add(fp)
                changes.append({"path": fp, "status": item.change_type or "M"})
        for item in repo.index.diff("HEAD"):
            fp = (item.b_path or item.a_path or "").replace("\\", "/")
            if fp and fp not in seen:
                seen.add(fp)
                changes.append({"path": fp, "status": f"S:{item.change_type or 'M'}"})
    except Exception:
        pass

    try:
        for fp in repo.untracked_files:
            norm = fp.replace("\\", "/")
            if norm not in seen:
                seen.add(norm)
                changes.append({"path": norm, "status": "??"})
    except Exception:
        pass

    return {"is_git_repo": True, "changes": changes[:100]}


@router.post("/projects/{project_id}/git-commit")
def commit_project_changes(project_id: str, payload: GitCommitRequest) -> Dict[str, Any]:
    """Stages selected files (or all changes) and creates a Git commit."""
    import git

    msg = payload.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Commit message cannot be empty")

    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"]).resolve()

    try:
        repo = git.Repo(str(root_path), search_parent_directories=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Not a Git repository: {exc}")

    repo_root = Path(repo.working_tree_dir or root_path).resolve()
    try:
        if payload.files:
            safe_paths: List[str] = []
            for fp in payload.files:
                candidate = (repo_root / fp).resolve()
                if not str(candidate).startswith(str(repo_root)):
                    raise HTTPException(status_code=400, detail=f"Invalid file path: {fp}")
                safe_paths.append(fp)
            if safe_paths:
                repo.git.add("--", *safe_paths)
        else:
            repo.git.add(A=True)

        commit = repo.index.commit(msg)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Git commit failed: {exc}")

    return {
        "sha": commit.hexsha,
        "short_sha": commit.hexsha[:7],
        "message": commit.message.strip(),
        "committed_files": payload.files or ["ALL"],
    }


@router.post("/projects/{project_id}/generate-tests")
def generate_unit_tests(project_id: str, payload: GenerateTestsRequest) -> Dict[str, Any]:
    """Generates starter unit tests for a source file based on its AST symbols and source code."""
    norm_path = payload.file_path.replace("\\", "/").lstrip("/")

    with db_session() as conn:
        proj = conn.execute("SELECT root_path FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        root_path = Path(proj["root_path"]).resolve()

        file_row = conn.execute(
            "SELECT id, language, layer FROM files WHERE project_id = ? AND relative_path = ?",
            (project_id, norm_path),
        ).fetchone()
        if not file_row:
            raise HTTPException(status_code=404, detail=f"File not indexed: {norm_path}")

        symbols = [
            dict(r)
            for r in conn.execute(
                """
                SELECT name, qualified_name, kind, signature, start_line, end_line
                FROM symbols
                WHERE file_id = ?
                ORDER BY start_line ASC
                """,
                (file_row["id"],),
            ).fetchall()
        ]

    abs_file = (root_path / norm_path).resolve()
    if not str(abs_file).startswith(str(root_path)) or not abs_file.is_file():
        raise HTTPException(status_code=404, detail="Source file not found on disk")

    source_text = abs_file.read_text(encoding="utf-8", errors="ignore")[:8000]
    lang = file_row["language"]
    base_name = Path(norm_path).stem

    llm_client, llm_mode = _build_llm_client()
    if llm_client is not None:
        try:
            prompt = (
                f"Hãy viết bộ unit test thực tế, chạy được cho file `{norm_path}` (ngôn ngữ: {lang}).\n"
                f"Danh sách symbols AST: {json.dumps(symbols[:15], ensure_ascii=False)}\n\n"
                f"Nội dung mã nguồn:\n```{lang}\n{source_text}\n```\n\n"
                "Chỉ trả về code test (không giải thích dài dòng), dùng pytest nếu là Python hoặc vitest/jest nếu là TS/JS."
            )
            ai_msg = llm_client.invoke(
                [
                    SystemMessage(content="Bạn là Senior QA & Software Engineer. Viết unit test sạch, rõ ràng, không bịa đặt import ngoài codebase."),
                    HumanMessage(content=prompt),
                ]
            )
            raw_test = getattr(ai_msg, "content", None)
            content = (
                "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in raw_test)
                if isinstance(raw_test, list)
                else str(raw_test or "")
            ).strip()
            # Strip markdown code fence if wrapped
            fence_match = re.match(r"^```[a-zA-Z0-9_-]*\n([\s\S]*?)\n```$", content)
            if fence_match:
                content = fence_match.group(1).strip()
            if content:
                test_ext = "py" if lang == "python" else ("ts" if "ts" in lang else "js")
                test_filename = f"test_{base_name}.{test_ext}" if lang == "python" else f"{base_name}.test.{test_ext}"
                return {
                    "file_path": norm_path,
                    "test_filename": test_filename,
                    "language": lang,
                    "test_code": content,
                    "llm_mode": llm_mode,
                }
        except Exception:
            pass

    # Deterministic AST fallback template
    testable = [s for s in symbols if s["kind"] in ("function", "method", "class", "component")]
    if lang == "python":
        lines = [
            "import pytest",
            f"# Auto-generated unit test skeleton for {norm_path}",
            "",
        ]
        if not testable:
            lines.extend([
                f"def test_{base_name}_module_loads():",
                "    assert True",
            ])
        else:
            for s in testable[:12]:
                fn_name = re.sub(r"[^a-zA-Z0-9_]", "_", s["name"]).lower()
                lines.extend([
                    f"def test_{fn_name}_happy_path():",
                    f"    # Target: {s['qualified_name']} (L{s['start_line']}-L{s['end_line']})",
                    "    # TODO: Arrange inputs, Act by calling target, Assert expected result",
                    "    assert True",
                    "",
                    f"def test_{fn_name}_edge_case():",
                    f"    # Verify boundary/error handling for {s['qualified_name']}",
                    "    assert True",
                    "",
                ])
        test_filename = f"test_{base_name}.py"
    else:
        lines = [
            'import { describe, it, expect } from "vitest";',
            f"// Auto-generated unit test skeleton for {norm_path}",
            "",
            f'describe("{base_name}", () => {{',
        ]
        if not testable:
            lines.extend([
                '  it("loads module cleanly", () => {',
                "    expect(true).toBe(true);",
                "  });",
            ])
        else:
            for s in testable[:12]:
                lines.extend([
                    f'  it("handles {s["qualified_name"]} (L{s["start_line"]})", () => {{',
                    "    // TODO: Arrange, Act, Assert",
                    "    expect(true).toBe(true);",
                    "  });",
                ])
        lines.append("});")
        test_ext = "ts" if "ts" in lang else "js"
        test_filename = f"{base_name}.test.{test_ext}"

    return {
        "file_path": norm_path,
        "test_filename": test_filename,
        "language": lang,
        "test_code": "\n".join(lines),
        "llm_mode": "deterministic_ast",
    }
