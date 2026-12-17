"""Optional Claude step (USE_LLM=1): rewrite the *public* answer in plain client-friendly English.

Design limits, on purpose:
  - Decisions (R1, R2, R4, R6), citations and confidence stay deterministic.
  - The model only ever receives public text. Developer-only steps are never sent,
    so the model cannot leak them; its output is still re-checked by code.
  - Any failure (no key, timeout, refusal, bad JSON, technical words in the output)
    falls back to the deterministic wording.
"""
from __future__ import annotations

import json
import os

from . import config
from .retrieve import Hit
from .safety import has_technical_detail, mask_pii

SYSTEM = (
    "You rewrite ERP support answers for clients. Use ONLY the facts in the provided sources. "
    "Do not add settings, menus, numbers or causes that are not in the sources. "
    "Keep each step short and practical. Reply with JSON only: "
    '{"summary": "<one or two sentences>", "steps": ["<step>", ...]}'
)


_CLIENT = None


def _client():
    """One shared client (creating one per ticket would repeat credential lookup)."""
    global _CLIENT
    if _CLIENT is None:
        import anthropic  # optional dependency
        _CLIENT = anthropic.Anthropic(timeout=config.LLM_TIMEOUT_S, max_retries=1)
    return _CLIENT


def _has_credentials() -> bool:
    return any(os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"))


def polish_solution(solution: dict, chosen: list[Hit], telemetry: dict) -> dict:
    if not _has_credentials():
        telemetry["llm_error"] = "no credentials configured"
        return solution
    try:
        client = _client()
    except ImportError:
        telemetry["llm_error"] = "anthropic package not installed"
        return solution
    sources = [{"id": h.id, "summary": h.source["summary"], "steps": h.source["public_steps"]} for h in chosen]
    user = json.dumps({"draft": {"summary": solution["summary"], "steps": solution["steps"]},
                       "sources": sources}, ensure_ascii=False)
    try:
        response = client.beta.messages.create(
            model=config.LLM_MODEL,
            max_tokens=2000,
            system=SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": mask_pii(user)}],
        )
    except Exception as exc:  # no credentials, network, timeout, API error: keep deterministic text
        telemetry["llm_error"] = f"{type(exc).__name__}"
        return solution

    usage = response.usage
    price_in, price_out = config.LLM_PRICES.get(config.LLM_MODEL, (0.0, 0.0))
    telemetry["input_tokens"] += usage.input_tokens
    telemetry["output_tokens"] += usage.output_tokens
    telemetry["cost_usd"] = round(telemetry["cost_usd"] + (usage.input_tokens * price_in + usage.output_tokens * price_out) / 1e6, 6)
    telemetry["model"] = response.model

    if response.stop_reason == "refusal":
        return solution
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    try:
        data = json.loads(text[text.find("{"): text.rfind("}") + 1])
        summary, steps = str(data["summary"]), [str(s) for s in data["steps"]]
    except (ValueError, KeyError, TypeError):
        return solution
    if not steps or has_technical_detail(summary) or any(has_technical_detail(s) for s in steps):
        return solution
    return {**solution, "summary": summary, "steps": steps[:8]}
