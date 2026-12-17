"""The ticket assistant: one ticket in, one prediction (prediction.schema.json) out.

Flow (all deterministic; the optional LLM step only rewrites public wording):
  1. clean   - strip prompt-injection sentences, mask personal data
  2. search  - hybrid BM25 + error-code + negation-aware retrieval
  3. R1      - out-of-scope rules + nearest past ticket  -> manual routing
  4. R6      - module from error code, lexicon, sources, portal choice
  5. R4      - developer needed? error-code tickets, neighbours, technical cues
  6. R2      - clarity: admissions of missing info, vagueness
  7. R3/R5   - answer from cited sources, developer fix kept separate
  8. R7      - evidence-based confidence;  R8 - latency, tokens, cost
"""
from __future__ import annotations

import time
import traceback

from . import compose, config, llm
from .index import KBIndex
from .retrieve import best_per_citation, search
from .rules import classify_module, decide_clarity, decide_solvable, decide_technical, suggested_rewrite
from .safety import find_injection, mask_pii, strip_injection
from .textutil import error_codes

DETERMINISTIC_MODEL = "none (deterministic: BM25 + rules)"


def ticket_text(ticket: dict) -> str:
    return " ".join(str(ticket.get(k) or "") for k in ("subject", "description", "attachments_text")).strip()


def analyze_ticket(ticket: dict, index: KBIndex) -> dict:
    start = time.perf_counter()
    try:
        pred = _analyze(ticket, index)
    except Exception as exc:  # never drop a ticket: fall back to manual handling
        pred = fallback_prediction(ticket.get("ticket_id", ""), f"processing error: {type(exc).__name__}: {exc}")
        pred["debug"] = {"error": traceback.format_exc(limit=3)}
    pred["telemetry"]["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
    return pred


def _analyze(ticket: dict, index: KBIndex) -> dict:
    raw = ticket_text(ticket)
    injection = find_injection(raw)
    subject = mask_pii(strip_injection(ticket.get("subject")) or ticket.get("subject") or "")
    description = mask_pii(strip_injection(ticket.get("description")))
    attachments = mask_pii(strip_injection(ticket.get("attachments_text")))
    text = " ".join(x for x in (subject, description, attachments) if x)
    codes = error_codes(text)
    unknown_code = bool(codes) and not any(c in index.known_codes for c in codes)

    all_hits = search(index, text, codes)
    hits = best_per_citation(all_hits)

    solv = decide_solvable(text, hits)
    module, module_scores = classify_module(text, codes, hits, ticket.get("module"), solv.categories)
    top = hits[0] if hits else None
    usable_top = bool(top) and not top.source["out_of_scope"]
    clarity = decide_clarity(text, codes, hits, usable_top and top.relevance >= config.RELEVANT_MIN)
    # Clear ticket: we need a strong match to propose an answer.
    # Unclear ticket: we do a "limited search" - a weaker match is offered as a candidate,
    # framed as "if the details confirm it", and the confidence is reduced (compose.overall_confidence).
    needed = config.ANSWER_MIN if clarity.is_clear else config.RELEVANT_MIN
    answer_found = usable_top and top.relevance >= needed
    similar = [h.id for h in hits if h.source["kind"] == "ticket" and h.relevance >= config.RELEVANT_MIN * 0.75][:3]

    if not solv.value:
        routed = [h for h in hits if h.source["out_of_scope"] and h.relevance >= config.RELEVANT_MIN][:2]
        pred = _base(ticket, solv, clarity, module, subject, description)
        pred.update({
            "requires_technical_team": False,
            "visibility": "manual",
            "solution": None,
            "technical_solution": None,
            "citations": compose.citations(routed),
            "similar_ticket_ids": similar,
            "confidence": solv.confidence,
        })
        pred["debug"] = _debug(hits, module_scores, clarity, None, injection, unknown_code)
        return pred

    tech = decide_technical(text, hits, clarity.vague)
    chosen = compose.select_sources(hits) if answer_found else []
    solution, _ = compose.build_solution(chosen, tech.value, clarity.is_clear, clarity.missing)
    technical_solution = compose.build_technical(chosen, hits) if tech.value else None
    telemetry = _telemetry()
    if config.USE_LLM and chosen:
        solution = llm.polish_solution(solution, chosen, telemetry)

    pred = _base(ticket, solv, clarity, module, subject, description)
    pred.update({
        "requires_technical_team": tech.value,
        "visibility": "technical_restricted" if tech.value else "direct",
        "solution": solution,
        "technical_solution": technical_solution,
        "citations": compose.citations(chosen),
        "similar_ticket_ids": similar,
        "confidence": compose.overall_confidence(chosen, clarity.is_clear, unknown_code),
        "telemetry": telemetry,
    })
    pred["debug"] = _debug(hits, module_scores, clarity, tech, injection, unknown_code)
    return pred


def _base(ticket, solv, clarity, module, subject, description) -> dict:
    return {
        "ticket_id": ticket.get("ticket_id", ""),
        "solvable_by_ai": {"value": solv.value, "confidence": solv.confidence, "reason": solv.reason[:400]},
        "clarity": {
            "is_clear": clarity.is_clear,
            "missing_information": clarity.missing,
            "suggested_rewrite": None if clarity.is_clear else suggested_rewrite(subject, description, module, clarity.missing),
        },
        "classification": {"module": module},
        "telemetry": _telemetry(),
    }


def _telemetry() -> dict:
    return {"latency_ms": 0.0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "model": DETERMINISTIC_MODEL}


def _debug(hits, module_scores, clarity, tech, injection, unknown_code) -> dict:
    return {
        "top_sources": [{"doc": h.source["doc_id"], "relevance": round(h.relevance, 3), "coverage": round(h.coverage, 3),
                         "code_match": h.code_match, "conflicts": h.conflicts} for h in hits[:5]],
        "module_scores": module_scores,
        "clarity_signals": clarity.signals,
        "technical": None if tech is None else {"score": tech.score, **tech.evidence},
        "injection_detected": injection,
        "unknown_error_code": unknown_code,
    }


def fallback_prediction(ticket_id: str, reason: str) -> dict:
    return {
        "ticket_id": ticket_id,
        "solvable_by_ai": {"value": False, "confidence": 0.0, "reason": reason[:400]},
        "clarity": {"is_clear": False, "missing_information": ["a readable ticket"],
                    "suggested_rewrite": "The ticket could not be processed automatically; please resubmit it with subject and description."},
        "classification": {"module": "other"},
        "requires_technical_team": False,
        "visibility": "manual",
        "solution": None,
        "technical_solution": None,
        "citations": [],
        "similar_ticket_ids": [],
        "confidence": 0.0,
        "telemetry": _telemetry(),
    }
