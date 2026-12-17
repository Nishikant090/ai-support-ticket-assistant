"""Builds the answer (R3), the developer fix (R5), the citations and the confidence (R7).

Answers are assembled only from retrieved knowledge-base text, so every step can
be traced to a cited source. Developer-only text is separated by code
(safety.has_technical_detail) and is never written into `solution`.
"""
from __future__ import annotations

import re

from . import config
from .retrieve import Hit
from .safety import has_technical_detail

_COMPONENT_RES = [
    re.compile(r"\b[a-z]+(?:-[a-z0-9]+)*-(?:worker|handler|renderer|spooler|refresher|cache|service|queue)\b"),
    re.compile(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b"),
]


def select_sources(hits: list[Hit]) -> list[Hit]:
    """Best source plus close runners-up (one per citation id), all above RELEVANT_MIN."""
    if not hits or hits[0].relevance < config.RELEVANT_MIN:
        return []
    best = hits[0].relevance
    chosen, seen = [], set()
    for h in hits:
        if len(chosen) >= config.MAX_CITATIONS:
            break
        if h.id in seen or h.relevance < config.RELEVANT_MIN:
            continue
        if chosen and h.relevance < config.SECONDARY_RATIO * best and h.source["kind"] == chosen[0].source["kind"]:
            continue  # same kind and clearly weaker: not needed
        if h.source["out_of_scope"]:
            continue
        seen.add(h.id)
        chosen.append(h)
    return chosen


def citations(chosen: list[Hit]) -> list[dict]:
    out = []
    for h in chosen:
        quote = h.source.get("quote") or None
        if quote and has_technical_detail(quote):
            quote = None
        out.append({
            "source_type": h.source["kind"],
            "id": h.id,
            "relevance": round(h.relevance, 2),
            "quote": quote,
        })
    return out


def _safe(steps: list[str]) -> list[str]:
    return [s for s in steps if s and not has_technical_detail(s)]


def build_solution(chosen: list[Hit], technical: bool, clear: bool, missing: list[str]) -> tuple[dict, str]:
    """Returns (solution, audience-independent summary). Never contains developer detail."""
    steps: list[str] = []
    if not clear and missing:
        steps.append("Ask the client for: " + "; ".join(missing) + ".")
    if not chosen:
        summary = ("No documented solution for this problem was found in the knowledge base. "
                   "The ticket goes to functional support for investigation; nothing should be changed until the cause is confirmed.")
        steps.append("Collect the document reference, the filters or settings used, and dated screenshots of what is wrong.")
        steps.append("Do not post adjusting entries or change settings to make the numbers agree.")
        return {"summary": summary, "steps": steps, "audience": "support"}, summary

    primary = chosen[0]
    prefix = "" if clear else "If the details confirm it: "
    if technical:
        summary = (f"This matches a known technical issue (see {primary.id}) and has been escalated to the technical team. "
                   "A developer will apply the fix; no action is needed in the meantime unless stated below.")
        public = _safe(primary.source["public_steps"])
        steps.extend(public or ["Avoid repeating the failing action until the technical team confirms the fix."])
    else:
        summary = primary.source["summary"] or f"This matches the known issue in {primary.id}."
        first = True
        for s in _safe(primary.source["public_steps"]):
            steps.append((prefix + s[0].lower() + s[1:]) if (first and prefix) else s)
            first = False
    for extra in chosen[1:]:
        extra_steps = _safe(extra.source["public_steps"])
        if extra_steps and extra.source["kind"] != primary.source["kind"]:
            label = extra.source["summary"] or "Related point"
            steps.append(f"{label.rstrip('.')} ({extra.id}): " + " ".join(extra_steps))
    steps = list(dict.fromkeys(steps))[:8]
    role = primary.source["role"]
    audience = "client" if technical else ("functional" if role == "functional" else "support")
    return {"summary": summary, "steps": steps, "audience": audience}, summary


def build_technical(chosen: list[Hit], hits: list[Hit]) -> dict:
    dev = next((h for h in chosen if h.source["role"] == "developer" and h.source["tech_steps"]), None)
    if dev is None:
        dev = next((h for h in hits[:5] if h.source["role"] == "developer" and h.source["tech_steps"]
                    and h.relevance >= config.RELEVANT_MIN), None)
    if dev is None:
        return {
            "root_cause_hypothesis": "Not documented in the knowledge base; needs developer investigation.",
            "fix_steps": ["Reproduce the problem on a test copy with the client's document.",
                          "Check the application logs around the time of the error before changing data."],
            "affected_components": [],
        }
    text = " ".join(dev.source["tech_steps"])
    comps = sorted({m for rx in _COMPONENT_RES for m in rx.findall(text)})
    return {
        "root_cause_hypothesis": f"{dev.source['root_cause'].rstrip('.')} (as in {dev.id}).",
        "fix_steps": dev.source["tech_steps"],
        "affected_components": comps,
    }


def overall_confidence(chosen: list[Hit], clear: bool, unknown_code: bool) -> float:
    """Evidence-based confidence, not the model's opinion of itself.

    evidence  = relevance of the best cited source (code match, term coverage, BM25 rank)
    x 0.75 if the ticket is unclear (the match may be the wrong one)
    x 0.75 if the ticket has an error code that no past ticket has
    x 0.9  if the cited sources point at different modules
    Weak candidate (below ANSWER_MIN, unclear tickets only) -> capped at 0.4.
    No usable source -> 0.2 or lower ("we are unsure").
    """
    if not chosen:
        return 0.2 if not unknown_code else 0.15
    conf = chosen[0].relevance
    if chosen[0].relevance < config.ANSWER_MIN:  # weak candidate offered for an unclear ticket
        conf = min(conf, 0.4)
    if not clear:
        conf *= 0.75
    if unknown_code:
        conf *= 0.75
    if len({h.source["module"] for h in chosen}) > 1:
        conf *= 0.9
    return round(max(0.05, min(conf, 0.97)), 2)
