"""The owner's projects: a name and a scope that says which of the owner's moments belong to it. Local only.

`<home>/team/projects.json` (0600) holds each project's definition: the owner's own words (a name, apps, sites, window
patterns and keywords), never anything from memory. It never leaves the machine: only a project's name travels, inside
the sealed notes the owner publishes. A teammate's note names a project by its name; it matches one of the owner's
projects when the names are equal, case aside.

What the scope means, in one rule (`covers`, and the same rule in SQL, `clause`):
  where  the moment's app is one of the apps, or its site is one of the sites (screen and input moments only);
         with no apps and no sites, anywhere
  what   its window title matches one of the window patterns, or its text contains one of the keywords;
         with no patterns and no keywords, anything
  A moment belongs to the project when it passes both. It is always inside a reader's own grant as well: the project
  narrows an agent's access, never widens it.

The project agent (memoryd/tools/team_digest.py) reads only through this scope: the clause is appended to the agent's
compiled grant, so a moment outside the project never reaches ranking, a limit or the model, and its citations are
checked by the catalog's own resolver with `covers` added to what it may see.
"""

from __future__ import annotations

import fnmatch
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from ..capture import Moment
from ..db import iso, to_us
from ..files import read_json, secure_dir, write_json
from ..policy import Exclusions, Grant, domain_matches, domain_of
from ..scope import Clause, CompiledScope, compile_scope
from ..workflows.evidence import Resolver
from .service import TeamError

FORMAT = 1
MAX_NAME, MAX_RULES, MAX_RULE = 80, 30, 80
_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
VISUAL = ("screen", "input")
WEEK = timedelta(days=7)


class ProjectError(TeamError):
    """A project the owner cannot save as given (400), one that does not exist (404) or a name already taken (409)."""


def ascii_lower(s: str) -> str:
    """Lower case as SQLite's lower() does it (ASCII only), so the SQL rule and the Python rule agree on every text."""
    return s.translate(_ASCII_LOWER)


def _list(raw, name: str, clean: Callable[[str], str | None]) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [x for x in re.split(r"[,\n]", raw)]
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ProjectError(f"{name} is a list of words")
    out: list[str] = []
    for x in raw:
        v = clean(x.strip())
        if v and v not in out:
            out.append(v)
    if len(out) > MAX_RULES:
        raise ProjectError(f"Keep {name} to {MAX_RULES} entries.")
    return out


def _app(x: str) -> str | None:
    if len(x) > MAX_RULE:
        raise ProjectError(f"An app name is at most {MAX_RULE} characters.")
    return x or None


def _site(x: str) -> str | None:
    if not x:
        return None
    d = x.lower().removeprefix("https://").removeprefix("http://").split("/")[0].removeprefix("www.")
    if not _DOMAIN.match(d):
        raise ProjectError(f"“{x}” is not a site: write a domain such as github.com (no path or wildcard).")
    return d


def _window(x: str) -> str | None:
    if not x:
        return None
    if "[" in x or "]" in x or len(x) > MAX_RULE:
        raise ProjectError("A window pattern uses * and ? only, and is at most 80 characters.")
    x = x.lower()
    return x if any(c in x for c in "*?") else f"*{x}*"  # a plain word means "a title containing it"


def _keyword(x: str) -> str | None:
    if not x:
        return None
    if not 2 <= len(x) <= MAX_RULE:
        raise ProjectError("A keyword is 2 to 80 characters.")
    return ascii_lower(x)


