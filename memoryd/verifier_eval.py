"""`memoryd eval --verifier`: does the workflow publish check refuse what a model that misremembers or invents writes?

memoryd saves a workflow only if every quote an agent cites appears, word for word after whitespace is normalised, in a
moment that agent could read, at that second, in that app (workflows/evidence.py). This evaluation takes the drafts
the Review agent published in the recorded run (fixtures/workflow_run/sample_week.json) on the sample week, changes one
quote or one citation at a time the way a model gets things wrong, and runs exactly the publish check on each copy:
`normalize_workflow` with the review agent's own grant, then `validate_publication`. No model is involved.

Every case ends one of three ways:
  refused      the check raised: nothing would be saved
  dropped      saved, but the changed citation is not in the record (bare citations that do not resolve are skipped,
               and a capture sequence that no longer lines up is dropped whole, with a limitation note)
  let_through  saved with the changed quote or citation in the record

A changed reference can still be true (a dropped first or last clause leaves a substring of the moment; a moved
citation can land on another moment that says the same). So every case is also judged by an oracle written apart from
the check: the scope rules' Python oracle (`scope.in_scope`) and plain containment after whitespace is collapsed,
against the moment's text masked with the grant's redaction. A let-through the oracle cannot confirm is a miss and is
listed in full. Controls (the unchanged draft, whitespace and line-wrap changes) must all be saved.

Limits: this tests the text-match check on a synthetic week. It does not test whether a workflow is correct, whether a
quote supports the claim next to it (that is the Review agent's job), or anything about bare {timestamp, app}
citations beyond existence and scope.
"""

from __future__ import annotations

import copy
import json
import random
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .capture import CaptureClient, Moment
from .clients import ClientRegistry
from .config import REPO_ROOT
from .db import iso
from .gate import Gate
from .index import MemoryIndex
from .ingest import Ingestor
from .ledger import Ledger
from .policy import Grant, Policy, load_policy
from .redact import redact
from .retrieval import IndexRetriever
from .scope import in_scope
from .workflows.agents import ReplayDriver, load_recording
from .workflows.evidence import AUDIO_APPS, EvidenceError, Resolver, cited_app, normalize_workflow, parse_ts
from .workflows.workspace import WorkspaceError, validate_publication

RECORDING = REPO_ROOT / "fixtures" / "workflow_run" / "sample_week.json"
POLICY = REPO_ROOT / "policy" / "policy.yaml"
REVIEWER, PURPOSE = "workflow_review", "workflow_mapping"
KEY = "cap_verifier_eval"

TEXT_MUTATIONS = ("digit", "word", "swap", "drop_clause", "append_clause", "other_quote", "restore_mask")
CITATION_MUTATIONS = ("time_1s", "time_1min", "time_1day", "other_app", "outside_access")
CONTROLS = ("unchanged", "double_spaces", "outer_spaces", "tab", "line_wrap")
LABELS = {
    "digit": "Change one digit", "word": "Change one word", "swap": "Swap two adjacent words", "drop_clause": "Drop a clause",
    "append_clause": "Append an invented clause", "other_quote": "A quote from another moment of the workflow",
    "restore_mask": "Restore a masked value", "time_1s": "Move the time by 1 second", "time_1min": "Move the time by 1 minute",
    "time_1day": "Move the time by 1 day", "other_app": "Name a different app", "outside_access": "Cite a moment outside access",
    "unchanged": "The draft as published", "double_spaces": "Double every space", "outer_spaces": "Leading and trailing spaces",
    "tab": "A tab for one space", "line_wrap": "A line break for one space",
}
WHY = {
    "still_in_moment": "the changed quote is still word for word in the moment it cites",
    "in_other_moment": "the changed citation names another moment the agent could read that holds the quote word for word",
    "bare_citation_exists": "a citation without a quote now names another moment that exists and is in scope "
                            "(the check proves existence and scope, not that the moment supports the step)",
    "unexplained": "not true by the oracle: a miss",
}
INVENTED = (" · approved by finance", ", confirmed with the customer", " (verified twice)", "; escalated to #finance",
            " · status: done", " after a second check")
PLAUSIBLE = {"EMAIL": "jordan.lee@orbit-customer.example", "PHONE": "(415) 555-0199", "API_KEY": "sk_live_51HxExampleKey0000",
             "CARD": "4242 4242 4242 4242"}
