import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, Optional

from app.config import settings

IDENTIFIER_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[_\-./:\s]+")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def expand_code_tokens(text: str) -> str:
    """Expands camelCase and snake_case identifiers so SQLite FTS5 matches sub-tokens."""
    if not text:
        return ""
    raw_words = re.findall(r"[A-Za-z0-9_./:-]+", text)
    expanded = []
    for word in raw_words:
        expanded.append(word)
        parts = [p.lower() for p in IDENTIFIER_SPLIT_RE.split(word) if len(p) > 1]
        if len(parts) > 1:
            expanded.extend(parts)
    return " ".join(expanded)


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL,
    root_path TEXT NOT NULL,
    git_url TEXT,
    last_indexed_commit TEXT,
    index_status TEXT NOT NULL DEFAULT 'pending',
    tech_stack_summary TEXT NOT NULL DEFAULT '{}',
    stats_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    language TEXT NOT NULL,
    layer TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    line_count INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    UNIQUE(project_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_files_project_layer ON files(project_id, layer);
CREATE INDEX IF NOT EXISTS idx_files_project_path ON files(project_id, relative_path);

CREATE TABLE IF NOT EXISTS symbols (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    docstring TEXT NOT NULL DEFAULT '',
    snippet TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_symbols_project_name ON symbols(project_id, name);
CREATE INDEX IF NOT EXISTS idx_symbols_project_kind ON symbols(project_id, kind);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file_id);

CREATE TABLE IF NOT EXISTS edges (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    source_symbol_id TEXT,
    target_symbol_id TEXT,
    source_file_id TEXT NOT NULL,
    target_file_id TEXT,
    relation_type TEXT NOT NULL,
    raw_target_name TEXT NOT NULL DEFAULT '',
    evidence_line INTEGER NOT NULL DEFAULT 1,
    evidence_snippet TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (source_file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_edges_project_src_sym ON edges(project_id, source_symbol_id);
CREATE INDEX IF NOT EXISTS idx_edges_project_tgt_sym ON edges(project_id, target_symbol_id);
CREATE INDEX IF NOT EXISTS idx_edges_project_src_file ON edges(project_id, source_file_id);
CREATE INDEX IF NOT EXISTS idx_edges_project_tgt_file ON edges(project_id, target_file_id);
CREATE INDEX IF NOT EXISTS idx_edges_project_rel ON edges(project_id, relation_type);

CREATE TABLE IF NOT EXISTS api_endpoints (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    symbol_id TEXT,
    direction TEXT NOT NULL,
    http_method TEXT NOT NULL,
    raw_path TEXT NOT NULL,
    normalized_path TEXT NOT NULL,
    line_number INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_api_project_norm ON api_endpoints(project_id, normalized_path, direction);

CREATE TABLE IF NOT EXISTS verified_flows (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    feature_key TEXT NOT NULL,
    title TEXT NOT NULL,
    commit_hash TEXT,
    is_stale INTEGER NOT NULL DEFAULT 0,
    involved_file_ids TEXT NOT NULL DEFAULT '[]',
    flow_graph_json TEXT NOT NULL DEFAULT '{}',
    mermaid_diagram TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_flows_project_key ON verified_flows(project_id, feature_key);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    agent_trace_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    file_id UNINDEXED,
    project_id UNINDEXED,
    relative_path,
    tokenized_content
);

CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
    symbol_id UNINDEXED,
    project_id UNINDEXED,
    name,
    qualified_name,
    kind,
    signature,
    docstring,
    tokenized_terms
);
"""


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target_path = db_path or settings.sqlite_path
    target_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def db_session(db_path: Optional[Path] = None) -> Generator[sqlite3.Connection, None, None]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> None:
    with db_session(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    result = dict(row)
    for json_col in ("tech_stack_summary", "stats_json", "involved_file_ids", "flow_graph_json", "agent_trace_json"):
        if json_col in result and isinstance(result[json_col], str):
            try:
                result[json_col] = json.loads(result[json_col])
            except json.JSONDecodeError:
                pass
    return result
