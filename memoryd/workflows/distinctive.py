"""Distinctive tokens: the specifics Forget and a new exclusion scrub out of the workflow agents' prose.

A workflow's prose (its title, description, step text, timing summaries) was written by an agent that had read
moments. When moments are deleted their citations go (catalog.py), but the prose can still repeat what they said:
an order number, an amount, a version, a name. Those are what this module finds: identifier-like tokens taken from the
removed moments that the workflow could not also have got from a moment it still cites.

A token is a run of letters, digits, `#` and `$`, with `.` and `-` inside it, at least 4 characters long. Tokens are
compared in pieces and ignoring case, so a token joined differently in the prose than in the moment still matches:
"release-v1.4.7" contains "v1.4.7", and "#4801" matches "4801". A piece is identifier-like when it contains a digit,
or starts with an upper-case letter and has at least 4 characters.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

TOKEN = re.compile(r"[A-Za-z0-9#$][A-Za-z0-9#$.\-]{3,}")
_SEP = re.compile(r"([.\-]+)")
MIN_LEN = 4
MAX_PARTS = 8  # a longer dotted or hyphenated run is compared whole and by its parts, not by every sub-run


def _identifier(piece: str) -> bool:
    return any(c.isdigit() for c in piece) or (piece[0].isupper() and len(piece) >= MIN_LEN)


def pieces(text: str | None) -> Iterator[tuple[str, bool]]:
    """(piece in lower case, identifier-like) for every piece of every token in `text`: the token, each run of its
    parts between `.` and `-`, and each of those without a leading `#` or `$`."""
    for tok in TOKEN.findall(text or ""):
        parts = _SEP.split(tok.rstrip(".-"))
        words, seps = parts[0::2], parts[1::2]
        if len(words) > MAX_PARTS:
            runs = [tok.rstrip(".-"), *words]
        else:
            runs = []
            for i in range(len(words)):
                run = words[i]
                runs.append(run)
                for j in range(i + 1, len(words)):
                    run += seps[j - 1] + words[j]
                    runs.append(run)
        for run in runs:
            for v in {run, run.lstrip("#$")}:
                if len(v) >= MIN_LEN:
                    yield v.lower(), _identifier(v)


def identifiers(texts: Iterable[str | None]) -> set[str]:
    """The identifier-like pieces of `texts`: the candidates a removal takes with it."""
    return {p for t in texts for p, ident in pieces(t) if ident}


def vocabulary(texts: Iterable[str | None]) -> set[str]:
    """Every piece of `texts`, identifier-like or not: what a workflow can still stand on."""
    return {p for t in texts for p, _ in pieces(t)}


def found(text: str | None, candidates: set[str]) -> set[str]:
    """The candidates that occur in `text`."""
    if not text or not candidates:
        return set()
    return {p for p, ident in pieces(text) if ident and p in candidates}
