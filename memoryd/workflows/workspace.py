"""The workflow agents' shared workspace: durable drafts, handoffs, checkpoints and the discovery cycle.

Interpretation and research strategy belong to the agents' prompts (agents.py). This state machine only says who
may change what, and when a cycle is complete. It is stored inside the catalog file, so a publication and its
receipt are saved in one atomic write.

Four agents share it:
  discover  reconnaissance over the cycle's interval; proposes drafts
  deepen    recovers the procedure for drafts assigned to it; hands complete payloads to review
  review    independently checks the sources, publishes or rejects; its finish closes the cycle
  maintain  keeps the saved catalog accurate; proposes corrections as drafts for review

A cycle covers [start, end]: from two hours before the catalog's checked-through time (or 7 days back, never more
than 90) to the moment it started. Review's finish moves checked-through to the cycle's end.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from ..db import iso

TASKS = ("discover", "deepen", "review", "maintain")
DISCOVER, DEEPEN, REVIEW, MAINTAIN = TASKS
NOTE_CHARS = 8000
MAX_DRAFTS = 200
MAX_HISTORY = 30
PAUSE_RESUMES_AFTER = timedelta(hours=24)
RESCAN_AFTER = timedelta(hours=1)


class WorkspaceError(ValueError):
    pass


def _parse(s) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_task(task: str) -> bool:
    return task in TASKS


def empty() -> dict:
    return {"revision": 0, "cycle": None, "drafts": {}, "receipts": {}}


def state(catalog: dict) -> dict:
    ws = catalog.get("agentWorkspace")
    return ws if isinstance(ws, dict) else empty()


def revision(ws: dict) -> int:
    return int(ws.get("revision") or 0)


def _cycle(ws: dict) -> dict:
    return ws.get("cycle") or {}


def assigned(ws: dict, task: str) -> bool:
    return any(d.get("status") == "open" and d.get("assignee") == task for d in (ws.get("drafts") or {}).values())


def can_finish(ws: dict) -> bool:
    c = _cycle(ws)
    return (bool(c) and c.get("status") == "running" and (c.get("finished") or {}).get(DISCOVER) is True
            and (c.get("finished") or {}).get(MAINTAIN) is True and not any(assigned(ws, t) for t in TASKS))


def ready(ws: dict, task: str, now: datetime) -> bool:
    """Whether this agent has work now. A finished or stopped cycle only lets discovery start a new one later."""
    if not is_task(task):
        return False
    c = _cycle(ws)
    if not c:
        return task == DISCOVER
    if c.get("status") == "paused":
        at = _parse(c.get("pausedAt"))
        return task == DISCOVER and at is not None and now - at >= PAUSE_RESUMES_AFTER
    if c.get("status") == "complete":
        end = _parse(c.get("end"))
        return task == DISCOVER and end is not None and now - end >= RESCAN_AFTER
    if assigned(ws, task):
        return True
    if task in (DISCOVER, MAINTAIN):
        return (c.get("finished") or {}).get(task) is not True
    if task == REVIEW:
        return can_finish(ws)
    return False


@dataclass
class Change:
    action: str
    expected_revision: int = -1
    draft_id: str | None = None
    assignee: str | None = None
    payload: dict | None = None
    note: str = ""
    extra: dict = field(default_factory=dict)


def pause(ws: dict, now: datetime) -> bool:
    """Persist a stop before the runners are cancelled, so late writes cannot advance the cycle. Drafts stay."""
    c = _cycle(ws)
    if c.get("status") == "running":
        c["status"] = "paused"
        c["pausedAt"] = iso(now)
        ws["revision"] = revision(ws) + 1
        return True
    return False


def start(ws: dict, catalog: dict, now: datetime) -> None:
    """Resume a stopped cycle, keep a running one, or open a new interval after the last checked-through time."""
    c = _cycle(ws)
    if c.get("status") == "paused":
        c["status"] = "running"
        c.pop("pausedAt", None)
        ws["revision"] = revision(ws) + 1
        return
    if c.get("status") == "running":
        return
    if c.get("status") == "complete":
        # Keep the last completed investigation per agent across cycles: research gaps and decisions, not evidence.
        notes = ws.setdefault("researchNotes", {})
        for task in TASKS:
            note = ((c.get("notes") or {}).get(task) or "").strip()
            if note:
                summary = note[:NOTE_CHARS]
                notes[task] = {"cycleId": c.get("id"), "from": c.get("start"), "through": c.get("end"), "note": summary,
                               "truncated": len(summary) < len(note)}  # from/through: what retention and Forget check
    checked = _parse(catalog.get("checkedThrough"))
    begin = (checked - timedelta(hours=2)) if checked else now - timedelta(days=7)
    begin = max(begin, now - timedelta(days=90))
    ws["cycle"] = {"id": str(uuid.uuid4()), "status": "running", "start": iso(begin), "end": iso(now), "startedAt": iso(now),
                   "finished": {}, "changes": {"created": 0, "updated": 0}}
    ws["drafts"] = {}  # completed drafts stay in the last catalog backup
    ws["revision"] = revision(ws) + 1


def apply(ws: dict, task: str, change: Change, now: datetime) -> dict:
    """checkpoint | propose | handoff | reject | finish. Raises WorkspaceError and leaves ws untouched on refusal."""
    if not is_task(task):
        raise WorkspaceError("Unknown workflow agent.")
    if revision(ws) != change.expected_revision:
        raise WorkspaceError("Workspace changed. Read context and retry against the current revision.")
    c = _cycle(ws)
    if c.get("status") != "running":
        raise WorkspaceError("Start or resume an update first.")
    if not (change.note or "").strip():
        raise WorkspaceError("Include the evidence decision or remaining question in note.")
    rev = revision(ws) + 1
    drafts = ws.setdefault("drafts", {})
    key = change.draft_id
    if change.action == "checkpoint":
        if change.draft_id or change.payload is not None or change.assignee:
            raise WorkspaceError("Checkpoint saves only a research note. Use propose or handoff to change a draft.")
        if len(change.note) > NOTE_CHARS:
            raise WorkspaceError("Keep the checkpoint within 8000 characters; save source references, remaining gaps and the next query, not raw captures.")
        c.setdefault("checkpoints", {})[task] = {"note": change.note, "savedAt": iso(now)}
    elif change.action in ("propose", "handoff"):
        if not (change.assignee and is_task(change.assignee)):
            raise WorkspaceError("Choose an existing workflow agent.")
        if key is None:
            key = str(uuid.uuid4())
        old = drafts.get(key)
        if change.action == "handoff" and old is None:
            raise WorkspaceError("Draft not found.")
        if old is not None and (old.get("status") != "open" or old.get("assignee") != task):
            raise WorkspaceError("Only the assigned agent can change an open draft.")
        if old is None and task not in (DISCOVER, MAINTAIN):
            raise WorkspaceError("Discover or Maintain creates new drafts; other agents refine assigned drafts.")
        if change.action == "handoff" and change.assignee == task and (change.payload is None or change.payload == old.get("payload")):
            raise WorkspaceError("This self-handoff does not edit the draft. Supply the changed workflow object in payload, or hand the draft "
                                 "to another agent with a question. note is commentary only; it never changes description, stages or "
                                 "procedure. No changes were saved.")
        payload = change.payload if change.payload is not None else (old or {}).get("payload")
        if not isinstance(payload, dict):
            raise WorkspaceError("A draft payload must be an object.")
        history = list((old or {}).get("history") or [])
        history.append({"agent": task, "note": change.note, "revision": rev, "to": change.assignee, "at": iso(now)})
        history = history[-MAX_HISTORY:]
        draft = {"id": key, "status": "open", "version": rev, "assignee": change.assignee, "payload": payload, "history": history}
        if old and "publicationRetry" in old:
            draft["publicationRetry"] = old["publicationRetry"]
        if old and old.get("rejections"):
            draft["rejections"] = old["rejections"]
        drafts[key] = draft
    elif change.action == "reject":
        if not key:
            raise WorkspaceError("draft_id is required.")
        d = drafts.get(key)
        if d is None:
            raise WorkspaceError("Draft not found.")
        if task != REVIEW or d.get("assignee") != task or d.get("status") != "open":
            raise WorkspaceError("Review must own this open draft to reject it.")
        if (d.get("publicationRetry") or {}).get("retryable") is True:
            raise WorkspaceError("Publication is waiting for source verification. Keep this draft open and retry publication, or hand it off "
                                 "for investigation. A temporary save failure is not evidence against the workflow.")
        d["status"] = "rejected"
        d["decision"] = change.note
        d.setdefault("history", []).append({"agent": task, "note": change.note, "revision": rev, "to": None, "at": iso(now)})
    elif change.action == "finish":
        if assigned(ws, task):
            raise WorkspaceError("Resolve or hand off your open drafts before finishing.")
        if task == REVIEW:
            raise WorkspaceError("Review finishes through the atomic catalog commit.")
        c.setdefault("finished", {})[task] = True
        c.setdefault("notes", {})[task] = change.note
        (c.get("checkpoints") or {}).pop(task, None)
    else:
        raise WorkspaceError("Unknown workspace action.")
    if len(drafts) > MAX_DRAFTS:
        raise WorkspaceError("Workspace is full. Finish the current drafts before proposing more.")
    ws["revision"] = rev
    receipt = {"revision": rev, "cycle": c.get("id"), "savedAt": iso(now), "action": change.action}
    if change.action != "checkpoint":
        receipt["note"] = change.note
    ws.setdefault("receipts", {})[task] = receipt
    return {"revision": rev, "draft_id": key, "saved": True}


def check_publish(ws: dict, rev: int, draft_id: str | None) -> None:
    """Checked before source verification and again under the catalog writer."""
    drafts = ws.get("drafts") or {}
    if draft_id and (drafts.get(draft_id) or {}).get("status") == "published":
        return  # a repeated request after a lost response gets the original receipt
    if revision(ws) != rev:
        raise WorkspaceError("Workspace changed. Read context before publishing.")
    if _cycle(ws).get("status") != "running":
        raise WorkspaceError("Start or resume an update first.")
    if draft_id:
        d = drafts.get(draft_id)
        if d is None:
            raise WorkspaceError("Draft not found.")
        if d.get("status") != "open" or d.get("assignee") != REVIEW:
            raise WorkspaceError("Review must own an open draft before publishing.")
    elif not can_finish(ws):
        raise WorkspaceError("Discovery, maintenance or draft review is still incomplete.")


def publication_payload(ws: dict, draft_id: str, proposed: dict | None) -> dict:
    d = (ws.get("drafts") or {}).get(draft_id) or {}
    if d.get("status") == "published" and proposed is not None and proposed != d.get("payload"):
        raise WorkspaceError("This draft was already published with a different payload. Propose a new correction instead of reusing its receipt.")
    payload = proposed if proposed is not None else d.get("payload")
    if not isinstance(payload, dict):
        raise WorkspaceError("Publication payload must be a workflow object matching outputContract.")
    return payload


def record_rejected_publication(ws: dict, draft_id: str, reason: str, now: datetime) -> None:
    """A definitive verification failure: keep the draft open with Review, and remember why (shown in the console)."""
    d = (ws.get("drafts") or {}).get(draft_id)
    if d is None:
        return
    d.setdefault("rejections", []).append({"reason": reason[:600], "at": iso(now)})
    d["rejections"] = d["rejections"][-10:]
    ws["revision"] = revision(ws) + 1


def published(ws: dict, draft_id: str | None, payload: dict | None, receipt: dict, now: datetime) -> None:
    if draft_id:
        d = ws["drafts"][draft_id]
        if payload is not None:
            d["payload"] = payload
        d["status"] = "published"
        d.pop("publicationRetry", None)
        d["receipt"] = receipt
        ch = _cycle(ws).setdefault("changes", {"created": 0, "updated": 0})
        for k in ("created", "updated"):
            ch[k] = int(ch.get(k) or 0) + int((receipt.get("changes") or {}).get(k) or 0)
    else:
        c = _cycle(ws)
        c["status"] = "complete"
        c["completedAt"] = iso(now)
    ws["revision"] = revision(ws) + 1
    ws.setdefault("receipts", {})[REVIEW] = {"revision": ws["revision"], "cycle": _cycle(ws).get("id"), "saved": True, "savedAt": iso(now),
                                             "action": "publish" if draft_id else "finish"}


def validate_publication(raw: dict, normalized: dict) -> None:
    """Publication must keep the reviewed procedure. Unsupported items are reported, never silently dropped."""
    stages = raw.get("stages") if isinstance(raw.get("stages"), list) else []
    verified = normalized.get("stages") or []
    if len(stages) != len(verified):
        raise WorkspaceError("Some stages could not be verified. Revise the draft before publishing.")
    for i, (before, after) in enumerate(zip(stages, verified), start=1):
        requested = len(before.get("procedure") or []) if isinstance(before, dict) else 0
        retained = len(after.get("procedure") or [])
        if requested != retained:
            raise WorkspaceError(f"Stage {i} retained {retained} of {requested} proposed procedure items. Check exact timestamp/app/quote "
                                 "references and the output contract, or explicitly revise unsupported claims. No workflow was saved.")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
