"""Policy: deny-by-default grants keyed by (agent, purpose), loaded from policy.yaml.

Phase 1 adds three things:
- `ingest`: what is masked before anything is stored, and what is never stored at all (exclusions).
- `purposes.<p>.consent_grant`: the narrower scope an agent may *ask* for when it has no standing grant.
  The user approves or denies the request out of band (console or CLI), for a limited time.
- Stricter validation, so the SQL scope compiler and the Python oracle agree exactly: window globs may
  only use `*` and `?`, and site entries must be plain domain names.
"""

from __future__ import annotations

import fnmatch
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .redact import ALL_TYPES as REDACT_TYPES

SOURCES = {"screen", "audio", "input"}
FIELDS = {"time", "app", "window", "url", "speaker", "text", "source"}
_DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$")
GRANT_FIELDS = {"sources", "allow_apps", "allow_url_domains", "deny_window_globs", "max_lookback_hours", "fields", "max_items", "max_chars", "redact",
                "team_items"}
MAX_TEAM_ITEMS = 20
TOP_LEVEL = ("version", "default", "ingest", "purposes", "clients")


class PolicyError(ValueError):
    """Why a policy file was refused. The message names keys and values of the policy file, never memory content."""


class PolicyLocked(PolicyError):
    """The running memoryd's policy file is missing, unreadable or invalid, so memoryd is locked: nothing is released
    and nothing new is stored until the file is valid again. `state` is what /v1/status shows under `policy`; `last_valid`
    is the last policy that was in force (None when memoryd started locked)."""

    def __init__(self, state: dict, last_valid: "Policy | None" = None):
        super().__init__(f"The policy file has an error, so nothing is shared or stored until it is fixed: {state.get('error')}")
        self.state, self.last_valid = state, last_valid


def domain_of(url: str | None) -> str | None:
    """Lower-case host of a URL without a leading www., or None. Used at ingest and in the Python oracle."""
    if not url:
        return None
    try:
        host = urlparse(url if "://" in url else "https://" + url).hostname or ""
    except ValueError:
        return None
    return host.lower().removeprefix("www.") or None


def domain_matches(domain: str, allowed) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in allowed)


@dataclass(frozen=True)
class Grant:
    purpose: str
    sources: frozenset[str]
    allow_apps: frozenset[str] | None = None  # None = any app (still filtered by the other rules)
    allow_url_domains: frozenset[str] | None = None  # applies when a moment has a URL
    deny_window_globs: tuple[str, ...] = ()
    max_lookback_hours: int = 24
    fields: tuple[str, ...] = ("time", "app", "text")
    max_items: int = 5
    max_chars: int = 1200
    redact: tuple[str, ...] = ("EMAIL", "PHONE", "CARD", "API_KEY")
    # Team content (docs/team.md): how many items teammates published (and the owner's own) one answer may include.
    # 0, the default, is none. Their characters count against max_chars like everything else, and they are masked with
    # `redact`. A grant may have no memory sources at all when it includes team content (the team_context purpose).
    team_items: int = 0

    def to_dict(self) -> dict:
        d: dict = {
            "sources": sorted(self.sources),
            "deny_window_globs": list(self.deny_window_globs),
            "max_lookback_hours": self.max_lookback_hours,
            "fields": list(self.fields),
            "max_items": self.max_items,
            "max_chars": self.max_chars,
            "redact": list(self.redact),
        }
        if self.allow_apps is not None:
            d["allow_apps"] = sorted(self.allow_apps)
        if self.allow_url_domains is not None:
            d["allow_url_domains"] = sorted(self.allow_url_domains)
        if self.team_items:
            d["team_items"] = self.team_items
        return d


@dataclass(frozen=True)
class Exclusions:
    """Moments matching any rule are never stored, and are purged if they were stored before the rule existed."""

    apps: frozenset[str] = frozenset()  # lower-case
    window_globs: tuple[str, ...] = ()  # lower-case, * and ? only
    url_domains: frozenset[str] = frozenset()  # lower-case; subdomains match too

    @property
    def empty(self) -> bool:
        return not (self.apps or self.window_globs or self.url_domains)

    def matches(self, app: str | None, window: str | None, url: str | None) -> bool:
        if (app or "").lower() in self.apps:
            return True
        title = (window or "").lower()
        if any(fnmatch.fnmatchcase(title, g) for g in self.window_globs):
            return True
        d = domain_of(url)
        return bool(d and self.url_domains and domain_matches(d, self.url_domains))

    def sha256(self) -> str:
        raw = "|".join([",".join(sorted(self.apps)), ",".join(self.window_globs), ",".join(sorted(self.url_domains))])
        return hashlib.sha256(raw.encode()).hexdigest()

    def to_dict(self) -> dict:
        return {"apps": sorted(self.apps), "window_globs": list(self.window_globs), "url_domains": sorted(self.url_domains)}