def clean(raw: dict) -> dict:
    """A project definition as the owner gave it, validated: {name, apps, sites, windows, keywords}."""
    if not isinstance(raw, dict):
        raise ProjectError("A project is {name, apps, sites, windows, keywords}.")
    extra = set(raw) - {"name", "apps", "sites", "windows", "keywords"}
    if extra:
        raise ProjectError(f"Unknown field(s): {', '.join(sorted(extra))}.")
    name = " ".join(str(raw.get("name") or "").split())
    if not name or len(name) > MAX_NAME:
        raise ProjectError(f"Give the project a name of 1 to {MAX_NAME} characters.")
    p = {"name": name, "apps": _list(raw.get("apps"), "apps", _app), "sites": _list(raw.get("sites"), "sites", _site),
         "windows": _list(raw.get("windows"), "window patterns", _window),
         "keywords": _list(raw.get("keywords"), "keywords", _keyword)}
    if not any(p[k] for k in ("apps", "sites", "windows", "keywords")):
        raise ProjectError("Say which moments belong to the project: at least one app, site, window pattern or keyword.")
    return p


# ---------------------------------------------------------------------------------------------- the rule
def covers(p: dict, m: Moment) -> bool:
    """Whether a moment belongs to the project (the Python form of `clause`; tests hold the two equal)."""
    apps = {a.lower() for a in p.get("apps") or []}
    sites = p.get("sites") or []
    if apps or sites:
        if m.source not in VISUAL:
            return False
        d = domain_of(m.url) if m.url else None
        if not ((m.app or "").lower() in apps or (d is not None and sites and domain_matches(d, sites))):
            return False
    globs, words = p.get("windows") or [], p.get("keywords") or []
    if globs or words:
        title = (m.window or "").lower()
        text = ascii_lower(m.text or "")
        if not ((m.source in VISUAL and any(fnmatch.fnmatchcase(title, g) for g in globs)) or any(w in text for w in words)):
            return False
    return True


def clause(p: dict) -> Clause:
    """The project's rule as one SQL clause over `moments m` (same rule as `covers`), reason `outside_project`."""
    where, params = [], []
    apps = sorted({a.lower() for a in p.get("apps") or []})
    if apps:
        where.append(f"m.app_lc IN ({','.join('?' * len(apps))})")
        params += apps
    for d in p.get("sites") or []:
        where.append("(m.url IS NOT NULL AND (m.domain = ? OR m.domain GLOB ?))")
        params += [d, "*." + d]
    parts = []
    if where:
        parts.append(f"(m.source IN ('screen','input') AND ({' OR '.join(where)}))")
    what, wparams = [], []
    for g in p.get("windows") or []:
        what.append("(m.source IN ('screen','input') AND m.window_lc GLOB ?)")
        wparams.append(g)
    for w in p.get("keywords") or []:
        what.append("instr(lower(m.text), ?) > 0")
        wparams.append(w)
    if what:
        parts.append(f"({' OR '.join(what)})")
    return Clause("outside_project", " AND ".join(parts) or "1", tuple(params + wparams))


def scoped(g: Grant, start: datetime, end: datetime, exclusions: Exclusions | None, p: dict) -> CompiledScope:
    """A grant narrowed to a project: the grant's own compiled scope with the project's clause added."""
    s = compile_scope(g, start, end, exclusions)
    return CompiledScope((*s.clauses, clause(p)), s.start, s.end)


class ProjectResolver(Resolver):
    """The catalog's citation check (workflows/evidence.py: a moment captured in that second, in that app, inside the
    reader's grant), with one more rule for what the reader may see: the moment belongs to the project."""

    def __init__(self, index, grant: Grant, start: datetime, end: datetime, exclusions: Exclusions | None, project: dict):
        super().__init__(index, grant, start, end, exclusions)
        self.project = project

    def sees(self, m: Moment) -> bool:
        return super().sees(m) and covers(self.project, m)


