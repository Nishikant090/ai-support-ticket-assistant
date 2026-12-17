"""BM25 keyword index over the knowledge-base sources.

Saved as one JSON file (index/kb_index.json). Building it twice gives a
byte-identical file: no timestamps, sorted keys, sorted sources.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from . import config
from .kb import load_sources
from .textutil import tokens

INDEX_VERSION = 1


# Code that shapes the stored sources: if it changes, a saved index is stale too.
_INDEXING_CODE = ("kb.py", "textutil.py", "safety.py", "modules.py", "index.py")


def _fingerprint(tickets_path: Path, modules_dir: Path) -> str:
    h = hashlib.sha256()
    for name in _INDEXING_CODE:
        h.update((Path(__file__).parent / name).read_bytes().replace(b"\r\n", b"\n"))
    h.update(Path(tickets_path).read_bytes())
    for p in sorted(Path(modules_dir).glob("*.txt")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


class KBIndex:
    def __init__(self, sources: list[dict], fingerprint: str = "", tickets_path: str = ""):
        self.sources = sorted(sources, key=lambda s: s["doc_id"])
        self.fingerprint = fingerprint
        self.tickets_path = tickets_path
        self.doc_tokens = [Counter(tokens(s["index_text"])) for s in self.sources]
        self.doc_len = [sum(c.values()) for c in self.doc_tokens]
        self.avg_len = (sum(self.doc_len) / len(self.doc_len)) if self.doc_len else 1.0
        df: Counter = Counter()
        for c in self.doc_tokens:
            df.update(c.keys())
        n = len(self.sources)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.max_idf = math.log(1 + (n + 0.5) / 0.5) if n else 1.0
        self.ticket_ids = {s["id"] for s in self.sources if s["kind"] == "ticket"}
        self.valid_ids = {s["id"] for s in self.sources}
        self.known_codes = {c for s in self.sources for c in s["error_codes"]}

    # --- scoring --------------------------------------------------------------
    def term_idf(self, term: str) -> float:
        return self.idf.get(term, self.max_idf)

    def bm25(self, query_terms: list[str], i: int) -> float:
        tf = self.doc_tokens[i]
        norm = config.BM25_K1 * (1 - config.BM25_B + config.BM25_B * self.doc_len[i] / self.avg_len)
        score = 0.0
        for term in set(query_terms):
            f = tf.get(term, 0)
            if f:
                score += self.idf.get(term, 0.0) * f * (config.BM25_K1 + 1) / (f + norm)
        return score

    def coverage(self, query_terms: list[str], i: int) -> float:
        """Share of the query's information (IDF mass) that this source contains, 0..1."""
        terms = set(query_terms)
        total = sum(self.term_idf(t) for t in terms)
        if not total:
            return 0.0
        hit = sum(self.term_idf(t) for t in terms if t in self.doc_tokens[i])
        return hit / total

    # --- persistence ----------------------------------------------------------
    def to_json(self) -> str:
        payload = {
            "version": INDEX_VERSION,
            "fingerprint": self.fingerprint,
            "tickets_path": self.tickets_path,
            "sources": self.sources,
        }
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=1)


def build_index(tickets_path: Path | str = config.DEFAULT_TICKETS,
                modules_dir: Path = config.MODULES_DIR,
                exclude_ids: set[str] | None = None) -> KBIndex:
    sources = load_sources(tickets_path, modules_dir, exclude_ids)
    rel = _rel(tickets_path)
    return KBIndex(sources, _fingerprint(Path(tickets_path), modules_dir), rel)


def _rel(path: Path | str) -> str:
    p = Path(path).resolve()
    try:
        return p.relative_to(config.ROOT).as_posix()
    except ValueError:
        return str(p)


def save_index(index: KBIndex, path: Path = config.INDEX_FILE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(index.to_json() + "\n", encoding="utf-8")
    return path


def load_index(path: Path = config.INDEX_FILE) -> KBIndex:
    """Load the saved index; rebuild in memory if it is missing or out of date."""
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        tickets_path = config.ROOT / payload.get("tickets_path", "")
        if payload.get("version") == INDEX_VERSION and tickets_path.exists():
            if _fingerprint(tickets_path, config.MODULES_DIR) == payload.get("fingerprint"):
                return KBIndex(payload["sources"], payload["fingerprint"], payload["tickets_path"])
            return build_index(tickets_path)
    return build_index(config.DEFAULT_TICKETS)
