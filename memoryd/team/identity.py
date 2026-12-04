"""A member's identity and card.

`<home>/team/identity.json` (0600) holds the two private keys. The card is the public half, self-signed:
{format, member_id, name, sign_pub, seal_pub, created, sig}. Because member_id is a hash of sign_pub, a card cannot be
forged for someone else's id, and its signature binds the seal key and the name to that id. Whether to trust the
person behind an id is the reader's decision (pinning), made after comparing the fingerprint.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from ..files import read_json, write_json
from .crypto import FORMAT, KEY_BYTES, CryptoError, Keys, b64d, b64e, canonical, fingerprint, member_id_of, verify

CARD_FIELDS = ("format", "member_id", "name", "sign_pub", "seal_pub", "created", "sig")
MAX_NAME = 80


class IdentityError(ValueError):
    pass


def clean_name(name) -> str:
    """A display name: one line, no control characters, at most 80 characters."""
    if not isinstance(name, str):
        raise IdentityError("A name is text.")
    out = " ".join("".join(ch for ch in name if unicodedata.category(ch)[0] != "C").split())
    if not out:
        raise IdentityError("Give a name your teammates will recognise.")
    if len(out) > MAX_NAME:
        raise IdentityError(f"Keep the name within {MAX_NAME} characters.")
    return out


def make_card(keys: Keys, name: str, created: str) -> dict:
    card = {"format": FORMAT, "member_id": keys.member_id, "name": name, "sign_pub": b64e(keys.sign_pub),
            "seal_pub": b64e(keys.seal_pub), "created": created}
    return {**card, "sig": keys.sign(canonical(card))}


def card_problem(card, expect_member_id: str | None = None) -> str | None:
    """Why a card from the folder cannot be used, or None when it is a valid self-signed card (for that id)."""
    if not isinstance(card, dict) or set(card) != set(CARD_FIELDS):
        return "the card does not have the card fields"
    if type(card["format"]) is not int or card["format"] != FORMAT:
        return "the card's format is not supported"
    if not all(isinstance(card[k], str) for k in CARD_FIELDS if k != "format"):
        return "the card's fields are not text"
    try:
        sign_pub = b64d(card["sign_pub"], KEY_BYTES, "signing key")
        b64d(card["seal_pub"], KEY_BYTES, "sealing key")
    except CryptoError as e:
        return f"the card's {e}"
    if member_id_of(sign_pub) != card["member_id"]:
        return "the card's member id is not the hash of its signing key"
    if expect_member_id is not None and card["member_id"] != expect_member_id:
        return "the card is filed under another member's id"
    try:
        if clean_name(card["name"]) != card["name"] or len(card["created"]) > 40:
            return "the card's name or date is malformed"
    except IdentityError:
        return "the card's name is malformed"
    try:
        verify(sign_pub, card["sig"], canonical({k: card[k] for k in CARD_FIELDS if k != "sig"}))
    except CryptoError:
        return "the card's signature does not verify"
    return None


def card_keys(card: dict) -> tuple[bytes, bytes]:
    """(sign_pub, seal_pub) of a card that passed card_problem()."""
    return b64d(card["sign_pub"], KEY_BYTES), b64d(card["seal_pub"], KEY_BYTES)


def public_view(card: dict) -> dict:
    return {"member_id": card["member_id"], "name": card["name"], "fingerprint": fingerprint(card["member_id"]),
            "created": card["created"]}


@dataclass
class Identity:
    keys: Keys
    name: str
    created: str
    card: dict

    @property
    def member_id(self) -> str:
        return self.keys.member_id

    @classmethod
    def create(cls, name: str, created: str) -> "Identity":
        keys = Keys.generate()
        name = clean_name(name)
        return cls(keys, name, created, make_card(keys, name, created))

    @classmethod
    def load(cls, path: Path) -> "Identity | None":
        data = read_json(path)
        if data is None:
            return None
        try:
            keys = Keys.from_private(data["sign_key"], data["seal_key"])
        except (KeyError, TypeError, CryptoError, ValueError) as e:
            raise IdentityError(f"{path} is damaged: {e}") from e
        card = data.get("card")
        if card_problem(card, keys.member_id) is not None:  # never publish a card that does not match the keys
            card = make_card(keys, clean_name(data.get("name") or "Member"), data.get("created") or "")
        return cls(keys, card["name"], card["created"], card)

    def save(self, path: Path) -> None:
        write_json(path, {"format": FORMAT, "member_id": self.member_id, "name": self.name, "created": self.created,
                          **self.keys.private(), "card": self.card})

    def public(self) -> dict:
        return {**public_view(self.card), "card": self.card}