@dataclass(frozen=True)
class IngestRules:
    redact: tuple[str, ...] = ("API_KEY", "CARD")
    exclude: Exclusions = Exclusions()
    retention_days: int | None = None  # moments older than this are deleted from memory.sqlite; None keeps them
    merge_similarity: float | None = 0.9  # merge near-identical grabs of one window (word overlap); None stores every grab


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str  # granted | unknown_client | purpose_not_granted | purpose_unknown
    grant: Grant | None = None


@dataclass
class Policy:
    version: int
    sha256: str
    purposes: dict[str, str]
    grants: dict[str, dict[str, Grant]] = field(default_factory=dict)
    consent_grants: dict[str, Grant] = field(default_factory=dict)
    ingest: IngestRules = IngestRules()
    path: str = ""

    def decide(self, client_id: str | None, purpose: str) -> Decision:
        """Standing grants only. Consent, pause and the order of checks live in the gate."""
        if client_id is None:
            return Decision(False, "unknown_client")
        if purpose not in self.purposes:
            return Decision(False, "purpose_unknown")
        grant = self.grants.get(client_id, {}).get(purpose)
        if grant is None:
            return Decision(False, "purpose_not_granted")
        return Decision(True, "granted", grant)

    def requestable(self, purpose: str) -> bool:
        return purpose in self.consent_grants

    def access_for(self, client_id: str) -> list[dict]:
        return [describe_access(g, self.purposes.get(p, "")) for p, g in sorted(self.grants.get(client_id, {}).items())]


def describe_access(g: Grant, description: str = "") -> dict:
    return {
        "purpose": g.purpose,
        "description": description,
        "sources": sorted(g.sources),
        "apps": sorted(g.allow_apps) if g.allow_apps is not None else "any",
        "sites": sorted(g.allow_url_domains) if g.allow_url_domains is not None else "any",
        "lookback_hours": g.max_lookback_hours,
        "fields": list(g.fields),
        "max_items": g.max_items,
        "max_chars": g.max_chars,
        "masked": list(g.redact),
        "team_items": g.team_items,
    }


_SOURCE_WORDS = {"screen": "screen text", "audio": "meeting audio", "input": "typing and clipboard"}
_MASK_WORDS = {"EMAIL": "emails", "PHONE": "phone numbers", "API_KEY": "keys", "CARD": "card numbers"}


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def scope_lines(g: Grant) -> list[str]:
    """Plain-English description of a grant, for the console, consent cards and the lens."""
    if not g.sources:  # a grant for team content alone
        return ["No memory: only what teammates published, and yours",
                f"Up to {g.team_items} team item{'s' if g.team_items != 1 else ''}, {g.max_chars} characters",
                *(["Masks " + _join([_MASK_WORDS.get(t, t.lower()) for t in g.redact])] if g.redact else [])]
    lines = [_join([_SOURCE_WORDS[s] for s in sorted(g.sources)]).capitalize() + " only"]
    visual = bool(g.sources & {"screen", "input"})
    if visual:
        lines.append("Apps: " + (", ".join(sorted(g.allow_apps)) if g.allow_apps is not None else "any"))
        if g.allow_url_domains is not None:
            lines.append("Sites: " + (", ".join(sorted(g.allow_url_domains)) or "none"))
        if g.deny_window_globs:
            lines.append("Hides windows matching " + ", ".join(g.deny_window_globs))
    h = g.max_lookback_hours
    lines.append(f"Last {h // 24} days" if h % 24 == 0 and h >= 48 else f"Last {h} hours" if h != 1 else "Last hour")
    lines.append(f"Up to {g.max_items} snippet{'s' if g.max_items != 1 else ''}, {g.max_chars} characters")
    lines.append("Releases " + _join(list(g.fields)))
    if g.redact:
        lines.append("Masks " + _join([_MASK_WORDS.get(t, t.lower()) for t in g.redact]))
    if g.team_items:
        lines.append(f"Also team content: up to {g.team_items} item{'s' if g.team_items != 1 else ''} teammates published, and yours")
    return lines


