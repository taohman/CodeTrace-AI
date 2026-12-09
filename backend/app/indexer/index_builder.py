import json
import sqlite3
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

from app.db.database import db_session, expand_code_tokens, row_to_dict, utc_now_iso
from app.db.vector_store import ProjectVectorStore
from app.indexer.ast_extractor import FileASTResult, TreeSitterASTExtractor
from app.ingestion.repo_manager import ScannedFile, get_git_head_commit, scan_repository_files


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _resolve_import_to_file(
    importer_rel_path: str,
    module_path: str,
    all_rel_paths: Set[str],
    suffix_lookup: Dict[str, List[str]],
) -> Optional[str]:
    """Resolves TS/JS relative imports (../../services/authApi) and Python module paths (src.services.auth_service)."""
    if not module_path:
        return None

    importer_dir = PurePosixPath(importer_rel_path).parent
    candidates: List[str] = []

    if module_path.startswith("."):
        joined = (importer_dir / module_path).as_posix()
        # Normalize .. segments
        parts: List[str] = []
        for seg in joined.split("/"):
            if seg in {"", "."}:
                continue
            if seg == "..":
                if parts:
                    parts.pop()
            else:
                parts.append(seg)
        norm_base = "/".join(parts)
        for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".py", "/index.ts", "/index.tsx", "/index.js", "/__init__.py"):
            candidates.append(norm_base + ext)
    elif "::" in module_path:
        # Rust crate::domain::contract::lifecycle -> domain/contract/lifecycle.rs or mod.rs
        rs_clean = module_path.removeprefix("crate::").removeprefix("self::").removeprefix("super::")
        rs_segs = rs_clean.split("::")
        for trim in (rs_segs, rs_segs[:-1]):
            if not trim:
                continue
            rs_path = "/".join(trim)
            candidates.extend([f"{rs_path}.rs", f"{rs_path}/mod.rs", f"src/{rs_path}.rs", f"src/{rs_path}/mod.rs"])
    else:
        dotted_as_path = module_path.replace(".", "/")
        for ext in (".py", ".ts", ".tsx", ".js", ".java", ".go", "/__init__.py", "/index.ts"):
            candidates.append(dotted_as_path + ext)
        if "/" in module_path:
            # Go package directory match
            pkg_tail = module_path.split("/")[-1]
            candidates.append(f"{module_path}/{pkg_tail}.go")

    for cand in candidates:
        if cand in all_rel_paths:
            return cand
        matches = suffix_lookup.get(cand)
        if matches and len(matches) == 1:
            return matches[0]
        elif matches:
            # Prefer match sharing top-level folder with importer (e.g. backend/...)
            importer_top = importer_rel_path.split("/")[0]
            for m in matches:
                if m.startswith(importer_top + "/"):
                    return m
            return matches[0]

    return None


