"""A proposal, and the checks memoryd makes before the owner sees it.

The finder (a model) writes a proposal; memoryd does not take its word for anything it can check:
- the workflow exists, the owner reviewed it, and it qualifies: memoryd counts the days and separate occasions its
  verified evidence still shows (at least 2 days, or at least 3 occasions), from the moments it cites, not from what
  the model says;
- the steps it covers exist (numbered from 1, as find_workflows and get_workflow number them);
- every tool is a read-only tool from the registry that any agent may be given (never an internal tool, never one that
  writes or asks for access);
- every field is present where required and within its size limit;
- a repair names an automation that exists, covers the same workflow, and whose results have been failing or empty;
  a new automation does not duplicate a healthy one.
A refused proposal goes back to the finder with the reason, which never quotes what the finder wrote (the reason is
also kept on the call's receipt, and receipts are never rewritten).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

from ..db import iso
from ..policy import Grant
from ..routines.declaration import RoutineError, schedule_seconds
from ..workflows.evidence import cited_refs, stage_refs

OCCASION_GAP = timedelta(minutes=30)  # moments further apart than this are separate occasions
MIN_DAYS, MIN_OCCASIONS = 2, 3
AUTOMATION_LOOKBACK_H = 168  # an automation reads the last 7 days at most, whatever the finder may read

TEXT = {  # field: (required, most characters)
    "title": (True, 80),
    "does": (True, 600),
    "result": (True, 400),
    "benefit": (True, 300),
    "success_test": (True, 400),
    "coverage": (False, 300),
    "schedule_reason": (False, 200),
}
PROMPT_MIN, PROMPT_MAX = 80, 6000
OWNER_KEEPS_MAX, OWNER_KEEPS_CHARS = 6, 200
STEPS_MAX, TOOLS_MAX = 20, 6
CONFIDENCE = ("high", "medium", "low")
ACTIONS = ("create", "repair")
FIELDS = {"action", "repairs", "workflow_id", "steps", "owner_keeps", "schedule", "tools", "prompt", "confidence", *TEXT}
LIMITS = {"text": {k: v[1] for k, v in TEXT.items()}, "prompt": [PROMPT_MIN, PROMPT_MAX], "owner_keeps": [OWNER_KEEPS_MAX, OWNER_KEEPS_CHARS],
          "steps": STEPS_MAX, "tools": TOOLS_MAX}
SCRUBBED = ("title", "does", "result", "benefit", "success_test", "coverage", "schedule_reason", "owner_keeps", "prompt")


class ProposalError(ValueError):
    """Why a proposal was refused. The message never quotes the proposal."""


def automation_tools(registry) -> list:
    """The tools an automation may be given: the registry's read-only tools that any agent may call."""
    return [t for t in registry if t.read_only and t.callers is None]


def recurrence(w: dict, moments: dict) -> dict:
    """How often a workflow's verified evidence shows it, from the screen and input moments it still cites (`moments`:
    ref -> Moment, as the index holds them now). Audio is left out: hearing about work is not doing it."""
    refs = cited_refs(w)
    times = sorted({m.ts for ref, m in moments.items() if ref in refs and m.source != "audio"})
    days = len({t.astimezone().date() for t in times})
    occasions, prev = 0, None
    for t in times:
        if prev is None or t - prev > OCCASION_GAP:
            occasions += 1
        prev = t
    t = w.get("timing") or {}
    return {"days": days, "occasions": occasions, "first_seen": iso(times[0]) if times else None,
            "last_seen": iso(times[-1]) if times else None, "average_minutes": t.get("averageMinutes"),
            "timed_runs": t.get("sampleCount") or 0, "qualifies": days >= MIN_DAYS or occasions >= MIN_OCCASIONS}


