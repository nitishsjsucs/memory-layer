"""The workflow catalog: what the agents have published, what the owner corrected, and the agents' shared workspace.

One JSON file (~/.memorylayer/workflows/catalog.json, mode 0600) with a backup of the previous version, written
atomically under one lock. Identity and the owner's words are preserved:
- a workflow keeps its id; an agent may update it only by naming that id (same job: same trigger and outcome);
- fields the owner edited are never overwritten by an agent; corrections and answers stay attached;
- a workflow missing from a later cycle is never deleted (the owner can archive it);
- the last 10 versions of each workflow are kept, and the owner can restore one.
Forgetting a time range removes every citation, quote and timing boundary from that range, here and in open drafts.
"""

from __future__ import annotations

import copy
import json
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from ..db import iso
from . import workspace as wsm
from .evidence import EvidenceError, OUTPUT_CONTRACT, Resolver, cited_refs, normalize_workflow, parse_ts

SCHEMA = 1
MAX_BYTES = 32 * 1024 * 1024
MAX_VERSIONS = 10
TEXT_FIELDS = ("title", "description", "trigger", "outcome")
REVIEW_STATUSES = ("unreviewed", "needs_edits", "reviewed")
ANSWERS_HEADER = "\n\nWorkflow answers (user supplied):\n"


class CatalogError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _empty() -> dict:
    return {"schemaVersion": SCHEMA, "revision": 0, "checkedThrough": None, "analyzedAt": None, "workflows": [],
            "changes": {"created": 0, "updated": 0}, "versions": {}, "agentWorkspace": wsm.empty()}


def agent_view(w: dict) -> dict:
    """A saved workflow as the agents read it: their claims and source addresses, never the stored source text."""
    refs = lambda ev: [{k: e.get(k) for k in ("timestamp", "app", "source", "speaker") if e.get(k)} for e in ev or []]  # noqa: E731
    return {
        "id": w["id"], "title": w.get("title"), "description": w.get("description"), "trigger": w.get("trigger"), "outcome": w.get("outcome"),
        "userEdits": w.get("userEdits") or {}, "userCorrection": w.get("userCorrection"), "lastReviewedAt": w.get("lastReviewedAt"),
        "needsWorkflowReview": bool(w.get("needsWorkflowReview")), "archived": bool(w.get("archived")),
        "confidence": w.get("confidence"), "people": w.get("people"), "teams": w.get("teams"), "handoffs": w.get("handoffs"),
        "variations": w.get("variations"), "bottlenecks": w.get("bottlenecks"),
        "captureSequence": [{k: e.get(k) for k in ("timestamp", "app")} for e in w.get("captureSequence") or []],
        "timingRuns": _timing_runs(w.get("timing")), "limitations": w.get("limitations"), "openQuestions": w.get("openQuestions"),
        "quality": w.get("quality"), "apps": w.get("apps"), "evidence": refs(w.get("evidence")),
        "stages": [{"name": s.get("name"), "description": s.get("description"), "timingRuns": _timing_runs(s.get("timing")),
                    "apps": s.get("apps"), "confidence": s.get("confidence"), "userEdited": bool(s.get("userEdited")),
                    "procedure": [{k: p.get(k) for k in ("kind", "text", "quote", "timestamp", "app")} for p in s.get("procedure") or []],
                    "evidence": refs(s.get("evidence")), "openQuestions": s.get("openQuestions")} for s in w.get("stages") or []],
    }


def _timing_runs(t: dict | None) -> list:
    return [{"start": {k: r["start"].get(k) for k in ("timestamp", "app", "quote")},
             "end": {k: r["end"].get(k) for k in ("timestamp", "app", "quote")}, "summary": r.get("summary")}
            for r in (t or {}).get("runs") or []]


