"""A routine is declared once: one markdown file whose front matter says who it runs as and what it may do, and whose
body is the prompt.

Memory Layer's own agents (the four workflow agents today; the owner's assistant, voice-answer filling, an automation
proposer, a skill learner and team agents next) are each one file, `<root>/<id>/routine.md`:

    ---
    id: workflow-discover                 # the folder's name: lowercase letters, digits and hyphens
    name: "Workflow agent: Discover"      # shown to the owner, and the client's display name
    client_id: workflow_discover          # the client it runs as: one of Memory Layer's own (own_agents.is_own)
    purpose: workflow_mapping             # the purpose it reads under; must exist in the policy
    tools: [search_memory, workflow_workspace]   # exactly what the model may call; each must exist and be callable by client_id
    model: sonnet                         # default model: sonnet, opus or haiku
    timeout: 900                          # seconds of wall-clock time per run
    schedule: every 24h                   # manual, daily, weekly, or every <n>m / <n>h / <n>d
    on_by_default: false                  # whether it may run by itself before the owner says so
    group: workflows                      # optional: routines switched and scheduled together (see board.py)
    prompt_files: [a.md, b.md]            # optional: the prompt is these files joined by a blank line (then the body);
                                          # paths are relative to the memoryd package for a built-in routine, to the
                                          # routine's own folder for the owner's
    kickoff: "The time now is {now}. …"   # optional: the first message of a scheduled run
    description: "…"                      # optional: one sentence for the owner
    ---
    The prompt.

Built-in routines ship in `memoryd/routines/builtin/`; routines the owner approved will live in `<home>/routines/<id>/`.
The loader reads every root and refuses a file with a reason rather than loading part of it: a client id that is not
Memory Layer's own (an outside agent's token must never run a routine), a tool that is not in the registry or that its
client may not call, a purpose the policy does not know, an unknown or missing field, a prompt file outside the place
it may come from. A refused file is reported, never half-loaded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

from ..own_agents import is_own

MODELS = {"sonnet": "Claude Sonnet", "opus": "Claude Opus", "haiku": "Claude Haiku"}
BUILTIN = Path(__file__).resolve().parent / "builtin"
PACKAGE = Path(__file__).resolve().parent.parent  # built-in routines may take prompt files from anywhere in memoryd/
FILE = "routine.md"
DEFAULT_KICKOFF = "The time now is {now}. Do your routine completely, then end with one factual sentence about what you did."

_ID = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
_CLIENT = re.compile(r"^[a-z][a-z0-9_]{1,40}$")  # what ClientRegistry.mint accepts
_EVERY = re.compile(r"^every\s+(\d{1,4})\s*([mhd])$")
_UNITS = {"m": 60, "h": 3600, "d": 86400}
_REQUIRED = ("id", "name", "client_id", "purpose", "tools", "model", "timeout", "schedule", "on_by_default")
_OPTIONAL = ("group", "prompt_files", "kickoff", "description")


class RoutineError(ValueError):
    """Why a routine file was refused."""


@dataclass(frozen=True)
class Root:
    """A folder of routines. `origin` is builtin (ships with memoryd) or owner (approved by the owner). A built-in
    routine may take prompt files from anywhere in the memoryd package; an owner's routine only from its own folder."""

    path: Path
    origin: str = "owner"

    def include_base(self, folder: Path) -> Path:
        return PACKAGE if self.origin == "builtin" else folder


