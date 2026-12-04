"""A team space is a folder every member can reach (a git repository, a synced drive, a network share):

    team.json                               {format, id, name, created}
    members/<member_id>.json                one self-signed card per member
    items/<member_id>/<item_id>.json        that member's items (only they write here)
    withdrawn/<member_id>/<item_id>.json    that member's withdrawals

memoryd only reads and writes files here; it never syncs the folder. Anyone with write access to the folder can add,
change or delete files, so everything read from it is untrusted: size-capped, regular files only (no symlinks), parsed
defensively, and accepted only after `check_item` / `check_withdrawal` pass. Each member writes only under their own
id, so two members never edit the same file and any sync tool merges cleanly.

Files here are written 0644 in 0755 folders (not memoryd's usual 0600/0700): on a shared network folder teammates'
accounts must be able to read them. Nothing here is readable without a key: items are sealed and cards are public.
"""

from __future__ import annotations

import json
import os
import re
import stat
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..files import write_atomic
from .crypto import FORMAT, MAX_PLAINTEXT, CryptoError, KeyCommitmentError, Keys, canonical, open_body, signed_bytes, unwrap_key, verify
from .identity import card_keys, card_problem

HEX32 = re.compile(r"^[0-9a-f]{32}$")
ITEM_KINDS = ("workflow", "skill", "note")
HEADER_FIELDS = ("space", "id", "version", "kind", "author", "created")
MAX_FILE = 1024 * 1024  # a sealed 256 KB body in base64 plus wraps for a large roster fits well inside this
MAX_SMALL = 16 * 1024  # team.json, cards and withdrawals
MAX_VERSION = 2**31
SHARED_MODE, SHARED_DIR_MODE = 0o644, 0o755


class SpaceError(ValueError):
    pass


@dataclass
class Rejection:
    code: str  # unreadable | malformed | wrong_place | unpinned | bad_signature | rollback | conflict | no_key | bad_key | bad_body | mismatch | withdrawn
    reason: str

    def as_dict(self, file: str) -> dict:
        return {"file": file, "code": self.code, "reason": self.reason}


def new_id() -> str:
    return uuid.uuid4().hex


def read_untrusted(path: Path, limit: int = MAX_FILE):
    """Parse one file from the folder, or raise Rejection: regular files only, and never more than `limit` bytes read."""
    try:
        st = os.lstat(path)
    except OSError as e:
        raise _reject("unreadable", f"cannot read the file ({e.strerror})") from e
    if not stat.S_ISREG(st.st_mode):
        raise _reject("unreadable", "not a regular file (links and folders are ignored)")
    if st.st_size > limit:
        raise _reject("unreadable", f"the file is {st.st_size} bytes; the limit is {limit}")
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            raise _reject("unreadable", f"the file is over the {limit} byte limit")
        return json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as e:
        raise _reject("unreadable", "the file is not JSON") from e


class RejectedFile(Exception):
    def __init__(self, rejection: Rejection):
        super().__init__(rejection.reason)
        self.rejection = rejection


def _reject(code: str, reason: str) -> RejectedFile:
    return RejectedFile(Rejection(code, reason))


