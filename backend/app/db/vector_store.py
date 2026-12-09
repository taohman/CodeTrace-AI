import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

import faiss
import numpy as np

from app.config import settings
from app.db.database import IDENTIFIER_SPLIT_RE

# Bilingual software domain concept map so Vietnamese natural language queries
# match English code symbols semantically with high recall and precision.
VI_EN_CONCEPT_SYNONYMS: Dict[str, List[str]] = {
    "dang nhap": ["login", "signin", "auth", "authenticate", "credentials", "password", "token", "session"],
    " dang xuat": ["logout", "signout", "revoke", "token"],
    "xac thuc": ["auth", "authenticate", "verify", "jwt", "token", "login"],
    "mat khau": ["password", "hash", "verify_password", "credentials", "secret"],
    "khoa tai khoan": ["lock", "locked", "active", "is_active", "failed", "attempts", "ban", "disable", "status", "auth", "user"],
    "tai khoan": ["account", "user", "users", "profile", "customer", "is_active"],
    "nguoi dung": ["user", "users", "profile", "customer", "account", "member"],
    "thong tin nguoi dung": ["user", "profile", "get_profile", "user_profile", "account", "fullname", "email"],
    "ho so": ["profile", "user_profile", "update_profile", "account"],
    "don hang": ["order", "orders", "order_item", "checkout", "purchase", "cart"],
    "tao don hang": ["create_order", "submit_order", "save_order", "order_form", "checkout", "place_order", "orders"],
    "ton kho": ["inventory", "stock", "reserve_stock", "sku", "quantity"],
    "thong bao": ["notification", "email", "send_order_confirmation", "alert"],
    "thanh toan": ["payment", "payment_method", "checkout", "total_amount", "card", "cod"],
    "giao dien": ["frontend", "component", "form", "card", "ui", "tsx", "react"],
    "co so du lieu": ["database", "model", "table", "repository", "orm", "sqlalchemy", "query", "schema"],
}

VECTOR_DIM = 384


def _strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D")


def preprocess_semantic_tokens(text: str) -> List[str]:
    """Extracts identifier subwords, n-grams, and bilingual domain concept expansions."""
    if not text:
        return []
    ascii_lower = _strip_accents(text).lower()
    tokens: List[str] = []

    for vi_phrase, en_terms in VI_EN_CONCEPT_SYNONYMS.items():
        if vi_phrase.strip() in ascii_lower:
            tokens.extend(en_terms * 2)

    raw_words = re.findall(r"[A-Za-z0-9_]+", text)
    for word in raw_words:
        w_ascii = _strip_accents(word).lower()
        if len(w_ascii) > 1:
            tokens.append(w_ascii)
        parts = [_strip_accents(p).lower() for p in IDENTIFIER_SPLIT_RE.split(word) if len(p) > 1]
        tokens.extend(parts)

    # Add character 4-grams for fuzzy identifier similarity (e.g. orderService ~ order_service)
    compact = [t for t in tokens if len(t) >= 4][:60]
    for tok in compact:
        for i in range(len(tok) - 3):
            tokens.append(f"#{tok[i:i+4]}")

    return tokens


def encode_text_to_vector(text: str, dim: int = VECTOR_DIM) -> np.ndarray:
    """Deterministic signed feature-hashing embedding normalized for cosine similarity in FAISS."""
    vec = np.zeros(dim, dtype=np.float32)
    tokens = preprocess_semantic_tokens(text)
    if not tokens:
        return vec

    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "little")
        idx = h % dim
        sign = 1.0 if ((h >> 32) & 1) == 0 else -1.0
        weight = 0.45 if tok.startswith("#") else 1.0
        vec[idx] += sign * weight

    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


class ProjectVectorStore:
    """FAISS IndexFlatIP vector store scoped per project for semantic symbol & file retrieval."""

    def __init__(self, project_id: str, vectors_dir: Optional[Path] = None):
        self.project_id = project_id
        self.base_dir = vectors_dir or settings.vectors_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.base_dir / f"{project_id}.faiss"
        self.meta_path = self.base_dir / f"{project_id}.meta.json"
        self.index = faiss.IndexFlatIP(VECTOR_DIM)
        self.metadata: List[Dict[str, Any]] = []
        self._load_if_exists()

    def _load_if_exists(self) -> None:
        if self.index_path.exists() and self.meta_path.exists():
            try:
                self.index = faiss.read_index(str(self.index_path))
                self.metadata = json.loads(self.meta_path.read_text(encoding="utf-8"))
            except Exception:
                self.index = faiss.IndexFlatIP(VECTOR_DIM)
                self.metadata = []

    def rebuild(self, items: List[Dict[str, Any]]) -> None:
        """Rebuilds the project's FAISS index from [{id, item_type, text, payload}]."""
        self.index = faiss.IndexFlatIP(VECTOR_DIM)
        self.metadata = []
        if not items:
            self.save()
            return

        matrix = np.vstack([encode_text_to_vector(item["text"]) for item in items]).astype(np.float32)
        self.index.add(matrix)
        self.metadata = [
            {
                "id": item["id"],
                "item_type": item.get("item_type", "symbol"),
                "payload": item.get("payload", {}),
            }
            for item in items
        ]
        self.save()

    def save(self) -> None:
        faiss.write_index(self.index, str(self.index_path))
        self.meta_path.write_text(json.dumps(self.metadata, ensure_ascii=False), encoding="utf-8")

    def delete(self) -> None:
        if self.index_path.exists():
            self.index_path.unlink()
        if self.meta_path.exists():
            self.meta_path.unlink()

    def search(
        self,
        query: str,
        top_k: int = 15,
        item_type: Optional[str] = None,
        layer_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if self.index.ntotal == 0 or not self.metadata:
            return []

        q_vec = encode_text_to_vector(query).reshape(1, VECTOR_DIM).astype(np.float32)
        fetch_k = min(self.index.ntotal, max(top_k * 4, 40))
        scores, indices = self.index.search(q_vec, fetch_k)

        results: List[Dict[str, Any]] = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0 or idx >= len(self.metadata) or score <= 0.05:
                continue
            entry = self.metadata[idx]
            if item_type and entry.get("item_type") != item_type:
                continue
            payload = entry.get("payload", {})
            if layer_filter and payload.get("layer") != layer_filter:
                continue
            results.append(
                {
                    "id": entry["id"],
                    "item_type": entry["item_type"],
                    "score": round(float(score), 4),
                    **payload,
                }
            )
            if len(results) >= top_k:
                break
        return results
