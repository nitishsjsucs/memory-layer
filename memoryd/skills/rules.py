"""What memoryd requires of a skill the learner proposes, before anything is saved. The model proposes; this checks.

The form (sizes, a name agents can use, three scenarios) and what a skill may not carry: an occasion's specifics
(identifiers copied from the evidence or from memory), private identifiers (emails, URLs, home folders, credentials, masked
values) and executable code. Evidence itself is checked against memory in service.py, with the catalog's verifier.

Every refusal is a `Refused` with a code (it goes on the receipt as the reason) and a message the model can act on.
Neither ever repeats the proposed text: a receipt holds no content, and the model already has what it sent.
"""

from __future__ import annotations

import re

from ..workflows.distinctive import pieces

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
NAME_CHARS = (3, 64)
DESCRIPTION_CHARS = (20, 300)
INSTRUCTION_WORDS = (100, 250)
INSTRUCTION_CHARS = 3000  # a skill must stay under this
QUOTE_CHARS = (12, 300)
EVIDENCE_ITEMS = (2, 6)
SCENARIOS = 3
SCENARIO_CHARS = (12, 500)
MAX_DRAFTS = 30  # learned drafts waiting for the owner; past this the learner saves only updates
SAVE_ATTEMPTS = 3  # per run: a refusal about the form may be corrected, not argued with forever

# Things a reusable skill never carries. Masked values ([EMAIL]) mean the text came from one occasion.
PRIVATE = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.-]+"  # an email address
    r"|\bhttps?://|\bwww\.\w"  # a URL
    r"|(?:^|[\s(\"'`])(?:~|/Users|/home|[A-Za-z]:\\Users)[/\\]"  # a home folder path
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:sk|pk|rk)_(?:live|test)_\w{6,}|\b(?:sk-|ghp_|gho_|github_pat_|xox[abprs]-)[\w-]{8,}"
    r"|\bBearer\s+[\w.~+/-]{12,}"  # credentials
    r"|\[(?:EMAIL|PHONE|API_KEY|CARD|SECRET|TOKEN|IBAN|SSN)\]",  # a masked value
    re.IGNORECASE,
)
CODE = re.compile(r"```|<script\b|\b(?:curl|wget|sudo|eval|exec)\b|ignore (?:all |the |previous )*instructions"
                  r"|disable\s+\w*\s*(?:safety|permissions?|confirmation)", re.IGNORECASE)


class Refused(ValueError):
    """Why memoryd did not save a proposed skill. `code` is the receipt's reason; the message is for the model."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _text(value, field: str, lo: int, hi: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Refused("form", f"{field} must be a non-empty string.")
    v = value.strip()
    if not lo <= len(v) <= hi:
        raise Refused("size", f"{field} must be {lo} to {hi} characters; it is {len(v)}.")
    return v


def words(text: str) -> int:
    return len(re.findall(r"[^\s#*>|`_-]+", text or ""))


def check_name(name) -> str:
    n = _text(name, "name", *NAME_CHARS).lower()
    if not NAME.match(n):
        raise Refused("form", "name must be lowercase words joined by single hyphens (letters and digits only).")
    return n


def check_form(name, description, instructions, evidence, scenarios) -> tuple[str, str, str, list[dict], list[str]]:
    """The proposal in normal form, or Refused. Evidence items are only shaped here, not verified."""
    n = check_name(name)
    d = _text(description, "description", *DESCRIPTION_CHARS)
    if not isinstance(instructions, str) or not instructions.strip():
        raise Refused("form", "instructions must be a non-empty string.")
    i = instructions.strip()
    if len(i) >= INSTRUCTION_CHARS:
        raise Refused("size", f"instructions must be under {INSTRUCTION_CHARS} characters; they are {len(i)}.")
    w = words(i)
    if not INSTRUCTION_WORDS[0] <= w <= INSTRUCTION_WORDS[1]:
        raise Refused("size", f"instructions must be {INSTRUCTION_WORDS[0]} to {INSTRUCTION_WORDS[1]} words; they are {w}.")
    if not isinstance(evidence, list) or not EVIDENCE_ITEMS[0] <= len(evidence) <= EVIDENCE_ITEMS[1]:
        raise Refused("evidence_form", f"evidence must be a list of {EVIDENCE_ITEMS[0]} to {EVIDENCE_ITEMS[1]} quotes, "
                                       "each {timestamp, app, quote}.")
    ev = []
    for k, e in enumerate(evidence):
        if not isinstance(e, dict) or not all(isinstance(e.get(f), str) and e[f].strip() for f in ("timestamp", "app", "quote")):
            raise Refused("evidence_form", f"evidence[{k}] must be {{timestamp, app, quote}}, each a non-empty string.")
        q = " ".join(e["quote"].split())
        if not QUOTE_CHARS[0] <= len(q) <= QUOTE_CHARS[1]:
            raise Refused("size", f"evidence[{k}].quote must be {QUOTE_CHARS[0]} to {QUOTE_CHARS[1]} characters.")
        ev.append({"timestamp": e["timestamp"].strip(), "app": e["app"].strip(), "quote": q})
    if not isinstance(scenarios, list) or len(scenarios) != SCENARIOS:
        raise Refused("scenarios", "scenarios must be exactly three checks: the intended use, a similar request that should "
                                   "not use the skill, and a privacy or authority boundary.")
    sc = [_text(s, f"scenarios[{k}]", *SCENARIO_CHARS) for k, s in enumerate(scenarios)]
    for field, text in (("name", n), ("description", d), ("instructions", i), *((f"scenarios[{k}]", s) for k, s in enumerate(sc))):
        if PRIVATE.search(text):
            raise Refused("private", f"{field} holds an email address, URL, home folder path, credential or masked value. "
                                     "A skill keeps none of these.")
        if CODE.search(text):
            raise Refused("code", f"{field} holds executable code or tries to change permissions. Save a method in words.")
    return n, d, i, ev, sc


def specifics(texts: list[str]) -> set[str]:
    """The identifiers with a digit in a skill's own text (an order or ticket number, an amount, a version), in the
    pieces distinctive.py compares. service.py refuses the skill if its quotes or memory hold any of them: a skill is
    for any occasion, and keeping one occasion's details out also keeps what Forget must find out of agents' folders."""
    return {p for t in texts for p, ident in pieces(t) if ident and any(c.isdigit() for c in p)}