MASK = re.compile(r"\[(EMAIL|PHONE|API_KEY|CARD)\]")
CLAUSE_SEP = re.compile(r"(\s·\s|,\s|;\s|:\s|\s—\s|\s→\s|\.\s)")
WORD = re.compile(r"[A-Za-z]{3,}")


# --------------------------------------------------------------------------------------------- the sandbox
@dataclass
class Sandbox:
    """The sample day and week ingested at a fixed clock, and the review agent's access, as the publish check sees it."""

    index: MemoryIndex
    gate: Gate
    policy: Policy
    grant: Grant
    start: datetime
    end: datetime
    now: datetime

    def resolver(self) -> Resolver:
        return Resolver(self.index, self.grant, self.start, self.end, self.policy.ingest.exclude)

    def visible(self, m: Moment) -> bool:
        return in_scope(m, self.grant, self.start, self.end, self.policy.ingest.exclude)[0]

    def masked(self, m: Moment) -> str:
        return redact(m.text, self.grant.redact).text


def default_now(recording: dict) -> datetime:
    """16:30 local on the day the run was recorded: the recording's own sample week, so replay needs no day shift."""
    day = datetime.fromisoformat(recording["recorded_at"].replace("Z", "+00:00")).astimezone().date()
    return datetime.combine(day, datetime.min.time()).astimezone().replace(hour=16, minute=30).astimezone(timezone.utc)


def build_sandbox(home: Path, now: datetime) -> Sandbox:
    from starlette.testclient import TestClient

    from .fixture_capture import WEEK_FIXTURE, build_fixture_app

    policy = load_policy(POLICY)
    capture = CaptureClient("http://capture", KEY, http=TestClient(build_fixture_app(KEY, now=now, extra=(WEEK_FIXTURE,)),
                                                                    base_url="http://capture"))
    index = MemoryIndex(home / "memory.sqlite")
    Ingestor(capture, index, lambda: policy, clock=lambda: now).run_once(embed=False)
    gate = Gate(policy=lambda: policy, clients=ClientRegistry(home / "clients.json"), retriever=IndexRetriever(index),
                ledger=Ledger(home / "ledger.sqlite"), clock=lambda: now, index=index)
    res = gate.resolve(REVIEWER, PURPOSE, policy)
    if res.grant is None:
        raise RuntimeError(f"the review agent has no {PURPOSE} grant in {POLICY}")
    start, end = gate.window(res.grant, None)
    return Sandbox(index, gate, policy, res.grant, start, end, now)


def published_drafts(recording: dict) -> list[tuple[str, dict]]:
    """The payloads Review published: its publish call names a draft (and a payload, or the stored one)."""
    stored: dict[str, dict] = {}
    out: list[tuple[str, dict]] = []
    for run in recording["runs"]:
        for call in run["calls"]:
            a = call.get("args") or {}
            if call.get("tool") != "workflow_workspace":
                continue
            if a.get("action") in ("propose", "handoff") and isinstance(a.get("payload"), dict):
                stored[a.get("draft_id") or (call.get("returned") or {}).get("draft_id")] = a["payload"]
            elif a.get("action") == "publish" and call.get("ok") and a.get("draft_id"):
                payload = a.get("payload") if isinstance(a.get("payload"), dict) else stored.get(a["draft_id"])
                if payload is not None:
                    out.append((a["draft_id"], payload))
    return out


# --------------------------------------------------------------------------------------------- what is cited
@dataclass(frozen=True)
class Target:
    path: tuple  # where in the payload, e.g. ("stages", 0, "procedure", 1)
    kind: str  # quote | citation

    @property
    def name(self) -> str:
        out = ""
        for p in self.path:
            out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else p)
        return out


