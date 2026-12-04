"""Workflow variables: what changes from run to run (inputs) and what a run produces (outputs), named by the owner.

A variable is the owner's: {id, kind: input|output, name, description, examples}. In the workflow's text a reference
to it is its name in braces ("refund {Amount} for {Order}"), so every reader (the owner, the workflow agents, outside
agents, exports and team shares) reads the reusable text without having to know about variables.

The owner makes one by selecting an exact value in one text field. Every plain-text occurrence of that value in that
field, and when the owner asks in every text field of the workflow, becomes the reference: only whole values at word
boundaries, never inside a URL, a link, inline code or another reference. Deleting the variable puts each example's
value back in the fields it was applied in; a reference no example accounts for becomes the plain name.

An example is captured text: {value, field, sources, appliedIn}. `sources` are the moments it came from, as
{ref, timestamp}: the verified quotes of its step that contain it, else any verified quote of the workflow that does,
else every moment its step (or, for a workflow-level field, the workflow) cites, because the text was written from
them; such an example is marked `unquoted: true` so the owner is told. Forget, an exclusion or retention that removes
one of those moments takes the example with it (catalog.py); the name and the description are the owner's words and
stay.

The Deepen agent may suggest variables (the output contract's `variables`). memoryd keeps a suggestion only if every
example value is an exact piece of a verified quote in the procedure of the stage it names, keeps it apart from the
owner's variables, and re-checks it against the record whenever the workflow is published again. Only the owner turns
a suggestion into a variable; an agent can never create, change or remove one.
"""

from __future__ import annotations

import re
import uuid
from typing import Iterator

MAX_VARIABLES, MAX_EXAMPLES, MAX_SUGGESTIONS, MAX_DISMISSED = 40, 20, 40, 100
NAME_CHARS, DESCRIPTION_CHARS, VALUE_CHARS, TEXT_CHARS = 100, 1000, 1000, 8000
KINDS = ("input", "output")
IDENT = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
TOP_FIELDS = ("title", "description", "trigger", "outcome")
_PATH = re.compile(r"^(?:(title|description|trigger|outcome)|stages\[(\d+)\]\.(name|description)|stages\[(\d+)\]\.procedure\[(\d+)\])$")
# What a value is never replaced inside: a URL, a Markdown link, inline or fenced code, an existing {reference}.
_PROTECTED = re.compile(r"```.*?```|`[^`\n]*`|\[[^\]\n]*\]\([^)\n]*\)|\{[^{}\n]*\}"
                        r"|\b[a-z][a-z0-9+.\-]*://[^\s<>\"'`]+|\bwww\.[^\s<>\"'`]+"
                        r"|(?<![\w@.\-])(?:[a-z0-9\-]+\.)+[a-z]{2,}(?::\d{1,5})?[/?#][^\s<>\"'`]*", re.IGNORECASE | re.DOTALL)
_REF = re.compile(r"\{([^{}\n]{1,100})\}")


class VariableError(ValueError):
    pass


def _word(c: str) -> bool:
    return c.isalnum() or c in "_-"


def norm(value: str) -> str:
    """A value as it is compared with quotes: runs of spaces and line breaks are one space (as contains_quote)."""
    return " ".join((value or "").split())


# ---------------------------------------------------------------------------------------------- the text it lives in
def paths(w: dict) -> Iterator[str]:
    """Every text field of a workflow a variable can be used in, in reading order."""
    yield from TOP_FIELDS
    for i, s in enumerate(w.get("stages") or []):
        yield f"stages[{i}].name"
        yield f"stages[{i}].description"
        for j, _ in enumerate(s.get("procedure") or []):
            yield f"stages[{i}].procedure[{j}]"


def _parse(path) -> tuple | None:
    m = _PATH.match(path) if isinstance(path, str) else None
    if not m:
        return None
    if m.group(1):
        return (m.group(1),)
    if m.group(2) is not None:
        return int(m.group(2)), m.group(3)
    return int(m.group(4)), "procedure", int(m.group(5))


def step_of(path) -> int | None:
    p = _parse(path)
    return p[0] if p and len(p) > 1 else None


def get_text(w: dict, path: str) -> str | None:
    p = _parse(path)
    if p is None:
        return None
    if len(p) == 1:
        v = w.get(p[0])
        return v if isinstance(v, str) else None
    stages = w.get("stages") or []
    if not p[0] < len(stages):
        return None
    s = stages[p[0]]
    if len(p) == 2:
        v = s.get(p[1])
        return v if isinstance(v, str) else None
    proc = s.get("procedure") or []
    return proc[p[2]].get("text") if p[2] < len(proc) else None