def why_not(w: dict | None, rec: dict | None) -> str | None:
    """Why a workflow cannot be automated now (None: it can)."""
    if w is None or w.get("archived"):
        return "workflow_id is not a workflow in the catalog."
    if (w.get("reviewStatus") or "unreviewed") != "reviewed":
        return "That workflow is not reviewed by the owner yet; only reviewed workflows can be automated."
    if rec is not None and not rec["qualifies"]:
        return (f"That workflow does not qualify: its verified evidence shows it on {rec['days']} day(s) and "
                f"{rec['occasions']} separate occasion(s); it needs at least {MIN_DAYS} days or {MIN_OCCASIONS} occasions.")
    return None


def _text(raw: dict, key: str) -> str | None:
    required, most = TEXT[key]
    v = raw.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ProposalError(f"{key} is required.")
        return None
    if not isinstance(v, str):
        raise ProposalError(f"{key} must be a string.")
    v = " ".join(v.split())
    if len(v) > most:
        raise ProposalError(f"{key} is {len(v)} characters; at most {most}.")
    return v


def check_prompt(v, owner: bool = False) -> str:
    who = "The prompt" if owner else "prompt"
    if not isinstance(v, str) or len(v.strip()) < PROMPT_MIN:
        raise ProposalError(f"{who} must be the full instructions the automation runs with, at least {PROMPT_MIN} characters.")
    v = v.strip().replace("\r\n", "\n")
    if len(v) > PROMPT_MAX:
        raise ProposalError(f"{who} is {len(v)} characters; at most {PROMPT_MAX}.")
    if "\n---" in "\n" + v:
        raise ProposalError(f"{who} must not contain a line starting with --- (it would end the routine file's front matter).")
    return v


def check_schedule(v) -> str:
    try:
        if not isinstance(v, str):
            raise RoutineError("")
        schedule_seconds(v)
    except RoutineError:
        raise ProposalError("schedule must be manual, daily, weekly, or every <n>m, <n>h or <n>d (at least a minute).") from None
    return v.strip().lower()


def check_tools(v, allowed: set[str], within: list[str] | None = None) -> list[str]:
    if not isinstance(v, list) or not v or not all(isinstance(t, str) for t in v) or len(set(v)) != len(v):
        raise ProposalError("tools must be a non-empty list of distinct tool names.")
    if len(v) > TOOLS_MAX:
        raise ProposalError(f"tools lists {len(v)}; at most {TOOLS_MAX}.")
    for i, t in enumerate(v):
        if t not in allowed:
            raise ProposalError(f"tools[{i}] is not a read-only Memory Layer tool an automation may use. Allowed: {', '.join(sorted(allowed))}.")
        if within is not None and t not in within:
            raise ProposalError(f"tools[{i}] was not in the proposal: the tool list can only be narrowed.")
    return list(v)


def normalize(raw, *, allowed_tools: set[str]) -> dict:
    """The proposal's own shape and sizes (nothing that needs the catalog). Raises ProposalError."""
    if not isinstance(raw, dict):
        raise ProposalError("proposal must be an object with the fields your instructions list.")
    extra = set(raw) - FIELDS
    if extra:
        raise ProposalError(f"proposal has {len(extra)} unknown field(s); use only: {', '.join(sorted(FIELDS))}.")
    action = raw.get("action", "create")
    if action not in ACTIONS:
        raise ProposalError("action must be create or repair.")
    repairs = raw.get("repairs")
    if action == "repair" and not isinstance(repairs, str):
        raise ProposalError("A repair names the automation it repairs in repairs (an id from context).")
    if action == "create" and repairs is not None:
        raise ProposalError("repairs is only for action repair.")
    if not isinstance(raw.get("workflow_id"), str) or not raw["workflow_id"]:
        raise ProposalError("workflow_id is required: the id of one reviewed workflow (from find_workflows).")
    steps = raw.get("steps")
    if (not isinstance(steps, list) or not steps or len(steps) > STEPS_MAX or len(set(steps)) != len(steps)
            or not all(isinstance(n, int) and not isinstance(n, bool) for n in steps)):
        raise ProposalError(f"steps must list the step numbers it covers (1 to {STEPS_MAX} distinct whole numbers).")
    keeps = raw.get("owner_keeps")
    if not isinstance(keeps, list) or not keeps or len(keeps) > OWNER_KEEPS_MAX or not all(isinstance(k, str) and k.strip() for k in keeps):
        raise ProposalError(f"owner_keeps must list 1 to {OWNER_KEEPS_MAX} things that stay with the owner (approvals, payments, "
                            "anything sent to another person).")
    keeps = [" ".join(k.split()) for k in keeps]
    if any(len(k) > OWNER_KEEPS_CHARS for k in keeps):
        raise ProposalError(f"each owner_keeps item may be at most {OWNER_KEEPS_CHARS} characters.")
    confidence = raw.get("confidence", "medium")
    if confidence not in CONFIDENCE:
        raise ProposalError("confidence must be high, medium or low.")
    return {"action": action, "repairs": repairs if action == "repair" else None, "workflow_id": raw["workflow_id"],
            "steps": sorted(steps), **{k: _text(raw, k) for k in TEXT}, "owner_keeps": keeps,
            "schedule": check_schedule(raw.get("schedule")), "tools": check_tools(raw.get("tools"), allowed_tools),
            "prompt": check_prompt(raw.get("prompt")), "confidence": confidence}