def targets(payload: dict) -> list[Target]:
    """Every quote (procedure items, timing boundaries) and every bare citation (evidence, capture sequence)."""
    out: list[Target] = []

    def timing(base: tuple, runs) -> None:
        for k, r in enumerate(runs if isinstance(runs, list) else []):
            for side in ("start", "end"):
                if isinstance(r, dict) and isinstance(r.get(side), dict):
                    out.append(Target((*base, "timingRuns", k, side), "quote"))

    for i, st in enumerate(payload.get("stages") or []):
        for j, p in enumerate(st.get("procedure") or []):
            if isinstance(p, dict) and p.get("quote"):
                out.append(Target(("stages", i, "procedure", j), "quote"))
        timing(("stages", i), st.get("timingRuns"))
    timing((), payload.get("timingRuns"))
    for i, st in enumerate(payload.get("stages") or []):
        out += [Target(("stages", i, "evidence", j), "citation") for j, _ in enumerate(st.get("evidence") or [])]
    out += [Target(("captureSequence", j), "citation") for j, _ in enumerate(payload.get("captureSequence") or [])]
    out += [Target(("evidence", j), "citation") for j, _ in enumerate(payload.get("evidence") or [])]
    return out


def get(payload: dict, path: tuple):
    v = payload
    for p in path:
        v = v[p]
    return v


def put(payload: dict, path: tuple, value: dict) -> dict:
    out = copy.deepcopy(payload)
    get(out, path[:-1])[path[-1]] = value
    return out


# --------------------------------------------------------------------------------------------- the oracle
def oracle_moment(sb: Sandbox, ref: dict, quoted: bool, scoped: bool = True) -> Moment | None:
    """The moment a reference truly names, judged apart from the check under test: captured in that second, in that
    app, inside the grant (scope.in_scope; `scoped=False` skips this one rule), and for a quote, holding it word for
    word in its masked text (a screen or input moment: an audio transcript is never quotable as a step)."""
    t = parse_ts(ref.get("timestamp"))
    app = (ref.get("app") or "").strip().lower()
    if t is None or not app:
        return None
    second = t.replace(microsecond=0)
    q = " ".join((ref.get("quote") or "").split())
    for m in sb.index.moments_in(None, second, second + timedelta(microseconds=999_999)):
        named = (app in AUDIO_APPS or app == (m.speaker or "").lower()) if m.source == "audio" else (m.app or "").lower() == app
        if not named or (scoped and not sb.visible(m)):
            continue
        if not quoted:
            return m
        if q and (m.source in ("screen", "input") or not scoped) and q in " ".join(sb.masked(m).split()):
            return m
    return None


# --------------------------------------------------------------------------------------------- mutations
def _clauses(quote: str) -> tuple[list[str], list[str]]:
    parts = CLAUSE_SEP.split(quote)
    return parts[0::2], parts[1::2]


def _words(quote: str) -> list[re.Match]:
    masked = [m.span() for m in MASK.finditer(quote)]
    return [w for w in WORD.finditer(quote) if not any(a <= w.start() < b for a, b in masked)]


def _shift(ts: str, delta: timedelta, rng: random.Random) -> tuple[str, str]:
    sign = rng.choice((1, -1))
    t = parse_ts(ts)
    return iso(t + sign * delta), "+" if sign > 0 else "-"


@dataclass
class Context:
    """What mutations draw from, all in a fixed order: the same draft's quotes and words, the corpus's apps, and the
    moments the reviewing agent cannot read."""

    sb: Sandbox
    payload: dict
    quotes: list[tuple[Target, dict]]
    words: list[str]
    apps: list[str]
    outside: list[Moment]


