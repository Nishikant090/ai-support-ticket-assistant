"""Module classification signals (R6).

Three independent signals are combined later in `rules.classify_module`:
  1. error-code prefix (FIN-, INV-, SAL-, PRC-, HR-) - strongest signal;
  2. a keyword lexicon written from the module notes in data/modules/;
  3. the modules of the retrieved knowledge-base sources.
The module the client picked in the portal is only a weak prior, because the
data README says it can be wrong.
"""
from __future__ import annotations

import re

CODE_PREFIX = {
    "FIN": "finance",
    "INV": "inventory",
    "SAL": "sales",
    "PRC": "procurement",
    "HR": "hr_payroll",
}

# (pattern, weight). Patterns are matched on lower-cased raw text.
LEXICON: dict[str, list[tuple[str, float]]] = {
    "finance": [
        (r"\bcash ?book\b", 2), (r"\bpetty cash\b", 2), (r"\bbank (upload|file|statement|matching|items?)\b", 1.5),
        (r"\btrial balance\b", 2), (r"\b(month|year)[- ]?(end|close|closing)\b", 1.5), (r"\bclos(ed|ing) month\b", 1.5),
        (r"\bsupplier bill\b", 1.5), (r"\bpay(ments?)? (draft|approver)\b", 1.5), (r"\bvoucher\b", 1.5),
        (r"\bexpense claim\b", 2), (r"\bledger\b", 2), (r"\baccount(ing)? (period|totals?|history)\b", 1.5),
        (r"\breceipt matching\b", 1.5), (r"\bforeign money\b", 1.5), (r"\brounding\b", 1),
        (r"\bvoided payments?\b", 1.5), (r"\bcancell?ed payments?\b", 1.5), (r"\bfinance\b", 1),
        (r"\bcustomer statement\b", 1.5), (r"\bstatement\b", 0.5), (r"\bbalance\b", 0.5), (r"\breport total\b", 1),
    ],
    "inventory": [
        (r"\bstock\b", 1.5), (r"\bstores?\b", 1), (r"\bshelf|shelves\b", 1.5), (r"\bbatch\b", 1),
        (r"\bserial\b", 2), (r"\bcount (list|page|screen|sheet|file)\b", 2), (r"\bstock ?take\b", 2),
        (r"\bvaluation|value run\b", 2), (r"\btransfer\b", 1), (r"\breservations?\b", 1.5),
        (r"\bwarehouse\b", 1), (r"\bpick(ing)?\b", 1), (r"\b(pallet|shelf) labels?\b", 2), (r"\blabel\b", 0.5),
        (r"\bquality hold\b", 2), (r"\buse-?by\b", 2), (r"\bexpir", 1.5), (r"\btool loan\b", 2),
        (r"\bcrates?\b", 1), (r"\bgoods issue\b", 2), (r"\bpart number\b", 1), (r"\bbox sizes?\b", 1),
    ],
    "sales": [
        (r"\bcustomers?\b", 1), (r"\bsales order\b", 2), (r"\bdeliver(y|ies)\b", 1), (r"\bcredit (limit|check|controller)\b", 2),
        (r"\bprice list\b", 2), (r"\bdiscount\b", 1.5), (r"\b(government|e-?invoice|einv)\b", 2),
        (r"\bcredit (note|draft)\b", 1.5), (r"\breturns?\b", 0.5), (r"\bsalesperson\b", 2), (r"\bquote copy\b", 1.5),
        (r"\bcoupons?\b", 2), (r"\bdelivery (note|address)\b", 1.5), (r"\border numbers?\b", 1),
        (r"\bdocument language\b", 1.5), (r"\bbill('s)? (is )?in the wrong language\b", 1.5), (r"\bwebshop|web orders?\b", 1.5),
        (r"\bagreed (amount|rate|price)\b", 1.5), (r"\bsales\b", 1),
    ],
    "procurement": [
        (r"\bsuppliers?\b", 1.5), (r"\bpurchase order\b", 2), (r"\bbuyers?\b", 1.5), (r"\bbuying\b", 2),
        (r"\bgoods receipt\b", 2), (r"\breceiv(ed|ing) .{0,20}(against|ordered)\b", 2), (r"\brequisition|buying request\b", 2),
        (r"\bapprov(er|al) history\b", 1.5), (r"\bsupplier catalogue|catalog\b", 2), (r"\bquote request\b", 2),
        (r"\border email\b", 2), (r"\bsurplus|extra goods\b", 1.5), (r"\bprocurement\b", 1), (r"\border (pdf|print)\b", 1),
    ],
    "hr_payroll": [
        (r"\bemployees?\b", 1.5), (r"\bpayroll\b", 2), (r"\bsalary\b", 2), (r"\bpay ?slips?\b", 2), (r"\bslips?\b", 1),
        (r"\bleave\b", 2), (r"\battendance\b", 2), (r"\bclock (file|records?)\b", 2), (r"\btime ?sheet\b", 2),
        (r"\bhr\b", 1.5), (r"\bdepartment\b", 1), (r"\bjoin(ed|ing)\b", 1), (r"\bcontracts?\b", 0.5),
        (r"\babsent\b", 1.5), (r"\bbadge\b", 1.5), (r"\bpay (run|plan|month|date)\b", 2), (r"\bstaff pay\b", 2),
        (r"\bemergency contact\b", 2), (r"\bwages?\b", 1.5), (r"\bpay\b", 1),
    ],
}
_LEXICON_RE = {m: [(re.compile(p), w) for p, w in pats] for m, pats in LEXICON.items()}


def code_module(code: str) -> str | None:
    return CODE_PREFIX.get(code.split("-")[0])


def lexicon_scores(text: str) -> dict[str, float]:
    low = (text or "").lower()
    scores = {m: 0.0 for m in LEXICON}
    for module, patterns in _LEXICON_RE.items():
        for rx, weight in patterns:
            if rx.search(low):
                scores[module] += weight
    return scores


def infer_source_module(text: str, codes: list[str], given: str | None) -> str:
    """Best guess of a knowledge-base ticket's real module (its label may be wrong)."""
    scores = lexicon_scores(text)
    for code in codes:
        mod = code_module(code)
        if mod:
            scores[mod] += 4
    if given in scores:
        scores[given] += 1.0
    best = max(scores, key=lambda m: scores[m])
    if scores[best] < 1.0:
        return given if given else "other"
    return best