def set_text(w: dict, path: str, text: str) -> None:
    p = _parse(path)
    if len(p) == 1:
        w[p[0]] = text
    elif len(p) == 2:
        w["stages"][p[0]][p[1]] = text
    else:
        w["stages"][p[0]]["procedure"][p[2]]["text"] = text


def label(path: str) -> str:
    """Where a field is, in the owner's words ("Starts when", "Step 2 · detail 1")."""
    p = _parse(path)
    if p is None:
        return path
    if len(p) == 1:
        return {"title": "Title", "description": "Summary", "trigger": "Starts when", "outcome": "Ends with"}[p[0]]
    if len(p) == 2:
        return f"Step {p[0] + 1} · {'name' if p[1] == 'name' else 'description'}"
    return f"Step {p[0] + 1} · detail {p[2] + 1}"


def parameterize(text: str, value: str, name: str) -> tuple[str, int]:
    """Replace every exact plain-text occurrence of `value` in `text` by "{name}": whole values only (a value that
    starts or ends with a letter, digit, "_" or "-" must not continue a longer word there), never inside a URL, a
    link, code or another reference. Returns the new text and how many were replaced."""
    if not value or not text:
        return text, 0
    shield = [(m.start(), m.end()) for m in _PROTECTED.finditer(text)]
    out, start, at, count = [], 0, 0, 0
    while True:
        at = text.find(value, at)
        if at < 0:
            break
        end = at + len(value)
        inside = any(a < end and at < b for a, b in shield)
        cut = (_word(value[0]) and at > 0 and _word(text[at - 1])) or (_word(value[-1]) and end < len(text) and _word(text[end]))
        if inside or cut:
            at += 1
            continue
        out += [text[start:at], "{" + name + "}"]
        start = at = end
        count += 1
    if not count:
        return text, 0
    out.append(text[start:])
    return "".join(out), count


def references(text: str | None) -> set[str]:
    """The names referenced in `text` ("{Order}" -> "Order")."""
    return set(_REF.findall(text or ""))


def unreferenced(text: str | None, names: set[str]) -> str:
    """`text` without its references to `names`: the owner's names are not the agents' words (catalog._strip)."""
    if not text or not names:
        return text or ""
    return _REF.sub(lambda m: " " if m.group(1) in names else m.group(0), text)


def uses(w: dict, name: str) -> list[str]:
    """The fields that reference the variable named `name`."""
    ref = "{" + name + "}"
    return [p for p in paths(w) if ref in (get_text(w, p) or "")]


# ---------------------------------------------------------------------------------------------- validation
def clean_name(v) -> str:
    name = " ".join(str(v or "").split())
    if not name:
        raise VariableError("Give the variable a name.")
    if len(name) > NAME_CHARS:
        raise VariableError(f"Keep a variable's name within {NAME_CHARS} characters.")
    if any(c in name for c in "{}"):
        raise VariableError("A variable's name cannot contain { or }.")
    return name


def clean_kind(v) -> str:
    if v not in KINDS:
        raise VariableError("A variable is an input or an output.")
    return v


def clean_description(v) -> str:
    d = str(v or "").strip()
    if len(d) > DESCRIPTION_CHARS:
        raise VariableError(f"Keep a variable's description within {DESCRIPTION_CHARS} characters.")
    return d


def validate(variables: list) -> None:
    """The stored shape's limits: at most 40 variables, ids [A-Za-z0-9_-]{1,80} and unique, names unique (ignoring
    case), at most 20 examples each, every example a non-empty value of at most 1000 characters."""
    if not isinstance(variables, list) or len(variables) > MAX_VARIABLES:
        raise VariableError(f"A workflow has at most {MAX_VARIABLES} variables.")
    ids, names = set(), set()
    for v in variables:
        if not isinstance(v, dict) or not isinstance(v.get("id"), str) or not IDENT.match(v["id"]) or v["id"] in ids:
            raise VariableError("Each variable needs its own id.")
        ids.add(v["id"])
        clean_kind(v.get("kind"))
        key = clean_name(v.get("name")).lower()
        if key in names:
            raise VariableError(f"There is already a variable named “{v['name']}”. Use a unique name.")
        names.add(key)
        clean_description(v.get("description"))
        ex = v.get("examples")
        if not isinstance(ex, list) or len(ex) > MAX_EXAMPLES:
            raise VariableError(f"A variable keeps at most {MAX_EXAMPLES} examples.")
        for e in ex:
            if not (isinstance(e, dict) and isinstance(e.get("value"), str) and e["value"].strip() and len(e["value"]) <= VALUE_CHARS):
                raise VariableError(f"An example is a value of 1 to {VALUE_CHARS} characters.")


