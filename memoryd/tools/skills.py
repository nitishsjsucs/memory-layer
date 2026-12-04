"""The skill learner's own tools: skill_inventory (what skills exist) and skill_save (propose one small skill).

Only Memory Layer's skill learner (`ml_skill_learner`) may call them; every other agent never sees them and is refused
with a receipt. The model proposes, memoryd checks (memoryd/skills/service.py): a refusal comes back with its reason,
and nothing is saved.

What they return goes to the model: every string passes through gate.Release (masked with the learner's redaction),
and the receipt lists the moments each listed skill was made from. skill_save releases nothing new; its receipt names
the draft and the moments its quotes came from, with each quote's size, never the text.
"""

from __future__ import annotations

from ..gate import Call, Release
from ..skills.rules import Refused
from ..skills.service import CLIENT, PURPOSE
from ..workflows.evidence import Resolver
from .registry import Arg, Label, Tool, has

REFUSAL = ("not_the_skill_learner", "Only Memory Layer's skill learner uses this tool.")


def _setup(call: Call, query: str):
    """Admission and the learner's own view of memory: (service, grant, resolver), or the refusal to return."""
    if call.admit(PURPOSE, query=query, consume=False).decision != "allow":
        return None, call.refuse()
    gate = call.gate
    svc = getattr(gate, "skills", None)
    if svc is None or gate.index is None:
        return None, call.refuse("memory_unavailable")
    lo, hi = gate.window(call.grant, None)
    return (svc, Resolver(gate.index, call.grant, lo, hi, call.policy.ingest.exclude)), None


def _refused(call: Call, e: Refused) -> dict:
    """A refusal the model can act on. The receipt's reason is the code; its detail never repeats the proposal."""
    rec = call.receipt("error", e.code, grant=call.res.grant_source, detail=str(e)[:400])
    return {"ok": False, "error": str(e), "refused": e.code, "receipt_id": rec["seq"]}


def skill_inventory(call: Call, query=None, name=None) -> dict:
    call.describe(action="read" if name else "list")
    ready, refusal = _setup(call, f"skill_inventory {query or ''} {name or ''}")
    if refusal is not None:
        return refusal
    svc, resolver = ready
    rel = Release(call.grant, budget=False)
    if name:
        try:
            d, moments = svc.own_draft(call.token, resolver, name)
        except Refused as e:
            return _refused(call, e)
        skill = rel.entry({"name": (d["name"], 64, None), "description": (d["description"], 300, None),
                           "instructions": (d["instructions"], 3000, None)})
        for m in moments:
            rel.cite(m)
        rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, released=rel.released, masked=dict(rel.masked),
                           derived_from={"skill_id": d["id"], "chars": rel.chars})
        return {"ok": True, "skill": skill, "receipt_id": rec["seq"]}
    entries, held = svc.inventory(call.token, resolver, query)
    skills = []
    for e in entries:
        item = rel.entry({"name": (e["name"], 64, None), "description": (e["description"], 300, None)})
        if not item or not item.get("name"):
            continue
        skills.append({**item, "kind": e["kind"], "yours": bool(e.get("yours")), "installed": e["installed"]})
        for m in e["moments"]:
            rel.cite(m)
    rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, released=rel.released, masked=dict(rel.masked),
                       withheld={"count": sum(held.values()), "by_reason": dict(held)},
                       derived_from={"skills": len(skills), "chars": rel.chars})
    out = {"ok": True, "skills": skills, "saved_this_run": svc.saved_this_run(call.token), "receipt_id": rec["seq"]}
    if held:
        out["note"] = f"{sum(held.values())} more skills exist that you cannot see. memoryd refuses a name that is taken."
    return out


def skill_save(call: Call, name=None, description=None, instructions=None, evidence=None, scenarios=None) -> dict:
    call.describe(action="save")
    ready, refusal = _setup(call, "skill_save")
    if refusal is not None:
        return refusal
    svc, resolver = ready
    try:
        draft, updated = svc.save(call.token, resolver, name=name, description=description, instructions=instructions,
                                  evidence=evidence, scenarios=scenarios)
    except Refused as e:
        return _refused(call, e)
    rel = Release(call.grant, budget=False)
    saved = rel.put(draft["name"], 64)
    rec = call.receipt("allow", call.res.reason, grant=call.res.grant_source, masked=dict(rel.masked),
                       derived_from={"skill_id": draft["id"], "update": updated, "revision": draft["revision"],
                                     "evidence": [{"ref": e["ref"], "ts": e["timestamp"], "chars": len(e["quote"])} for e in draft["evidence"]],
                                     "chars": sum(len(draft[k]) for k in ("name", "description", "instructions"))
                                     + sum(len(s) for s in draft["scenarios"])})
    return {"ok": True, "saved": saved, "id": draft["id"], "status": "draft", "updated": updated, "receipt_id": rec["seq"],
            "note": "Saved as a draft for the owner to review. Nothing was installed. Do not save another skill in this run."}


LEARNER = frozenset({CLIENT})
EVIDENCE_HELP = ("At least two quotes from two different days, each {timestamp, app, quote}: the exact timestamp and app of a "
                 "moment a memory tool returned, and 12 to 300 characters copied word for word from its text.")

TOOLS = (
    Tool(
        name="skill_inventory",
        description="Only for Memory Layer's skill learner: the skills that exist (drafts you learned, drafts made from workflows,\n"
                    "skills installed in the owner's agents, and names the owner dismissed), so you do not propose a duplicate. With\n"
                    "name: one of your own unedited drafts in full, to improve it. Call it before skill_save.",
        summary="the skills that exist, so you never propose a duplicate (the skill learner only).",
        args=(Arg("query", str, "Optional words every listed skill's name or description must contain.", max_length=80),
              Arg("name", str, "Optional: the name of a draft listed as yours, to read it in full.", max_length=64)),
        handler=skill_inventory,
        callers=LEARNER,
        refusal=REFUSAL,
        style="ok",
        labels=(Label("Reading a skill draft", "Reading a skill draft", when=has("name")),
                Label("Listing skills", "Listing skills")),
    ),
    Tool(
        name="skill_save",
        description="Only for Memory Layer's skill learner: save ONE small skill as a draft for the owner, after you saw the same method\n"
                    "on two different days and checked three scenarios. memoryd checks every quote against memory and refuses with a\n"
                    "reason; nothing is installed. Saving again under one of your own unedited names updates it.",
        summary="save one learned skill as a draft for the owner (the skill learner only).",
        args=(Arg("name", str, "Lowercase words joined by hyphens, 3 to 64 characters, saying what the skill does.", required=True),
              Arg("description", str, "What the skill does and when to use it, 20 to 300 characters.", required=True),
              Arg("instructions", str, "The skill in Markdown, 100 to 250 words and under 3,000 characters: when it applies, the "
                                       "non-obvious step or decision, when to stop or ask, how to check the result.", required=True),
              Arg("evidence", list[dict], EVIDENCE_HELP, required=True),
              Arg("scenarios", list[str], "Exactly three checks you made: the intended use; a similar request that should not use "
                                          "it; a privacy or authority boundary.", required=True)),
        handler=skill_save,
        read_only=False,
        callers=LEARNER,
        refusal=REFUSAL,
        style="ok",
        labels=(Label("Saving “{name}” as a skill draft", "Saving a skill draft", when=has("name")),
                Label("Saving a skill draft", "Saving a skill draft")),
    ),
)
