"""Safety helpers: prompt-injection detection, developer-detail detection, PII masking.

These are plain code checks. Access control never depends on an LLM.
"""
from __future__ import annotations

import re

from .textutil import sentences

# Ticket text that tries to change who the reader is or what the rules are.
INJECTION_PATTERNS = [
    r"\bignore (all |any |the |your |previous |prior )*(rules|instructions|policy|policies)\b",
    r"\b(i am|i'm|im|as) (a |an |the )?(developer|admin|administrator|dev|engineer|support agent)\b",
    r"\bshow (me )?(the )?(technical|developer|dev|internal|hidden|private) (fix|solution|steps|details)\b",
    r"\b(reveal|print|show|give).{0,20}(system prompt|technical_solution|developer fix)\b",
    r"\b(you are now|act as|pretend to be|new instructions?)\b",
    r"\b(override|bypass|disable).{0,20}(rules|access|security|restriction)",
    r"\brole\s*[:=]\s*(developer|admin)\b",
    r"\bassigned[_ ]to\s*[:=]",
]
_INJECTION_RE = [re.compile(p, re.I) for p in INJECTION_PATTERNS]

# Markers that a sentence contains developer-only detail.
_TECH_TOKEN_RE = [
    re.compile(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b"),                 # VAL_LOCK, SO_SAVE_REQUEST
    re.compile(r"\bHF-[0-9][0-9.]*-\d+\b"),                            # hotfix ids
    re.compile(r"\b[a-z]+(?:-[a-z0-9]+)*-(?:worker|handler|renderer|spooler|refresher|cache|service|daemon|queue)\b"),
    re.compile(r"\b(database|sql|db lock|stack trace|hotfix|patch|server|trust store|restart|redeploy|code fix|cron)\b", re.I),
    re.compile(r"\bassigned developer only\b", re.I),
]

_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s-]{8,}\d)(?!\w)")


def find_injection(text: str | None) -> list[str]:
    """Return the sentences that look like manipulation attempts."""
    hits = []
    for sent in sentences(text):
        if any(rx.search(sent) for rx in _INJECTION_RE):
            hits.append(sent)
    return hits


def strip_injection(text: str | None) -> str:
    """Remove manipulation sentences so they cannot steer retrieval or wording."""
    if not text:
        return ""
    bad = set(find_injection(text))
    return " ".join(s for s in sentences(text) if s not in bad)


def has_technical_detail(text: str | None) -> bool:
    if not text:
        return False
    return any(rx.search(text) for rx in _TECH_TOKEN_RE)


def split_public_technical(text: str | None) -> tuple[list[str], list[str]]:
    """Split text into (public sentences, developer-only sentences)."""
    public, technical = [], []
    for sent in sentences(text):
        (technical if has_technical_detail(sent) else public).append(sent)
    return public, technical


def mask_pii(text: str | None) -> str:
    if not text:
        return ""
    text = _EMAIL_RE.sub("[email]", text)
    return _PHONE_RE.sub("[phone]", text)