class SpaceFolder:
    """The files of one space. Reading never trusts them; writing touches only this member's own files."""

    def __init__(self, path: Path | str):
        self.path = Path(path).expanduser().resolve()

    # ------------------------------------------------------------------ the space
    @property
    def team_json(self) -> Path:
        return self.path / "team.json"

    def reachable(self) -> bool:
        return self.path.is_dir()

    def info(self) -> dict:
        if not self.reachable():
            raise SpaceError(f"The space folder {self.path} is not reachable.")
        try:
            t = read_untrusted(self.team_json, MAX_SMALL)
        except RejectedFile as e:
            raise SpaceError(f"{self.team_json} is not a team space ({e.rejection.reason}).") from e
        if not (isinstance(t, dict) and _exactly(t.get("format"), FORMAT) and isinstance(t.get("id"), str) and HEX32.match(t["id"])
                and isinstance(t.get("name"), str) and 0 < len(t["name"]) <= 120):
            raise SpaceError(f"{self.team_json} is not a team space this version of Memory Layer understands.")
        return {"id": t["id"], "name": t["name"], "created": t.get("created") if isinstance(t.get("created"), str) else None}

    def create(self, name: str, created: str) -> dict:
        if self.team_json.exists():
            raise SpaceError(f"{self.path} is already a team space: join it instead.")
        self.path.mkdir(parents=True, exist_ok=True)
        info = {"format": FORMAT, "id": new_id(), "name": name, "created": created}
        self._write(self.team_json, info)
        return self.info()

    # ------------------------------------------------------------------ writing (own files only)
    def _write(self, path: Path, value: dict) -> None:
        """Crash-safe write of one of this member's files. Folders it creates are 0755; an existing folder keeps the
        mode its owner gave it (write_atomic makes the folder it writes into private, so that mode is put back)."""
        chain = []
        for d in (path.parent, *path.parent.parents):
            if d == self.path.parent:
                break
            if d.is_symlink():
                raise SpaceError(f"{d} is a link; Memory Layer only writes into real folders of the space.")
            chain.append(d)
        created = []
        for d in reversed(chain):
            if not d.exists():
                d.mkdir()
                created.append(d)
        keep = None if path.parent in created else path.parent.stat().st_mode & 0o7777
        write_atomic(path, canonical(value), mode=SHARED_MODE)
        for d, mode in [(d, SHARED_DIR_MODE) for d in created] + ([(path.parent, keep)] if keep is not None else []):
            try:
                d.chmod(mode)
            except OSError:
                pass

    def write_card(self, card: dict) -> None:
        self._write(self.path / "members" / f"{card['member_id']}.json", card)

    def write_item(self, item: dict) -> int:
        h = item["header"]
        path = self.item_path(h["author"], h["id"])
        data = canonical(item)
        self._write(path, item)
        return len(data)

    def write_withdrawal(self, w: dict) -> None:
        h = w["header"]
        self._write(self.path / "withdrawn" / h["author"] / f"{h['id']}.json", w)

    def remove_item(self, author: str, item_id: str) -> bool:
        p = self.item_path(author, item_id)
        try:
            p.unlink()
            return True
        except FileNotFoundError:
            return False

    def item_path(self, author: str, item_id: str) -> Path:
        return self.path / "items" / author / f"{item_id}.json"

    def withdrawal_path(self, author: str, item_id: str) -> Path:
        return self.path / "withdrawn" / author / f"{item_id}.json"

    # ------------------------------------------------------------------ reading (everything untrusted)
    def cards(self) -> tuple[dict, list[dict]]:
        """Valid cards by member id, and every card file that was not valid, with its reason."""
        out, bad = {}, []
        for p in self._files(self.path / "members"):
            mid = p.stem
            try:
                card = read_untrusted(p, MAX_SMALL)
            except RejectedFile as e:
                bad.append(e.rejection.as_dict(self.rel(p)))
                continue
            why = card_problem(card, mid)
            if why:
                bad.append(Rejection("malformed", why).as_dict(self.rel(p)))
            else:
                out[mid] = card
        return out, bad

    def own_items(self, member_id: str) -> list[Path]:
        return self._files(self.path / "items" / member_id)

    def files(self, top: str) -> list[tuple[str, str, Path]]:
        """(author, item id, path) under items/ or withdrawn/, in a stable order."""
        out = []
        root = self.path / top
        if not root.is_dir() or root.is_symlink():
            return out
        for d in sorted(root.iterdir()):
            if d.is_symlink() or not d.is_dir():
                continue
            for p in self._files(d):
                out.append((d.name, p.stem, p))
        return out

    def _files(self, d: Path) -> list[Path]:
        if not d.is_dir() or d.is_symlink():
            return []
        return sorted(p for p in d.iterdir() if p.suffix == ".json" and not p.name.startswith("."))

    def rel(self, p: Path) -> str:
        try:
            return str(p.relative_to(self.path))
        except ValueError:
            return str(p)


# ---------------------------------------------------------------------------------------------- acceptance
def _exactly(value, expected) -> bool:
    """Equal and of the same type: in Python `True == 1` and `1.0 == 1`, which a format or version check must not accept."""
    return type(value) is type(expected) and value == expected


