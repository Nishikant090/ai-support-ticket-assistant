"""Hybrid retrieval: BM25 ranking + exact error-code match + negation-aware re-ranking.

relevance (0..1) of a source for a ticket =
    coverage  (share of the ticket's IDF-weighted terms found in the source)
  x rank factor (BM25 score relative to the best BM25 score for this ticket)
  x evidence factor (very short tickets cannot be matched with full confidence)
  + bonus when the ticket's error code appears in the source
  x penalty when the source's cause/fix is something the ticket explicitly rules out
    ("not a draft", "no holds or transfers", "no change to the agreed order").
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .index import KBIndex
from .textutil import STOPWORDS, FILLER, normalise_word, tokens

# A clause that *starts* with a negation rules something out ("No holds or transfers",
# "..., not a draft"). "has no date" in mid-clause describes a symptom, so it is skipped.
_NEGATION_RE = re.compile(r"(?:^|[.;,:!?]\s*)(no|not an?|not any|not the|without|none of|never)\s+([^.;,!?]*)", re.I)
# "I don't know / don't have / not sure" describe missing information, not facts.
_EPISTEMIC = {"know", "have", "sure", "remember", "with", "idea", "access"}


@dataclass
class Hit:
    source: dict
    relevance: float
    coverage: float
    bm25: float
    code_match: bool = False
    conflicts: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.source["id"]


def negated_terms(text: str) -> list[str]:
    out: list[str] = []
    for m in _NEGATION_RE.finditer(text or ""):
        words = re.findall(r"[a-z]+", m.group(2).lower())
        if words and words[0] in _EPISTEMIC:
            continue
        content = [w for w in words if w not in STOPWORDS and w not in FILLER and w != "or"][:2]
        out.extend(normalise_word(w) for w in content)
    return out


def search(index: KBIndex, text: str, codes: list[str]) -> list[Hit]:
    q = tokens(text, keep_filler=False)
    if not q and not codes:
        return []
    raw = [(i, index.bm25(q, i)) for i in range(len(index.sources))]
    best_bm25 = max((s for _, s in raw), default=0.0) or 1.0
    negs = set(negated_terms(text))
    # A 2-word ticket can "fully match" almost anything, so short queries earn less relevance.
    evidence = min(1.0, (len(set(q)) + len(codes)) / config.FULL_EVIDENCE_TERMS) ** 0.5
    hits: list[Hit] = []
    for i, bm in raw:
        src = index.sources[i]
        code_match = bool(set(codes) & set(src["error_codes"]))
        if bm <= 0 and not code_match:
            continue
        cov = index.coverage(q, i)
        rel = cov * (0.55 + 0.45 * bm / best_bm25) * evidence
        conflict_tokens = set(tokens(src["conflict_text"]))
        conflicts = sorted(negs & conflict_tokens)
        if code_match and not conflicts:  # same code but a contradicting fix earns no bonus
            rel += config.CODE_MATCH_BONUS
        for _ in conflicts:
            rel *= config.NEGATION_PENALTY
        hits.append(Hit(src, min(rel, 1.0), cov, bm, code_match, conflicts))
    hits.sort(key=lambda h: (-h.relevance, h.source["doc_id"]))
    return hits


def best_per_citation(hits: list[Hit]) -> list[Hit]:
    """Collapse note chunks: keep the best-scoring chunk per citation id."""
    seen, out = set(), []
    for h in hits:
        if h.id not in seen:
            seen.add(h.id)
            out.append(h)
    return out