class CodebaseIndexBuilder:
    """Builds and incrementally updates the Structural, Lexical (FTS5), and Semantic (FAISS) Codebase Index."""

    def __init__(self, db_path: Optional[Path] = None, vectors_dir: Optional[Path] = None):
        self.db_path = db_path
        self.vectors_dir = vectors_dir
        self.extractor = TreeSitterASTExtractor()

    def index_project(self, project_id: str, force_full: bool = False) -> Dict[str, Any]:
        with db_session(self.db_path) as conn:
            proj_row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            if not proj_row:
                raise ValueError(f"Project {project_id} not found")
            project = row_to_dict(proj_row)
            assert project is not None
            root_path = Path(project["root_path"])
            if not root_path.exists():
                raise FileNotFoundError(f"Repository path does not exist: {root_path}")

            conn.execute(
                "UPDATE projects SET index_status = 'indexing', updated_at = ? WHERE id = ?",
                (utc_now_iso(), project_id),
            )

        scanned_files, lang_counts = scan_repository_files(root_path)
        current_commit = get_git_head_commit(root_path)

        with db_session(self.db_path) as conn:
            existing_rows = conn.execute(
                "SELECT id, relative_path, content_hash FROM files WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            existing_by_path = {r["relative_path"]: (r["id"], r["content_hash"]) for r in existing_rows}
            scanned_by_path = {sf.relative_path: sf for sf in scanned_files}

            changed_file_ids: Set[str] = set()
            deleted_paths = set(existing_by_path.keys()) - set(scanned_by_path.keys())
            for d_path in deleted_paths:
                fid, _ = existing_by_path[d_path]
                changed_file_ids.add(fid)

            modified_or_new_files: List[ScannedFile] = []
            unchanged_count = 0
            for sf in scanned_files:
                prev = existing_by_path.get(sf.relative_path)
                if not force_full and prev is not None and prev[1] == sf.content_hash:
                    unchanged_count += 1
                else:
                    if prev is not None:
                        changed_file_ids.add(prev[0])
                    modified_or_new_files.append(sf)

            # Fast path: zero file changes and not forced
            if not force_full and not deleted_paths and not modified_or_new_files and existing_rows:
                conn.execute(
                    "UPDATE projects SET index_status = 'ready', last_indexed_commit = ?, updated_at = ? WHERE id = ?",
                    (current_commit, utc_now_iso(), project_id),
                )
                return {
                    "project_id": project_id,
                    "incremental": True,
                    "changed_files": 0,
                    "unchanged_files": unchanged_count,
                    "commit": current_commit,
                }

            # Mark verified flows touching changed/deleted files as stale!
            if changed_file_ids:
                flow_rows = conn.execute(
                    "SELECT id, involved_file_ids FROM verified_flows WHERE project_id = ? AND is_stale = 0",
                    (project_id,),
                ).fetchall()
                for frow in flow_rows:
                    try:
                        involved = set(json.loads(frow["involved_file_ids"] or "[]"))
                    except json.JSONDecodeError:
                        involved = set()
                    if involved & changed_file_ids:
                        conn.execute("UPDATE verified_flows SET is_stale = 1 WHERE id = ?", (frow["id"],))

            # Clean deleted & modified file records before re-extracting symbols
            for d_path in deleted_paths:
                fid, _ = existing_by_path[d_path]
                self._delete_file_artifacts(conn, fid)

            for sf in modified_or_new_files:
                prev = existing_by_path.get(sf.relative_path)
                if prev is not None:
                    self._delete_file_artifacts(conn, prev[0])

            # Insert new/updated files & symbols
            now_str = utc_now_iso()
            ast_by_rel_path: Dict[str, FileASTResult] = {}

            for sf in scanned_files:
                ast_by_rel_path[sf.relative_path] = self.extractor.extract(sf.content, sf.language)

            for sf in modified_or_new_files:
                file_id = existing_by_path[sf.relative_path][0] if sf.relative_path in existing_by_path else _new_id("file")
                conn.execute(
                    """
                    INSERT INTO files (id, project_id, relative_path, language, layer, content_hash, line_count, size_bytes, indexed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        file_id,
                        project_id,
                        sf.relative_path,
                        sf.language,
                        sf.layer,
                        sf.content_hash,
                        sf.line_count,
                        sf.size_bytes,
                        now_str,
                    ),
                )
                conn.execute(
                    "INSERT INTO files_fts (file_id, project_id, relative_path, tokenized_content) VALUES (?, ?, ?, ?)",
                    (
                        file_id,
                        project_id,
                        expand_code_tokens(sf.relative_path),
                        expand_code_tokens(sf.content),
                    ),
                )

                ast_res = ast_by_rel_path[sf.relative_path]
                sym_qname_to_id: Dict[str, str] = {}
                for sym in ast_res.symbols:
                    sym_id = _new_id("sym")
                    sym_qname_to_id[sym.qualified_name] = sym_id
                    conn.execute(
                        """
                        INSERT INTO symbols (id, project_id, file_id, name, qualified_name, kind, start_line, end_line, signature, docstring, snippet)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sym_id,
                            project_id,
                            file_id,
                            sym.name,
                            sym.qualified_name,
                            sym.kind,
                            sym.start_line,
                            sym.end_line,
                            sym.signature,
                            sym.docstring,
                            sym.snippet,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO symbols_fts (symbol_id, project_id, name, qualified_name, kind, signature, docstring, tokenized_terms)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sym_id,
                            project_id,
                            sym.name,
                            sym.qualified_name,
                            sym.kind,
                            sym.signature,
                            sym.docstring,
                            expand_code_tokens(f"{sf.relative_path} {sym.qualified_name} {sym.signature} {sym.docstring}"),
                        ),
                    )

                for ep in ast_res.endpoints:
                    ep_id = _new_id("api")
                    ep_sym_id = sym_qname_to_id.get(ep.symbol_qualified_name or "")
                    conn.execute(
                        """
                        INSERT INTO api_endpoints (id, project_id, file_id, symbol_id, direction, http_method, raw_path, normalized_path, line_number)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ep_id,
                            project_id,
                            file_id,
                            ep_sym_id,
                            ep.direction,
                            ep.http_method,
                            ep.raw_path,
                            ep.normalized_path,
                            ep.line,
                        ),
                    )

            # Rebuild all cross-file & cross-layer edges deterministically from current symbols & AST
            conn.execute("DELETE FROM edges WHERE project_id = ?", (project_id,))
            edge_count = self._build_cross_layer_edges(conn, project_id, ast_by_rel_path)

            # Rebuild FAISS semantic vector index for all project symbols
            vector_count = self._rebuild_vector_index(conn, project_id)

            # Compute summary statistics for Project Dashboard
            layer_counts: Dict[str, int] = {}
            for sf in scanned_files:
                layer_counts[sf.layer] = layer_counts.get(sf.layer, 0) + 1

            sym_total = conn.execute(
                "SELECT COUNT(*) AS cnt FROM symbols WHERE project_id = ?", (project_id,)
            ).fetchone()["cnt"]
            api_total = conn.execute(
                "SELECT COUNT(*) AS cnt FROM api_endpoints WHERE project_id = ?", (project_id,)
            ).fetchone()["cnt"]

            tech_stack = self._infer_tech_stack(scanned_files, lang_counts)
            stats = {
                "total_files": len(scanned_files),
                "total_symbols": sym_total,
                "total_edges": edge_count,
                "total_api_endpoints": api_total,
                "vector_entries": vector_count,
                "languages": lang_counts,
                "layers": layer_counts,
            }

            conn.execute(
                """
                UPDATE projects
                SET index_status = 'ready',
                    last_indexed_commit = ?,
                    tech_stack_summary = ?,
                    stats_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    current_commit,
                    json.dumps(tech_stack),
                    json.dumps(stats),
                    utc_now_iso(),
                    project_id,
                ),
            )

            return {
                "project_id": project_id,
                "incremental": bool(existing_rows) and not force_full,
                "changed_files": len(modified_or_new_files) + len(deleted_paths),
                "unchanged_files": unchanged_count,
                "commit": current_commit,
                "stats": stats,
                "tech_stack": tech_stack,
            }

    def _delete_file_artifacts(self, conn: sqlite3.Connection, file_id: str) -> None:
        sym_rows = conn.execute("SELECT id FROM symbols WHERE file_id = ?", (file_id,)).fetchall()
        for s in sym_rows:
            conn.execute("DELETE FROM symbols_fts WHERE symbol_id = ?", (s["id"],))
        conn.execute("DELETE FROM files_fts WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))

    def _build_cross_layer_edges(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        ast_by_rel_path: Dict[str, FileASTResult],
    ) -> int:
        file_rows = conn.execute(
            "SELECT id, relative_path, layer FROM files WHERE project_id = ?", (project_id,)
        ).fetchall()
        rel_to_file_id = {r["relative_path"]: r["id"] for r in file_rows}
        all_rel_paths = set(rel_to_file_id.keys())

        suffix_lookup: Dict[str, List[str]] = {}
        for rp in all_rel_paths:
            parts = rp.split("/")
            for i in range(len(parts)):
                suf = "/".join(parts[i:])
                suffix_lookup.setdefault(suf, []).append(rp)

        sym_rows = conn.execute(
            """
            SELECT s.id, s.file_id, s.name, s.qualified_name, s.kind, f.relative_path
            FROM symbols s
            JOIN files f ON f.id = s.file_id
            WHERE s.project_id = ?
            """,
            (project_id,),
        ).fetchall()

        # Index symbols by (file_id, qualified_name), (file_id, name), qualified_name, and name
        sym_by_file_and_qname: Dict[Tuple[str, str], Dict[str, Any]] = {}
        sym_by_file_and_name: Dict[Tuple[str, str], Dict[str, Any]] = {}
        syms_by_qname: Dict[str, List[Dict[str, Any]]] = {}
        syms_by_name: Dict[str, List[Dict[str, Any]]] = {}

        for sr in sym_rows:
            d = dict(sr)
            sym_by_file_and_qname[(d["file_id"], d["qualified_name"])] = d
            sym_by_file_and_name[(d["file_id"], d["name"])] = d
            syms_by_qname.setdefault(d["qualified_name"], []).append(d)
            syms_by_name.setdefault(d["name"], []).append(d)

        edges_to_insert: List[Tuple[Any, ...]] = []
        seen_edge_keys: Set[Tuple[Any, ...]] = set()

        def add_edge(
            src_sym_id: Optional[str],
            tgt_sym_id: Optional[str],
            src_file_id: str,
            tgt_file_id: Optional[str],
            rel_type: str,
            raw_target: str,
            line: int,
            snippet: str,
            conf: float = 1.0,
        ) -> None:
            key = (src_sym_id, tgt_sym_id, src_file_id, tgt_file_id, rel_type, raw_target, line)
            if key in seen_edge_keys:
                return
            seen_edge_keys.add(key)
            edges_to_insert.append(
                (
                    _new_id("edge"),
                    project_id,
                    src_sym_id,
                    tgt_sym_id,
                    src_file_id,
                    tgt_file_id,
                    rel_type,
                    raw_target,
                    line,
                    snippet[:200],
                    conf,
                )
            )

        # 1. IMPORTS & CALLS / USES_MODEL edges
        for rel_path, ast_res in ast_by_rel_path.items():
            src_file_id = rel_to_file_id.get(rel_path)
            if not src_file_id:
                continue

            # Map local imported alias -> (target_file_id, imported_symbol_name)
            local_imports: Dict[str, Tuple[str, str]] = {}
            imported_file_ids: Set[str] = set()

            for imp in ast_res.imports:
                target_rel = _resolve_import_to_file(rel_path, imp.module_path, all_rel_paths, suffix_lookup)
                if target_rel:
                    tgt_fid = rel_to_file_id[target_rel]
                    imported_file_ids.add(tgt_fid)
                    local_imports[imp.local_alias] = (tgt_fid, imp.imported_name)
                    tgt_sym = sym_by_file_and_name.get((tgt_fid, imp.imported_name))
                    add_edge(
                        src_sym_id=None,
                        tgt_sym_id=tgt_sym["id"] if tgt_sym else None,
                        src_file_id=src_file_id,
                        tgt_file_id=tgt_fid,
                        rel_type="IMPORTS",
                        raw_target=f"{imp.module_path}:{imp.imported_name}",
                        line=imp.line,
                        snippet=f"import {imp.imported_name} from {imp.module_path}",
                        conf=1.0,
                    )

            # Resolve calls inside this file
            for call in ast_res.calls:
                src_sym = (
                    sym_by_file_and_qname.get((src_file_id, call.caller_qualified_name))
                    if call.caller_qualified_name
                    else None
                )
                src_sym_id = src_sym["id"] if src_sym else None

                resolved_target: Optional[Dict[str, Any]] = None
                confidence = 0.95

                # Strategy A: Receiver hint points to a known class or imported namespace (e.g. AuthService.authenticate_user)
                if call.receiver_hint:
                    hint_qname = f"{call.receiver_hint}.{call.callee_name}"
                    if hint_qname in syms_by_qname:
                        # Prefer imported file if present
                        candidates = syms_by_qname[hint_qname]
                        resolved_target = next(
                            (c for c in candidates if c["file_id"] in imported_file_ids),
                            candidates[0],
                        )
                        confidence = 1.0
                    elif call.receiver_hint in local_imports:
                        tgt_fid, orig_cls = local_imports[call.receiver_hint]
                        if orig_cls == "*":
                            resolved_target = sym_by_file_and_name.get((tgt_fid, call.callee_name))
                        else:
                            resolved_target = sym_by_file_and_qname.get(
                                (tgt_fid, f"{orig_cls}.{call.callee_name}")
                            ) or sym_by_file_and_name.get((tgt_fid, call.callee_name))
                        confidence = 1.0

                # Strategy B: Direct imported function/class/model (e.g. loginUser(...), UserModel(...))
                if resolved_target is None and call.callee_name in local_imports:
                    tgt_fid, orig_name = local_imports[call.callee_name]
                    resolved_target = sym_by_file_and_name.get((tgt_fid, orig_name))
                    confidence = 1.0

                # Strategy C: Same-file function/method call (e.g. verify_password inside auth_service.py)
                if resolved_target is None:
                    resolved_target = sym_by_file_and_name.get((src_file_id, call.callee_name))
                    if resolved_target:
                        confidence = 1.0

                # Strategy D: Unique symbol name across imported files
                if resolved_target is None and call.callee_name in syms_by_name:
                    imp_matches = [s for s in syms_by_name[call.callee_name] if s["file_id"] in imported_file_ids]
                    if len(imp_matches) == 1:
                        resolved_target = imp_matches[0]
                        confidence = 0.9

                if resolved_target is not None:
                    rel_type = "USES_MODEL" if resolved_target["kind"] == "model" else call.relation_type
                    add_edge(
                        src_sym_id=src_sym_id,
                        tgt_sym_id=resolved_target["id"],
                        src_file_id=src_file_id,
                        tgt_file_id=resolved_target["file_id"],
                        rel_type=rel_type,
                        raw_target=resolved_target["qualified_name"],
                        line=call.line,
                        snippet=call.snippet,
                        conf=confidence,
                    )

        # 2. Cross-Layer HTTP API Bridge: Frontend CONSUMED_FRONTEND -> Backend EXPOSED_BACKEND
        fe_eps = conn.execute(
            "SELECT * FROM api_endpoints WHERE project_id = ? AND direction = 'CONSUMED_FRONTEND'",
            (project_id,),
        ).fetchall()
        be_eps = conn.execute(
            "SELECT * FROM api_endpoints WHERE project_id = ? AND direction = 'EXPOSED_BACKEND'",
            (project_id,),
        ).fetchall()

        be_by_path: Dict[str, List[sqlite3.Row]] = {}
        for be in be_eps:
            be_by_path.setdefault(be["normalized_path"], []).append(be)

        for fe in fe_eps:
            norm_path = fe["normalized_path"]
            matches = list(be_by_path.get(norm_path, []))

            # Also allow suffix match when FE omits/adds prefix (e.g. /auth/login vs /api/auth/login)
            if not matches:
                for b_path, b_rows in be_by_path.items():
                    if b_path.endswith(norm_path) or norm_path.endswith(b_path):
                        matches.extend(b_rows)

            for be in matches:
                if be["http_method"] in {"ANY", fe["http_method"]} or fe["http_method"] == "ANY":
                    add_edge(
                        src_sym_id=fe["symbol_id"],
                        tgt_sym_id=be["symbol_id"],
                        src_file_id=fe["file_id"],
                        tgt_file_id=be["file_id"],
                        rel_type="HTTP_CALLS",
                        raw_target=f"{fe['http_method']} {fe['raw_path']}",
                        line=fe["line_number"],
                        snippet=f"HTTP {fe['http_method']} {fe['raw_path']} -> {be['raw_path']}",
                        conf=1.0 if be["normalized_path"] == norm_path else 0.85,
                    )

        conn.executemany(
            """
            INSERT INTO edges (
                id, project_id, source_symbol_id, target_symbol_id,
                source_file_id, target_file_id, relation_type,
                raw_target_name, evidence_line, evidence_snippet, confidence
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            edges_to_insert,
        )
        return len(edges_to_insert)

    def _rebuild_vector_index(self, conn: sqlite3.Connection, project_id: str) -> int:
        rows = conn.execute(
            """
            SELECT s.id, s.name, s.qualified_name, s.kind, s.start_line, s.end_line,
                   s.signature, s.docstring, f.relative_path, f.layer
            FROM symbols s
            JOIN files f ON f.id = s.file_id
            WHERE s.project_id = ?
            """,
            (project_id,),
        ).fetchall()

        vec_items: List[Dict[str, Any]] = []
        for r in rows:
            doc_text = (
                f"[{r['layer']}] {r['relative_path']} {r['kind']} {r['qualified_name']} "
                f"{r['signature']} {r['docstring']}"
            )
            vec_items.append(
                {
                    "id": r["id"],
                    "item_type": "symbol",
                    "text": doc_text,
                    "payload": {
                        "symbol_id": r["id"],
                        "name": r["name"],
                        "qualified_name": r["qualified_name"],
                        "kind": r["kind"],
                        "relative_path": r["relative_path"],
                        "layer": r["layer"],
                        "start_line": r["start_line"],
                        "end_line": r["end_line"],
                        "signature": r["signature"],
                    },
                }
            )

        store = ProjectVectorStore(project_id, vectors_dir=self.vectors_dir)
        store.rebuild(vec_items)
        return len(vec_items)

    def _infer_tech_stack(self, scanned_files: List[ScannedFile], lang_counts: Dict[str, int]) -> Dict[str, Any]:
        frameworks: List[str] = []
        joined_sample = "\n".join(sf.content[:1500] for sf in scanned_files[:40]).lower()

        if '"react"' in joined_sample or "from \"react\"" in joined_sample or "from 'react'" in joined_sample:
            frameworks.append("React")
        if '"next"' in joined_sample or "next/" in joined_sample:
            frameworks.append("Next.js")
        if "fastapi" in joined_sample:
            frameworks.append("FastAPI")
        if "express" in joined_sample:
            frameworks.append("Express")
        if "sqlalchemy" in joined_sample:
            frameworks.append("SQLAlchemy")
        if "prisma" in joined_sample:
            frameworks.append("Prisma")
        if "axios" in joined_sample:
            frameworks.append("Axios")
        if "axum" in joined_sample:
            frameworks.append("Axum")
        if "actix_web" in joined_sample or "actix-web" in joined_sample:
            frameworks.append("Actix-web")
        if "sqlx" in joined_sample:
            frameworks.append("SQLx")
        if "springframework" in joined_sample:
            frameworks.append("Spring Boot")
        if "gin-gonic" in joined_sample:
            frameworks.append("Gin")
        if "gorm.io" in joined_sample:
            frameworks.append("GORM")

        return {
            "primary_languages": sorted(lang_counts.keys(), key=lambda k: lang_counts[k], reverse=True),
            "frameworks": frameworks,
        }