def workflow_index(w: dict) -> dict:
    """Small routing context for the agents, never a substitute for reading the workflow and its sources."""
    stages = w.get("stages") or []
    dates = sorted(e["timestamp"] for e in [*(w.get("evidence") or []), *(e for s in stages for e in s.get("evidence") or [])]
                   if parse_ts(e.get("timestamp")))
    return {"id": w["id"], "title": w.get("title"), "trigger": w.get("trigger"), "outcome": w.get("outcome"),
            "userCorrection": w.get("userCorrection"), "needsWorkflowReview": bool(w.get("needsWorkflowReview")),
            "quality": w.get("quality"), "openQuestions": w.get("openQuestions"), "lastReviewedAt": w.get("lastReviewedAt"),
            "userEdits": w.get("userEdits") or {}, "archived": bool(w.get("archived")),
            "evidenceCoverage": {"stageCount": len(stages), "stagesWithProcedure": sum(1 for s in stages if s.get("procedure"))},
            "timing": {"runCount": len(((w.get("timing") or {}).get("runs")) or [])},
            "sourceRange": {"first": dates[0], "last": dates[-1]} if dates else None}


class WorkflowCatalog:
    def __init__(self, directory: Path, clock: Callable[[], datetime]):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "catalog.json"
        self.backup = self.dir / "catalog.backup.json"
        self.stars_path = self.dir / "stars.json"
        self.profile_path = self.dir / "profile.json"
        self.clock = clock
        self.lock = threading.RLock()
        self.listeners: list[Callable[[str, dict], None]] = []

    # ------------------------------------------------------------------ storage
    def read(self) -> dict:
        with self.lock:
            if not self.path.exists():
                return _empty()
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for k, v in _empty().items():
                data.setdefault(k, v)
            return data

    def _write(self, previous: dict, nxt: dict) -> None:
        body = json.dumps(nxt, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_BYTES:
            raise CatalogError("Workflow catalog exceeds the local storage limit. No changes were saved.", 413)
        for path, data in ((self.backup, json.dumps(previous, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), (self.path, body)):
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.chmod(0o600)
            tmp.replace(path)

    def _emit(self, event: str, detail: dict) -> None:
        for f in list(self.listeners):
            try:
                f(event, detail)
            except Exception:
                pass

    def reset(self) -> None:
        with self.lock:
            for p in (self.path, self.backup, self.stars_path):
                p.unlink(missing_ok=True)

    # ------------------------------------------------------------------ the agents' workspace
    def workspace(self) -> dict:
        return wsm.state(self.read())

    def agent_state(self, task: str) -> dict:
        cat = self.read()
        ws = wsm.state(cat)
        now = self.clock()
        return {"ready": wsm.ready(ws, task, now), "canFinish": wsm.can_finish(ws), "workspace": ws, "catalogRevision": cat["revision"],
                "receiptRevision": ((ws.get("receipts") or {}).get(task) or {}).get("revision", 0)}

    def context(self, task: str, draft_id: str | None = None, workflow_id: str | None = None) -> dict:
        cat = self.read()
        ws = wsm.state(cat)
        now = self.clock()
        cycle = ws.get("cycle")
        history_start = iso(now - timedelta(days=90))
        contract = {"outputContract": OUTPUT_CONTRACT,
                    "publicationShape": "Publish one workflow object matching outputContract. Do not wrap it in a catalog or workflows array."}
        if draft_id:
            d = (ws.get("drafts") or {}).get(draft_id)
            if d is None:
                raise CatalogError(self._missing_draft(ws, task, draft_id), 404)
            return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycle": cycle, "draft": d,
                    "evidenceStatus": "These are an agent's proposed quotations, not original memory results. Independently read the "
                                      "sources with the memory tools before publishing.", **contract}
        if workflow_id:
            w = next((w for w in cat["workflows"] if w["id"] == workflow_id), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycle": cycle, "historyStart": history_start,
                    "workflow": agent_view(w), **contract}
        return {
            "task": task, "ready": wsm.ready(ws, task, now), "canFinish": wsm.can_finish(ws), "revision": wsm.revision(ws),
            "catalogRevision": cat["revision"], "historyStart": history_start, "checkedThrough": cat.get("checkedThrough"),
            "cycle": cycle and {k: cycle.get(k) for k in ("id", "status", "start", "end", "finished", "changes", "checkpoints")},
            "drafts": [{"id": d["id"], "status": d["status"], "assignee": d.get("assignee"), "version": d.get("version"),
                        "title": (d.get("payload") or {}).get("title") or (d.get("payload") or {}).get("name"),
                        "question": (d.get("history") or [{}])[-1].get("note"),
                        "lastRejectedPublication": ((d.get("rejections") or [None])[-1] or {}).get("reason")}
                       for d in (ws.get("drafts") or {}).values()],
            "workflows": [workflow_index(w) for w in cat["workflows"]],
            "researchNotes": ws.get("researchNotes") or {},
            "profile": self.profile(),
            "observedAt": iso(now),
            "next": 'Read a draft with {"action":"context","draft_id":"exact-id"}, or a saved workflow with {"action":"context",'
                    '"workflow_id":"exact-id"}. These return the full record and outputContract. Do not reconstruct unseen payloads from this index.',
        }

    @staticmethod
    def _missing_draft(ws: dict, task: str, draft_id) -> str:
        mine = [{"id": d["id"], "title": (d.get("payload") or {}).get("title")} for d in (ws.get("drafts") or {}).values()
                if d.get("status") == "open" and d.get("assignee") == task]
        return (f"Draft {json.dumps(draft_id)} not found. Copy an exact id from these open drafts assigned to you; do not guess or modify "
                f"identifiers: {json.dumps(mine)}. No changes were saved.")

    def remaining(self, task: str) -> dict:
        cat = self.read()
        ws = wsm.state(cat)
        return {"revision": wsm.revision(ws), "catalogRevision": cat["revision"], "cycleStatus": (ws.get("cycle") or {}).get("status"),
                "canFinish": wsm.can_finish(ws),
                "openDrafts": [{"id": d["id"], "assignee": d.get("assignee"), "title": (d.get("payload") or {}).get("title")}
                               for d in (ws.get("drafts") or {}).values() if d.get("status") == "open"]}

    def start(self, task: str) -> dict:
        if task != wsm.DISCOVER:
            raise CatalogError("Only Discover starts or resumes a cycle.", 403)
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            ws = wsm.state(cat)
            wsm.start(ws, cat, self.clock())
            cat["agentWorkspace"] = ws
            self._write(prev, cat)
        self._emit("workspace", {"task": task, "action": "start"})
        return {"revision": wsm.revision(ws), "cycle": ws["cycle"], "saved": True}

    def pause(self) -> bool:
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            ws = wsm.state(cat)
            changed = wsm.pause(ws, self.clock())
            if changed:
                cat["agentWorkspace"] = ws
                self._write(prev, cat)
        return changed

    def apply(self, task: str, change: wsm.Change) -> dict:
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            ws = wsm.state(cat)
            if change.draft_id and change.action in ("handoff", "reject") and change.draft_id not in (ws.get("drafts") or {}):
                raise CatalogError(self._missing_draft(ws, task, change.draft_id), 404)
            try:
                out = wsm.apply(ws, task, change, self.clock())
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409 if "revision" in str(e).lower() else 400) from e
            cat["agentWorkspace"] = ws
            self._write(prev, cat)
        self._emit("workspace", {"task": task, "action": change.action, "draft_id": out.get("draft_id")})
        return out

    def publish(self, draft_id: str, expected_revision: int, catalog_revision: int, note: str, resolver: Resolver,
                payload: dict | None = None) -> dict:
        """Review publishes one draft: verify every citation, keep the reviewed procedure intact, save atomically."""
        if not (note or "").strip():
            raise CatalogError("Explain the review decision.")
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            ws = wsm.state(cat)
            try:
                wsm.check_publish(ws, expected_revision, draft_id)
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409) from e
            d = ws["drafts"][draft_id]
            if d.get("status") == "published":
                return d["receipt"]
            if cat["revision"] != catalog_revision:
                raise CatalogError("Catalog changed. Read context again.", 409)
            try:
                body = wsm.publication_payload(ws, draft_id, payload)
                normalized = normalize_workflow(body, resolver)
                wsm.validate_publication(body, normalized)
                through = ws["cycle"]["end"]
                nxt = reconcile(cat, [normalized], through, by="review", now=self.clock())
            except (EvidenceError, wsm.WorkspaceError, CatalogError) as e:
                wsm.record_rejected_publication(ws, draft_id, str(e), self.clock())
                cat["agentWorkspace"] = ws
                self._write(prev, cat)
                raise CatalogError(str(e), 422) from e
            wid = nxt.pop("_ids")[0]
            receipt = {"revision": nxt["revision"], "changes": nxt["changes"], "checkedThrough": nxt["checkedThrough"], "workflowId": wid,
                       "verifiedReferences": resolver.reads}
            d["history"].append({"agent": wsm.REVIEW, "note": note, "revision": wsm.revision(ws) + 1, "to": None, "at": iso(self.clock())})
            wsm.published(ws, draft_id, body, receipt, self.clock())
            nxt["agentWorkspace"] = ws
            self._write(prev, nxt)
        self._emit("published", {"workflow_id": wid, "changes": receipt["changes"]})
        return receipt

    def finish_review(self, expected_revision: int, catalog_revision: int, note: str) -> dict:
        if not (note or "").strip():
            raise CatalogError("Explain the review decision.")
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            ws = wsm.state(cat)
            try:
                wsm.check_publish(ws, expected_revision, None)
            except wsm.WorkspaceError as e:
                raise CatalogError(str(e), 409) from e
            if cat["revision"] != catalog_revision:
                raise CatalogError("Catalog changed. Read context again.", 409)
            through = ws["cycle"]["end"]
            nxt = reconcile(cat, [], through, by="review", now=self.clock())
            nxt.pop("_ids")
            ws["cycle"].setdefault("notes", {})[wsm.REVIEW] = note
            receipt = {"revision": nxt["revision"], "changes": ws["cycle"].get("changes"), "checkedThrough": through}
            wsm.published(ws, None, None, receipt, self.clock())
            nxt["agentWorkspace"] = ws
            self._write(prev, nxt)
        self._emit("finished", receipt)
        return receipt

    # ------------------------------------------------------------------ the owner
    def workflows(self) -> list[dict]:
        return self.read()["workflows"]

    def get(self, wid: str) -> dict | None:
        return next((w for w in self.workflows() if w["id"] == wid), None)

    def versions(self, wid: str) -> list[dict]:
        return list(reversed(self.read()["versions"].get(wid) or []))

    def edit(self, wid: str, body: dict) -> dict:
        """The owner edits a workflow. Edited fields are theirs: agents never overwrite them."""
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            w = next((w for w in cat["workflows"] if w["id"] == wid), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            if body.get("expected_revision") != w.get("revision"):
                raise CatalogError("This workflow changed. Reload it before editing.", 409)
            before = copy.deepcopy(w)
            now = self.clock()
            if body.get("restore_revision") is not None:
                snap = next((v for v in cat["versions"].get(wid) or [] if v["revision"] == body["restore_revision"]), None)
                if snap is None:
                    raise CatalogError("That version is no longer kept.", 404)
                restored = copy.deepcopy(snap["workflow"])
                for k in ("id", "createdAt", "userCorrection"):
                    restored[k] = w.get(k)
                w.clear()
                w.update(restored)
                w["restoredFrom"] = body["restore_revision"]
            edits = dict(w.get("userEdits") or {})
            for f in TEXT_FIELDS:
                if f in body and isinstance(body[f], str):
                    v = body[f].strip()[:8000]
                    if not v and f == "title":
                        raise CatalogError("A workflow needs a title.")
                    if v != (w.get(f) or ""):
                        w[f] = v
                        edits[f] = True
            if isinstance(body.get("stages"), list):
                self._edit_stages(w, body["stages"], edits)
            if "archived" in body:
                w["archived"] = bool(body["archived"])
            if body.get("review_status") in REVIEW_STATUSES:
                w["reviewStatus"] = body["review_status"]
            if isinstance(body.get("review_note"), str):
                w["reviewNote"] = body["review_note"].strip()[:4000]
            if w == before:
                return w
            w["userEdits"] = edits
            w["userEditedAt"] = iso(now)
            _push_version(cat, before, "owner", now)
            w["revision"] = int(before.get("revision") or 0) + 1
            cat["revision"] += 1
            self._write(prev, cat)
        self._emit("edited", {"workflow_id": wid})
        return w

    @staticmethod
    def _edit_stages(w: dict, stages: list, edits: dict) -> None:
        old = w.get("stages") or []
        if len(stages) > 100:
            raise CatalogError("At most 100 steps.")
        new, structural = [], len(stages) != len(old)
        for i, s in enumerate(stages):
            if not isinstance(s, dict) or not str(s.get("name") or "").strip():
                raise CatalogError(f"Step {i + 1} needs a name.")
            src = s.get("source_index")
            base = copy.deepcopy(old[src]) if isinstance(src, int) and 0 <= src < len(old) else {
                "timing": None, "procedure": [], "openQuestions": [], "apps": [], "confidence": 0, "observedOccurrences": 0,
                "observedDays": 0, "evidence": []}
            structural = structural or src != i
            base["name"] = str(s["name"]).strip()[:200]
            base["description"] = str(s.get("description") or "").strip()[:8000]
            if isinstance(s.get("procedure"), list):
                old_proc = base.get("procedure") or []
                proc = []
                if len(s["procedure"]) > 100:
                    raise CatalogError("At most 100 details per step.")
                for j, b in enumerate(s["procedure"]):
                    if not isinstance(b, dict) or b.get("kind") not in ("action", "input", "output", "decision", "check"):
                        raise CatalogError("Each detail needs a kind: action, input, output, decision or check.")
                    text = str(b.get("text") or "").strip()[:8000]
                    if not text:
                        continue
                    k = b.get("source_index")
                    item = copy.deepcopy(old_proc[k]) if isinstance(k, int) and 0 <= k < len(old_proc) else {}
                    structural = structural or k != j
                    if item.get("text") != text or item.get("kind") != b["kind"]:
                        item["userEdited"] = True
                    item.update(kind=b["kind"], text=text)
                    proc.append(item)
                base["procedure"] = proc
            base["userEdited"] = True
            new.append(base)
        renamed = {o.get("name"): n["name"] for o, n in zip([old[s["source_index"]] if isinstance(s.get("source_index"), int)
                                                              and 0 <= s["source_index"] < len(old) else {} for s in stages], new)}
        w["bottlenecks"] = [{**b, "stage": renamed[b["stage"]]} for b in w.get("bottlenecks") or [] if b.get("stage") in renamed]
        w["stages"] = new
        edits["stages"] = True
        if structural:  # the evidence no longer describes this structure: claims drop back to a candidate
            w["evidenceStatus"] = "candidate"
            w["timing"] = None
            w["captureSequence"] = []

    def correct(self, wid: str, correction: str | None = None, answers: list | None = None) -> dict:
        """Free-text correction and answers to open questions. Maintain investigates them in the next cycle."""
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            w = next((w for w in cat["workflows"] if w["id"] == wid), None)
            if w is None:
                raise CatalogError("Workflow not found", 404)
            text = (correction if correction is not None else (w.get("userCorrection") or "").split(ANSWERS_HEADER)[0]) or ""
            if len(text) > 4000:
                raise CatalogError("Keep the correction within 4000 characters.")
            prior_answers = []
            if ANSWERS_HEADER in (w.get("userCorrection") or ""):
                try:
                    prior_answers = json.loads(w["userCorrection"].split(ANSWERS_HEADER, 1)[1])
                except ValueError:
                    prior_answers = []
            if answers is not None:
                clean = [{"question": str(a.get("question", ""))[:600], "answer": str(a.get("answer", ""))[:2000]}
                         for a in answers if isinstance(a, dict) and str(a.get("answer", "")).strip()]
                by_q = {a["question"]: a for a in prior_answers}
                by_q.update({a["question"]: a for a in clean})
                prior_answers = list(by_q.values())
            value = text.strip() + (ANSWERS_HEADER + json.dumps(prior_answers, ensure_ascii=False) if prior_answers else "")
            w["userCorrection"] = value.strip() or None
            w["needsWorkflowReview"] = bool(w["userCorrection"])
            w["correctedAt"] = iso(self.clock())
            ws = wsm.state(cat)
            if (ws.get("cycle") or {}).get("status") == "running":
                (ws["cycle"].setdefault("finished", {})).pop(wsm.MAINTAIN, None)  # re-open maintenance for this cycle
                ws["revision"] = wsm.revision(ws) + 1
                cat["agentWorkspace"] = ws
            cat["revision"] += 1
            self._write(prev, cat)
        self._emit("corrected", {"workflow_id": wid})
        return w

    # ------------------------------------------------------------------ forget, stars, profile
    def forget(self, start: datetime, end: datetime) -> dict:
        """Remove every citation inside [start, end]: evidence, quotes, timing runs, sequences; drafts citing it; agent notes.

        Returns counts plus `ids`, the workflows that changed, so the caller can drop skill drafts and guides built from them."""
        def inside(ts) -> bool:
            t = parse_ts(ts)
            return t is not None and start <= t <= end

        touched: list[str] = []
        with self.lock:
            cat = self.read()
            prev = copy.deepcopy(cat)
            for w in cat["workflows"]:
                if not _strip(w, inside):
                    continue
                touched.append(w["id"])
                note = f"Some evidence was deleted by you on {iso(self.clock())[:10]}."
                if note not in (w.get("limitations") or []):
                    w.setdefault("limitations", []).append(note)
                if any(not s.get("procedure") for s in w.get("stages") or []):
                    w["evidenceStatus"] = "candidate"
            for snaps in cat["versions"].values():
                for v in snaps:
                    _strip(v["workflow"], inside)
            ws = wsm.state(cat)
            dropped = 0
            for d in (ws.get("drafts") or {}).values():
                if not _mentions(d.get("payload"), inside):
                    continue
                if d.get("status") == "open":  # an open draft cannot continue without its evidence
                    d["status"], d["decision"] = "rejected", "Evidence in this draft was deleted by the owner."
                d["payload"] = {}  # finished drafts keep their receipt, never the deleted sources
                for h in d.get("history") or []:
                    h["note"] = "(removed with the deleted evidence)"
                dropped += 1
            # The agents' free-text notes carry no citations to check, so drop every note that could cover the range.
            notes = ws.get("researchNotes") or {}
            for task in [t for t, n in notes.items() if (parse_ts(n.get("through")) or end) >= start]:
                del notes[task]
                dropped += 1
            c = ws.get("cycle") or {}
            if c.get("notes") and (parse_ts(c.get("end")) or end) >= start:
                c["notes"] = {}
                dropped += 1
            stars = [x for x in self.stars() if not (inside(x.get("start")) or inside(x.get("end")))]
            if touched or dropped:
                ws["revision"] = wsm.revision(ws) + 1
                cat["agentWorkspace"] = ws
                cat["revision"] += 1
                self._write(prev, cat)
            if len(stars) != len(self.stars()):
                self._save_stars(stars)
            if self.path.exists():  # never leave the forgotten range in the backup copy
                self.backup.write_bytes(self.path.read_bytes())
                self.backup.chmod(0o600)
        return {"workflows": len(touched), "drafts": dropped, "ids": touched}

    def stars(self) -> list[dict]:
        if not self.stars_path.exists():
            return []
        return json.loads(self.stars_path.read_text(encoding="utf-8"))

    def star(self, start: datetime, end: datetime, note: str | None = None) -> dict:
        now = self.clock()
        if end <= start:
            raise CatalogError("A starred session must end after it starts.")
        if end - start > timedelta(hours=24):
            raise CatalogError("A starred session is at most 24 hours.")
        if start > now:
            raise CatalogError("A starred session starts in the past.")
        s = {"id": str(uuid.uuid4()), "start": iso(start), "end": iso(end), "note": (note or "").strip()[:400] or None, "createdAt": iso(now)}
        with self.lock:
            self._save_stars(self.stars() + [s])
        return s

    def _save_stars(self, stars: list[dict]) -> None:
        self.stars_path.write_text(json.dumps(stars, indent=1), encoding="utf-8")
        self.stars_path.chmod(0o600)

    def unstar(self, sid: str) -> bool:
        with self.lock:
            stars = self.stars()
            keep = [s for s in stars if s["id"] != sid]
            self._save_stars(keep)
        return len(keep) != len(stars)

    def profile(self) -> dict:
        if not self.profile_path.exists():
            return {}
        return json.loads(self.profile_path.read_text(encoding="utf-8"))

    def set_profile(self, about: str) -> dict:
        p = {"about": (about or "").strip()[:4000], "updatedAt": iso(self.clock())}
        self.profile_path.write_text(json.dumps(p, indent=1), encoding="utf-8")
        self.profile_path.chmod(0o600)
        return p


def _push_version(cat: dict, w: dict, by: str, now: datetime) -> None:
    snaps = cat["versions"].setdefault(w["id"], [])
    snaps.append({"revision": w.get("revision", 0), "savedAt": iso(now), "by": w.get("lastChangedBy") or by, "workflow": copy.deepcopy(w)})
    del snaps[:-MAX_VERSIONS]


def reconcile(previous: dict, updates: list[dict], through: str, *, by: str, now: datetime) -> dict:
    """Merge published workflows into the catalog. An id must name an existing workflow; no id means a new one.
    Absence from an update never removes a workflow. The owner's corrections and edited fields are kept."""
    cat = copy.deepcopy(previous)
    current = cat["workflows"]
    seen, created, updated, ids = set(), 0, 0, []
    for w in updates:
        w = copy.deepcopy(w)
        wid = w.get("id")
        if wid:
            if wid in seen:
                raise CatalogError("A workflow can only be updated once per commit.")
            seen.add(wid)
            prior = next((p for p in current if p["id"] == wid), None)
            if prior is None:
                raise CatalogError("Unknown workflow ID. Read the current catalog before updating, or use id null for a new job.")
            _push_version(cat, prior, "agent", now)
            edits = prior.get("userEdits") or {}
            for f in TEXT_FIELDS:
                if edits.get(f):
                    w[f] = prior.get(f)
            if edits.get("stages"):
                w["stages"] = prior.get("stages")
            for k in ("userCorrection", "userEdits", "userEditedAt", "reviewStatus", "reviewNote", "archived", "createdAt", "correctedAt"):
                if k in prior:
                    w[k] = prior[k]
            w["revision"] = int(prior.get("revision") or 0) + 1
            w["needsWorkflowReview"] = False
            w["lastReviewedAt"] = through
            w["lastChangedBy"] = by
            w["catalogStatus"] = "current"
            current[current.index(prior)] = w
            updated += 1
        else:
            w["id"] = f"wf-{uuid.uuid4()}"
            w["revision"] = 1
            w["createdAt"] = through
            w["lastReviewedAt"] = through
            w["lastChangedBy"] = by
            w["catalogStatus"] = "current"
            w["reviewStatus"] = "unreviewed"
            current.append(w)
            created += 1
        ids.append(w["id"])
    for i, w in enumerate(current):
        w["rank"] = i + 1
    cat["revision"] = int(cat.get("revision") or 0) + 1
    cat["checkedThrough"] = through
    cat["analyzedAt"] = iso(now)
    cat["changes"] = {"created": created, "updated": updated}
    cat["_ids"] = ids
    return cat


def _strip(w: dict, inside: Callable[[str], bool]) -> bool:
    """Drop citations inside a forgotten range from one workflow record. True when something was removed."""
    changed = False

    def keep(items, ts_of):
        nonlocal changed
        out = [x for x in items or [] if not inside(ts_of(x))]
        changed = changed or len(out) != len(items or [])
        return out

    def timing(t):
        nonlocal changed
        if not t:
            return t
        runs = [r for r in t.get("runs") or [] if not (inside(r["start"]["timestamp"]) or inside(r["end"]["timestamp"]))]
        if len(runs) == len(t.get("runs") or []):
            return t
        changed = True
        if not runs:
            return None
        mins = [(parse_ts(r["end"]["timestamp"]) - parse_ts(r["start"]["timestamp"])).total_seconds() / 60 for r in runs]
        return {**t, "sampleCount": len(runs), "averageMinutes": round(sum(mins) / len(mins), 1), "minMinutes": round(min(mins), 1),
                "maxMinutes": round(max(mins), 1), "runs": runs}

    w["evidence"] = keep(w.get("evidence"), lambda e: e.get("timestamp"))
    seq = keep(w.get("captureSequence"), lambda e: e.get("timestamp"))
    w["captureSequence"] = seq if len(seq) == len(w.get("captureSequence") or []) else []
    w["bottlenecks"] = keep(w.get("bottlenecks"), lambda b: (b.get("evidence") or {}).get("timestamp"))
    w["timing"] = timing(w.get("timing"))
    for s in w.get("stages") or []:
        s["evidence"] = keep(s.get("evidence"), lambda e: e.get("timestamp"))
        s["procedure"] = keep(s.get("procedure"), lambda p: p.get("timestamp"))
        s["timing"] = timing(s.get("timing"))
    return changed


def _mentions(value, inside: Callable[[str], bool]) -> bool:
    if isinstance(value, dict):
        return any(_mentions(v, inside) for v in value.values())
    if isinstance(value, list):
        return any(_mentions(v, inside) for v in value)
    return isinstance(value, str) and len(value) >= 19 and value[4] == "-" and inside(value)


def all_refs(cat: dict) -> set[str]:
    return set().union(*(cited_refs(w) for w in cat["workflows"])) if cat["workflows"] else set()