def check_against(p: dict, w: dict | None, rec: dict | None, automations: list[dict]) -> None:
    """The checks that need the catalog and the existing automations. Raises ProposalError."""
    problem = why_not(w, rec)
    if problem:
        raise ProposalError(problem)
    n = len(w.get("stages") or [])
    bad = [s for s in p["steps"] if not 1 <= s <= n]
    if bad:
        raise ProposalError(f"steps must be numbers from 1 to {n} (that workflow has {n} steps); {len(bad)} are not.")
    if all(not stage_refs(w["stages"][s - 1]) for s in p["steps"]):
        raise ProposalError("None of those steps has verified evidence left; choose steps that do.")
    if p["action"] == "repair":
        target = next((a for a in automations if a["id"] == p["repairs"]), None)
        if target is None:
            raise ProposalError("repairs is not the id of an existing automation (see context).")
        if target["workflow_id"] != p["workflow_id"]:
            raise ProposalError("A repair keeps the workflow of the automation it repairs.")
        if target["health"] not in ("failing", "empty"):
            raise ProposalError("That automation's results have not been failing or empty; there is nothing to repair.")
        return
    for a in automations:
        if a["workflow_id"] == p["workflow_id"] and set(a["steps"]) & set(p["steps"]):
            if a["health"] in ("failing", "empty"):
                raise ProposalError("An automation already covers some of those steps and has been failing or empty: propose a "
                                    "repair of it instead (action repair, repairs: its id).")
            raise ProposalError("An automation already covers some of those steps and works; propose something else, or nothing.")


def grant_for(template: Grant, w: dict, steps: list[int]) -> Grant:
    """An automation's scope: the finder's own grant (so never wider than what designed it), narrowed to the apps of
    the steps it covers and to the last 7 days, under the purpose `automation`."""
    apps: set[str] = set()
    for s in steps:
        apps |= {a.lower() for a in w["stages"][s - 1].get("apps") or [] if isinstance(a, str)}
    allowed = frozenset(a for a in (template.allow_apps or ()) if a.lower() in apps) if template.allow_apps is not None else frozenset(apps)
    if not allowed:
        raise ProposalError("The steps it covers use no app inside the finder's own access, so the automation could read nothing.")
    return replace(template, purpose="automation", allow_apps=allowed,
                   max_lookback_hours=min(template.max_lookback_hours, AUTOMATION_LOOKBACK_H))


def overlaps(a_from: str | None, a_to: str | None, start: datetime, end: datetime) -> bool:
    from ..capture import parse_ts

    lo, hi = parse_ts(a_from) if a_from else None, parse_ts(a_to) if a_to else None
    return lo is not None and hi is not None and lo <= end and hi >= start