def new_id(prefix: str = "v") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------------------------- where a value came from
def _quotes(w: dict, step: int | None = None) -> Iterator[tuple[str, dict]]:
    """(path, procedure item) for every verified quote still standing, in one step or the whole workflow."""
    for i, s in enumerate(w.get("stages") or []):
        if step is not None and i != step:
            continue
        for j, p in enumerate(s.get("procedure") or []):
            if p.get("quote") and p.get("ref") and not p.get("expired"):
                yield f"stages[{i}].procedure[{j}]", p


def _times(w: dict) -> dict[str, str]:
    """ref -> timestamp for every citation of the record."""
    out: dict[str, str] = {}

    def add(e):
        if isinstance(e, dict) and e.get("ref") and e.get("timestamp") and not e.get("expired"):
            out.setdefault(e["ref"], e["timestamp"])

    for e in [*(w.get("evidence") or []), *(w.get("captureSequence") or [])]:
        add(e)
    for t in (w.get("timing"), *(s.get("timing") for s in w.get("stages") or [])):
        for r in (t or {}).get("runs") or []:
            add(r.get("start"))
            add(r.get("end"))
    for s in w.get("stages") or []:
        for e in [*(s.get("evidence") or []), *(s.get("procedure") or [])]:
            add(e)
    for b in w.get("bottlenecks") or []:
        add(b.get("evidence"))
    return out


def sources_for(w: dict, path: str, value: str, cited: set[str]) -> tuple[list[dict], bool]:
    """The moments an owner's example value came from (see the module docstring), and whether they are verified quotes
    holding it (False: the moments `cited`, every ref the step or the record cites, chosen by the caller)."""
    v = norm(value)
    step = step_of(path)
    for where in ((step,) if step is not None else ()) + (None,):
        hits = {p["ref"]: p["timestamp"] for _, p in _quotes(w, where) if v in norm(p["quote"])}
        if hits:
            return [{"ref": r, "timestamp": t} for r, t in sorted(hits.items())], True
    times = _times(w)
    return [{"ref": r, "timestamp": times[r]} for r in sorted(cited) if r in times], False


def refs(w: dict) -> set[str]:
    """Every moment the record's variables and suggestions name as a source (not part of the workflow's evidence)."""
    out: set[str] = set()
    for v in [*(w.get("variables") or []), *(w.get("variableSuggestions") or [])]:
        for e in v.get("examples") or []:
            out |= {s.get("ref") for s in e.get("sources") or [] if s.get("ref")}
    return out


def strings(w: dict) -> Iterator[str]:
    """Every captured or agent-written string the variables hold: example values, suggestions' names and descriptions,
    dismissed names (what Forget's token check reads)."""
    for v in w.get("variables") or []:
        yield from (e.get("value") for e in v.get("examples") or [] if isinstance(e.get("value"), str))
    for s in w.get("variableSuggestions") or []:
        yield from (x for x in (s.get("name"), s.get("description")) if isinstance(x, str))
        yield from (e.get("value") for e in s.get("examples") or [] if isinstance(e.get("value"), str))
    yield from (x for x in w.get("dismissedVariables") or [] if isinstance(x, str))


# ---------------------------------------------------------------------------------------------- agents' suggestions
def suggestions_from(raw, stages: list[dict]) -> tuple[list[dict], int]:
    """An agent's proposed variables, checked against the verified stages of the same publication. A suggestion is
    kept whole or dropped whole: every example must name a stage and give a value found word for word (spacing aside)
    in a verified quote of that stage's procedure. Returns (kept, how many were dropped)."""
    if not isinstance(raw, list):
        return [], 0
    by_name = {}
    for i, s in enumerate(stages):
        by_name.setdefault(str(s.get("name") or "").strip().lower(), i)
    view = {"stages": stages}
    kept, dropped, names = [], 0, set()
    for item in raw[:MAX_SUGGESTIONS]:
        try:
            if not isinstance(item, dict):
                raise VariableError("not an object")
            name, kind = clean_name(item.get("name")), clean_kind(item.get("kind"))
            description = str(item.get("description") or "").strip()[:DESCRIPTION_CHARS]
            raw_ex = item.get("examples")
            if not isinstance(raw_ex, list) or not 1 <= len(raw_ex) <= MAX_EXAMPLES or name.lower() in names:
                raise VariableError("examples")
            examples = []
            for e in raw_ex:
                e = e if isinstance(e, dict) else {}
                step = by_name.get(str(e.get("stage") or "").strip().lower())
                value = norm(e.get("value") if isinstance(e.get("value"), str) else "")
                if step is None or not value or len(value) > VALUE_CHARS:
                    raise VariableError("example")
                hit = next(((path, p) for path, p in _quotes(view, step) if value in norm(p["quote"])), None)
                if hit is None:
                    raise VariableError("example not quoted")
                examples.append({"value": value, "field": hit[0], "sources": [{"ref": hit[1]["ref"], "timestamp": hit[1]["timestamp"]}]})
        except VariableError:
            dropped += 1
            continue
        names.add(name.lower())
        kept.append({"id": new_id("s"), "kind": kind, "name": name, "description": description, "examples": examples})
    return kept, dropped + max(0, len(raw) - MAX_SUGGESTIONS)


