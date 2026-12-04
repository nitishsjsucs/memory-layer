"""The local team library: `<home>/team/library/<space>/<author>/<item>.json` (0600), one file per accepted item.

Agents and the console read only these copies, never the space folder. The owner's own shared items are kept here too
(so an agent sees what the owner published alongside teammates' items), which makes this a store of memory-derived
content: withdrawing an item deletes its file, and there is no index or cache beside the files that could keep a copy.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..files import read_json, secure_dir, write_json
from .space import HEX32


def item_title(content: dict) -> str:
    """A short label for lists: the workflow's title, the skill's name, or the note's project and type."""
    kind = content.get("kind")
    if kind == "workflow":
        return str((content.get("workflow") or {}).get("title") or "Untitled workflow")
    if kind == "skill":
        return str((content.get("skill") or {}).get("name") or "Untitled skill")
    if kind == "note":
        n = content.get("note") or {}
        return f"{n.get('project') or 'No project'}: {str(n.get('type') or 'note').replace('_', ' ')}"
    return str(kind or "item")


def _strings(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return []


def content_text(content: dict) -> str:
    return " ".join(_strings({k: v for k, v in content.items() if k in ("workflow", "skill", "note", "project")}))


def item_project(content: dict) -> str | None:
    p = content.get("project") or (content.get("note") or {}).get("project")
    return p if isinstance(p, str) and p else None


class Library:
    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def _path(self, space: str, author: str, item_id: str) -> Path:
        for part in (space, author, item_id):  # ids come from verified headers; never let one name a path elsewhere
            if not HEX32.match(part):
                raise ValueError("library ids are 32 hex characters")
        return self.dir / space / author / f"{item_id}.json"

    def put(self, entry: dict) -> None:
        secure_dir(self.dir)
        secure_dir(self.dir / entry["space"])
        write_json(self._path(entry["space"], entry["author"], entry["id"]), entry)

    def get(self, space: str, author: str, item_id: str) -> dict | None:
        return read_json(self._path(space, author, item_id))

    def delete(self, space: str, author: str, item_id: str) -> bool:
        p = self._path(space, author, item_id)
        try:
            p.unlink()
        except FileNotFoundError:
            return False
        for d in (p.parent, p.parent.parent):  # leave no empty author or space folders behind
            try:
                d.rmdir()
            except OSError:
                break
        return True

    def delete_id(self, item_id: str) -> int:
        """Every copy of one item, in whatever space or author folder it is filed (withdrawal and Forget use this, so
        a damaged identity or space record never leaves a copy behind)."""
        if not HEX32.match(item_id or ""):
            return 0
        n = 0
        for p in self.dir.glob(f"*/*/{item_id}.json") if self.dir.is_dir() else []:
            parts = p.relative_to(self.dir).parts
            n += self.delete(parts[0], parts[1], item_id)
        return n

    def delete_author(self, space: str, author: str) -> int:
        d = self.dir / space / author
        if not HEX32.match(space) or not HEX32.match(author) or not d.is_dir():
            return 0
        n = len(list(d.glob("*.json")))
        shutil.rmtree(d, ignore_errors=True)
        return n

    def delete_space(self, space: str) -> int:
        d = self.dir / space
        if not HEX32.match(space) or not d.is_dir():
            return 0
        n = len(list(d.glob("*/*.json")))
        shutil.rmtree(d, ignore_errors=True)
        return n

    def paths(self) -> list[Path]:
        return sorted(p for p in self.dir.glob("*/*/*.json")) if self.dir.is_dir() else []

    def entries(self) -> list[dict]:
        out = []
        for p in self.paths():
            e = read_json(p)
            if isinstance(e, dict) and isinstance(e.get("content"), dict):
                out.append(e)
        return out

    def find(self, item_id: str) -> dict | None:
        """One entry by item id (or a unique prefix of at least 6 characters)."""
        if not re.fullmatch(r"[0-9a-f]{6,32}", item_id or ""):
            return None
        hits = [p for p in self.paths() if p.stem.startswith(item_id)]
        if len(hits) != 1:
            return None
        return read_json(hits[0])

    def query(self, *, kind: str | None = None, author: str | None = None, project: str | None = None, q: str | None = None,
              space: str | None = None, limit: int | None = 50) -> list[dict]:
        """Accepted items, newest first. `author` is a member id (or prefix) or a name; `project` matches the project name
        without regard to case; `q` needs every word to appear in the item's text."""
        words = [w for w in re.findall(r"\w+", (q or "").lower()) if w]
        out = []
        for e in self.entries():
            c = e["content"]
            if kind and e.get("kind") != kind:
                continue
            if space and e.get("space") != space:
                continue
            if author and not (re.fullmatch(r"[0-9a-f]{4,32}", author) and e.get("author", "").startswith(author)
                               or (e.get("author_name") or "").lower() == author.lower()):
                continue
            if project and (item_project(c) or "").lower() != project.lower():
                continue
            if words:
                hay = content_text(c).lower()
                if not all(w in hay for w in words):
                    continue
            out.append(summary(e))
        out.sort(key=lambda s: (s.get("created") or "", s["id"]), reverse=True)
        return out[:limit] if limit else out


def summary(e: dict) -> dict:
    c = e["content"]
    return {"id": e["id"], "space": e["space"], "author": e["author"], "author_name": e.get("author_name"), "own": bool(e.get("own")),
            "kind": e["kind"], "version": e["version"], "created": e.get("created"), "received": e.get("received"),
            "title": item_title(c), "project": item_project(c), "edited": bool(c.get("edited")), "size": e.get("size")}