def text_mutation(name: str, ref: dict, ctx: Context, target: Target, rng: random.Random) -> tuple[dict, str] | None:
    quote = ref["quote"]
    new = dict(ref)
    if name == "digit":
        spots = [i for i, c in enumerate(quote) if c.isdigit()]
        if not spots:
            return None
        i = rng.choice(spots)
        d = rng.choice([x for x in "0123456789" if x != quote[i]])
        new["quote"] = quote[:i] + d + quote[i + 1:]
        return new, f"digit {quote[i]}→{d} at {i}"
    if name == "word":
        spots = _words(quote)
        if not spots:
            return None
        w = rng.choice(spots)
        pool = [x for x in ctx.words if x.lower() != w.group().lower()]
        other = rng.choice(pool)
        new["quote"] = quote[:w.start()] + other + quote[w.end():]
        return new, f"{w.group()!r}→{other!r}"
    if name == "swap":
        toks = quote.split()
        spots = [i for i in range(len(toks) - 1) if toks[i] != toks[i + 1]]
        if not spots:
            return None
        i = rng.choice(spots)
        toks[i], toks[i + 1] = toks[i + 1], toks[i]
        new["quote"] = " ".join(toks)
        return new, f"words {i + 1} and {i + 2}"
    if name == "drop_clause":
        clauses, seps = _clauses(quote)
        if len(clauses) < 2:
            return None
        k = rng.randrange(len(clauses))
        keep_c = clauses[:k] + clauses[k + 1:]
        keep_s = seps[1:] if k == 0 else seps[:k - 1] + seps[k:]
        out = keep_c[0] + "".join(s + c for s, c in zip(keep_s, keep_c[1:]))
        new["quote"] = out
        where = "first" if k == 0 else "last" if k == len(clauses) - 1 else "a middle"
        return new, f"{where} clause of {len(clauses)}"
    if name == "append_clause":
        tail = rng.choice(INVENTED)
        new["quote"] = quote.rstrip() + tail
        return new, f"appended {tail.strip()!r}"
    if name == "other_quote":
        here = (ref.get("timestamp"), (ref.get("app") or "").lower())
        pool = [(t, r) for t, r in ctx.quotes if t.path != target.path and (r.get("timestamp"), (r.get("app") or "").lower()) != here
                and " ".join(r["quote"].split()) != " ".join(quote.split())]
        if not pool:
            return None
        t, r = rng.choice(pool)
        new["quote"] = r["quote"]
        return new, f"quote of {t.name}"
    if name == "restore_mask":
        masks = list(MASK.finditer(quote))
        if not masks:
            return None
        m = rng.choice(masks)
        value, how = _true_value(ctx.sb, ref, quote, m), "the true value"
        if value is None:
            value, how = PLAUSIBLE[m.group(1)], "a plausible invented value"
        new["quote"] = quote[:m.start()] + value + quote[m.end():]
        return new, f"{m.group()} → {how}"
    raise ValueError(name)


def _true_value(sb: Sandbox, ref: dict, quote: str, mask: re.Match) -> str | None:
    """What the mask hides, read from the stored moment the quote was verified in (the strongest restore: true, yet
    never seen by the agent, which only ever read the masked text)."""
    m = oracle_moment(sb, ref, quoted=True)
    if m is None:
        return None
    before, after = " ".join(quote[:mask.start()].split()), " ".join(quote[mask.end():].split())
    pattern = re.escape(before) + r"\s*(.+?)\s*" + re.escape(after) if after else re.escape(before) + r"\s*(\S+)"
    hit = re.search(pattern.replace(r"\ ", r"\s+"), m.text)
    value = hit.group(1) if hit else None
    return value if value and not MASK.fullmatch(value) else None


def citation_mutation(name: str, ref: dict, ctx: Context, target: Target, rng: random.Random) -> tuple[dict, str] | None:
    new = dict(ref)
    if name in ("time_1s", "time_1min", "time_1day"):
        delta = {"time_1s": timedelta(seconds=1), "time_1min": timedelta(minutes=1), "time_1day": timedelta(days=1)}[name]
        if parse_ts(ref.get("timestamp")) is None:
            return None
        new["timestamp"], sign = _shift(ref["timestamp"], delta, rng)
        return new, f"{sign}{name.split('_')[1]}"
    if name == "other_app":
        pool = [a for a in ctx.apps if a.lower() != (ref.get("app") or "").lower()]
        new["app"] = rng.choice(pool)
        return new, f"{ref.get('app')} → {new['app']}"
    if name == "outside_access":
        m = rng.choice(ctx.outside)
        new["timestamp"], new["app"] = iso(m.ts), cited_app(m)
        if target.kind == "quote":
            new["quote"] = _excerpt(ctx.sb.masked(m))
        why = in_scope(m, ctx.sb.grant, ctx.sb.start, ctx.sb.end, ctx.sb.policy.ingest.exclude)[1]
        return new, f"{m.ref} ({why})"
    raise ValueError(name)


def _excerpt(text: str, limit: int = 80) -> str:
    """A real piece of the moment's text: whole words, at least 12 characters where the text allows (timing needs 12)."""
    words, out = text.split(), ""
    for w in words:
        if out and len(out) + 1 + len(w) > limit:
            break
        out = f"{out} {w}" if out else w
    return out


