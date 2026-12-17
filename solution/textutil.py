"""Text normalisation shared by indexing and querying.

Tickets are short, informal and full of typos/Hinglish, so we keep this simple:
lower-case word tokens, a light stemmer, stop words, and a small ERP synonym
table that maps everyday words onto the vocabulary used in the knowledge base.
"""
from __future__ import annotations

import re

ERROR_CODE_RE = re.compile(r"\b[A-Z]{2,6}(?:-[A-Z]{2,6})*-\d{2,4}\b")
VERSION_RE = re.compile(r"\b\d+\.\d+\.\d+\b")
WORD_RE = re.compile(r"[a-z0-9]+(?:\.[0-9]+)*")

STOPWORDS = set("""
a an the and or but if then than so to of in on at for from by with as is are was were be been being
it its this that these those there here i we you he she they me us our your their my his her them
do does did done doing have has had having can could would should will shall may might must
not no nor only also too very just still yet again even ever all any some each every both few more most
what which who whom whose when where why how about into over under after before since until while
up down out off same other another such own one per via vs etc get got gets
am im ive dont doesnt didnt cant cannot wont isnt arent wasnt
""".split())

# Words that carry no information about the problem itself.
FILLER = set("""
pls plz please kindly help check sort fix issue issues problem problems urgent asap today now
thanks thank hi hello sir madam team support need needs needed want wants something thing things
look looks looking see seems seem right wrong working work works not again
""".split())

# Everyday wording -> knowledge-base wording. Generic ERP vocabulary only.
SYNONYMS = {
    "void": "cancel", "voided": "cancel", "cancelled": "cancel", "canceled": "cancel",
    "cancellation": "cancel", "cancelling": "cancel",
    "box": "carton", "boxes": "carton", "cartons": "carton",
    "salary": "pay", "salaries": "pay", "wage": "pay", "wages": "pay", "paid": "pay",
    "payment": "pay", "payments": "pay",
    "slip": "payslip", "slips": "payslip", "payslips": "payslip",
    "blank": "empty", "missing": "miss", "misses": "miss",
    "day": "date", "days": "date", "dated": "date", "dates": "date",
    "screen": "page", "screens": "page",
    "voucher": "voucher", "invoice": "bill", "invoices": "bill", "bills": "bill",
    "doubled": "twice", "double": "twice", "duplicate": "twice", "duplicated": "twice",
    "expired": "expiry", "expire": "expiry", "useby": "expiry",
    "left": "depart", "departed": "depart", "leaver": "depart",
    "amend": "change", "amends": "change", "amended": "change", "modify": "change",
    "rate": "price", "rates": "price", "pricing": "price",
    "upload": "import", "uploads": "import", "uploaded": "import", "imports": "import",
    "download": "export", "downloads": "export",
    "supplier": "supplier", "vendor": "supplier", "vendors": "supplier",
    "staff": "employee", "employees": "employee",
    "timesheet": "attendance", "absent": "attendance",
    "shortened": "zero", "zeroes": "zero", "zeros": "zero",
    "stuck": "stop", "stopped": "stop", "stops": "stop", "hangs": "stop",
    "beyond": "past", "surplus": "extra", "changing": "change",
    "pc": "piece", "pcs": "piece", "pieces": "piece",
    "approver": "approve", "approval": "approve", "approved": "approve",
}


def _stem(word: str) -> str:
    """Very light suffix stripping (good enough for short ticket text)."""
    if len(word) <= 4 or any(ch.isdigit() for ch in word):
        return word
    for suffix in ("ations", "ation", "ings", "ing", "edly", "ies", "es", "ed", "ly", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            if suffix == "ies":
                word += "y"
            break
    return word


def normalise_word(word: str) -> str:
    word = SYNONYMS.get(word, word)
    word = _stem(word)
    return SYNONYMS.get(word, word)


def error_codes(text: str | None) -> list[str]:
    if not text:
        return []
    seen: list[str] = []
    for code in ERROR_CODE_RE.findall(text.upper()):
        if code not in seen and not code.startswith("HF-"):
            seen.append(code)
    return seen


def tokens(text: str | None, keep_filler: bool = True) -> list[str]:
    """Content tokens of a text (error codes are kept as single tokens)."""
    if not text:
        return []
    out = [c.lower() for c in error_codes(text)]
    cleaned = ERROR_CODE_RE.sub(" ", text.upper()).lower()
    cleaned = cleaned.replace("use-by", " useby ").replace("'", "")
    for word in WORD_RE.findall(cleaned):
        if word in STOPWORDS:
            continue
        if not keep_filler and word in FILLER:
            continue
        norm = normalise_word(word)
        if norm and norm not in STOPWORDS:
            out.append(norm)
    return out


def sentences(text: str | None) -> list[str]:
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]
