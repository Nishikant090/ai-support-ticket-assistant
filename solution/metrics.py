"""The five submission metrics, exactly as defined in validation/VALIDATION.md, plus diagnostics."""
from __future__ import annotations

import math


def f1(pred: list[bool], gold: list[bool]) -> float:
    tp = sum(p and g for p, g in zip(pred, gold))
    fp = sum(p and not g for p, g in zip(pred, gold))
    fn = sum(g and not p for p, g in zip(pred, gold))
    if tp + fp == 0:  # no predicted positives
        return 1.0 if tp + fn == 0 else 0.0
    return 2 * tp / (2 * tp + fp + fn)


def compute(preds: list[dict], golds: list[dict]) -> dict:
    n = len(golds)
    solv = sum(p["solvable_by_ai"]["value"] == g["solvable_by_ai"] for p, g in zip(preds, golds)) / n
    clarity = f1([not p["clarity"]["is_clear"] for p in preds], [not g["is_clear"] for g in golds])
    tech = f1([p["requires_technical_team"] for p in preds], [g["requires_technical_team"] for g in golds])
    with_sources = [(p, g) for p, g in zip(preds, golds) if g.get("relevant_source_ids")]
    hits = sum(bool({c["id"] for c in p["citations"]} & set(g["relevant_source_ids"])) for p, g in with_sources)
    cite = hits / len(with_sources) if with_sources else 0.0
    cost = sum(p["telemetry"]["cost_usd"] for p in preds) / n
    return {
        "solvability_accuracy": round(solv, 4),
        "clarity_f1": round(clarity, 4),
        "technical_routing_f1": round(tech, 4),
        "citation_hit_rate": round(cite, 4),
        "avg_cost_usd_per_ticket": round(cost, 4),
    }


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, math.ceil(q / 100 * len(s)) - 1)
    return s[k]


def diagnostics(preds: list[dict], golds: list[dict], inputs: list[dict]) -> dict:
    """Extra, non-submitted numbers: module accuracy, latency, per-ticket mistakes."""
    lat = [p["telemetry"]["latency_ms"] for p in preds]
    rows, module_ok = [], 0
    for p, g, t in zip(preds, golds, inputs):
        cited = [c["id"] for c in p["citations"]]
        checks = {
            "solvable": p["solvable_by_ai"]["value"] == g["solvable_by_ai"],
            "clear": p["clarity"]["is_clear"] == g["is_clear"],
            "technical": p["requires_technical_team"] == g["requires_technical_team"],
            "module": p["classification"]["module"] == g["module"],
            "citation": (bool(set(cited) & set(g["relevant_source_ids"])) if g["relevant_source_ids"] else None),
        }
        module_ok += checks["module"]
        rows.append({
            "ticket_id": t["ticket_id"],
            "wrong": [k for k, v in checks.items() if v is False],
            "predicted": {"solvable": p["solvable_by_ai"]["value"], "clear": p["clarity"]["is_clear"],
                          "technical": p["requires_technical_team"], "module": p["classification"]["module"],
                          "citations": cited, "confidence": p["confidence"]},
            "gold": {"solvable": g["solvable_by_ai"], "clear": g["is_clear"], "technical": g["requires_technical_team"],
                     "module": g["module"], "sources": g["relevant_source_ids"]},
        })
    # Is confidence informative? Compare mean confidence of tickets with/without a citation hit.
    hit_conf = [r["predicted"]["confidence"] for r in rows if r["gold"]["sources"] and "citation" not in r["wrong"]]
    miss_conf = [r["predicted"]["confidence"] for r in rows if (not r["gold"]["sources"]) or "citation" in r["wrong"]]
    return {
        "module_accuracy": round(module_ok / len(rows), 4) if rows else 0.0,
        "latency_ms": {"p50": round(percentile(lat, 50), 2), "p95": round(percentile(lat, 95), 2),
                       "max": round(max(lat), 2) if lat else 0.0,
                       "share_under_15s": round(sum(l < 15000 for l in lat) / len(lat), 4) if lat else 0.0},
        "confidence_check": {
            "mean_conf_when_correct_source_cited": round(sum(hit_conf) / len(hit_conf), 3) if hit_conf else None,
            "mean_conf_when_no_or_wrong_source": round(sum(miss_conf) / len(miss_conf), 3) if miss_conf else None,
        },
        "tickets": rows,
    }