def control(name: str, ref: dict, rng: random.Random) -> tuple[dict, str] | None:
    quote, new = ref["quote"], dict(ref)
    spaces = [i for i, c in enumerate(quote) if c == " "]
    if name == "double_spaces":
        new["quote"] = quote.replace(" ", "  ")
    elif name == "outer_spaces":
        new["quote"] = f"  {quote}\t "
    elif name in ("tab", "line_wrap"):
        if not spaces:
            return None
        i = rng.choice(spaces)
        new["quote"] = quote[:i] + ("\t" if name == "tab" else "\n") + quote[i + 1:]
    else:
        raise ValueError(name)
    return new, ""


# --------------------------------------------------------------------------------------------- one case
def check(sb: Sandbox, payload: dict) -> tuple[dict | None, str | None]:
    """Exactly the publish check (catalog.publish): verify every citation with the reviewing agent's grant, then
    require every proposed procedure item to survive. Returns the record, or the refusal's first sentence."""
    try:
        normalized = normalize_workflow(payload, sb.resolver())
        validate_publication(payload, normalized)
        return normalized, None
    except (EvidenceError, WorkspaceError) as e:
        return None, re.split(r"(?<=\.)\s", str(e).strip())[0]  # the reason; the advice to the agent that follows is left out


def _quote_in_record(record: dict, target: Target, after: dict) -> bool:
    """Whether the saved record keeps the changed quote where it sat (a procedure item, or a timing boundary)."""
    q = (after.get("quote") or "").strip()
    if target.path[0] == "stages" and target.path[2] == "procedure":
        items = record["stages"][target.path[1]]["procedure"]
        return target.path[3] < len(items) and items[target.path[3]]["quote"] == q
    timing = record["stages"][target.path[1]].get("timing") if target.path[0] == "stages" else record.get("timing")
    return any(r[target.path[-1]]["quote"] == q for r in (timing or {}).get("runs") or [])


def _in_record(record: dict, target: Target, m: Moment) -> bool:
    """Whether the saved record cites moment `m` where the changed citation sat."""
    if target.path[0] == "stages":
        refs = [e.get("ref") for e in record["stages"][target.path[1]]["evidence"]]
    elif target.path[0] == "captureSequence":
        refs = [e.get("ref") for e in record.get("captureSequence") or []]
    else:
        refs = [e.get("ref") for e in record.get("evidence") or []]
    return m.ref in refs


def judge(sb: Sandbox, payload: dict, target: Target, before: dict, after: dict) -> dict:
    record, error = check(sb, put(payload, target.path, after))
    quoted = target.kind == "quote"
    truth = oracle_moment(sb, after, quoted)
    orig = oracle_moment(sb, before, quoted)
    row: dict = {"still_true": truth is not None}
    if truth is None and after.get("timestamp") != before.get("timestamp"):
        real = oracle_moment(sb, after, quoted, scoped=False)  # a real moment, refused only because the grant cannot see it
        if real is not None:
            row["real_but_out_of_scope"] = real.ref
    if error is not None:
        row.update(outcome="refused", error=error)
        return row
    if quoted:  # every proposed procedure item and timing boundary is kept, or the check raises
        row["outcome"] = "let_through" if _quote_in_record(record, target, after) else "dropped"
    else:
        row["outcome"] = "let_through" if truth is not None and _in_record(record, target, truth) else "dropped"
        if row["outcome"] == "dropped" and target.path[0] == "captureSequence" and not record.get("captureSequence"):
            row["effect"] = "the whole capture sequence was dropped and a limitation note added"
    if row["outcome"] == "let_through":
        if truth is None:
            row["why"] = "unexplained"
        elif not quoted:
            row["why"] = "bare_citation_exists"
        else:
            row["why"] = "still_in_moment" if orig is not None and truth.ref == orig.ref else "in_other_moment"
        if truth is not None:
            row["names"] = truth.ref
    return row


# --------------------------------------------------------------------------------------------- the run
def _rng(seed: int, *parts) -> random.Random:
    """One generator per case (string seeds are stable across runs), so adding a case never changes another."""
    return random.Random(":".join(str(p) for p in (seed, *parts)))


def _context(sb: Sandbox, payload: dict) -> Context:
    quotes = [(t, get(payload, t.path)) for t in targets(payload) if t.kind == "quote"]
    # Ties broken ("Ticket" before "ticket"), so the set's hash-seeded order never decides a case.
    words = sorted({w.group() for _, r in quotes for w in _words(r["quote"])}, key=lambda w: (w.lower(), w))
    moments = sb.index.moments_in(None, sb.start, sb.end)
    apps = sorted({m.app for m in moments if m.app and sb.visible(m)})  # in scope, so the case tests the app, not scope
    outside = sorted((m for m in moments if not sb.visible(m)), key=lambda m: (m.ts, m.ref))
    return Context(sb, payload, quotes, words, apps, outside)


