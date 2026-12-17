"""Knowledge base: past tickets + module notes, turned into searchable "sources".

Each source keeps what we need later:
  - text to search on,
  - the public (safe) part of its answer and the developer-only part, split by code,
  - labels derived from the resolved ticket (who fixed it, was it out of scope,
    did support have to ask the client for more details first).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import config
from .modules import infer_source_module
from .safety import has_technical_detail
from .textutil import error_codes, sentences

# A resolved ticket whose solution was a hand-off, not a fix.
_OOS_RE = re.compile(
    r"project team|account manager|client'?s? it\b|client it team|outside erp|new dashboard request|"
    r"commercial quotation|no broken screen|no existing connection failure|did not invent a price",
    re.I,
)
_AFTER_ASKING_RE = re.compile(r"^\s*after asking,?\s*", re.I)
_DEV_MARKER_RE = re.compile(r"assigned developer only:\s*", re.I)
_PUBLIC_ACTOR_RE = re.compile(r"^\s*(ask|support|finance|stores|sales|hr|payroll|the buyer|buyer|the client|client)\b", re.I)


def _cap(text: str) -> str:
    text = text.strip().rstrip(".").strip()
    return text[:1].upper() + text[1:] + "." if text else text


def _split_fix_steps(sentence: str) -> list[str]:
    body = _DEV_MARKER_RE.sub("", sentence).strip().rstrip(".")
    parts = re.split(r",\s*(?:and\s+)?|\s+and\s+(?=(?:apply|clear|restart|rerun|rebuild|stop|check|complete|reload|resume|repair|compare|restore|cancel|move|test)\b)", body)
    return [_cap(p) for p in parts if p.strip()]


def _covered(step: str, existing: list[str]) -> bool:
    """True if most words of `step` already appear in the existing steps."""
    words = set(re.findall(r"[a-z0-9_-]+", step.lower())) - {"and", "the", "a", "to", "with", "of"}
    have = set(re.findall(r"[a-z0-9_-]+", " ".join(existing).lower()))
    return bool(words) and len(words & have) / len(words) >= 0.6


def ticket_source(t: dict) -> dict:
    solution = t.get("solution") or ""
    after_asking = bool(_AFTER_ASKING_RE.match(solution))
    clean = _AFTER_ASKING_RE.sub("", solution)
    sents = sentences(clean)
    explanation = sents[0] if sents else ""
    public_steps, tech_steps = [], []
    after_marker = False
    for s in sents[1:]:
        if has_technical_detail(s):
            after_marker = after_marker or bool(_DEV_MARKER_RE.search(s))
            tech_steps.extend(_split_fix_steps(s))
        elif after_marker and not _PUBLIC_ACTOR_RE.match(s):
            # Text after "Assigned developer only:" stays private unless it is clearly
            # addressed to a non-developer (client, support, finance, stores ...). When in doubt: private.
            tech_steps.append(_cap(s))
        else:
            public_steps.append(_cap(s))
    if has_technical_detail(explanation):  # never let the summary carry dev detail
        tech_steps = _split_fix_steps(explanation) + tech_steps
        explanation = ""
    role = t.get("resolved_by_role", "support")
    for step in t.get("resolution_steps") or []:
        if role == "developer" and has_technical_detail(step) and not _covered(step, tech_steps):
            tech_steps.append(_cap(step))
    codes = list(dict.fromkeys((t.get("error_codes") or []) + error_codes(
        " ".join(str(t.get(k) or "") for k in ("subject", "description", "attachments_text")))))
    symptom = " ".join(str(t.get(k) or "") for k in ("subject", "description", "attachments_text") if t.get(k))
    all_text = " ".join([symptom, t.get("root_cause") or "", solution, " ".join(t.get("resolution_steps") or [])])
    ask_steps = [s for s in t.get("resolution_steps") or [] if re.match(r"^\s*ask\b", s, re.I)]
    return {
        "doc_id": t["ticket_id"],
        "id": t["ticket_id"],
        "kind": "ticket",
        "module": infer_source_module(all_text, codes, t.get("module")),
        "given_module": t.get("module"),
        "role": role,
        "error_codes": codes,
        "config_keys": t.get("config_keys") or [],
        "out_of_scope": bool(_OOS_RE.search(solution + " " + (t.get("root_cause") or ""))),
        "after_asking": after_asking,
        "symptom": symptom,
        # Text searched by BM25: symptom twice (it is what new tickets look like) + resolution.
        "index_text": " ".join([symptom, symptom, t.get("root_cause") or "", clean,
                                " ".join(t.get("resolution_steps") or [])]),
        # Text checked against things the new ticket explicitly rules out.
        "conflict_text": " ".join([t.get("description") or "", t.get("root_cause") or "", clean]),
        "root_cause": t.get("root_cause") or "",
        "summary": _cap(explanation) if explanation else "",
        "public_steps": public_steps,
        "tech_steps": tech_steps,
        "ask_steps": ask_steps,
        "quote": (t.get("description") or "")[:200],
    }


def note_sources(module: str, text: str) -> list[dict]:
    """Split one module note into chunks: each bullet and each paragraph is a chunk."""
    note_id = f"MOD-{module.upper()}"
    chunks: list[dict] = []
    paragraphs = re.split(r"\n\s*\n", text.strip())
    for p_idx, para in enumerate(paragraphs):
        lines = [l.strip() for l in para.splitlines() if l.strip()]
        if p_idx == 0 and len(lines) == 1 and len(lines[0].split()) <= 6:
            continue  # title line such as "finance notes, support desk"
        bullets = [l[1:].strip() for l in lines if l.startswith("-")]
        prose = [l for l in lines if not l.startswith("-") and not l.endswith(":")]
        for b in bullets:
            symptom, _, fix = b.partition(":")
            chunks.append(_chunk(note_id, module, len(chunks), symptom.strip(), fix.strip() or b))
        if prose:
            body = " ".join(prose)
            chunks.append(_chunk(note_id, module, len(chunks), "", body))
    return chunks


def _chunk(note_id: str, module: str, n: int, symptom: str, fix: str) -> dict:
    steps = [_cap(s) for part in re.split(r";\s*", fix) for s in sentences(part)]
    return {
        "doc_id": f"{note_id}#{n}",
        "id": note_id,
        "kind": "module_note",
        "module": module,
        "given_module": module,
        "role": "support",
        "error_codes": [],
        "config_keys": [],
        "out_of_scope": False,
        "after_asking": False,
        "symptom": symptom,
        "index_text": " ".join([symptom, symptom, fix]),
        "conflict_text": fix,
        "root_cause": "",
        "summary": _cap(symptom) if symptom else "",
        "public_steps": steps,
        "tech_steps": [],
        "ask_steps": [],
        "quote": (symptom or fix)[:200],
        "chunk_text": (symptom + ": " + fix) if symptom else fix,
    }


def load_sources(tickets_path: Path | str = config.DEFAULT_TICKETS,
                 modules_dir: Path = config.MODULES_DIR,
                 exclude_ids: set[str] | None = None) -> list[dict]:
    tickets = json.loads(Path(tickets_path).read_text(encoding="utf-8"))
    sources = [ticket_source(t) for t in tickets if t["ticket_id"] not in (exclude_ids or set())]
    for path in sorted(Path(modules_dir).glob("*.txt")):
        sources.extend(note_sources(path.stem, path.read_text(encoding="utf-8")))
    return sources


def raw_tickets(tickets_path: Path | str = config.DEFAULT_TICKETS) -> list[dict]:
    return json.loads(Path(tickets_path).read_text(encoding="utf-8"))