def recheck(suggestion: dict, w: dict) -> dict | None:
    """A stored suggestion against the record as it is now: each example's source must still be a verified quote of
    the record that contains its value (wherever that item now sits). None when any example fails."""
    where = {p["ref"]: (path, p) for path, p in _quotes(w)}
    out = []
    for e in suggestion.get("examples") or []:
        src = (e.get("sources") or [{}])[0]
        hit = where.get(src.get("ref"))
        if hit is None or not e.get("value") or norm(e["value"]) not in norm(hit[1]["quote"]):
            return None
        out.append({**e, "field": hit[0]})
    return {**suggestion, "examples": out} if out else None


def merge_suggestions(offered: list[dict], prior: list[dict], w: dict) -> tuple[list[dict], int]:
    """The suggestions a published record keeps: this publication's first, then earlier ones it did not repeat, each
    re-checked against the record, never one named like an owner variable or one the owner dismissed. Returns the
    list and how many of `offered` survived."""
    taken = {str(v.get("name") or "").lower() for v in w.get("variables") or []} | {
        str(x).lower() for x in w.get("dismissedVariables") or []}
    out, kept = [], 0
    for n, s in enumerate([*offered, *prior]):
        key = str(s.get("name") or "").lower()
        if key in taken or len(out) >= MAX_SUGGESTIONS:
            continue
        s = recheck(s, w)
        if s is None:
            continue
        taken.add(key)
        out.append(s)
        kept += n < len(offered)
    return out, kept


# ---------------------------------------------------------------------------------------------- the owner's operations
class Change:
    """One owner operation on one record: what it touched, so the catalog can mark those fields as the owner's."""

    def __init__(self, w: dict):
        self.w = w
        self.touched: set[str] = set()

    @property
    def variables(self) -> list[dict]:
        return self.w.setdefault("variables", [])

    def find(self, vid) -> dict:
        v = next((v for v in self.w.get("variables") or [] if v.get("id") == vid), None)
        if v is None:
            raise VariableError("That variable is no longer in this workflow. Reload it.")
        return v

    def replace(self, path: str, value: str, name: str) -> int:
        text = get_text(self.w, path)
        if text is None:
            return 0
        new, n = parameterize(text, value, name)
        if n:
            if len(new) > TEXT_CHARS:
                raise VariableError("This reference makes the text too long.")
            set_text(self.w, path, new)
            self.touched.add(path)
        return n

    def apply(self, v: dict, example: dict, fields) -> int:
        """Put references to `v` where `example`'s value is, in `fields`; remember where (to restore on delete)."""
        n = 0
        for path in fields:
            hit = self.replace(path, example["value"], v["name"])
            if hit and path not in example.setdefault("appliedIn", []):
                example["appliedIn"].append(path)
            n += hit
        return n

    def everywhere(self, v: dict) -> int:
        return sum(self.apply(v, e, list(paths(self.w))) for e in v.get("examples") or [])

    def rename(self, old: str, new: str) -> None:
        for path in paths(self.w):
            text = get_text(self.w, path) or ""
            if "{" + old + "}" in text:
                set_text(self.w, path, text.replace("{" + old + "}", "{" + new + "}"))
                self.touched.add(path)

    def restore(self, v: dict) -> None:
        """Put each example's value back in the fields it was applied in; any other reference becomes the name."""
        ref = "{" + v["name"] + "}"
        for path in paths(self.w):
            text = get_text(self.w, path) or ""
            if ref not in text:
                continue
            value = next((e["value"] for e in v.get("examples") or [] if path in (e.get("appliedIn") or []) and e.get("value")), v["name"])
            set_text(self.w, path, text.replace(ref, value))
            self.touched.add(path)

    def remap(self, moved: dict[str, str | None]) -> None:
        """Steps or details were reordered or removed (catalog._edit_stages): follow them. A removed field drops out of
        appliedIn; an example whose field was removed keeps its value and sources."""
        for v in [*(self.w.get("variables") or []), *(self.w.get("variableSuggestions") or [])]:
            for e in v.get("examples") or []:
                if e.get("field") in moved:
                    e["field"] = moved[e["field"]]
                if e.get("appliedIn"):
                    e["appliedIn"] = [moved.get(p, p) for p in e["appliedIn"] if moved.get(p, p)]