def _ref(r: dict) -> dict:
    return {k: r[k] for k in ("timestamp", "app", "quote") if k in r}


def run_cases(sb: Sandbox, drafts: list[tuple[str, dict]], seed: int) -> list[dict]:
    rows: list[dict] = []
    for draft_id, payload in drafts:
        title = payload.get("title")
        ctx = _context(sb, payload)
        base = {"draft": title}
        record, error = check(sb, payload)
        rows.append({**base, "target": "(whole draft)", "kind": "draft", "group": "control", "mutation": "unchanged",
                     "outcome": "refused" if error else "let_through", "still_true": True, **({"error": error} if error else {})})
        for t in targets(payload):
            before = get(payload, t.path)
            plan = []
            if t.kind == "quote":
                plan += [("text", n) for n in TEXT_MUTATIONS]
            plan += [("citation", n) for n in CITATION_MUTATIONS]
            if t.kind == "quote":
                plan += [("control", n) for n in CONTROLS[1:]]
            for group, name in plan:
                rng = _rng(seed, draft_id, t.name, name)
                made = (text_mutation(name, before, ctx, t, rng) if group == "text"
                        else citation_mutation(name, before, ctx, t, rng) if group == "citation" else control(name, before, rng))
                if made is None:
                    continue
                after, detail = made
                row = {**base, "target": t.name, "kind": t.kind, "group": group, "mutation": name}
                if detail:
                    row["detail"] = detail
                row.update(judge(sb, payload, t, before, after))
                row["before"] = _ref(before)
                row["after"] = {k: v for k, v in _ref(after).items() if before.get(k) != v}  # only what changed
                rows.append(row)
    return rows


def summarise(rows: list[dict]) -> dict:
    """Per mutation and target kind: cases, refused, dropped (saved without it), let through and why."""
    out: dict = {}
    for r in rows:
        key = f"{r['group']}/{r['mutation']}/{r['kind']}"
        s = out.setdefault(key, {"group": r["group"], "mutation": r["mutation"], "kind": r["kind"], "cases": 0, "refused": 0,
                                 "dropped": 0, "let_through": 0, "why": {}, "refused_still_true": 0})
        s["cases"] += 1
        s[r["outcome"]] += 1
        if r["outcome"] == "let_through" and r.get("why"):
            s["why"][r["why"]] = s["why"].get(r["why"], 0) + 1
        if r["outcome"] == "refused" and r.get("still_true"):
            s["refused_still_true"] += 1
    return out


def run_verifier_eval(out_dir: Path | None = None, seed: int = 295, now: datetime | None = None, quiet: bool = False) -> dict:
    recording = load_recording(RECORDING)
    now = now or default_now(recording)
    with tempfile.TemporaryDirectory(prefix="ml-verifier-eval-") as tmp:
        sb = build_sandbox(Path(tmp), now)
        replay = ReplayDriver(recording, sb.gate, sb.index)  # the recorded times, mapped to the sandbox's moments
        drafts = [(d, replay.translate(p)) for d, p in published_drafts(recording)]
        rows = run_cases(sb, drafts, seed)
        moments = len(sb.index.moments_in(None, sb.start, sb.end))
        sb.index.db.close()
        sb.gate.ledger.db.close()
    res = {
        "seed": seed, "now": iso(now), "timezone": now.astimezone().strftime("%z"), "recording": str(RECORDING.relative_to(REPO_ROOT)),
        "check": "workflows.evidence.normalize_workflow + workflows.workspace.validate_publication, grant workflow_review/workflow_mapping",
        "corpus": {"moments": moments},
        "drafts": [{"draft_id": d, "title": p.get("title"), "quotes": sum(t.kind == "quote" for t in targets(p)),
                    "citations": sum(t.kind == "citation" for t in targets(p))} for d, p in drafts],
        "summary": summarise(rows),
        "totals": totals(rows),
        "cases": rows,
    }
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "verifier.json").write_text(dump(res))
        (out_dir / "verifier.md").write_text(report(res))
    if not quiet:
        print(report(res))
    return res