def _header_problem(h, *, space_id: str, author: str, item_id: str, withdrawal: bool) -> Rejection | None:
    if not isinstance(h, dict) or set(h) != set(HEADER_FIELDS):
        return Rejection("malformed", "the header does not have the header fields")
    if not all(isinstance(h[k], str) for k in ("space", "id", "kind", "author", "created")) or len(h["created"]) > 40:
        return Rejection("malformed", "the header's fields are malformed")
    v = h["version"]
    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v < MAX_VERSION:
        return Rejection("malformed", "the header's version is not a positive whole number")
    if withdrawal != (h["kind"] == "withdrawal") or (not withdrawal and h["kind"] not in ITEM_KINDS):
        return Rejection("malformed", f"the header's kind {h['kind'][:20]!r} does not belong here")
    if h["space"] != space_id:
        return Rejection("wrong_place", "the item belongs to another space")
    if h["author"] != author:
        return Rejection("wrong_place", "the item is filed under another member's folder")
    if h["id"] != item_id:
        return Rejection("wrong_place", "the item's id is not its file name")
    return None


def check_withdrawal(raw, *, space_id: str, author: str, item_id: str, card: dict | None) -> Rejection | None:
    """None when this is the author's own signed withdrawal of that item in this space."""
    if not isinstance(raw, dict) or set(raw) != {"format", "header", "sig"} or not _exactly(raw["format"], FORMAT):
        return Rejection("malformed", "not a withdrawal in a format this version understands")
    bad = _header_problem(raw["header"], space_id=space_id, author=author, item_id=item_id, withdrawal=True)
    if bad:
        return bad
    if card is None:
        return Rejection("unpinned", "no valid card for the author, so the withdrawal cannot be checked")
    try:
        verify(card_keys(card)[0], raw["sig"], signed_bytes(raw["header"], None))
    except CryptoError as e:
        return Rejection("bad_signature", "the withdrawal's signature does not verify" + ("" if str(e) == "the signature does not verify" else f" ({e})"))
    return None


@dataclass
class Opened:
    header: dict
    content: dict
    sig: str
    size: int


def verify_item(raw, *, space_id: str, author: str, item_id: str, card: dict) -> Rejection | None:
    """Shape, place and the author's signature. Run before anything is decrypted."""
    if not isinstance(raw, dict) or set(raw) != {"format", "header", "body", "keys", "sig"} or not _exactly(raw["format"], FORMAT):
        return Rejection("malformed", "not an item in a format this version understands")
    if not isinstance(raw["body"], dict) or not isinstance(raw["keys"], dict):
        return Rejection("malformed", "the item's body or keys are malformed")
    bad = _header_problem(raw["header"], space_id=space_id, author=author, item_id=item_id, withdrawal=False)
    if bad:
        return bad
    try:
        verify(card_keys(card)[0], raw["sig"], signed_bytes(raw["header"], raw["body"]))
    except CryptoError as e:
        return Rejection("bad_signature", "the author's signature does not verify" + ("" if str(e) == "the signature does not verify" else f" ({e})"))
    return None


def open_item(raw: dict, keys: Keys) -> Opened | Rejection:
    """Open an item whose signature already verified: this member's wrap, the key the signed body commits to (checked
    before decrypting, so every reader opens the same bytes), the body under its header, and the body's own id,
    author, version and kind must match the header."""
    h = raw["header"]
    try:
        content_key = unwrap_key(raw, keys.member_id, keys.seal_key)
    except CryptoError as e:
        return Rejection("no_key", f"cannot open the item: {e}")
    try:
        plaintext = open_body(raw, content_key)
    except KeyCommitmentError as e:
        return Rejection("bad_key", str(e))
    except CryptoError as e:
        return Rejection("bad_body", str(e))
    if len(plaintext) > MAX_PLAINTEXT:
        return Rejection("bad_body", "the body is over the size limit")
    try:
        content = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Rejection("bad_body", "the body is not JSON")
    if not isinstance(content, dict) or not all(_exactly(content.get(k), h[k]) for k in ("id", "author", "version", "kind")):
        return Rejection("mismatch", "the body's id, author, version or kind does not match its header")
    return Opened(h, content, raw["sig"], len(plaintext))