@dataclass(frozen=True)
class Routine:
    id: str
    name: str
    client_id: str
    purpose: str
    tools: tuple[str, ...]
    model: str
    timeout_s: int
    schedule: str
    on_by_default: bool
    prompt: str
    path: Path
    origin: str = "builtin"
    group: str | None = None
    kickoff: str | None = None
    description: str = ""
    prompt_files: tuple[str, ...] = field(default=())

    @property
    def every_s(self) -> int | None:
        return schedule_seconds(self.schedule)

    @property
    def switch(self) -> str:
        """The key the owner's on/off choice is stored under: the group, when the routine belongs to one."""
        return self.group or self.id

    def first_message(self, now_iso: str) -> str:
        return (self.kickoff or DEFAULT_KICKOFF).replace("{now}", now_iso)

    def declaration(self) -> dict:
        """The front matter as the owner's console shows it (the prompt is served separately: it is long)."""
        return {"id": self.id, "name": self.name, "description": self.description, "client_id": self.client_id,
                "purpose": self.purpose, "tools": list(self.tools), "model": self.model, "timeout_s": self.timeout_s,
                "schedule": self.schedule, "on_by_default": self.on_by_default, "group": self.group, "origin": self.origin,
                "prompt_files": list(self.prompt_files)}


@dataclass
class Loaded:
    routines: dict[str, Routine] = field(default_factory=dict)  # in load order: roots in order, ids sorted in each
    refused: list[dict] = field(default_factory=list)  # [{"path", "id"?, "reason"}]


def schedule_seconds(schedule: str) -> int | None:
    """Seconds between runs, or None for manual. Raises RoutineError for anything else."""
    s = (schedule or "").strip().lower()
    if s == "manual":
        return None
    if s == "daily":
        return 86400
    if s == "weekly":
        return 7 * 86400
    m = _EVERY.match(s)
    if m and int(m.group(1)) > 0:
        n = int(m.group(1)) * _UNITS[m.group(2)]
        if n >= 60:
            return n
    raise RoutineError(f"schedule must be manual, daily, weekly, or every <n>m|h|d of at least a minute; not {schedule!r}")


def split_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        raise RoutineError("the file must start with front matter between --- lines")
    end = text.find("\n---\n", 3)  # from the opening line's own newline, so an empty front matter is found too
    if end < 0:
        if text.endswith("\n---"):
            end = len(text) - 4
        else:
            raise RoutineError("the front matter is not closed with a --- line")
    try:
        meta = yaml.safe_load(text[4:end + 1])
    except yaml.YAMLError as e:
        raise RoutineError(f"the front matter is not valid YAML: {str(e).splitlines()[0]}") from None
    if not isinstance(meta, dict):
        raise RoutineError("the front matter must be a mapping of fields")
    return meta, text[end + 5:]