def _as_set(value, name: str, lower: bool = False) -> frozenset[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise PolicyError(f"{name} must be a list of strings")
    return frozenset((v.strip().lower() if lower else v.strip()) for v in value)


def _globs(value, name: str) -> tuple[str, ...]:
    globs = value or []
    if not isinstance(globs, list) or not all(isinstance(v, str) for v in globs):
        raise PolicyError(f"{name} must be a list of strings")
    for gl in globs:
        if "[" in gl or "]" in gl:
            raise PolicyError(f"{name}: '{gl}' uses [ ]; only * and ? are supported")
    return tuple(g.lower() for g in globs)


def _domains(value, name: str) -> frozenset[str] | None:
    ds = _as_set(value, name, lower=True)
    if ds is None:
        return None
    for d in ds:
        if not _DOMAIN.match(d):
            raise PolicyError(f"{name}: '{d}' is not a plain domain name (no scheme, path, port or wildcard)")
    return frozenset(d.removeprefix("www.") for d in ds)


def _grant(where: str, purpose: str, raw: dict) -> Grant:
    if not isinstance(raw, dict):
        raise PolicyError(f"{where} must be a mapping")
    extra = set(raw) - GRANT_FIELDS
    if extra:
        raise PolicyError(f"{where}: unknown field(s) {sorted(extra)}")
    sources = _as_set(raw.get("sources"), f"{where}.sources")
    team_items = raw.get("team_items", 0)
    if not isinstance(team_items, int) or isinstance(team_items, bool) or not 0 <= team_items <= MAX_TEAM_ITEMS:
        raise PolicyError(f"{where}.team_items must be a whole number from 0 (no team content) to {MAX_TEAM_ITEMS}")
    if sources is None or not sources <= SOURCES or (not sources and not team_items):
        raise PolicyError(f"{where}.sources must be a non-empty subset of {sorted(SOURCES)} "
                          "(or empty, for a grant of team content alone: team_items)")
    fields = tuple(raw.get("fields", ["time", "app", "text"]))
    if not set(fields) <= FIELDS or "text" not in fields:
        raise PolicyError(f"{where}.fields must include 'text' and only use {sorted(FIELDS)}")
    lookback = int(raw.get("max_lookback_hours", 24))
    if not 1 <= lookback <= 720:
        raise PolicyError(f"{where}.max_lookback_hours must be 1..720")
    max_items = int(raw.get("max_items", 5))
    max_chars = int(raw.get("max_chars", 1200))
    if not 1 <= max_items <= 100 or not 100 <= max_chars <= 60000:
        raise PolicyError(f"{where}: max_items must be 1..100 and max_chars 100..60000")
    redact_types = tuple(t.upper() for t in raw.get("redact", ["EMAIL", "PHONE", "CARD", "API_KEY"]))
    if not set(redact_types) <= set(REDACT_TYPES):
        raise PolicyError(f"{where}.redact may only use {sorted(REDACT_TYPES)}")
    return Grant(
        purpose=purpose,
        sources=sources,
        allow_apps=_as_set(raw.get("allow_apps"), f"{where}.allow_apps"),
        allow_url_domains=_domains(raw.get("allow_url_domains"), f"{where}.allow_url_domains"),
        deny_window_globs=_globs(raw.get("deny_window_globs"), f"{where}.deny_window_globs"),
        max_lookback_hours=lookback,
        fields=fields,
        max_items=max_items,
        max_chars=max_chars,
        redact=redact_types,
        team_items=team_items,
    )


def grant_from_dict(purpose: str, raw: dict) -> Grant:
    """Rebuild a grant from a stored snapshot (consent approvals keep the scope the user saw)."""
    return _grant(f"snapshot.{purpose}", purpose, raw)


def _ingest(raw) -> IngestRules:
    raw = raw or {}
    if not isinstance(raw, dict) or set(raw) - {"redact", "exclude", "retention_days", "merge_similarity"}:
        raise PolicyError("ingest may only contain redact, exclude, retention_days and merge_similarity")
    merge = raw.get("merge_similarity", 0.9)
    if merge is not None and (not isinstance(merge, (int, float)) or not 0.5 <= merge <= 1.0):
        raise PolicyError("ingest.merge_similarity must be between 0.5 and 1.0, or null to store every grab")
    retention = raw.get("retention_days")
    if retention is not None and (not isinstance(retention, int) or not 1 <= retention <= 3650):
        raise PolicyError("ingest.retention_days must be a whole number of days from 1 to 3650")
    redact_types = tuple(t.upper() for t in raw.get("redact", ["API_KEY", "CARD"]))
    if not set(redact_types) <= set(REDACT_TYPES):
        raise PolicyError(f"ingest.redact may only use {sorted(REDACT_TYPES)}")
    ex = raw.get("exclude") or {}
    if not isinstance(ex, dict) or set(ex) - {"apps", "window_globs", "url_domains"}:
        raise PolicyError("ingest.exclude may only contain apps, window_globs and url_domains")
    return IngestRules(
        retention_days=retention,
        merge_similarity=float(merge) if merge is not None else None,
        redact=redact_types,
        exclude=Exclusions(
            apps=_as_set(ex.get("apps") or [], "ingest.exclude.apps", lower=True) or frozenset(),
            window_globs=_globs(ex.get("window_globs"), "ingest.exclude.window_globs"),
            url_domains=_domains(ex.get("url_domains") or [], "ingest.exclude.url_domains") or frozenset(),
        ),
    )


def _mapping(value, where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PolicyError(f"{where} must be a mapping")
    return value


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PolicyError(f"the policy file {path} does not exist") from None
    except IsADirectoryError:
        raise PolicyError(f"the policy file {path} is a folder, not a file") from None
    except PermissionError:
        raise PolicyError(f"the policy file {path} cannot be read (permission denied)") from None
    except UnicodeDecodeError:
        raise PolicyError(f"the policy file {path} is not UTF-8 text") from None
    except OSError as e:
        raise PolicyError(f"the policy file {path} cannot be read ({e.strerror or type(e).__name__})") from None


def _yaml(text: str):
    """The file's YAML. A syntax error is reported by where it is, never with the file's lines quoted."""
    try:
        return yaml.safe_load(text)
    except yaml.MarkedYAMLError as e:
        mark = e.problem_mark or e.context_mark
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise PolicyError(f"not valid YAML{where}: {e.problem or e.context or 'syntax error'}") from None
    except yaml.YAMLError as e:
        raise PolicyError(f"not valid YAML: {type(e).__name__}") from None


def load_policy(path: Path) -> Policy:
    """Read and validate the policy file. Every way it can be wrong (missing, unreadable, not YAML, an unknown key at
    any level, a wrong type) raises PolicyError with a message that names the key, never a traceback."""
    path = Path(path)
    text = _read(path)
    raw = _yaml(text)
    raw = _mapping(raw, "the policy file")
    unknown = sorted(str(k) for k in set(raw) - set(TOP_LEVEL))
    if unknown:  # a mistyped section name would otherwise do nothing, silently
        raise PolicyError(f"unknown top-level key(s) {unknown}; the policy file may only contain {', '.join(TOP_LEVEL)}")
    if raw.get("default", "deny") != "deny":
        raise PolicyError("default must be 'deny'")
    try:
        version = int(raw.get("version", 1))
    except (TypeError, ValueError):
        raise PolicyError("version must be a whole number") from None
    try:
        return _parse(raw, text, version, path)
    except PolicyError:
        raise
    except (AttributeError, TypeError, ValueError) as e:  # a value of the wrong type somewhere a check does not name
        raise PolicyError(f"a value has the wrong type ({type(e).__name__}); check the file against policy/policy.yaml") from None


def _parse(raw: dict, text: str, version: int, path: Path) -> Policy:
    purposes: dict[str, str] = {}
    consent: dict[str, Grant] = {}
    for p, body in _mapping(raw.get("purposes"), "purposes").items():
        body = _mapping(body, f"purposes.{p}")
        if set(body) - {"description", "consent_grant"}:
            raise PolicyError(f"purposes.{p}: unknown field(s) {sorted(set(body) - {'description', 'consent_grant'})}")
        purposes[p] = body.get("description", "")
        if body.get("consent_grant") is not None:
            consent[p] = _grant(f"purposes.{p}.consent_grant", p, body["consent_grant"])
    grants: dict[str, dict[str, Grant]] = {}
    for client, body in _mapping(raw.get("clients"), "clients").items():
        body = _mapping(body, f"clients.{client}")
        if set(body) - {"grants"}:
            raise PolicyError(f"clients.{client}: unknown field(s) {sorted(set(body) - {'grants'})}")
        for purpose, g in _mapping(body.get("grants"), f"clients.{client}.grants").items():
            if purpose not in purposes:
                raise PolicyError(f"clients.{client}.grants.{purpose}: purpose is not in the catalogue")
            grants.setdefault(client, {})[purpose] = _grant(f"clients.{client}.grants.{purpose}", purpose, g)
    return Policy(
        version=version,
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        purposes=purposes,
        grants=grants,
        consent_grants=consent,
        ingest=_ingest(raw.get("ingest")),
        path=str(path),
    )