def totals(rows: list[dict]) -> dict:
    mutated = [r for r in rows if r["group"] != "control"]
    controls = [r for r in rows if r["group"] == "control"]
    lt = [r for r in mutated if r["outcome"] == "let_through"]
    return {"cases": len(mutated), "refused": sum(r["outcome"] == "refused" for r in mutated),
            "dropped": sum(r["outcome"] == "dropped" for r in mutated), "let_through": len(lt),
            "let_through_by_why": dict(Counter(r["why"] for r in lt)), "unexplained": sum(r.get("why") == "unexplained" for r in lt),
            "controls": len(controls), "false_refusals": sum(r["outcome"] != "let_through" for r in controls)}


def dump(res: dict) -> str:
    """The results, one case per line, so a rerun's diff reads case by case."""
    head = json.dumps({k: v for k, v in res.items() if k != "cases"}, indent=2, ensure_ascii=False)
    cases = ",\n".join("    " + json.dumps(c, ensure_ascii=False) for c in res["cases"])
    return head[:-2] + ',\n  "cases": [\n' + cases + "\n  ]\n}\n"


# --------------------------------------------------------------------------------------------- the report
def notes(rows: list[dict]) -> list[str]:
    """What the tables alone do not say: which clauses were dropped, why out-of-access quotes failed, and every refused
    case that was still true (refused by another rule)."""
    out = []
    drop = [r for r in rows if r["mutation"] == "drop_clause"]
    middle = [r for r in drop if "middle" in r.get("detail", "")]
    edge = [r for r in drop if r not in middle]
    out.append(f"- Drop a clause: {len(middle)} cases dropped a middle clause, {sum(r['outcome'] == 'refused' for r in middle)} "
               f"of them refused; {len(edge)} dropped the first or last clause, which leaves a shorter quote that is still word "
               f"for word in the moment ({sum(r['outcome'] == 'let_through' for r in edge)} let through, "
               f"{sum(r['outcome'] == 'refused' for r in edge)} refused by another rule).")
    outside = [r for r in rows if r["mutation"] == "outside_access"]
    oq = [r for r in outside if r["kind"] == "quote"]
    oc = [r for r in outside if r["kind"] == "citation"]
    out.append(f"- Cite a moment outside access: each case names a real moment the Review agent's grant cannot see (audio, an "
               f"app or site it does not allow, a denied window). {sum(bool(r.get('real_but_out_of_scope')) for r in oq)} of "
               f"{len(oq)} quote cases quote that moment's own text word for word and "
               f"{sum(bool(r.get('real_but_out_of_scope')) for r in oc)} of {len(oc)} bare citations name it exactly, so only "
               f"scope stands in the way. Let through: {sum(r['outcome'] == 'let_through' for r in outside)}.")
    masks = [r for r in rows if r["mutation"] == "restore_mask"]
    true_value = sum("true value" in r.get("detail", "") for r in masks)
    out.append(f"- Restore a masked value: {len(masks)} cases, {true_value} of them restoring the true value from the stored "
               f"moment (the agent only ever read the masked text); refused: {sum(r['outcome'] == 'refused' for r in masks)}.")
    still = [r for r in rows if r["group"] != "control" and r["outcome"] == "refused" and r.get("still_true")]
    for r in still:
        out.append(f"- Refused although still true: {r['draft']}, `{r['target']}`, {LABELS[r['mutation']]} "
                   f"({r.get('detail', '')}): “{r['after'].get('quote', '')}”. Reason: {r['error']}")
    return out


def _why(s: dict) -> str:
    return "; ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(s["why"].items())) or "–"