def parse(path: Path, root: Root, *, registry=None, purposes: Iterable[str] | None) -> Routine:
    """One routine file, validated in full. Raises RoutineError with the reason; returns nothing partial. `purposes`
    None: the policy file is invalid (memoryd is locked, nothing runs), so the purpose is checked once it is valid."""
    from ..tools import REGISTRY

    registry = registry or REGISTRY
    meta, body = split_front_matter(path.read_text(encoding="utf-8"))
    unknown = sorted(set(meta) - set(_REQUIRED) - set(_OPTIONAL))
    if unknown:
        raise RoutineError(f"unknown field(s): {', '.join(unknown)}")
    missing = [k for k in _REQUIRED if meta.get(k) is None]
    if missing:
        raise RoutineError(f"missing field(s): {', '.join(missing)}")
    rid, cid, purpose = meta["id"], meta["client_id"], meta["purpose"]
    if not isinstance(rid, str) or not _ID.match(rid):
        raise RoutineError("id must be lowercase letters, digits and hyphens, starting with a letter (2–41 characters)")
    if rid != path.parent.name:
        raise RoutineError(f"id {rid!r} must be the name of its folder ({path.parent.name!r})")
    if not isinstance(meta["name"], str) or not meta["name"].strip():
        raise RoutineError("name must be a non-empty string")
    if not isinstance(cid, str) or not _CLIENT.match(cid) or not is_own(cid):
        raise RoutineError(f"client_id {cid!r} is not one of Memory Layer's own agents (own_agents.py); a routine never "
                           "runs as an outside agent")
    if not isinstance(purpose, str) or (purposes is not None and purpose not in set(purposes)):
        raise RoutineError(f"purpose {purpose!r} is not in the policy")
    tools = meta["tools"]
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) for t in tools) or len(set(tools)) != len(tools):
        raise RoutineError("tools must be a non-empty list of distinct tool names")
    for t in tools:
        if t not in registry.tools:
            raise RoutineError(f"tool {t!r} is not in the tool registry")
        if not registry.get(t).callable_by(cid):
            raise RoutineError(f"tool {t!r} may not be called by {cid}")
    if meta["model"] not in MODELS:
        raise RoutineError(f"model must be one of {', '.join(MODELS)}")
    timeout = meta["timeout"]
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 10 <= timeout <= 7200:
        raise RoutineError("timeout must be a whole number of seconds from 10 to 7200")
    if not isinstance(meta["schedule"], str):
        raise RoutineError("schedule must be a string")
    schedule_seconds(meta["schedule"])
    if not isinstance(meta["on_by_default"], bool):
        raise RoutineError("on_by_default must be true or false")
    group = meta.get("group")
    if group is not None and (not isinstance(group, str) or not _ID.match(group)):
        raise RoutineError("group must be lowercase letters, digits and hyphens")
    for k in ("kickoff", "description"):
        if meta.get(k) is not None and not isinstance(meta[k], str):
            raise RoutineError(f"{k} must be a string")
    files = meta.get("prompt_files") or []
    if not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
        raise RoutineError("prompt_files must be a list of paths")
    base = root.include_base(path.parent).resolve()
    parts = []
    for f in files:
        p = (base / f).resolve()
        if not p.is_relative_to(base):
            raise RoutineError(f"prompt file {f!r} is outside {'the memoryd package' if root.origin == 'builtin' else 'its routine folder'}")
        if not p.is_file():
            raise RoutineError(f"prompt file {f!r} does not exist")
        parts.append(p.read_text(encoding="utf-8"))
    if body.strip():
        parts.append(body.lstrip("\n"))
    prompt = "\n\n".join(parts)
    if not prompt.strip():
        raise RoutineError("the routine has no prompt: write it as the body, or name prompt_files")
    return Routine(id=rid, name=meta["name"].strip(), client_id=cid, purpose=purpose, tools=tuple(tools), model=meta["model"],
                   timeout_s=timeout, schedule=meta["schedule"].strip(), on_by_default=meta["on_by_default"], prompt=prompt,
                   path=path, origin=root.origin, group=group, kickoff=meta.get("kickoff"),
                   description=(meta.get("description") or "").strip(), prompt_files=tuple(files))


def load(roots: Iterable[Root], *, purposes: Iterable[str] | None, registry=None) -> Loaded:
    """Every routine under the roots, in order. A routine id or client id already taken by an earlier file is refused
    (an owner's routine cannot replace a built-in one, and two routines never share a token); so is a group member whose
    schedule or default differs from the group's first member, because a group is switched and scheduled as one."""
    purposes = set(purposes) if purposes is not None else None
    out = Loaded()
    clients: dict[str, str] = {}
    for root in roots:
        if not Path(root.path).is_dir():
            continue
        for path in sorted(Path(root.path).glob(f"*/{FILE}")):
            try:
                r = parse(path, root, registry=registry, purposes=purposes)
                if r.id in out.routines:
                    raise RoutineError(f"routine id {r.id!r} is already declared by {out.routines[r.id].path}")
                if r.client_id in clients:
                    raise RoutineError(f"client_id {r.client_id!r} is already used by routine {clients[r.client_id]!r}")
                first = next((x for x in out.routines.values() if r.group and x.group == r.group), None)
                if first and (first.schedule, first.on_by_default) != (r.schedule, r.on_by_default):
                    raise RoutineError(f"group {r.group!r}: schedule and on_by_default must match {first.id!r}")
            except (RoutineError, OSError, UnicodeDecodeError) as e:
                out.refused.append({"path": str(path), "id": path.parent.name, "reason": str(e)})
                continue
            out.routines[r.id] = r
            clients[r.client_id] = r.id
    return out


def default_roots(home: Path | None) -> list[Root]:
    roots = [Root(BUILTIN, "builtin")]
    if home is not None:
        roots.append(Root(Path(home) / "routines", "owner"))
    return roots
