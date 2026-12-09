import re
import time
from collections import Counter, deque
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import git
from langchain_core.tools import StructuredTool

from app.db.database import db_session, expand_code_tokens, row_to_dict
from app.db.vector_store import ProjectVectorStore, preprocess_semantic_tokens
from app.indexer.ast_extractor import TreeSitterASTExtractor, normalize_api_path


def _build_fts_match_expr(query: str) -> str:
    """Builds a safe SQLite FTS5 OR expression from natural language or identifier queries."""
    tokens = preprocess_semantic_tokens(query)
    clean_tokens = [
        t for t in tokens
        if not t.startswith("#") and re.match(r"^[a-z0-9_]{2,}$", t)
    ]
    # Deduplicate preserving order
    seen: Set[str] = set()
    unique: List[str] = []
    for tok in clean_tokens:
        if tok not in seen:
            seen.add(tok)
            unique.append(tok)
    if not unique:
        raw = re.findall(r"[A-Za-z0-9_]{2,}", expand_code_tokens(query))
        unique = list(dict.fromkeys(w.lower() for w in raw))
    if not unique:
        return ""
    return " OR ".join(f'"{tok}"*' for tok in unique[:14])


class CodebaseToolkit:
    """Implements the 6 core Agent Code Tools backed by SQLite Graph, FTS5, FAISS, Tree-sitter, and GitPython."""

    def __init__(
        self,
        project_id: str,
        db_path: Optional[Path] = None,
        vectors_dir: Optional[Path] = None,
    ):
        self.project_id = project_id
        self.db_path = db_path
        self.vectors_dir = vectors_dir
        self.ast_extractor = TreeSitterASTExtractor()
        self.vector_store = ProjectVectorStore(project_id, vectors_dir=vectors_dir)
        self.execution_log: List[Dict[str, Any]] = []

        with db_session(self.db_path) as conn:
            proj = row_to_dict(
                conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            )
            if not proj:
                raise ValueError(f"Project {project_id} not found")
            self.root_path = Path(proj["root_path"]).resolve()

    def _record_call(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        summary: str,
        result_count: int,
        started_at: float,
    ) -> None:
        duration_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        self.execution_log.append(
            {
                "step_index": len(self.execution_log) + 1,
                "tool_name": tool_name,
                "arguments": arguments,
                "summary": summary,
                "result_count": result_count,
                "duration_ms": duration_ms,
            }
        )

    # -------------------------------------------------------------------------
    # TOOL 1: FILE SEARCH (Path + FTS5 Content + Semantic Vector RRF)
    # -------------------------------------------------------------------------
    def file_search(
        self,
        query: str,
        mode: str = "hybrid",
        layer_filter: Optional[str] = None,
        top_k: int = 12,
    ) -> Dict[str, Any]:
        """Searches project files by path name, FTS5 lexical content, and semantic symbol relevance."""
        t0 = time.perf_counter()
        rrf_scores: Dict[str, float] = {}
        file_meta: Dict[str, Dict[str, Any]] = {}

        with db_session(self.db_path) as conn:
            all_files = conn.execute(
                "SELECT id, relative_path, language, layer, line_count FROM files WHERE project_id = ?",
                (self.project_id,),
            ).fetchall()
            for r in all_files:
                if layer_filter and r["layer"] != layer_filter:
                    continue
                file_meta[r["id"]] = dict(r)
                file_meta[r["relative_path"]] = dict(r)

            # 1. Path substring & token match
            if mode in {"path", "hybrid"}:
                q_tokens = [
                    t for t in preprocess_semantic_tokens(query)
                    if not t.startswith("#") and len(t) >= 3
                ]
                path_hits: List[Tuple[str, int]] = []
                for fid, meta in list(file_meta.items()):
                    if not fid.startswith("file_"):
                        continue
                    rp_low = meta["relative_path"].lower()
                    hit_score = 0
                    if query.lower().strip() in rp_low:
                        hit_score += 5
                    for qt in q_tokens[:12]:
                        if qt in rp_low:
                            hit_score += 1
                    if hit_score > 0:
                        path_hits.append((fid, hit_score))
                path_hits.sort(key=lambda x: x[1], reverse=True)
                for rank, (fid, _) in enumerate(path_hits[:top_k * 2]):
                    rrf_scores[fid] = rrf_scores.get(fid, 0.0) + 1.0 / (20 + rank)

            # 2. SQLite FTS5 lexical search
            if mode in {"content_fts", "hybrid"}:
                fts_expr = _build_fts_match_expr(query)
                if fts_expr:
                    try:
                        fts_rows = conn.execute(
                            """
                            SELECT file_id, bm25(files_fts) AS rank_score
                            FROM files_fts
                            WHERE project_id = ? AND files_fts MATCH ?
                            ORDER BY rank_score
                            LIMIT ?
                            """,
                            (self.project_id, fts_expr, top_k * 2),
                        ).fetchall()
                        for rank, r in enumerate(fts_rows):
                            fid = r["file_id"]
                            if fid in file_meta:
                                rrf_scores[fid] = rrf_scores.get(fid, 0.0) + 1.1 / (20 + rank)
                    except Exception:
                        pass

        # 3. Semantic Vector search aggregated to file level
        if mode in {"semantic", "hybrid"}:
            sem_hits = self.vector_store.search(query, top_k=top_k * 2, layer_filter=layer_filter)
            for rank, sh in enumerate(sem_hits):
                rp = sh.get("relative_path")
                meta = file_meta.get(rp or "")
                if meta:
                    fid = meta["id"]
                    rrf_scores[fid] = rrf_scores.get(fid, 0.0) + 1.0 / (20 + rank)

        ranked_ids = sorted(rrf_scores.keys(), key=lambda fid: rrf_scores[fid], reverse=True)[:top_k]
        search_terms = [
            t for t in preprocess_semantic_tokens(query)
            if not t.startswith("#") and len(t) >= 3
        ][:8]

        results: List[Dict[str, Any]] = []
        for fid in ranked_ids:
            meta = file_meta[fid]
            abs_p = (self.root_path / meta["relative_path"]).resolve()
            previews: List[Dict[str, Any]] = []
            if abs_p.exists() and search_terms:
                try:
                    for idx, line_str in enumerate(abs_p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        low_line = line_str.lower()
                        if any(term in low_line for term in search_terms):
                            previews.append({"line": idx, "snippet": line_str.strip()[:160]})
                            if len(previews) >= 3:
                                break
                except OSError:
                    pass

            results.append(
                {
                    "relative_path": meta["relative_path"],
                    "layer": meta["layer"],
                    "language": meta["language"],
                    "line_count": meta["line_count"],
                    "score": round(rrf_scores[fid], 4),
                    "matched_lines_preview": previews,
                }
            )

        self._record_call(
            "file_search",
            {"query": query, "mode": mode, "layer_filter": layer_filter},
            f"Found {len(results)} relevant files for '{query}'",
            len(results),
            t0,
        )
        return {"query": query, "results": results}

    # -------------------------------------------------------------------------
    # TOOL 2: SYMBOL SEARCH (Exact/Fuzzy SQL + FTS5 + FAISS Semantic RRF)
    # -------------------------------------------------------------------------
    def symbol_search(
        self,
        query: str,
        symbol_kinds: Optional[List[str]] = None,
        layer_filter: Optional[str] = None,
        search_type: str = "hybrid",
        top_k: int = 15,
    ) -> Dict[str, Any]:
        """Finds classes, functions, methods, React components, API routes, and DB models."""
        t0 = time.perf_counter()
        rrf_scores: Dict[str, float] = {}
        sym_cache: Dict[str, Dict[str, Any]] = {}

        with db_session(self.db_path) as conn:
            base_sql = """
                SELECT s.id AS symbol_id, s.name, s.qualified_name, s.kind,
                       s.start_line, s.end_line, s.signature, s.docstring,
                       f.relative_path, f.layer
                FROM symbols s
                JOIN files f ON f.id = s.file_id
                WHERE s.project_id = ?
            """
            params: List[Any] = [self.project_id]
            if layer_filter:
                base_sql += " AND f.layer = ?"
                params.append(layer_filter)
            if symbol_kinds:
                placeholders = ",".join("?" for _ in symbol_kinds)
                base_sql += f" AND s.kind IN ({placeholders})"
                params.extend(symbol_kinds)

            rows = conn.execute(base_sql, params).fetchall()
            for r in rows:
                sym_cache[r["symbol_id"]] = dict(r)

            # 1. Exact & fuzzy identifier matching
            if search_type in {"exact", "fuzzy", "hybrid"}:
                q_clean = query.strip().lower()
                q_tokens = [
                    t for t in preprocess_semantic_tokens(query)
                    if not t.startswith("#") and len(t) >= 3
                ]
                exact_hits: List[Tuple[str, float]] = []
                for sid, sdata in sym_cache.items():
                    name_low = sdata["name"].lower()
                    qname_low = sdata["qualified_name"].lower()
                    score = 0.0
                    if q_clean == name_low or q_clean == qname_low:
                        score += 10.0
                    elif q_clean and (q_clean in qname_low or qname_low in q_clean):
                        score += 5.0
                    for qt in q_tokens[:12]:
                        if qt in qname_low:
                            score += 1.5
                        elif qt in sdata["relative_path"].lower():
                            score += 0.6
                    if score > 0:
                        exact_hits.append((sid, score))
                exact_hits.sort(key=lambda x: x[1], reverse=True)
                for rank, (sid, sc) in enumerate(exact_hits[:top_k * 2]):
                    boost = 2.0 if sc >= 10.0 else 1.2
                    rrf_scores[sid] = rrf_scores.get(sid, 0.0) + boost / (15 + rank)

            # 2. FTS5 symbol search
            if search_type in {"fuzzy", "hybrid"}:
                fts_expr = _build_fts_match_expr(query)
                if fts_expr:
                    try:
                        fts_rows = conn.execute(
                            """
                            SELECT symbol_id, bm25(symbols_fts) AS rank_score
                            FROM symbols_fts
                            WHERE project_id = ? AND symbols_fts MATCH ?
                            ORDER BY rank_score
                            LIMIT ?
                            """,
                            (self.project_id, fts_expr, top_k * 2),
                        ).fetchall()
                        for rank, fr in enumerate(fts_rows):
                            sid = fr["symbol_id"]
                            if sid in sym_cache:
                                rrf_scores[sid] = rrf_scores.get(sid, 0.0) + 1.0 / (18 + rank)
                    except Exception:
                        pass

        # 3. FAISS Semantic search
        if search_type in {"semantic", "hybrid"}:
            sem_hits = self.vector_store.search(query, top_k=top_k * 2, layer_filter=layer_filter)
            for rank, sh in enumerate(sem_hits):
                sid = sh.get("symbol_id") or sh.get("id")
                if sid in sym_cache:
                    rrf_scores[sid] = rrf_scores.get(sid, 0.0) + 1.0 / (18 + rank)

        ranked_sids = sorted(rrf_scores.keys(), key=lambda sid: rrf_scores[sid], reverse=True)[:top_k]
        results = [
            {
                **sym_cache[sid],
                "score": round(rrf_scores[sid], 4),
            }
            for sid in ranked_sids
        ]

        self._record_call(
            "symbol_search",
            {"query": query, "symbol_kinds": symbol_kinds, "layer_filter": layer_filter},
            f"Found {len(results)} symbols matching '{query}'",
            len(results),
            t0,
        )
        return {"query": query, "results": results}

    # -------------------------------------------------------------------------
    # TOOL 3: AST ANALYZER (Structural file/symbol inspection)
    # -------------------------------------------------------------------------
    def ast_analyzer(self, relative_path: str, symbol_name: Optional[str] = None) -> Dict[str, Any]:
        """Analyzes AST structure of a file or symbol: imports, defined symbols, outgoing calls, and HTTP/ORM hooks."""
        t0 = time.perf_counter()
        norm_rel = relative_path.strip().lstrip("/")

        with db_session(self.db_path) as conn:
            frow = conn.execute(
                "SELECT * FROM files WHERE project_id = ? AND relative_path = ?",
                (self.project_id, norm_rel),
            ).fetchone()
            if not frow:
                # Try suffix match
                frow = conn.execute(
                    "SELECT * FROM files WHERE project_id = ? AND relative_path LIKE ? LIMIT 1",
                    (self.project_id, f"%{norm_rel}"),
                ).fetchone()
            if not frow:
                self._record_call("ast_analyzer", {"relative_path": relative_path}, "File not found in index", 0, t0)
                return {"error": f"File '{relative_path}' not found in indexed codebase."}

            file_info = dict(frow)
            abs_file = (self.root_path / file_info["relative_path"]).resolve()
            content = abs_file.read_text(encoding="utf-8", errors="replace") if abs_file.exists() else ""
            ast_res = self.ast_extractor.extract(content, file_info["language"])

            imports_out = [
                {
                    "module": imp.module_path,
                    "imported_name": imp.imported_name,
                    "local_alias": imp.local_alias,
                    "line": imp.line,
                }
                for imp in ast_res.imports
            ]

            symbols_out = [
                {
                    "name": s.name,
                    "qualified_name": s.qualified_name,
                    "kind": s.kind,
                    "start_line": s.start_line,
                    "end_line": s.end_line,
                    "signature": s.signature,
                    "docstring": s.docstring,
                }
                for s in ast_res.symbols
                if not symbol_name or symbol_name.lower() in s.qualified_name.lower()
            ]

            calls_out = [
                {
                    "caller": c.caller_qualified_name,
                    "callee": f"{c.receiver_hint}.{c.callee_name}" if c.receiver_hint else c.callee_name,
                    "relation_type": c.relation_type,
                    "line": c.line,
                    "snippet": c.snippet,
                }
                for c in ast_res.calls
                if not symbol_name or (c.caller_qualified_name and symbol_name.lower() in c.caller_qualified_name.lower())
            ]

            endpoints_out = [
                {
                    "direction": ep.direction,
                    "http_method": ep.http_method,
                    "path": ep.raw_path,
                    "normalized_path": ep.normalized_path,
                    "symbol": ep.symbol_qualified_name,
                    "line": ep.line,
                }
                for ep in ast_res.endpoints
            ]

        self._record_call(
            "ast_analyzer",
            {"relative_path": file_info["relative_path"], "symbol_name": symbol_name},
            f"Parsed AST of {file_info['relative_path']} ({len(symbols_out)} symbols, {len(calls_out)} calls, {len(endpoints_out)} endpoints)",
            len(symbols_out) + len(calls_out),
            t0,
        )
        return {
            "relative_path": file_info["relative_path"],
            "language": file_info["language"],
            "layer": file_info["layer"],
            "imports": imports_out,
            "defined_symbols": symbols_out,
            "outgoing_calls": calls_out,
            "http_endpoints": endpoints_out,
        }

    # -------------------------------------------------------------------------
    # TOOL 4: DEPENDENCY ANALYZER (Multi-hop Call Graph, Impact & API Bridge)
    # -------------------------------------------------------------------------
    def dependency_analyzer(
        self,
        target: str,
        direction: str = "downstream_callees",
        max_depth: int = 4,
    ) -> Dict[str, Any]:
        """Traverses verified code dependency edges: downstream_callees, upstream_callers, or api_bridge."""
        t0 = time.perf_counter()
        max_depth = max(1, min(max_depth, 6))

        with db_session(self.db_path) as conn:
            if direction == "api_bridge":
                norm_api = normalize_api_path(target) if "/" in target else target
                ep_rows = conn.execute(
                    """
                    SELECT a.*, f.relative_path, f.layer, s.qualified_name AS symbol_name, s.start_line, s.end_line
                    FROM api_endpoints a
                    JOIN files f ON f.id = a.file_id
                    LEFT JOIN symbols s ON s.id = a.symbol_id
                    WHERE a.project_id = ? AND (a.normalized_path LIKE ? OR a.raw_path LIKE ? OR f.relative_path LIKE ?)
                    """,
                    (self.project_id, f"%{norm_api}%", f"%{target}%", f"%{target}%"),
                ).fetchall()

                http_edges = conn.execute(
                    """
                    SELECT e.relation_type, e.raw_target_name, e.evidence_line, e.evidence_snippet, e.confidence,
                           s1.qualified_name AS from_symbol, s1.start_line AS from_start, s1.end_line AS from_end,
                           f1.relative_path AS from_file, f1.layer AS from_layer,
                           s2.qualified_name AS to_symbol, s2.start_line AS to_start, s2.end_line AS to_end,
                           f2.relative_path AS to_file, f2.layer AS to_layer
                    FROM edges e
                    JOIN files f1 ON f1.id = e.source_file_id
                    LEFT JOIN files f2 ON f2.id = e.target_file_id
                    LEFT JOIN symbols s1 ON s1.id = e.source_symbol_id
                    LEFT JOIN symbols s2 ON s2.id = e.target_symbol_id
                    WHERE e.project_id = ? AND e.relation_type = 'HTTP_CALLS'
                      AND (e.raw_target_name LIKE ? OR f1.relative_path LIKE ? OR f2.relative_path LIKE ?)
                    """,
                    (self.project_id, f"%{target}%", f"%{target}%", f"%{target}%"),
                ).fetchall()

                bridges = [dict(r) for r in http_edges]
                endpoints = [dict(r) for r in ep_rows]
                self._record_call(
                    "dependency_analyzer",
                    {"target": target, "direction": direction},
                    f"Bridged {len(bridges)} cross-layer HTTP edges and {len(endpoints)} API endpoints for '{target}'",
                    len(bridges) + len(endpoints),
                    t0,
                )
                return {"target": target, "direction": direction, "endpoints": endpoints, "http_bridges": bridges}

            # Resolve seed symbol IDs and seed file IDs for target
            seed_sym_rows = conn.execute(
                """
                SELECT s.id, s.name, s.qualified_name, s.kind, s.file_id, s.start_line, s.end_line,
                       f.relative_path, f.layer
                FROM symbols s
                JOIN files f ON f.id = s.file_id
                WHERE s.project_id = ?
                  AND (
                      s.id = ?
                      OR LOWER(s.qualified_name) = LOWER(?)
                      OR LOWER(s.name) = LOWER(?)
                      OR LOWER(s.qualified_name) LIKE LOWER(?)
                      OR LOWER(f.relative_path) LIKE LOWER(?)
                  )
                """,
                (self.project_id, target, target, target, f"{target}.%", f"%{target}"),
            ).fetchall()

            seed_syms = [dict(r) for r in seed_sym_rows]
            seed_sym_ids: Set[str] = {s["id"] for s in seed_syms}
            seed_file_ids: Set[str] = {s["file_id"] for s in seed_syms}

            # Also check direct file path match even if file has no matching symbol query
            direct_files = conn.execute(
                "SELECT id, relative_path, layer FROM files WHERE project_id = ? AND LOWER(relative_path) LIKE LOWER(?)",
                (self.project_id, f"%{target}"),
            ).fetchall()
            for df in direct_files:
                seed_file_ids.add(df["id"])

            # Load all project edges joined with symbol & file info for fast multi-hop BFS
            all_edges = conn.execute(
                """
                SELECT e.id, e.source_symbol_id, e.target_symbol_id, e.source_file_id, e.target_file_id,
                       e.relation_type, e.raw_target_name, e.evidence_line, e.evidence_snippet, e.confidence,
                       s1.qualified_name AS from_symbol, s1.kind AS from_kind, s1.start_line AS from_start_line, s1.end_line AS from_end_line,
                       f1.relative_path AS from_file, f1.layer AS from_layer,
                       s2.qualified_name AS to_symbol, s2.kind AS to_kind, s2.start_line AS to_start_line, s2.end_line AS to_end_line,
                       f2.relative_path AS to_file, f2.layer AS to_layer
                FROM edges e
                JOIN files f1 ON f1.id = e.source_file_id
                LEFT JOIN files f2 ON f2.id = e.target_file_id
                LEFT JOIN symbols s1 ON s1.id = e.source_symbol_id
                LEFT JOIN symbols s2 ON s2.id = e.target_symbol_id
                WHERE e.project_id = ?
                """,
                (self.project_id,),
            ).fetchall()

            # Build adjacency lists
            # Note: If a class method is called, also link any class-level callers/callees cleanly
            sym_to_class_methods: Dict[str, List[str]] = {}
            all_syms = conn.execute(
                "SELECT id, name, qualified_name, kind, file_id FROM symbols WHERE project_id = ?",
                (self.project_id,),
            ).fetchall()
            cls_qname_to_id = {r["qualified_name"]: r["id"] for r in all_syms if r["kind"] in {"class", "model"}}
            for r in all_syms:
                if "." in r["qualified_name"]:
                    cls_prefix = r["qualified_name"].split(".", 1)[0]
                    cls_id = cls_qname_to_id.get(cls_prefix)
                    if cls_id:
                        sym_to_class_methods.setdefault(cls_id, []).append(r["id"])

            # Expand class seeds to include their methods
            for cid in list(seed_sym_ids):
                for mid in sym_to_class_methods.get(cid, []):
                    seed_sym_ids.add(mid)

            traversed_edges: List[Dict[str, Any]] = []
            visited_edge_ids: Set[str] = set()

            if direction == "downstream_callees":
                frontier_syms = set(seed_sym_ids)
                for hop in range(1, max_depth + 1):
                    next_syms: Set[str] = set()
                    for erow in all_edges:
                        if erow["relation_type"] == "IMPORTS":
                            continue
                        src_sid = erow["source_symbol_id"]
                        if src_sid and src_sid in frontier_syms and erow["id"] not in visited_edge_ids:
                            visited_edge_ids.add(erow["id"])
                            ed = dict(erow)
                            ed["hop"] = hop
                            traversed_edges.append(ed)
                            tgt_sid = erow["target_symbol_id"]
                            if tgt_sid:
                                next_syms.add(tgt_sid)
                                for mid in sym_to_class_methods.get(tgt_sid, []):
                                    next_syms.add(mid)
                    frontier_syms = next_syms - seed_sym_ids
                    seed_sym_ids.update(next_syms)
                    if not frontier_syms:
                        break
            else:
                # upstream_callers (Reverse call graph + file importers for Change Impact Analysis)
                frontier_syms = set(seed_sym_ids)
                frontier_files = set(seed_file_ids)
                seen_syms = set(seed_sym_ids)

                for hop in range(1, max_depth + 1):
                    next_syms = set()
                    for erow in all_edges:
                        eid = erow["id"]
                        if eid in visited_edge_ids:
                            continue
                        tgt_sid = erow["target_symbol_id"]
                        tgt_fid = erow["target_file_id"]
                        rel = erow["relation_type"]

                        matched = False
                        if rel != "IMPORTS" and tgt_sid and tgt_sid in frontier_syms:
                            matched = True
                        elif hop == 1 and rel == "IMPORTS" and (
                            (tgt_sid and tgt_sid in frontier_syms) or (tgt_fid and tgt_fid in frontier_files)
                        ):
                            matched = True

                        if matched:
                            visited_edge_ids.add(eid)
                            ed = dict(erow)
                            ed["hop"] = hop
                            traversed_edges.append(ed)
                            src_sid = erow["source_symbol_id"]
                            if src_sid and src_sid not in seen_syms:
                                next_syms.add(src_sid)
                                # If a method was impacted, callers of its enclosing class or route are also traced
                    seen_syms.update(next_syms)
                    frontier_syms = next_syms
                    frontier_files = set()
                    if not frontier_syms:
                        break

        self._record_call(
            "dependency_analyzer",
            {"target": target, "direction": direction, "max_depth": max_depth},
            f"Traversed {len(traversed_edges)} {direction} dependency edges from '{target}'",
            len(traversed_edges),
            t0,
        )
        return {
            "target": target,
            "direction": direction,
            "seed_symbols": [
                {
                    "symbol_id": s["id"],
                    "qualified_name": s["qualified_name"],
                    "kind": s["kind"],
                    "relative_path": s["relative_path"],
                    "layer": s["layer"],
                    "start_line": s["start_line"],
                    "end_line": s["end_line"],
                }
                for s in seed_syms
            ],
            "edges": traversed_edges,
        }

    # -------------------------------------------------------------------------
    # TOOL 5: CODE READER (Line-accurate targeted source reader)
    # -------------------------------------------------------------------------
    def code_reader(
        self,
        relative_path: str,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
        symbol_name: Optional[str] = None,
        context_lines: int = 6,
    ) -> Dict[str, Any]:
        """Reads targeted line ranges or a specific symbol from a source file with line numbers."""
        t0 = time.perf_counter()
        norm_rel = relative_path.strip().lstrip("/")

        with db_session(self.db_path) as conn:
            frow = conn.execute(
                "SELECT id, relative_path, language, layer, line_count FROM files WHERE project_id = ? AND relative_path = ?",
                (self.project_id, norm_rel),
            ).fetchone()
            if not frow:
                frow = conn.execute(
                    "SELECT id, relative_path, language, layer, line_count FROM files WHERE project_id = ? AND relative_path LIKE ? LIMIT 1",
                    (self.project_id, f"%{norm_rel}"),
                ).fetchone()
            if not frow:
                self._record_call("code_reader", {"relative_path": relative_path}, "File not found", 0, t0)
                return {"error": f"File '{relative_path}' does not exist in indexed codebase."}

            fmeta = dict(frow)
            if symbol_name and (start_line is None or end_line is None):
                srow = conn.execute(
                    """
                    SELECT start_line, end_line FROM symbols
                    WHERE file_id = ? AND (LOWER(qualified_name) = LOWER(?) OR LOWER(name) = LOWER(?))
                    LIMIT 1
                    """,
                    (fmeta["id"], symbol_name, symbol_name),
                ).fetchone()
                if srow:
                    start_line = max(1, srow["start_line"] - context_lines)
                    end_line = srow["end_line"] + context_lines

        abs_file = (self.root_path / fmeta["relative_path"]).resolve()
        if not str(abs_file).startswith(str(self.root_path)) or not abs_file.exists():
            return {"error": "Invalid or inaccessible file path."}

        lines = abs_file.read_text(encoding="utf-8", errors="replace").splitlines()
        total_lines = len(lines)
        s_line = max(1, start_line or 1)
        e_line = min(total_lines, end_line or min(total_lines, s_line + 150))
        if e_line - s_line > 180:
            e_line = s_line + 180

        numbered = "\n".join(
            f"L{ln:03d} | {lines[ln - 1]}" for ln in range(s_line, e_line + 1)
        )

        self._record_call(
            "code_reader",
            {
                "relative_path": fmeta["relative_path"],
                "start_line": s_line,
                "end_line": e_line,
                "symbol_name": symbol_name,
            },
            f"Read {fmeta['relative_path']} lines {s_line}-{e_line}",
            e_line - s_line + 1,
            t0,
        )
        return {
            "relative_path": fmeta["relative_path"],
            "language": fmeta["language"],
            "layer": fmeta["layer"],
            "start_line": s_line,
            "end_line": e_line,
            "total_lines": total_lines,
            "numbered_code": numbered,
        }

    # -------------------------------------------------------------------------
    # TOOL 6: GIT ANALYZER (Commit history, recent diffs & co-change coupling)
    # -------------------------------------------------------------------------
    def git_analyzer(
        self,
        relative_path: Optional[str] = None,
        mode: str = "file_history",
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Reads Git commit history, recent repository changes, and co-changed coupled files."""
        t0 = time.perf_counter()
        try:
            repo = git.Repo(str(self.root_path), search_parent_directories=True)
        except Exception:
            self._record_call("git_analyzer", {"relative_path": relative_path, "mode": mode}, "Not a Git repo", 0, t0)
            return {"is_git_repo": False, "commits": [], "co_changed_files": []}

        norm_rel = relative_path.strip().lstrip("/") if relative_path else None
        commits_out: List[Dict[str, Any]] = []
        co_change_counter: Counter[str] = Counter()

        try:
            iter_kwargs: Dict[str, Any] = {"max_count": max(1, min(limit, 30))}
            if norm_rel and mode in {"file_history", "co_changed_files"}:
                iter_kwargs["paths"] = norm_rel

            for c in repo.iter_commits(**iter_kwargs):
                touched = list(c.stats.files.keys())
                commits_out.append(
                    {
                        "commit_hash": c.hexsha[:8],
                        "author": str(c.author.name),
                        "date": c.committed_datetime.isoformat(),
                        "message": c.message.strip().splitlines()[0],
                        "changed_files": touched[:20],
                    }
                )
                if norm_rel:
                    for tf in touched:
                        if tf != norm_rel:
                            co_change_counter[tf] += 1
        except Exception as exc:
            return {"is_git_repo": True, "error": str(exc), "commits": []}

        co_changed = [
            {"relative_path": fp, "co_commit_count": cnt}
            for fp, cnt in co_change_counter.most_common(10)
        ]

        self._record_call(
            "git_analyzer",
            {"relative_path": norm_rel, "mode": mode, "limit": limit},
            f"Inspected {len(commits_out)} Git commits" + (f" for {norm_rel}" if norm_rel else ""),
            len(commits_out),
            t0,
        )
        return {
            "is_git_repo": True,
            "head_commit": repo.head.commit.hexsha[:8],
            "relative_path": norm_rel,
            "commits": commits_out,
            "co_changed_files": co_changed,
        }

    def as_langchain_tools(self) -> List[StructuredTool]:
        """Exposes all 6 tools as LangChain StructuredTools for LLM tool-calling in LangGraph."""
        return [
            StructuredTool.from_function(
                func=self.file_search,
                name="file_search",
                description=(
                    "Search codebase files by path, FTS5 keyword, or semantic concept. "
                    "Optional layer_filter: 'frontend', 'backend', 'database', 'test'."
                ),
            ),
            StructuredTool.from_function(
                func=self.symbol_search,
                name="symbol_search",
                description=(
                    "Search classes, functions, methods, React components, API routes, and DB models. "
                    "Returns exact file path, line numbers, and signature."
                ),
            ),
            StructuredTool.from_function(
                func=self.ast_analyzer,
                name="ast_analyzer",
                description=(
                    "Parse a source file with Tree-sitter AST to extract imports, defined symbols, "
                    "outgoing function calls, and HTTP/route endpoints."
                ),
            ),
            StructuredTool.from_function(
                func=self.dependency_analyzer,
                name="dependency_analyzer",
                description=(
                    "Traverse the verified code dependency graph. "
                    "direction='downstream_callees' traces execution flow FE->BE->DB; "
                    "direction='upstream_callers' finds every impacted caller/importer; "
                    "direction='api_bridge' connects Frontend HTTP calls to Backend routes."
                ),
            ),
            StructuredTool.from_function(
                func=self.code_reader,
                name="code_reader",
                description=(
                    "Read numbered source code lines from a file by start_line/end_line or symbol_name "
                    "to verify business rules, DB schema columns, and error handling."
                ),
            ),
            StructuredTool.from_function(
                func=self.git_analyzer,
                name="git_analyzer",
                description=(
                    "Inspect Git commit history, recent repository changes, and co-changed coupled files."
                ),
            ),
        ]