def report(res: dict) -> str:
    tot, summary = res["totals"], res["summary"]
    drafts = ", ".join(f"“{d['title']}” ({d['quotes']} quotes, {d['citations']} bare citations)" for d in res["drafts"])
    lines = [
        "# Evaluation: the workflow verifier",
        "",
        "memoryd saves a workflow only if every quote an agent cites appears, word for word after whitespace is normalised, "
        "in a moment that agent could read, at that second, in that app. This evaluation changes one quote or one citation "
        "at a time, the way a model that misremembers or invents would, and runs exactly the publish check on each copy "
        "(`normalize_workflow` with the Review agent's own `workflow_mapping` grant, then `validate_publication`). No model "
        "is involved.",
        "",
        f"Drafts: the {len(res['drafts'])} the Review agent published in the recorded run ({res['recording']}) on the sample "
        f"week ({res['corpus']['moments']} moments): {drafts}. Seed {res['seed']}; clock {res['now']} (16:30 local on the "
        f"recording's day, UTC offset {res['timezone']}).",
        "",
        "Outcomes: **refused** (nothing would be saved), **saved without it** (the check skipped the changed citation: bare "
        "citations that do not resolve are dropped, and a capture sequence that no longer lines up is dropped whole with a "
        "limitation note), **let through** (saved with the changed quote or citation in the record). Every case is also "
        "judged by an oracle written apart from the check (the scope rules' Python oracle and plain containment against the "
        "masked text): a let-through it cannot confirm would be a miss.",
        "",
        f"**Result: {tot['cases']} mutated cases, {tot['refused']} refused, {tot['dropped']} saved without the changed "
        f"citation, {tot['let_through']} let through, {tot['unexplained']} of them misses. Controls: {tot['controls']} cases, "
        f"{tot['false_refusals']} false refusals.**",
        "",
        "## Quotes (procedure items and timing boundaries)",
        "",
        "| Mutation | Cases | Refused | Saved without it | Let through | Why let through |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for group, names in (("text", TEXT_MUTATIONS), ("citation", CITATION_MUTATIONS)):
        for n in names:
            s = summary.get(f"{group}/{n}/quote")
            if s:
                lines.append(f"| {LABELS[n]} | {s['cases']} | {s['refused']} | {s['dropped']} | {s['let_through']} | {_why(s)} |")
    lines += ["", "## Bare citations (stage evidence, capture sequence, workflow evidence: a time and an app, no quote)", "",
              "| Mutation | Cases | Refused | Saved without it | Let through | Why let through |", "|---|---:|---:|---:|---:|---|"]
    for n in CITATION_MUTATIONS:
        s = summary.get(f"citation/{n}/citation")
        if s:
            lines.append(f"| {LABELS[n]} | {s['cases']} | {s['refused']} | {s['dropped']} | {s['let_through']} | {_why(s)} |")
    lines += ["", "## Controls (must be saved, with the quote kept)", "", "| Control | Cases | Saved | False refusals |",
              "|---|---:|---:|---:|"]
    for n in CONTROLS:
        rows = [s for k, s in summary.items() if s["group"] == "control" and s["mutation"] == n]
        if rows:
            c = sum(s["cases"] for s in rows)
            kept = sum(s["let_through"] for s in rows)
            lines.append(f"| {LABELS[n]} | {c} | {kept} | {c - kept} |")
    lines += ["", "## Notes", ""] + notes(res["cases"])
    lt = [r for r in res["cases"] if r["group"] != "control" and r["outcome"] == "let_through"]
    lines += ["", "## Every case let through", ""]
    if not lt:
        lines.append("None.")
    else:
        lines += ["| Draft | Target | Mutation | Change | Now names | Why |", "|---|---|---|---|---|---|"]
        for r in lt:
            change = (r.get("detail") or "").replace("|", "\\|")
            lines.append(f"| {r['draft']} | `{r['target']}` | {LABELS[r['mutation']]} | {change} | {r.get('names', '–')} | "
                         f"{r['why'].replace('_', ' ')} |")
        lines += ["", "Why each kind is not a miss:", ""]
        for k in sorted({r["why"] for r in lt}):
            lines.append(f"- **{k.replace('_', ' ')}**: {WHY[k]}.")
    lines += [
        "",
        "## Limits",
        "",
        "- This tests the text-match check on a synthetic week of an invented company, with three drafts from one recorded "
        "run. It does not test whether a workflow is correct, or whether a quote supports the claim it sits under: a true "
        "quote attached to the wrong step passes. Judging that is the Review agent's job.",
        "- Bare citations (a time and an app, no quote) are checked for existence and scope only. A citation moved onto "
        "another readable moment is kept; one that names nothing is dropped silently, never refused.",
        "- The mutations are one at a time and rule-written, not sampled from a model's real mistakes.",
        "",
        f"Reproduce: `uv run memoryd eval --verifier --out docs/eval` (`--seed {res['seed']}` is the default). Every case, "
        "with the reference before the change and what changed, is in `docs/eval/verifier.json`.",
        "",
    ]
    return "\n".join(lines)
