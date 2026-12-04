"""The project agent's two tools: read the owner's moments inside one project's scope (project_moments), and submit one
status draft for memoryd to check (project_draft).

Only Memory Layer's project agent (`ml_team_digest`) may call them: every other agent never sees them listed and is
refused with a receipt if it calls one anyway. Both work only during a run the owner started for one project from the
Projects screen (memoryd/team/digest.py binds the run's token to that project), and the run's token is held to these
two tools, so the agent has no general read tool at all.

How the scope is enforced: the agent's grant (policy.yaml, `ml_team_digest`) is compiled into SQL as for every agent,
and the project's own rule (memoryd/team/projects.py, `clause`) is added to it, so a moment outside the project never
reaches ranking, a limit or the model. The owner's receipt counts what matched outside it (`outside_project`, among
the grant's own reasons); the agent gets one fixed note. Its citations are checked by the catalog's own resolver with
the same project rule (projects.ProjectResolver): a bullet is kept only if every citation names a moment inside the
project that this agent could read.
"""

from __future__ import annotations

from ..gate import WITHHELD_NOTE, Call, Release
from ..index import fts_query
from ..redact import redact
from ..retrieval import Candidate
from ..team import projects as _projects
from ..team.digest import CITE_HELP, MAX_BULLETS, MAX_CITES
from ..team.projection import STATUS_STATES
from .registry import Arg, Label, Tool

CLIENT = "ml_team_digest"
PURPOSE = "team_digest"
POOL = 60  # keyword hits read before the release's own limit (one moment can match in several chunks)


def _team(call: Call):
    return getattr(call.gate, "team", None)


def project_moments(call: Call, q=None, start=None, end=None, limit=None) -> dict:
    if call.admit(PURPOSE, query=f"project_moments {q or ''}", consume=False).decision != "allow":
        return call.refuse()
    team, gate = _team(call), call.gate
    if team is None or gate.index is None:
        return call.fail("memory_unavailable")
    p, why = team.digest.project_for(call.token)
    if p is None:
        return call.refuse("not_this_run", why)
    g = call.grant
    lo, hi = gate.window(g, None, start, end)
    scope = _projects.scoped(g, lo, hi, call.policy.ingest.exclude, p)
    cap = min(limit or g.max_items, g.max_items)
    fts = fts_query(q) if q else None
    read, held = None, None
    if fts:
        hits, seen = [], set()
        for h in gate.index.scoped_search(scope, fts, limit=POOL):
            if h.stored.id not in seen:
                seen.add(h.stored.id)
                hits.append(Candidate(h.stored.moment, h.text, 0.0, h.stored.id))
        held = gate.index.withheld(scope, fts)  # for the owner's receipt: matches outside the grant or the project
        retrieval = "project_search"
    else:
        read = gate.index.read_window(scope, limit=cap, keep="newest")
        hits = [Candidate(m, m.text, 0.0) for m in reversed(read.moments)]  # newest first
        retrieval = "project_window"
    rel = Release(g).moments(hits, cap)
    return call.allow(rel, scope=(lo, hi), retrieval=retrieval, items_max=cap, withheld=held,
                      at_least=bool(getattr(held, "capped", False)), derived={"project": p["id"]}, read=read,
                      project=p["name"], note=WITHHELD_NOTE if held else None)


def project_draft(call: Call, state: str, bullets: list) -> dict:
    call.describe(bullets=len(bullets) if isinstance(bullets, list) else None)
    if call.admit(PURPOSE, query=f"project_draft {state}", consume=False).decision != "allow":
        return call.refuse()
    team, gate = _team(call), call.gate
    if team is None or gate.index is None:
        return call.fail("memory_unavailable")
    p, why = team.digest.project_for(call.token)
    if p is None:
        return call.refuse("not_this_run", why)
    g = call.grant
    lo, hi = gate.window(g, None)
    resolver = _projects.ProjectResolver(gate.index, g, lo, hi, call.policy.ingest.exclude, p)
    types = g.redact
    draft, said, dropped = team.digest.submit(call.token, state=state, bullets=bullets, resolver=resolver,
                                              mask=lambda text: redact(text, types).text)
    derived = {"project": p["id"]}
    if draft is None:
        rec = call.receipt("deny", "draft_dropped", grant=call.res.grant_source, detail=said[:600],
                           derived_from={**derived, "dropped": len(dropped)})
        return {"ok": False, "error": said, "dropped": dropped, "receipt_id": rec["seq"]}
    refs = sorted({c["ref"] for b in draft["bullets"] for c in b["cites"]})
    rec = call.receipt("allow", "draft_kept", grant=call.res.grant_source,
                       derived_from={**derived, "draft": draft["id"], "bullets": len(draft["bullets"]), "dropped": len(dropped),
                                     "cites": refs})
    return {"ok": True, "draft_id": draft["id"], "kept": len(draft["bullets"]), "dropped": dropped, "message": said,
            "receipt_id": rec["seq"]}


TOOLS = (
    Tool(
        name="project_moments",
        description="Only for Memory Layer's project agent: the owner's moments inside the one project the owner chose (its apps,\n"
                    "sites, window titles and keywords), within your access. Without q, the newest; with q, the best matches.\n"
                    "Each moment has a time and an app: cite exactly those in project_draft.",
        summary="the owner's moments inside the chosen project's scope (project agent only).",
        args=(Arg("q", str, "Optional words to search for inside the project.", max_length=200),
              Arg("start", str, "Optional ISO time; narrows the window and never widens your access."),
              Arg("end", str, "Optional ISO time; narrows the window and never widens your access."),
              Arg("limit", int, "Optional maximum number of moments (your access may allow fewer).", ge=1, le=50)),
        handler=project_moments,
        callers=frozenset({CLIENT}),
        refusal=("not_the_project_agent", "Only Memory Layer's project agent reads a project's moments this way."),
        labels=(Label("Reading the project's moments about “{q}”", "Reading the project's moments", when=lambda a: bool(a.get("q"))),
                Label("Reading the project's moments", "Reading the project's moments")),
    ),
    Tool(
        name="project_draft",
        description="Only for Memory Layer's project agent: submit ONE status draft for the owner to edit. memoryd keeps a bullet only\n"
                    "if every citation names a moment inside the project that you could read, drops the rest and says why.\n"
                    "Nothing is published: the owner edits it and presses Share.",
        summary="submit one status draft for memoryd to check (project agent only).",
        args=(Arg("state", str, f"The project's state as the moments show it: one of {', '.join(STATUS_STATES)}.", required=True,
                  max_length=20),
              Arg("bullets", list[dict], f"1 to {MAX_BULLETS} bullets, each {{text, cites}}: text up to 300 characters, cites 1 to "
                                         f"{MAX_CITES} of {{timestamp, app}}. {CITE_HELP}", required=True)),
        handler=project_draft,
        read_only=False,
        callers=frozenset({CLIENT}),
        refusal=("not_the_project_agent", "Only Memory Layer's project agent submits drafts."),
        style="ok",
        labels=(Label("Submitting a status draft", "Submitting a status draft"),),
    ),
)
