"""Deterministic decisions: R1 (can AI handle it), R2 (is it clear), R4 (developer needed), R6 (module).

Every decision returns the evidence it used, so the output can explain itself
(see the `debug` field of each prediction).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .modules import code_module, lexicon_scores
from .retrieve import Hit
from .textutil import tokens

# ----------------------------------------------------------------------------- R1
OUT_OF_SCOPE_RULES: dict[str, list[str]] = {
    "new_feature": [
        r"\bbuild (us |me )?(a |an )?new\b", r"\bnew (feature|screen|dashboard|report|module|integration|app)\b",
        r"\bwe have never had\b", r"\bno connection yet\b", r"\bcustomi[sz]", r"\bfeature request\b",
        r"\b(make|set up|create)\b.{0,40}\bautomatically\b", r"\bdevelop (a|an|new|us)\b",
    ],
    "project": [
        r"\bdata migration\b", r"\bmigrat(e|ion) .{0,30}(old|legacy) system\b",
        r"\brecords from (our|the) old system\b", r"\bimplementation project\b",
    ],
    "training": [
        r"\btraining\b", r"\btrain (our|the|my|new)\b", r"\bworkshop\b", r"\bdemo session\b",
        r"\bteach (us|our|the)\b", r"\bnew (people|staff|joiners) need help\b",
    ],
    "commercial": [
        r"\b(give|send|share|need|want|get)\b.{0,25}\b(a )?(price|quote|quotation)\b", r"\bhow much (will|does|is)\b",
        r"\bwhat will .{0,40}\bcost\b", r"\blicen[cs]e\b.{0,40}\b(cost|price|renew)", r"\brenewal (price|cost|quote)\b",
    ],
    "hardware_it": [
        r"\bvpn\b", r"\bscanner\b", r"\bwi-?fi\b", r"\binternet connection\b", r"\bkeyboard layout\b",
        r"\blaptop\b", r"\brouter\b", r"\btext editor\b", r"\boutside (the )?erp\b",
    ],
}
_OOS_RE = {cat: [re.compile(p, re.I) for p in pats] for cat, pats in OUT_OF_SCOPE_RULES.items()}
ROUTE_TO = {
    "new_feature": "the project team for scoping and a quote",
    "project": "the project team to agree scope and cost",
    "training": "the account manager to arrange training",
    "commercial": "the account manager for a commercial quote",
    "hardware_it": "the client's own IT team (outside ERP support)",
    "similar_past_request": "a person, as similar past requests were not support problems",
}


@dataclass
class Solvability:
    value: bool
    confidence: float
    reason: str
    categories: list[str] = field(default_factory=list)


def decide_solvable(text: str, hits: list[Hit]) -> Solvability:
    cats = [cat for cat, rxs in _OOS_RE.items() if any(rx.search(text) for rx in rxs)]
    top_ticket = next((h for h in hits if h.source["kind"] == "ticket"), None)
    neighbour_oos = bool(top_ticket and top_ticket.source["out_of_scope"]
                         and top_ticket.relevance >= config.ANSWER_MIN)
    if cats:
        conf = 0.95 if len(cats) > 1 or neighbour_oos else 0.9
        reason = f"Not a support problem ({', '.join(c.replace('_', ' ') for c in cats)}); route to {ROUTE_TO[cats[0]]}."
        return Solvability(False, conf, reason, cats)
    if neighbour_oos:
        return Solvability(False, 0.7, f"Closest past ticket {top_ticket.id} was a non-support request; route to a person.",
                           ["similar_past_request"])
    best = hits[0].relevance if hits else 0.0
    if best >= config.ANSWER_MIN:
        kind = "known issue" if hits[0].source["kind"] == "ticket" else "documented guidance in"
        reason = f"Standard support problem; matches {kind} {hits[0].id}."
    else:
        reason = "Looks like a standard support problem, but the knowledge base has no close match."
    return Solvability(True, round(min(0.95, 0.6 + 0.35 * best), 2), reason)


# ----------------------------------------------------------------------------- R2
_ADMISSION_RE = [
    re.compile(r"\b(?:don'?t|do not|dont) (?:have|know)\b\s*(?:the |which |what |our |any )?([^.;,!?]*)", re.I),
    re.compile(r"\bnot sure\b\s*(?:about |which |what |if )?([^.;,!?]*)", re.I),
    re.compile(r"\bno (sample|example|screenshot|file|details?|log)s?\b", re.I),
    re.compile(r"\bwithout (?:a |the |any )?(sample|example|screenshot|details?)\b", re.I),
    re.compile(r"\bstill deciding\b\s*(?:on |about )?(?:the )?([^.;,!?]*)", re.I),
    re.compile(r"\b(maybe|no idea|unsure|can'?t remember|can'?t recall)\b", re.I),
]
_GENERIC_MISSING = ["exact error message or error code", "document number (order, bill, receipt or employee)",
                    "screen or menu where it happens", "steps to reproduce and what you expected"]


@dataclass
class Clarity:
    is_clear: bool
    missing: list[str]
    signals: list[str]
    vague: bool = False


def decide_clarity(text: str, codes: list[str], hits: list[Hit], answer_found: bool) -> Clarity:
    signals, missing = [], []
    for rx in _ADMISSION_RE:
        for m in rx.finditer(text):
            signals.append(m.group(0).strip())
            obj = (m.group(1) or "").strip() if m.lastindex else ""
            if obj.lower() in ("sample", "example", "screenshot", "file", "log", "detail", "details"):
                obj = f"a {obj.lower().rstrip('s')} (file, screenshot or record) showing the problem"
            if obj and obj.lower() not in ("maybe", "no idea", "unsure", "cant remember", "can't remember"):
                missing.append(_tidy(obj))
    informative = {t for t in tokens(text, keep_filler=False) if t not in {c.lower() for c in codes}}
    vague = len(informative) < config.VAGUE_MIN_INFORMATIVE
    if vague:
        signals.append(f"only {len(informative)} informative words")
    is_clear = not signals
    if not is_clear:
        if answer_found and hits:
            for step in hits[0].source.get("ask_steps", []):
                missing.append(_tidy(re.sub(r"^\s*ask\s+(for\s+)?", "", step, flags=re.I)))
        if vague or not missing:
            missing.extend(g for g in _GENERIC_MISSING if not (codes and g.startswith("exact error")))
    return Clarity(is_clear, _dedupe(missing)[:5], signals, vague)


def _dedupe(items: list[str]) -> list[str]:
    """Drop empty items and items whose words are already covered by an earlier item."""
    out, seen_words = [], []
    for item in items:
        words = set(tokens(item, keep_filler=False))
        if not item or any(words and (words <= prev or prev <= words) for prev in seen_words):
            continue
        out.append(item)
        seen_words.append(words)
    return out


def _tidy(phrase: str) -> str:
    phrase = re.sub(r"\s+(here|with me|yet|now|today)$", "", phrase.strip(), flags=re.I)
    return phrase.strip().rstrip(".")


def suggested_rewrite(subject: str, description: str, module: str, missing: list[str]) -> str:
    asks = "; ".join(missing) if missing else "the exact error message and document number"
    return (f"[{module}] {subject.strip()}: {description.strip()} "
            f"Please add: {asks}. Template: 'On <screen/menu>, when I <action> for <document number>, "
            f"I get <exact error message or code>. Expected: <result>. Attached: <screenshot or sample file>.'")


# ----------------------------------------------------------------------------- R4
# Wording that usually means a defect in the software rather than a setting or a user step.
_STRONG_CUES = [
    r"\b(since|after) (the |an |our |last )?(update|upgrade|patch|release)\b",
    r"\b(on|version|v)\s*\d+\.\d+\.\d+\b|\b\d+\.\d+\.\d+\b",
    r"\b(twice|doubled|duplicated?|two [a-z ]{0,20}for one)\b",
    r"\b(for|after) (\d+|several|many|six|five|four|three) hours\b",
    r"\b(service|server|database|worker)\b.{0,25}\b(stopped|down|crash|crashed|not running)\b",
    r"\bsent (it )?once\b",
    r"\b(deadlock|timed out|timeout)\b",
    r"\bkeeps? [a-z]+ing after (each|every)\b",
]
_WEAK_CUES = [r"\b(log|logs|job|jobs|queue|worker)\b"]
_STRONG_RE = [re.compile(p, re.I) for p in _STRONG_CUES]
_WEAK_RE = [re.compile(p, re.I) for p in _WEAK_CUES]


@dataclass
class Technical:
    value: bool
    score: float
    evidence: dict


def decide_technical(text: str, hits: list[Hit], vague: bool = False) -> Technical:
    """Score in 0..1 from three signals; >= TECH_THRESHOLD means a developer is needed.

    code_vote  - of past tickets with the same error code, the (relevance-weighted) share fixed by a developer
    neighbour  - the same share among the closest past tickets (halved when the ticket is vague)
    cue        - defect wording: "since the update", a version number, "doubled", "service stopped" ...
    """
    code_hits = [h for h in hits if h.code_match and h.source["kind"] == "ticket"]
    close = [h for h in hits[:3] if h.source["kind"] == "ticket" and h.relevance >= config.ANSWER_MIN]
    strong = [rx.pattern for rx in _STRONG_RE if rx.search(text)]
    weak = [rx.pattern for rx in _WEAK_RE if rx.search(text)]
    cue = min(1.0, 0.5 * len(strong) + 0.25 * len(weak))

    def dev_share(hs: list[Hit]) -> float | None:
        total = sum(h.relevance for h in hs)
        return (sum(h.relevance for h in hs if h.source["role"] == "developer") / total) if total else None

    code_vote = dev_share(code_hits)
    neighbour = (dev_share(close) or 0.0) * (0.5 if vague else 1.0)
    if code_vote is not None:
        score = 0.6 * code_vote + 0.2 * neighbour + 0.2 * cue
    else:
        score = max(0.6 * neighbour + 0.4 * cue, cue)
    return Technical(score >= config.TECH_THRESHOLD, round(score, 3),
                     {"code_vote": code_vote, "neighbour_vote": round(neighbour, 3),
                      "strong_cues": strong, "weak_cues": weak})


# ----------------------------------------------------------------------------- R6
def classify_module(text: str, codes: list[str], hits: list[Hit], selected: str | None,
                    oos_categories: list[str]) -> tuple[str, dict]:
    if any(c in ("training", "commercial", "hardware_it") for c in oos_categories):
        return "other", {"rule": "training, pricing and IT-hardware requests belong to no ERP module"}
    scores = lexicon_scores(text)
    for code in codes:
        mod = code_module(code)
        if mod:
            scores[mod] += 4
    for h in hits[:3]:
        if h.relevance >= config.RELEVANT_MIN and h.source["module"] in scores:
            scores[h.source["module"]] += 3 * h.relevance
    if selected in scores:
        scores[selected] += 0.75
    best = max(scores, key=lambda m: (scores[m], m == selected))
    if scores[best] < 1.0:
        best = selected if selected in config.ALL_MODULES else "other"
    return best, {k: round(v, 2) for k, v in scores.items()}
