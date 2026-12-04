"""TeamService (`rt.team`): the one entry point the Control API, the console and agents use for team spaces.

What it keeps under `<home>/team/` (folder 0700, files 0600):
  identity.json   the member's private keys and self-signed card               (no memory content)
  spaces.json     joined spaces: folder path, pinned cards, the highest version seen of each item, withdrawals seen
                                                                                 (no memory content)
  shared.json     every item the owner shared: space, source ids, hash, size, and the timestamps and references of the
                  evidence its source cited, so Forget can withdraw it          (memory-derived: registered for Forget)
  library/        accepted copies, the owner's own included                     (memory-derived: registered for Forget)
  suggestions.json  the team learning agent's suggestions and the owner's choices on them (learning.py)
                                                                                 (memory-derived: registered for Forget)
  projects.json   the owner's projects: a name and a scope in the owner's own words (projects.py); only the name ever
                  travels, inside a note the owner shares                      (the owner's words: no memory content)
  drafts.json     the project agent's status drafts, each bullet with the moments it cites (digest.py)
                                                                                 (memory-derived: registered for Forget)
  .lock           an exclusive lock (fcntl) held by every operation that writes any of the above, so a running memoryd
                  and the `memoryd team` command on the same home never interleave         (empty)

The promises, as they apply here:
- Only the owner sends. `share` takes the `confirm` token of a `preview`, and the bytes it seals must hash to what the
  preview showed; nothing is ever published by a scan, a pin or a schedule. Pinning a member re-wraps the owner's
  existing items for them, which the pin's receipt lists.
- Receipted. Share, withdraw and a pin that re-wraps items each write one owner-action receipt: ids, space, kind,
  size, recipients, and the references of any quotes included, never text.
- Forgettable. Forget of a range withdraws every shared item whose source cited it (folder file, library copy and
  record), and a new exclusion does the same for items citing a purged moment. Both also withdraw an item whose source
  workflow the catalog took evidence or text out of after it was shared: the agents' prose can repeat a removed moment
  without citing it, and the catalog scrubs that prose (workflows/catalog.py), so the shared copy may hold it. A
  withdrawal that cannot reach an unmounted folder is kept as a content-free pending entry and retried on the next
  scan or share.
- A note shared from a draft (source `draft`) keeps, in its record, the moments the draft's bullets cite when it is
  shared, so Forget of a range one of them is in, or an exclusion that removes one, withdraws the note as it withdraws
  a workflow (retention keeps it: expiry only ends verbatim memory, see `_reconcile_shared`); the citations never leave
  the machine.
- A shared item whose source changes (an agent rewrote the workflow, the owner edited it or marked it not reviewed)
  stays shared at the version the owner reviewed and shared; `shared()` marks it "changed since you shared it", and
  nothing new is published until the owner reviews it and shares it again.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..db import iso
from ..files import read_json, secure_dir, write_json
from . import compare as _compare
from .crypto import FORMAT, MAX_PLAINTEXT, CryptoError, canonical, rewrap, seal, seal_withdrawal
from .identity import Identity, IdentityError, card_keys, clean_name, public_view
from .library import Library, item_title, summary
from .projection import ProjectionError, Projection, cited, content_problem, project_note, project_skill, project_workflow, render
from .space import (HEX32, MAX_SMALL, Rejection, SpaceError, SpaceFolder, RejectedFile, check_withdrawal, new_id, open_item,
                    read_untrusted, verify_item)

LOCK_WAIT = 30.0  # seconds to wait for another process on this home to finish writing the team state
CHANGED = {  # why a shared item's source is no longer what was shared (see `shared`)
    "changed": "the workflow agents rewrote the workflow, so it is no longer reviewed",
    "evidence_deleted": "some of the workflow's evidence was deleted, so it is no longer reviewed",
    "not_reviewed": "the workflow is no longer marked as reviewed",
    "edited": "the workflow was edited or reviewed again",
    "archived": "the workflow was archived",
    "gone": "the workflow no longer exists",
}
CHANGED_NOTE = "Changed since you shared it: teammates keep the version you shared. Review it and share it again to update them."

NOTICE = ("Withdrawing an item makes every Memory Layer delete its copy. It cannot erase a copy a teammate made outside "
          "Memory Layer, and a member you unpin keeps what they already read.")


class TeamError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def _parse(ts) -> datetime | None:
    if not isinstance(ts, str):
        return None
    try:
        t = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


class TeamService:
    def __init__(self, directory: Path, *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 receipts=None, events=None, workflow: Callable[[str], dict | None] | None = None,
                 workflows: Callable[[], list[dict]] | None = None, skill: Callable[[str], dict | None] | None = None,
                 resolve_refs: Callable[[set[str]], set[str]] | None = None, owner_record: Callable[[dict], dict] | None = None,
                 lock_wait: float = LOCK_WAIT):
        self.dir = Path(directory)
        self.identity_path = self.dir / "identity.json"
        self.spaces_path = self.dir / "spaces.json"
        self.shared_path = self.dir / "shared.json"
        self.library = Library(self.dir / "library")
        self.clock = clock
        self.receipts, self.events = receipts, events
        self._workflow_get, self._workflows, self._skill = workflow, workflows, skill
        self.resolve_refs = resolve_refs
        self._owner_record = owner_record
        self.lock = threading.RLock()
        self.lock_path = self.dir / ".lock"
        self.lock_wait = lock_wait
        self._held, self._fd = 0, None
        from .digest import Digest  # the project agent's drafts: part of the team store for Forget, like the suggestions
        from .learning import Learning  # the suggestion store: part of the team store for Forget, lives beside it
        from .projects import Projects  # the owner's project definitions: the owner's own words, never shared

        self.learning = Learning(self.dir / "suggestions.json", self)
        self.projects = Projects(self.dir / "projects.json", clock=lambda: self.clock(), write=self._writing,
                                 publish=lambda change: self._publish(None, change))
        self.digest = Digest(self.dir / "drafts.json", self)

    @classmethod
    def for_runtime(cls, rt) -> "TeamService":
        """Wired to the runtime: the catalog's public reads, the skill drafts, the ledger, the event bus and the index."""
        return cls(rt.settings.home / "team", clock=lambda: rt.clock(), receipts=rt.ledger.receipts, events=rt.events,
                   workflow=lambda wid: rt.catalog.get(wid), workflows=lambda: rt.catalog.workflows(),
                   skill=lambda wid: rt.drafts.skill(wid) if rt.drafts is not None else None,
                   resolve_refs=lambda refs: set(rt.index.moments_by_refs(refs)),
                   owner_record=lambda w: rt.catalog.owner_record(w))

    @contextmanager
    def _writing(self):
        """Held by every operation that writes the team state: this process's lock, then an exclusive lock on
        `<home>/team/.lock` shared with every other process on the same home (a running memoryd and the command).
        Re-entrant within a thread. Gives up after `lock_wait` seconds with a 409 rather than hang on a stuck writer."""
        with self.lock:
            if self._held == 0:
                secure_dir(self.dir)
                fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
                deadline = time.monotonic() + self.lock_wait
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            os.close(fd)
                            raise TeamError("Another Memory Layer process is changing your team state. Try again in a moment.", 409) from None
                        time.sleep(0.02)
                self._fd = fd
            self._held += 1
            try:
                yield
            finally:
                self._held -= 1
                if self._held == 0:
                    fd, self._fd = self._fd, None
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)

    # ================================================================== identity
    def identity(self) -> dict | None:
        """The member's public identity (id, name, fingerprint, card), or None before one is created."""
        ident = self._load_identity()
        return ident.public() if ident else None

    def create_identity(self, name: str) -> dict:
        """Create the member's keys and card. Once only: the member id is the signing key, so it never changes."""
        with self._writing():
            if self.identity_path.exists():
                raise TeamError("You already have a team identity.", 409)
            try:
                ident = Identity.create(name, iso(self.clock()))
            except IdentityError as e:
                raise TeamError(str(e)) from e
            secure_dir(self.dir)
            ident.save(self.identity_path)
            return ident.public()

    def _load_identity(self) -> Identity | None:
        try:
            return Identity.load(self.identity_path)
        except IdentityError as e:
            raise TeamError(str(e), 500) from e

    def _ident(self) -> Identity:
        ident = self._load_identity()
        if ident is None:
            raise TeamError("Create your team identity first: a name your teammates will see.", 409)
        return ident

    # ================================================================== spaces
    def _state(self) -> dict:
        data = read_json(self.spaces_path, {"format": FORMAT, "spaces": {}})
        data.setdefault("spaces", {})
        return data

    def _save_state(self, data: dict) -> None:
        secure_dir(self.dir)
        write_json(self.spaces_path, data)

    def _space_id(self, space_id: str | None, data: dict | None = None) -> str:
        spaces = (data or self._state())["spaces"]
        if not space_id:
            if len(spaces) == 1:
                return next(iter(spaces))
            raise TeamError("Name the space." if spaces else "Create or join a space first.", 400 if spaces else 409)
        if space_id in spaces:
            return space_id
        hits = [s for s in spaces if len(space_id) >= 4 and s.startswith(space_id)]
        if len(hits) != 1:
            raise TeamError("No joined space with that id.", 404)
        return hits[0]

    def _folder(self, st: dict) -> SpaceFolder:
        folder = SpaceFolder(st["path"])
        if not folder.reachable():
            raise TeamError(f"The space folder {st['path']} is not reachable right now.", 503)
        return folder

    def spaces(self) -> list[dict]:
        """Joined spaces: id, name, folder, whether it is reachable, and how many members are pinned."""
        data = self._state()
        shared = self._shared()["items"]
        return [{"id": sid, "name": st["name"], "path": st["path"], "joined": st.get("joined"),
                 "reachable": SpaceFolder(st["path"]).reachable(), "pinned": len(st.get("pins") or {}),
                 "shared": sum(1 for r in shared.values() if r["space"] == sid)} for sid, st in sorted(data["spaces"].items())]

    def roster(self, space_id: str | None = None) -> list[dict]:
        """Who the owner's items in a space are sealed for besides the owner: every member they pinned there."""
        data = self._state()
        st = data["spaces"][self._space_id(space_id, data)]
        return [{"member_id": mid, "name": card["name"]} for mid, card in sorted((st.get("pins") or {}).items())]

    def create_space(self, path: str | Path, name: str) -> dict:
        """Make a folder a new team space (team.json and this member's card)."""
        with self._writing():
            ident = self._ident()
            try:
                name = clean_name(name)[:120]
                info = SpaceFolder(path).create(name, iso(self.clock()))
            except (IdentityError, SpaceError) as e:
                raise TeamError(str(e)) from e
            return self._join(SpaceFolder(path), info, ident)

    def join_space(self, path: str | Path) -> dict:
        """Join the space in a folder: write this member's card there. Nobody can read your items until you pin them."""
        with self._writing():
            ident = self._ident()
            folder = SpaceFolder(path)
            try:
                info = folder.info()
            except SpaceError as e:
                raise TeamError(str(e), 404) from e
            return self._join(folder, info, ident)

    def _join(self, folder: SpaceFolder, info: dict, ident: Identity) -> dict:
        try:
            folder.write_card(ident.card)
        except (SpaceError, OSError) as e:
            raise TeamError(f"Could not write your card into the space: {e}", 503) from e
        data = self._state()
        st = data["spaces"].setdefault(info["id"], {"pins": {}, "seen": {}, "accepted": {}, "withdrawn": [], "joined": iso(self.clock())})
        st.update(name=info["name"], path=str(folder.path))
        self._save_state(data)
        self._publish(info["id"], "roster")
        return {"id": info["id"], "name": info["name"], "path": str(folder.path), "member_id": ident.member_id}

    # ================================================================== members
    def members(self, space_id: str | None = None) -> dict:
        """Every valid card in the space with whether you pinned it, plus card files that are not valid (with reasons).
        `card_changed`: the member signed a new card since you pinned them; pin again to accept it."""
        data = self._state()
        sid = self._space_id(space_id, data)
        st = data["spaces"][sid]
        ident = self._ident()
        cards, bad = self._folder(st).cards()
        pins = st.get("pins") or {}
        out = []
        for mid, card in cards.items():
            out.append({**public_view(card), "me": mid == ident.member_id, "pinned": mid in pins,
                        "card_changed": mid in pins and pins[mid] != card, "card_missing": False})
        for mid, card in pins.items():
            if mid not in cards:
                out.append({**public_view(card), "me": False, "pinned": True, "card_changed": False, "card_missing": True})
        out.sort(key=lambda m: (not m["me"], m["name"].lower(), m["member_id"]))
        return {"space": sid, "members": out, "rejected": bad}

    def _member(self, candidates, member_id: str) -> str:
        if member_id in candidates:
            return member_id
        hits = [m for m in candidates if len(member_id or "") >= 4 and m.startswith(member_id.replace(" ", "").lower())]
        if len(hits) != 1:
            raise TeamError("No member with that id in the space.", 404)
        return hits[0]

    def pin(self, space_id: str | None, member_id: str) -> dict:
        """Accept a member (after the owner compared their fingerprint): read their items, and seal yours for them.
        Your existing items in the space are re-wrapped so they can open them; the receipt lists those items."""
        with self._writing():
            ident = self._ident()
            data = self._state()
            sid = self._space_id(space_id, data)
            st = data["spaces"][sid]
            folder = self._folder(st)
            cards, _ = folder.cards()
            mid = self._member(cards, member_id)
            if mid == ident.member_id:
                raise TeamError("You are always a member of your own spaces.")
            changed = mid in (st.get("pins") or {}) and st["pins"][mid] != cards[mid]
            st.setdefault("pins", {})[mid] = cards[mid]
            self._save_state(data)
            rewrapped = self._rewrap_own(sid, st, folder, ident, force={mid} if changed else set())
            opened = [r for r in rewrapped if mid in r["added"] or changed]
            rid = None
            if opened:  # the new member can now open items derived from the owner's memory: that is a release
                rid = self._receipt(tool="team_pin", reason="owner_pin", space=sid, member=mid,
                                    items=[{"item": r["item"], "kind": r["kind"], "size": r["size"]} for r in opened], released=[])
            self._publish(sid, "roster")
            return {"space": sid, "member": public_view(cards[mid]), "rewrapped": [r["item"] for r in opened], "receipt_id": rid}

    def unpin(self, space_id: str | None, member_id: str) -> dict:
        """Stop trusting a member: their items leave your library, and your items stop being sealed for them (existing
        items are re-wrapped without them; what they already read cannot be taken back)."""
        with self._writing():
            ident = self._ident()
            data = self._state()
            sid = self._space_id(space_id, data)
            st = data["spaces"][sid]
            mid = self._member(st.get("pins") or {}, member_id)
            card = st["pins"].pop(mid)
            removed = self.library.delete_author(sid, mid)
            for key in [k for k in st.get("accepted") or {} if k.startswith(mid + "/")]:
                st["accepted"].pop(key)  # re-pinning later accepts their items again (never an older version: `seen` stays)
            self._save_state(data)
            folder = SpaceFolder(st["path"])
            rewrapped = self._rewrap_own(sid, st, folder, ident) if folder.reachable() else []
            if not folder.reachable():  # the next scan that reaches the folder removes their wraps
                st["rewrap"] = True
                self._save_state(data)
            self._publish(sid, "roster")
            if removed:
                self._publish(sid, "library", removed=removed)
            dropped = self.learning.reconcile_library()  # suggestions built on their items go with them
            return {"space": sid, "member": public_view(card), "removed_from_library": removed,
                    "rewrapped": [r["item"] for r in rewrapped], "folder_reachable": folder.reachable(),
                    "suggestions_removed": dropped}

    def _recipients(self, st: dict, ident: Identity) -> dict[str, bytes]:
        out = {ident.member_id: ident.keys.seal_pub}
        for mid, card in (st.get("pins") or {}).items():
            out[mid] = card_keys(card)[1]
        return out

    def _rewrap_own(self, sid: str, st: dict, folder: SpaceFolder, ident: Identity, force: set[str] = frozenset()) -> list[dict]:
        """Rebuild the key wraps of the owner's items in the space for the current roster (header, body, signature kept).
        `force`: members whose seal key changed, so their existing wraps are stale even though their id is there."""
        recips = self._recipients(st, ident)
        out = []
        for path in folder.own_items(ident.member_id):
            try:
                raw = read_untrusted(path)
            except RejectedFile:
                continue
            if verify_item(raw, space_id=sid, author=ident.member_id, item_id=path.stem, card=ident.card) is not None:
                continue  # not a genuine item of ours: never re-seal someone else's file
            before = set(raw["keys"])
            if before == set(recips) and not force:
                continue
            try:
                size = folder.write_item(rewrap(raw, ident.keys, recips))
            except (CryptoError, SpaceError, OSError):
                continue  # what was re-wrapped is still reported (and receipted by pin); the rest keeps its wraps
            out.append({"item": path.stem, "kind": raw["header"]["kind"], "size": size, "added": sorted(set(recips) - before)})
        return out

    # ================================================================== sharing
    def _shared(self) -> dict:
        data = read_json(self.shared_path, {"format": FORMAT, "items": {}, "pending": []})
        data.setdefault("items", {})
        data.setdefault("pending", [])
        return data

    def _save_shared(self, data: dict) -> None:
        secure_dir(self.dir)
        write_json(self.shared_path, data)

    def _resolve_workflow(self, wid: str) -> dict:
        if self._workflow_get is None:
            raise TeamError("Workflows are not available here.", 404)
        w = self._workflow_get(wid) if wid else None
        if w is None and wid and self._workflows is not None:
            hits = [x for x in self._workflows() if len(wid) >= 4 and (x["id"].startswith(wid) or x["id"][3:].startswith(wid))]
            w = hits[0] if len(hits) == 1 else None
        if w is None:
            raise TeamError("Workflow not found.", 404)
        if w.get("archived"):
            raise TeamError("Archived workflows are not shared.")
        return w

    def _project(self, source: dict, options: dict | None) -> Projection:
        if not isinstance(source, dict) or source.get("kind") not in ("workflow", "skill", "note"):
            raise TeamError("Share a workflow, a skill or a note: {kind, id} or {kind: 'note', type, project, text}.")
        try:
            if source["kind"] == "note":
                return self._note(source, options)
            w = self._resolve_workflow(source.get("id") or "")
            # The owner's rendering of the record: a quote whose moment is gone from the index is not there to share.
            shown = self._owner_record(w) if self._owner_record is not None else w
            if source["kind"] == "workflow":
                proj = project_workflow(shown, options)
            else:
                proj = project_skill(self._skill(w["id"]) if self._skill else None, shown, options)
        except ProjectionError as e:
            raise TeamError(str(e)) from e
        proj.timestamps, proj.refs = cited(w)  # every citation of the stored record, for Forget and exclusions
        return proj

    def _note(self, source: dict, options: dict | None) -> Projection:
        """A note. From a draft (`draft`: its id), the record keeps the moments its bullets cite now, for Forget: the
        owner may have rewritten every word, but what the agent drew the note from is what Forget must reach."""
        did = source.get("draft")
        proj = project_note({k: v for k, v in source.items() if k not in ("kind", "draft")}, options)
        if did is None:
            return proj
        dr = self.digest.get(did if isinstance(did, str) else "")
        if dr is None:
            raise ProjectionError("That draft no longer exists (Forget or an exclusion may have removed it). Write the note again.")
        proj.timestamps, proj.refs = self.digest.citations(dr["id"])
        proj.source = {**proj.source, "draft": dr["id"], "project_id": dr["project_id"]}
        return proj

    def _content(self, proj: Projection, item_id: str, version: int, ident: Identity) -> dict:
        return {"format": FORMAT, "kind": proj.kind, "id": item_id, "author": ident.member_id, "version": version, **proj.content}

    def _record_for(self, shared: dict, sid: str, key: str | None) -> tuple[str, dict] | None:
        if key is None:
            return None
        return next(((i, r) for i, r in shared["items"].items() if r["space"] == sid and r.get("source_key") == key), None)

    def preview(self, space_id: str | None, source: dict, options: dict | None = None) -> dict:
        """Exactly what `share` would seal, without sharing: the body, its bytes, size, mask counts, every block with
        whether it is on, and a readable rendering. Pass `confirm` to `share` to send these exact bytes."""
        with self.lock:
            ident = self._ident()
            data = self._state()
            sid = self._space_id(space_id, data)
            st = data["spaces"][sid]
            proj = self._project(source, options)
            hit = self._record_for(self._shared(), sid, proj.source_key)
            item_id, version = (hit[0], hit[1]["version"] + 1) if hit else (new_id(), 1)
            content = self._content(proj, item_id, version, ident)
            plaintext = canonical(content)
            sha = _sha(plaintext)
            recips = [{"member_id": mid, "name": card["name"]} for mid, card in sorted((st.get("pins") or {}).items())]
            return {"space": sid, "space_name": st["name"], "kind": proj.kind, "item_id": item_id, "version": version, "update": bool(hit),
                    "body": content, "plaintext": plaintext.decode("utf-8"), "size": len(plaintext), "limit": MAX_PLAINTEXT,
                    "too_large": len(plaintext) > MAX_PLAINTEXT, "sha256": sha, "confirm": f"{item_id}.{version}.{sha}",
                    "mask_counts": proj.mask_counts, "blocks": proj.blocks, "quotes": proj.quotes, "recipients": recips,
                    "rendering": render(content), "notice": NOTICE}

    def share(self, space_id: str | None, source: dict, options: dict | None = None, *, confirm: str) -> dict:
        """Seal and publish the previewed item. Refused unless the bytes are exactly the ones the preview showed."""
        with self._writing():
            ident = self._ident()
            self._retry_pending()
            data = self._state()
            sid = self._space_id(space_id, data)
            st = data["spaces"][sid]
            m = re.fullmatch(r"([0-9a-f]{32})\.(\d{1,9})\.([0-9a-f]{64})", confirm or "")
            if not m:
                raise TeamError("Preview the item first, then share it with the preview's confirm token.")
            item_id, version, sha = m.group(1), int(m.group(2)), m.group(3)
            proj = self._project(source, options)
            shared = self._shared()
            hit = self._record_for(shared, sid, proj.source_key)
            if hit and (item_id, version) != (hit[0], hit[1]["version"] + 1):
                raise TeamError("This item changed since you previewed it. Preview it again.", 409)
            if not hit and (version != 1 or item_id in shared["items"] or self._id_used(sid, st, item_id, ident)):
                raise TeamError("This preview is out of date. Preview it again.", 409)
            content = self._content(proj, item_id, version, ident)
            plaintext = canonical(content)
            if _sha(plaintext) != sha:
                raise TeamError("This item changed since you previewed it. Preview it again.", 409)
            if len(plaintext) > MAX_PLAINTEXT:
                raise TeamError(f"This item is {len(plaintext)} bytes; the limit is {MAX_PLAINTEXT}. Turn some blocks off.", 413)
            folder = self._folder(st)
            now = iso(self.clock())
            header = {"space": sid, "id": item_id, "version": version, "kind": proj.kind, "author": ident.member_id, "created": now}
            recips = self._recipients(st, ident)
            before = dict(shared["items"].get(item_id) or {})
            # The record goes first: if the folder write fails half-way, Forget still knows this item may exist.
            shared["items"][item_id] = {"space": sid, "kind": proj.kind, "version": version, "source": proj.source,
                                        "source_key": proj.source_key, "sha256": _sha(plaintext), "size": len(plaintext),
                                        "shared_at": before.get("shared_at") or now, "updated_at": now,
                                        # every version's citations: an older version may still sit in a reader's library
                                        "timestamps": sorted(set(before.get("timestamps") or []) | set(proj.timestamps)),
                                        "refs": sorted(set(before.get("refs") or []) | set(proj.refs))}
            self._save_shared(shared)
            try:
                folder.write_item(seal(header, plaintext, recips, ident.keys))
            except (OSError, SpaceError, CryptoError) as e:
                if before:
                    shared["items"][item_id] = before
                else:
                    shared["items"].pop(item_id, None)
                self._save_shared(shared)
                raise TeamError(f"Could not write the item into the space: {e}", 503) from e
            self.library.put({"space": sid, "space_name": st["name"], "id": item_id, "author": ident.member_id, "author_name": ident.name,
                              "own": True, "kind": proj.kind, "version": version, "created": now, "received": now,
                              "size": len(plaintext), "content": content})
            key = f"{ident.member_id}/{item_id}"
            st.setdefault("seen", {})[key] = version
            st.setdefault("accepted", {})[key] = {"version": version}
            self._save_state(data)
            rid = self._receipt(tool="team_share", reason="owner_share", item=item_id, version=version, space=sid, kind=proj.kind,
                                size=len(plaintext), source=proj.source, recipients=sorted(recips), blocks=content["blocks"],
                                edited=content["edited"], masked=proj.mask_counts, released=proj.quotes)
            if (proj.source or {}).get("draft"):
                self.digest.mark_published(proj.source["draft"], item_id, version)
            self._publish(sid, "shared")
            self._publish(sid, "library", added=1)
            return {"space": sid, "item_id": item_id, "version": version, "kind": proj.kind, "size": len(plaintext),
                    "update": bool(hit), "recipients": sorted(recips), "receipt_id": rid}

    def _id_used(self, sid: str, st: dict, item_id: str, ident: Identity) -> bool:
        folder = SpaceFolder(st["path"])
        return (f"{ident.member_id}/{item_id}" in (st.get("withdrawn") or []) or folder.item_path(ident.member_id, item_id).exists()
                or folder.withdrawal_path(ident.member_id, item_id).exists())

    def shared(self, space_id: str | None = None) -> list[dict]:
        """The owner's shared items (newest first), with a title read from the owner's own library copy."""
        items = self._shared()["items"]
        ident = self._load_identity_quietly()
        out = []
        for iid, r in items.items():
            if space_id and r["space"] != space_id:
                continue
            entry = self.library.get(r["space"], ident.member_id, iid) if ident else None
            why = self._source_change(r)
            out.append({"id": iid, "space": r["space"], "kind": r["kind"], "version": r["version"], "size": r["size"],
                        "shared_at": r.get("shared_at"), "updated_at": r.get("updated_at"), "source": r.get("source"),
                        "title": item_title(entry["content"]) if entry else None, "changed_since_shared": why is not None,
                        "change": {"reason": why, "detail": CHANGED[why], "note": CHANGED_NOTE} if why else None})
        return sorted(out, key=lambda x: (x["updated_at"] or "", x["id"]), reverse=True)

    def _source(self, rec: dict) -> tuple[bool, dict | None]:
        """(has a workflow source, that workflow now or None)."""
        src = rec.get("source") or {}
        if src.get("kind") not in ("workflow", "skill") or self._workflow_get is None:
            return False, None
        return True, self._workflow_get(src.get("id") or "")

    def _source_change(self, rec: dict) -> str | None:
        """Why the source of a shared item is no longer what was shared, or None. The shared copy is not touched: it stays
        at the version the owner reviewed and shared, and share refuses a source that is not reviewed."""
        has, w = self._source(rec)
        if not has:
            return None
        if w is None:
            return "gone"
        if w.get("archived"):
            return "archived"
        if w.get("reviewStatus") != "reviewed":
            reason = (w.get("reviewReset") or {}).get("reason")
            return reason if reason in ("changed", "evidence_deleted") else "not_reviewed"
        if w.get("revision") != (rec.get("source") or {}).get("revision"):
            return "edited"
        return None

    def _lost_since_shared(self, rec: dict) -> bool:
        """The catalog took evidence or text out of this item's source workflow after the item was last shared: a Forget
        or an exclusion reached it, and the agents' prose (which the shared copy repeats) may have held what was removed
        even where it cited nothing in the range. The catalog's own marks say so (evidenceDeleted, textRemoved)."""
        has, w = self._source(rec)
        last = _parse(rec.get("updated_at"))
        if not has or w is None or last is None:
            return False
        return any((at := _parse((w.get(k) or {}).get("at"))) is not None and at >= last for k in ("evidenceDeleted", "textRemoved"))

    def withdraw(self, item_id: str) -> dict:
        """Withdraw one of the owner's items: a signed withdrawal in the space, the item file and every library copy go
        (each teammate's Memory Layer deletes its copy on its next scan)."""
        with self._writing():
            items = self._shared()["items"]
            hits = [i for i in items if i == item_id or (len(item_id or "") >= 6 and i.startswith(item_id))]
            if len(hits) != 1:
                raise TeamError("You have not shared an item with that id (or it was already withdrawn).", 404)
            return self._withdraw(hits[0], items[hits[0]], "owner_withdraw")

    def _withdraw(self, item_id: str, rec: dict, reason: str, *, pending_ok: bool = False) -> dict:
        """Withdraw one shared item. The local side (library copy, record) always goes; the folder side (a signed
        withdrawal, the item file removed) is written now, or kept as a content-free pending entry when allowed."""
        sid = rec["space"]
        written, error = False, None
        try:
            written = self._write_withdrawal(sid, self._state()["spaces"].get(sid) or {}, item_id, rec["version"], self._ident())
        except (SpaceError, OSError, TeamError) as e:
            if not pending_ok:
                raise TeamError(f"Could not reach the space to withdraw the item: {e}", 503) from e
            error = str(e)
        self.library.delete_id(item_id)
        ident = self._load_identity_quietly()
        data = self._state()
        st = data["spaces"].get(sid)
        if st is not None and ident is not None:
            key = f"{ident.member_id}/{item_id}"
            if key not in st.setdefault("withdrawn", []):
                st["withdrawn"].append(key)
            st.get("accepted", {}).pop(key, None)
            self._save_state(data)
        shared = self._shared()
        shared["items"].pop(item_id, None)
        if not written:  # content-free: which item, in which space; retried on the next scan or share
            shared["pending"].append({"space": sid, "item": item_id, "version": rec["version"], "kind": rec["kind"]})
        self._save_shared(shared)
        rid = self._receipt(tool="team_withdraw", reason=reason, item=item_id, version=rec["version"], space=sid, kind=rec["kind"],
                            size=rec.get("size"), folder_written=written, released=[])
        self._publish(sid, "shared")
        self._publish(sid, "library", removed=1)
        return {"space": sid, "item_id": item_id, "kind": rec["kind"], "folder_written": written, "error": error, "receipt_id": rid}

    def _load_identity_quietly(self) -> Identity | None:
        try:
            return self._load_identity()
        except TeamError:
            return None

    def _write_withdrawal(self, sid: str, st: dict, item_id: str, version: int, ident: Identity) -> bool:
        if not st:
            raise TeamError("That space is no longer joined.", 404)
        folder = self._folder(st)
        header = {"space": sid, "id": item_id, "version": version, "kind": "withdrawal", "author": ident.member_id,
                  "created": iso(self.clock())}
        folder.write_withdrawal(seal_withdrawal(header, ident.keys))
        folder.remove_item(ident.member_id, item_id)
        return True

    def _retry_pending(self) -> int:
        shared = self._shared()
        if not shared["pending"]:
            return 0
        ident = self._ident()
        data = self._state()
        left, done = [], 0
        for p in shared["pending"]:
            try:
                self._write_withdrawal(p["space"], data["spaces"].get(p["space"]) or {}, p["item"], p["version"], ident)
                done += 1
            except (SpaceError, OSError, TeamError):
                left.append(p)
        shared["pending"] = left
        self._save_shared(shared)
        return done

    # ================================================================== reading
    def scan(self, space_id: str | None = None) -> dict:
        """Verify and open new items from every joined space (or one), apply withdrawals, and report new unpinned
        members and every file that was rejected, with its reason. Writes nothing in the folder except the owner's own card
        (put back if missing) and pending withdrawals or re-wraps the owner already asked for while it was away."""
        with self._writing():
            data = self._state()
            sids = [self._space_id(space_id, data)] if space_id else sorted(data["spaces"])
            reports = [self._scan_one(sid) for sid in sids]
            self.learning.reconcile_library()  # a withdrawn or updated item takes its suggestions with it
            return {"spaces": reports, **{k: sum(r.get(k, 0) for r in reports) for k in ("added", "updated", "removed")},
                    "rejected": sum(len(r.get("rejected", [])) for r in reports)}

    def _scan_one(self, sid: str) -> dict:
        ident = self._ident()
        try:
            self._retry_pending()
        except TeamError:
            pass
        data = self._state()
        st = data["spaces"][sid]
        report = {"space": sid, "name": st["name"], "added": 0, "updated": 0, "removed": 0, "unchanged": 0,
                  "new_members": [], "unpinned": 0, "changed_cards": [], "rejected": []}
        folder = SpaceFolder(st["path"])
        try:
            info = folder.info()
        except SpaceError as e:
            return {**report, "error": str(e)}
        if info["id"] != sid:
            return {**report, "error": "The folder now holds a different space."}
        cards, bad = folder.cards()
        report["rejected"] += bad
        if st.pop("rewrap", False):
            self._rewrap_own(sid, st, folder, ident)
        if cards.get(ident.member_id) != ident.card:  # someone removed or replaced our card: put it back
            try:
                folder.write_card(ident.card)
            except (SpaceError, OSError):
                pass
        pins = st.setdefault("pins", {})
        seen, accepted = st.setdefault("seen", {}), st.setdefault("accepted", {})
        withdrawn = set(st.setdefault("withdrawn", []))
        unpinned = [mid for mid in sorted(cards) if mid != ident.member_id and mid not in pins]
        known = set(st.get("known") or [])  # members already reported, so `new_members` names each newcomer once
        report["new_members"] = [public_view(cards[mid]) for mid in unpinned if mid not in known]
        report["unpinned"] = len(unpinned)
        st["known"] = sorted(known | set(cards))
        report["changed_cards"] = [mid for mid in sorted(pins) if mid in cards and cards[mid] != pins[mid]]

        def reject(path, r: Rejection):
            report["rejected"].append(r.as_dict(folder.rel(path)))

        for author, iid, path in folder.files("withdrawn"):
            key = f"{author}/{iid}"
            if key in withdrawn:
                continue
            if not (HEX32.match(author) and HEX32.match(iid)):
                reject(path, Rejection("malformed", "not a member id and item id"))
                continue
            try:
                raw = read_untrusted(path, MAX_SMALL)
            except RejectedFile as e:
                reject(path, e.rejection)
                continue
            # a withdrawal only ever removes, so any valid card for that id may sign it (pinned or not)
            why = check_withdrawal(raw, space_id=sid, author=author, item_id=iid, card=pins.get(author) or cards.get(author))
            if why:
                reject(path, why)
                continue
            withdrawn.add(key)
            accepted.pop(key, None)
            if self.library.delete(sid, author, iid):
                report["removed"] += 1

        for author, iid, path in folder.files("items"):
            if author == ident.member_id:
                continue
            key = f"{author}/{iid}"
            if not (HEX32.match(author) and HEX32.match(iid)):
                reject(path, Rejection("malformed", "not a member id and item id"))
                continue
            if key in withdrawn:
                reject(path, Rejection("withdrawn", "its author withdrew this item; a withdrawal is permanent"))
                continue
            card = pins.get(author)
            if card is None:
                reject(path, Rejection("unpinned", "the author is not pinned, so their items are ignored"))
                continue
            try:
                raw = read_untrusted(path)
            except RejectedFile as e:
                reject(path, e.rejection)
                continue
            why = verify_item(raw, space_id=sid, author=author, item_id=iid, card=card)
            if why:
                reject(path, why)
                continue
            v = raw["header"]["version"]
            if v < seen.get(key, 0):
                reject(path, Rejection("rollback", f"version {v} is older than version {seen[key]} already seen; rollbacks are ignored"))
                continue
            acc = accepted.get(key)
            sig = _sha(raw["sig"])
            if acc and acc["version"] == v:
                if acc.get("sig") == sig:
                    report["unchanged"] += 1
                else:
                    reject(path, Rejection("conflict", f"a different copy of version {v} than the one already accepted"))
                continue
            seen[key] = max(seen.get(key, 0), v)  # signed by the author, so a genuine version exists
            opened = open_item(raw, ident.keys)
            if isinstance(opened, Rejection):
                reject(path, opened)
                continue
            problem = content_problem(opened.content)
            if problem:
                reject(path, Rejection("malformed", problem))
                continue
            self.library.put({"space": sid, "space_name": st["name"], "id": iid, "author": author, "author_name": card["name"],
                              "own": False, "kind": opened.header["kind"], "version": v, "created": opened.header["created"],
                              "received": iso(self.clock()), "size": opened.size, "content": opened.content})
            accepted[key] = {"version": v, "sig": sig}
            report["updated" if acc else "added"] += 1
        st["withdrawn"] = sorted(withdrawn)
        self._save_state(data)
        if report["added"] or report["updated"] or report["removed"]:
            self._publish(sid, "library", added=report["added"], updated=report["updated"], removed=report["removed"])
        if report["new_members"] or report["changed_cards"]:
            self._publish(sid, "roster")
        return report

    def library_items(self, *, kind: str | None = None, author: str | None = None, project: str | None = None, q: str | None = None,
                      space_id: str | None = None, limit: int | None = 50) -> list[dict]:
        """Accepted items (teammates' and your own), newest first, filtered by kind, author (id or name), project and text."""
        return self.library.query(kind=kind, author=author, project=project, q=q, space=space_id, limit=limit)

    def item(self, item_id: str) -> dict | None:
        """One library item in full: its summary, the opened content and a readable rendering."""
        e = self.library.find(item_id)
        if e is None:
            return None
        return {**summary(e), "content": e["content"], "rendering": render(e["content"], None if e.get("own") else e.get("author_name"))}

    # ================================================================== learning
    def _side(self, ref) -> tuple[dict, str, dict]:
        """(workflow projection, label, source) for {item: id}, {workflow: id}, or a bare id of either."""
        if isinstance(ref, str):
            ref = {"item": ref} if self.library.find(ref) else {"workflow": ref}
        if not isinstance(ref, dict):
            raise TeamError("Compare {item: id} or {workflow: id}.")
        if "item" in ref:
            e = self.library.find(str(ref["item"]))
            if e is None or e.get("kind") != "workflow":
                raise TeamError("No workflow item with that id in your team library.", 404)
            label = "yours (shared)" if e.get("own") else (e.get("author_name") or e["author"][:8])
            return e["content"].get("workflow") or {}, label, {"item": e["id"], "author": e["author"]}
        if "workflow" in ref:
            w = self._resolve_workflow(str(ref["workflow"]))
            try:  # your own workflow, projected for you only: timing included, nothing leaves the machine
                p = project_workflow(w, {"blocks": {"timing": True}})
            except ProjectionError as e:
                raise TeamError(str(e)) from e
            return p.content["workflow"], "yours", {"workflow": w["id"]}
        raise TeamError("Compare {item: id} or {workflow: id}.")

    def compare(self, left, right, *, embed: _compare.Embed | None = None) -> dict:
        """Align two workflows step by step (deterministic, local). Each side is a library item or one of your reviewed
        workflows. `rows` is side by side and every row names step numbers, so an agent can cite them."""
        lw, ll, ls = self._side(left)
        rw, rl, rs = self._side(right)
        return {**_compare.align(lw, rw, embed=embed, labels=(ll, rl)), "left_source": ls, "right_source": rs}

    def related(self, workflow_id: str, limit: int = 5) -> list[dict]:
        """Teammates' workflow items most like one of yours (overview, apps and step names), best first."""
        mine, _, _ = self._side({"workflow": workflow_id})
        out = []
        for e in self.library.entries():
            if e.get("kind") != "workflow" or e.get("own"):
                continue
            score = _compare.overlap(mine, e["content"].get("workflow") or {})
            if score > 0:
                out.append({**summary(e), "overlap": score})
        out.sort(key=lambda x: (-x["overlap"], x["id"]))
        return out[:limit]

    # ================================================================== Forget and exclusions (stores.py)
    def store_paths(self) -> list[Path]:
        return (([self.shared_path] if self.shared_path.exists() else []) + self.library.paths() + self.learning.paths()
                + self.digest.paths())

    def forget_range(self, start: datetime, end: datetime) -> dict | None:
        """Forget: shared items (below), the team learning agent's suggestions built on the range (learning.py) and the
        project agent's draft bullets citing it (digest.py)."""
        out = self._forget_shared(start, end) or {}
        n, b = self.learning.forget_range(start, end), self.digest.forget_range(start, end)
        return {**out, **({"suggestions": n} if n else {}), **({"draft_bullets": b} if b else {})} or None

    def _forget_shared(self, start: datetime, end: datetime) -> dict | None:
        """Forget: withdraw every shared item whose source cited a moment in [start, end], or whose source workflow this
        Forget took evidence or text out of (the workflows store runs first), and drop its record."""
        if not self.shared_path.exists():
            return None
        with self._writing():
            items = self._shared()["items"]
            hits = [(i, r) for i, r in items.items()
                    if any((t := _parse(ts)) is not None and start <= t <= end for ts in r.get("timestamps") or [])
                    or self._lost_since_shared(r) or self._note_lost(r)]
            if not hits:
                return None
            outs = [self._withdraw(i, r, "owner_forget", pending_ok=True) for i, r in hits]
            return {"withdrawn": sum(1 for o in outs if o["folder_written"]), "pending": sum(1 for o in outs if not o["folder_written"])}

    def forget_preview(self, start: datetime, end: datetime, workflow_ids: set[str], doomed: set[str]) -> list[dict]:
        """The shared items Forget of [start, end] would withdraw, changing nothing: an item that cited a time in the
        range, one whose source workflow the preview says loses evidence (`workflow_ids`), and a note citing a moment
        about to be deleted (`doomed`: the refs, merged aliases included). Forget also withdraws an item whose source
        loses only prose the range held; which words go is not previewed (see console_views.forget_preview)."""
        if not self.shared_path.exists():
            return []
        names = {sid: st.get("name") for sid, st in self._state()["spaces"].items()}
        titles = {s["id"]: s.get("title") for s in self.shared()}
        out = []
        for iid, r in self._shared()["items"].items():
            src = r.get("source") or {}
            hit = (any((t := _parse(ts)) is not None and start <= t <= end for ts in r.get("timestamps") or [])
                   or (src.get("kind") in ("workflow", "skill") and src.get("id") in workflow_ids)
                   or any(x in doomed for x in r.get("refs") or []))
            if hit:
                out.append({"id": iid, "kind": r["kind"], "title": titles.get(iid),
                            "space": names.get(r["space"]) or r["space"]})
        return sorted(out, key=lambda x: (x["kind"], x["title"] or "", x["id"]))

    def _note_lost(self, rec: dict) -> bool:
        """A note shared from a draft cites a moment the index no longer holds: Forget reached it through a merged
        moment that began before the range (the index store has already run), so its timestamp alone does not say so."""
        if (rec.get("source") or {}).get("kind") != "note" or not rec.get("refs") or self.resolve_refs is None:
            return False
        alive = self.resolve_refs(set(rec["refs"]))
        return not all(x in alive for x in rec["refs"])

    def reconcile(self, reason: str) -> dict | None:
        """The index lost moments: shared items (below), suggestions (learning.py) and draft bullets (digest.py) that
        cite them."""
        out = self._reconcile_shared(reason) or {}
        n, b = self.learning.reconcile(reason), self.digest.reconcile(reason)
        return {**out, **({"suggestions": n} if n else {}), **({"draft_bullets": b} if b else {})} or None

    def _reconcile_shared(self, reason: str) -> dict | None:
        """The index lost moments. "excluded": withdraw every shared item citing one (the owner said it should never have
        been stored). "expired": retention only ends verbatim memory, so the item stays and stops tracking those refs.
        Either way, an item whose source workflow the catalog took evidence or text out of after it was shared is
        withdrawn (after expiry the catalog does that only for a moment that vanished before its retention ran out)."""
        if self.resolve_refs is None or not self.shared_path.exists():
            return None
        with self._writing():
            shared = self._shared()
            gone, changed = [], False
            for iid, r in list(shared["items"].items()):
                if self._lost_since_shared(r):
                    gone.append((iid, r, "excluded" if reason == "excluded" else "evidence_deleted"))
                    continue
                refs = r.get("refs") or []
                if not refs:
                    continue
                alive = self.resolve_refs(set(refs))
                if all(x in alive for x in refs):
                    continue
                if reason == "excluded":
                    gone.append((iid, r, "excluded"))
                else:
                    r["refs"] = [x for x in refs if x in alive]
                    changed = True
            if changed:
                self._save_shared(shared)
            outs = [self._withdraw(i, r, why, pending_ok=True) for i, r, why in gone]
            return {"withdrawn": len(outs)} if outs else None

    # ================================================================== receipts and events
    def _receipt(self, **body) -> int | None:
        if self.receipts is None:
            return None
        rec = self.receipts.append({"ts": iso(self.clock()), "client_id": "owner", "decision": "allow", **body})
        return rec["seq"]

    def _publish(self, sid: str, change: str, **counts) -> None:
        if self.events is not None:
            self.events.publish("team", space=sid, change=change, **counts)