def _plain(xs: list[str], quote: bool = False) -> str:
    xs = [f"“{x}”" if quote else x for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " or " + xs[-1]


def describe(p: dict) -> str:
    """The scope in one plain sentence, for the console."""
    where = []
    if p.get("apps"):
        where.append(f"in {_plain(p['apps'])}")
    if p.get("sites"):
        where.append(f"on {_plain(p['sites'])}")
    what = []
    if p.get("windows"):
        what.append(f"whose window title matches {_plain(p['windows'], True)}")
    if p.get("keywords"):
        what.append(f"that mention {_plain(p['keywords'], True)}")
    head = "Moments " + " or ".join(where) if where else "Any moment"
    return head + (" " + " or ".join(what) if what else "") + "."


# ---------------------------------------------------------------------------------------------- the store
class Projects:
    """The owner's project definitions. Writes hold the team state's lock (`write` is TeamService._writing)."""

    def __init__(self, path: Path, *, clock: Callable[[], datetime], write, publish: Callable[[str], None] | None = None):
        self.path = Path(path)
        self.clock, self._writing, self._publish = clock, write, publish

    def _data(self) -> dict:
        d = read_json(self.path, None)
        if not isinstance(d, dict) or d.get("format") != FORMAT or not isinstance(d.get("projects"), dict):
            d = {"format": FORMAT, "projects": {}}
        return d

    def _save(self, d: dict) -> None:
        secure_dir(self.path.parent)
        write_json(self.path, d)

    def paths(self) -> list[Path]:
        return [self.path] if self.path.exists() else []

    def list(self) -> list[dict]:
        return sorted(self._data()["projects"].values(), key=lambda p: p["name"].lower())

    def get(self, pid: str) -> dict | None:
        p = self._data()["projects"].get(pid or "")
        return dict(p) if p else None

    def require(self, pid: str) -> dict:
        p = self.get(pid)
        if p is None:
            raise ProjectError("No project with that id.", 404)
        return p

    def named(self, name: str | None) -> dict | None:
        key = " ".join(str(name or "").split()).casefold()
        return next((p for p in self.list() if p["name"].casefold() == key), None) if key else None

    def _taken(self, d: dict, name: str, pid: str | None) -> None:
        if any(p["name"].casefold() == name.casefold() and p["id"] != pid for p in d["projects"].values()):
            raise ProjectError("You already have a project with that name.", 409)

    def create(self, raw: dict) -> dict:
        p = clean(raw)
        with self._writing():
            d = self._data()
            self._taken(d, p["name"], None)
            now = iso(self.clock())
            p = {"id": uuid.uuid4().hex[:12], **p, "created": now, "updated": now}
            d["projects"][p["id"]] = p
            self._save(d)
        self._changed()
        return dict(p)

    def update(self, pid: str, raw: dict) -> dict:
        p = clean(raw)
        with self._writing():
            d = self._data()
            old = d["projects"].get(pid or "")
            if old is None:
                raise ProjectError("No project with that id.", 404)
            self._taken(d, p["name"], pid)
            old.update(p, updated=iso(self.clock()))
            self._save(d)
        self._changed()
        return dict(old)

    def delete(self, pid: str) -> dict:
        with self._writing():
            d = self._data()
            p = d["projects"].pop(pid or "", None)
            if p is None:
                raise ProjectError("No project with that id.", 404)
            self._save(d)
        self._changed()
        return p

    def _changed(self) -> None:
        if self._publish is not None:
            self._publish("projects")


def week_counts(index, p: dict, now: datetime, digest_grant: Grant | None, exclusions: Exclusions | None) -> dict:
    """How many of the owner's moments of the last 7 days the project covers, and how many of those the project agent
    could read (its grant narrowed to the project). Counts only: nothing is read out."""
    lo, hi = now - WEEK, now
    c = clause(p)
    conn = index.db.conn()
    total = conn.execute(f"SELECT count(*) FROM moments m WHERE m.ts BETWEEN ? AND ? AND ({c.sql})",
                         [to_us(lo), to_us(hi), *c.params]).fetchone()[0]
    readable = None
    if digest_grant is not None:
        s = scoped(digest_grant, max(lo, now - timedelta(hours=digest_grant.max_lookback_hours)), hi, exclusions, p)
        readable = conn.execute(f"SELECT count(*) FROM moments m WHERE {s.where}", s.params).fetchone()[0]
    return {"moments": total, "readable": readable, "from": iso(lo), "to": iso(hi)}
