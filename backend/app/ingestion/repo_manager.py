import hashlib
import os
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import git

from app.config import settings

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    ".next",
    "out",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".pytest_cache",
    ".mypy_cache",
    "coverage",
    ".idea",
    ".vscode",
    "target",
    "vendor",
}

IGNORED_EXTENSIONS = {
    ".pyc",
    ".pyo",
    ".so",
    ".dll",
    ".dylib",
    ".exe",
    ".bin",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".svg",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".mp3",
    ".mp4",
    ".sqlite",
    ".db",
    ".faiss",
    ".lock",
}

EXTENSION_LANGUAGE_MAP: Dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "jsx",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".java": "java",
    ".json": "json",
    ".sql": "sql",
    ".prisma": "prisma",
    ".toml": "toml",
    ".xml": "xml",
    ".md": "markdown",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".css": "css",
    ".html": "html",
}


@dataclass
class ScannedFile:
    relative_path: str
    absolute_path: Path
    language: str
    layer: str
    content: str
    content_hash: str
    line_count: int
    size_bytes: int


def extract_zip_safely(zip_bytes_path: Path, destination_dir: Path) -> Path:
    """Extracts a ZIP archive safely while preventing path traversal and unwrapping single root folders."""
    if destination_dir.exists():
        shutil.rmtree(destination_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = destination_dir.resolve()

    with zipfile.ZipFile(zip_bytes_path, "r") as zf:
        for member in zf.infolist():
            member_target = (destination_dir / member.filename).resolve()
            if not str(member_target).startswith(str(dest_resolved)):
                raise ValueError(f"Unsafe path detected inside ZIP archive: {member.filename}")
            zf.extract(member, destination_dir)

    entries = [p for p in destination_dir.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return destination_dir


def clone_git_repository(git_url: str, destination_dir: Path, branch: Optional[str] = None) -> Path:
    """Clones a Git repository into destination_dir."""
    if destination_dir.exists():
        shutil.rmtree(destination_dir)
    destination_dir.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"depth": 50}
    if branch:
        kwargs["branch"] = branch
    git.Repo.clone_from(git_url, str(destination_dir), **kwargs)
    return destination_dir


def get_git_head_commit(root_path: Path) -> Optional[str]:
    """Returns the current HEAD commit SHA if root_path is inside a Git repo."""
    try:
        repo = git.Repo(str(root_path), search_parent_directories=True)
        return repo.head.commit.hexsha
    except Exception:
        return None


def classify_file_layer(relative_path: str, language: str, content: str) -> str:
    """Classifies a file into architectural layers using path structure and code imports."""
    p_lower = relative_path.lower().replace("\\", "/")
    parts = set(p_lower.split("/"))

    if (
        "tests" in parts
        or "__tests__" in parts
        or p_lower.endswith(
            (
                ".test.ts",
                ".test.tsx",
                ".spec.ts",
                ".spec.tsx",
                "_test.py",
                "_test.go",
                "test.java",
                "tests.java",
            )
        )
        or Path(p_lower).name.startswith("test_")
    ):
        return "test"

    if language in {"json", "yaml", "markdown", "toml", "xml"} or Path(p_lower).name in {
        "package.json",
        "tsconfig.json",
        "pyproject.toml",
        "requirements.txt",
        "cargo.toml",
        "go.mod",
        "pom.xml",
        "dockerfile",
    }:
        return "config"

    if (
        "models" in parts
        or "entities" in parts
        or "migrations" in parts
        or "prisma" in parts
        or language in {"sql", "prisma"}
        or "__tablename__" in content
        or "declarative_base" in content
        or "@Entity" in content
        or "sqlx::FromRow" in content
        or "diesel::table!" in content
    ):
        return "database"

    if (
        "frontend" in parts
        or "fe" in parts
        or "client" in parts
        or "components" in parts
        or "pages" in parts
        or "hooks" in parts
        or language in {"tsx", "jsx", "css", "html"}
        or 'from "react"' in content
        or "from 'react'" in content
    ):
        return "frontend"

    if (
        "backend" in parts
        or "be" in parts
        or "server" in parts
        or "controllers" in parts
        or "routes" in parts
        or "routers" in parts
        or "repositories" in parts
        or "handlers" in parts
        or language in {"rust", "go", "java"}
        or "fastapi" in content.lower()
        or "express" in content.lower()
        or "sqlalchemy" in content.lower()
    ):
        return "backend"

    if "services" in parts:
        if "axios" in content or "fetch(" in content or "localStorage" in content:
            return "frontend"
        return "backend"

    return "shared"


def scan_repository_files(root_path: Path) -> Tuple[List[ScannedFile], Dict[str, int]]:
    """Walks the repository, filters out ignored/binary/oversized files, and collects metadata."""
    scanned: List[ScannedFile] = []
    lang_counts: Dict[str, int] = {}

    for dirpath, dirnames, filenames in os.walk(root_path):
        dirnames[:] = sorted(
            d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".git")
        )
        for fname in sorted(filenames):
            if fname.startswith(".env"):
                continue
            full_path = Path(dirpath) / fname
            ext = full_path.suffix.lower()
            if ext in IGNORED_EXTENSIONS:
                continue

            try:
                stat = full_path.stat()
            except OSError:
                continue

            if stat.st_size > settings.max_file_size_bytes or stat.st_size == 0:
                continue

            language = EXTENSION_LANGUAGE_MAP.get(ext)
            if not language:
                continue

            try:
                raw_bytes = full_path.read_bytes()
                if b"\x00" in raw_bytes[:2048]:
                    continue
                content = raw_bytes.decode("utf-8", errors="replace")
            except OSError:
                continue

            rel_path = full_path.relative_to(root_path).as_posix()
            content_hash = hashlib.sha256(raw_bytes).hexdigest()
            line_count = content.count("\n") + 1
            layer = classify_file_layer(rel_path, language, content)

            scanned.append(
                ScannedFile(
                    relative_path=rel_path,
                    absolute_path=full_path,
                    language=language,
                    layer=layer,
                    content=content,
                    content_hash=content_hash,
                    line_count=line_count,
                    size_bytes=stat.st_size,
                )
            )
            lang_counts[language] = lang_counts.get(language, 0) + 1

    return scanned, lang_counts
