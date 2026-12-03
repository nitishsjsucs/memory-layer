"""Redaction: mask emails, phone numbers, payment cards and secrets.

It runs twice ("redact twice"): at ingest, with the policy's `ingest.redact` types (keys and card numbers
by default), so those never reach memory.sqlite; and again at release, with each grant's own `redact`
types. Detectors are deliberately conservative regexes plus a Luhn check; a fuller secret rule set
can replace the key patterns later.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

ALL_TYPES = ("EMAIL", "PHONE", "CARD", "API_KEY")

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# International or North American numbers with at least 10 digits; avoids matching years, ids and times.
_PHONE = re.compile(r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_KEY_PREFIXES = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|sk_(?:live|test)_[A-Za-z0-9]{10,}|rk_(?:live|test)_[A-Za-z0-9]{10,}"
    r"|pk_live_[A-Za-z0-9]{10,}|whsec_[A-Za-z0-9]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b"
)
# NAME=value or NAME: value where NAME looks like a secret; masks the value only.
_ASSIGNMENT = re.compile(
    r"\b([A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|API_KEY|APIKEY|PRIVATE_KEY|ACCESS_KEY|DATABASE_URL)[A-Z0-9_]*)"
    r"(\s*[=:]\s*)(['\"]?)([^\s'\"]{8,})\3",
    re.IGNORECASE,
)


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


@dataclass
class Redaction:
    text: str
    counts: Counter = field(default_factory=Counter)


def redact(text: str, types: tuple[str, ...] | list[str] = ALL_TYPES) -> Redaction:
    """Return text with the requested PII types replaced by tokens like [EMAIL], plus counts per type."""
    wanted = {t.upper() for t in types}
    counts: Counter = Counter()

    def sub(pattern: re.Pattern, token: str, s: str, check=None) -> str:
        def repl(m: re.Match) -> str:
            if check and not check(m):
                return m.group(0)
            counts[token] += 1
            return f"[{token}]"

        return pattern.sub(repl, s)

    out = text
    if "API_KEY" in wanted:
        out = _ASSIGNMENT.sub(lambda m: (counts.update(["API_KEY"]) or f"{m.group(1)}{m.group(2)}[API_KEY]"), out)
        out = sub(_KEY_PREFIXES, "API_KEY", out)
    if "EMAIL" in wanted:
        out = sub(_EMAIL, "EMAIL", out)
    if "CARD" in wanted:
        out = sub(_CARD, "CARD", out, check=lambda m: _luhn_ok(re.sub(r"\D", "", m.group(0))))
    if "PHONE" in wanted:
        out = sub(_PHONE, "PHONE", out)
    return Redaction(out, counts)
