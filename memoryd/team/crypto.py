"""The item format of a team space: signed by its author, sealed for the author's roster. See docs/team.md.

    {"format": 1,
     "header": {"space", "id", "version", "kind", "author", "created"},
     "body":   {"alg": "chacha20poly1305", "nonce", "ciphertext", "commit"},
     "keys":   {"<member_id>": {"epk", "nonce", "wrapped"}, ...},
     "sig":    Ed25519 over canonical({"header", "body"})}

- The body is ChaCha20-Poly1305 under a random 32-byte content key, with the canonical header as associated data, so
  a body cannot be moved under another header.
- `commit` commits the signed body to its content key: HMAC-SHA256 keyed by the content key over
  `memory-layer team key commitment` followed by the canonical header. ChaCha20-Poly1305 alone is not key-committing:
  an author could find two keys that both decrypt one ciphertext and wrap a different one for each reader. A reader
  checks the commitment after unwrapping and before decrypting, so one item opens to the same bytes for every reader.
- The content key is wrapped once per recipient: X25519 between a fresh ephemeral key and the recipient's seal key,
  HKDF-SHA256 (salt = SHA-256 of the canonical header; info = `memory-layer team item key` followed by the raw
  ephemeral public key and the raw recipient seal key, so a wrap is bound to both ends), then ChaCha20-Poly1305 (no
  associated data: the key-encryption key is already bound to the header and to both keys).
- `keys` is outside the signature, so the author can re-wrap an item for a new roster without re-signing it.
- A withdrawal is a signed header (`kind: "withdrawal"`) with no body: Ed25519 over canonical({"header"}).

Every primitive comes from the `cryptography` package; this module only arranges them. Bytes travel as standard
base64 with padding. Every check that fails raises CryptoError with a reason a person can read.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FORMAT = 1
ALG = "chacha20poly1305"
HKDF_INFO = b"memory-layer team item key"
COMMIT_LABEL = b"memory-layer team key commitment"
BODY_FIELDS = ("alg", "nonce", "ciphertext", "commit")
KEY_BYTES, NONCE_BYTES, SIG_BYTES = 32, 12, 64
MAX_PLAINTEXT = 256 * 1024  # one item's sealed body, before encryption (the brief's 256 KB)

_RAW = serialization.Encoding.Raw
_RAW_PRIV = serialization.PrivateFormat.Raw
_RAW_PUB = serialization.PublicFormat.Raw


class CryptoError(ValueError):
    """A signature, key or ciphertext did not check out. The message says which, never what the content was."""


class KeyCommitmentError(CryptoError):
    """The unwrapped content key is not the one the signed body commits to."""


def canonical(obj) -> bytes:
    """sort_keys, compact separators, UTF-8: the only byte form that is ever signed, hashed or used as associated data."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def b64d(value, length: int | None = None, what: str = "value") -> bytes:
    """Strict base64: anything else, or the wrong length, is a CryptoError rather than a crash in the caller."""
    if not isinstance(value, str):
        raise CryptoError(f"{what} is not base64 text")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as e:
        raise CryptoError(f"{what} is not valid base64") from e
    if length is not None and len(raw) != length:
        raise CryptoError(f"{what} has the wrong length")
    return raw


def member_id_of(sign_pub: bytes) -> str:
    """A member is their signing key: the first 16 bytes of SHA-256 of it, in hex."""
    return hashlib.sha256(sign_pub).digest()[:16].hex()


def fingerprint(member_id: str) -> str:
    """The member id in eight groups of four, for two people to read to each other before pinning."""
    return " ".join(member_id[i:i + 4] for i in range(0, len(member_id), 4))


class Keys:
    """One member's two private keys: Ed25519 to sign, X25519 to open what was sealed for them."""

    def __init__(self, sign: Ed25519PrivateKey, seal: X25519PrivateKey):
        self.sign_key, self.seal_key = sign, seal

    @classmethod
    def generate(cls) -> "Keys":
        return cls(Ed25519PrivateKey.generate(), X25519PrivateKey.generate())

    @classmethod
    def from_private(cls, sign_b64: str, seal_b64: str) -> "Keys":
        return cls(Ed25519PrivateKey.from_private_bytes(b64d(sign_b64, KEY_BYTES, "signing key")),
                   X25519PrivateKey.from_private_bytes(b64d(seal_b64, KEY_BYTES, "sealing key")))

    def private(self) -> dict:
        return {"sign_key": b64e(self.sign_key.private_bytes(_RAW, _RAW_PRIV, serialization.NoEncryption())),
                "seal_key": b64e(self.seal_key.private_bytes(_RAW, _RAW_PRIV, serialization.NoEncryption()))}

    @property
    def sign_pub(self) -> bytes:
        return self.sign_key.public_key().public_bytes(_RAW, _RAW_PUB)

    @property
    def seal_pub(self) -> bytes:
        return self.seal_key.public_key().public_bytes(_RAW, _RAW_PUB)

    @property
    def member_id(self) -> str:
        return member_id_of(self.sign_pub)

    def sign(self, data: bytes) -> str:
        return b64e(self.sign_key.sign(data))


def verify(sign_pub: bytes, sig, data: bytes) -> None:
    """Raise CryptoError unless `sig` is the holder of `sign_pub` signing exactly `data`."""
    raw = b64d(sig, SIG_BYTES, "signature")
    try:
        Ed25519PublicKey.from_public_bytes(sign_pub).verify(raw, data)
    except (InvalidSignature, ValueError) as e:
        raise CryptoError("the signature does not verify") from e


def signed_bytes(header: dict, body: dict | None) -> bytes:
    """What an item's signature covers: header and body. A withdrawal has no body, so it signs its header alone."""
    return canonical({"header": header} if body is None else {"header": header, "body": body})


def _kek(shared: bytes, header: dict, epk: bytes, recipient: bytes) -> bytes:
    """The key-encryption key of one wrap: bound to the header (salt) and to both ends of the exchange (info)."""
    salt = hashlib.sha256(canonical(header)).digest()
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=salt, info=HKDF_INFO + epk + recipient).derive(shared)


def key_commitment(content_key: bytes, header: dict) -> bytes:
    """What the signed body commits to: HMAC-SHA256 keyed by the content key over the label and the canonical header."""
    return hmac.new(content_key, COMMIT_LABEL + canonical(header), hashlib.sha256).digest()


def wrap_key(content_key: bytes, header: dict, seal_pub: bytes) -> dict:
    """The content key, sealed for one recipient with a fresh ephemeral X25519 key."""
    eph = X25519PrivateKey.generate()
    epk = eph.public_key().public_bytes(_RAW, _RAW_PUB)
    shared = eph.exchange(X25519PublicKey.from_public_bytes(seal_pub))
    nonce = os.urandom(NONCE_BYTES)
    wrapped = ChaCha20Poly1305(_kek(shared, header, epk, seal_pub)).encrypt(nonce, content_key, None)
    return {"epk": b64e(epk), "nonce": b64e(nonce), "wrapped": b64e(wrapped)}


def wrap_keys(content_key: bytes, header: dict, recipients: dict[str, bytes]) -> dict:
    """{member_id: wrap} for every recipient (member_id -> their X25519 seal key)."""
    return {mid: wrap_key(content_key, header, pub) for mid, pub in sorted(recipients.items())}


def unwrap_key(item: dict, member_id: str, seal_key: X25519PrivateKey) -> bytes:
    """The content key from this member's wrap, or CryptoError when there is none or it does not open."""
    keys = item.get("keys")
    w = keys.get(member_id) if isinstance(keys, dict) else None
    if not isinstance(w, dict):
        raise CryptoError("the item is not sealed for this member")
    epk = b64d(w.get("epk"), KEY_BYTES, "ephemeral key")
    nonce = b64d(w.get("nonce"), NONCE_BYTES, "wrap nonce")
    wrapped = b64d(w.get("wrapped"), KEY_BYTES + 16, "wrapped key")
    recipient = seal_key.public_key().public_bytes(_RAW, _RAW_PUB)
    try:
        shared = seal_key.exchange(X25519PublicKey.from_public_bytes(epk))
        return ChaCha20Poly1305(_kek(shared, item["header"], epk, recipient)).decrypt(nonce, wrapped, None)
    except (InvalidTag, ValueError) as e:  # ValueError: a low-order ephemeral key gives an all-zero secret
        raise CryptoError("this member's key wrap does not open") from e


def seal(header: dict, plaintext: bytes, recipients: dict[str, bytes], keys: Keys) -> dict:
    """A signed item: the plaintext encrypted under a fresh content key bound to the header, wrapped for each recipient."""
    if len(plaintext) > MAX_PLAINTEXT:
        raise CryptoError(f"the item is {len(plaintext)} bytes; the limit is {MAX_PLAINTEXT}")
    content_key = ChaCha20Poly1305.generate_key()
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = ChaCha20Poly1305(content_key).encrypt(nonce, plaintext, canonical(header))
    body = {"alg": ALG, "nonce": b64e(nonce), "ciphertext": b64e(ciphertext), "commit": b64e(key_commitment(content_key, header))}
    return {"format": FORMAT, "header": header, "body": body, "keys": wrap_keys(content_key, header, recipients),
            "sig": keys.sign(signed_bytes(header, body))}


def check_commitment(item: dict, content_key: bytes) -> None:
    """Raise KeyCommitmentError unless `content_key` is the key the signed body commits to."""
    body = item.get("body")
    commit = b64d(body.get("commit") if isinstance(body, dict) else None, 32, "key commitment")
    if not hmac.compare_digest(commit, key_commitment(content_key, item["header"])):
        raise KeyCommitmentError("this member's content key is not the one the signed body commits to")


def open_body(item: dict, content_key: bytes) -> bytes:
    """Check the key commitment, then decrypt the body under its own header. A body moved under another header fails
    here, and so does a key other than the committed one, even one that would decrypt."""
    body = item.get("body")
    if not isinstance(body, dict) or set(body) != set(BODY_FIELDS) or body.get("alg") != ALG:
        raise CryptoError("the body is not a chacha20poly1305 body in this format")
    check_commitment(item, content_key)
    nonce = b64d(body.get("nonce"), NONCE_BYTES, "body nonce")
    ciphertext = b64d(body.get("ciphertext"), None, "ciphertext")
    if len(ciphertext) > MAX_PLAINTEXT + 16:
        raise CryptoError("the body is over the size limit")
    try:
        return ChaCha20Poly1305(content_key).decrypt(nonce, ciphertext, canonical(item["header"]))
    except InvalidTag as e:
        raise CryptoError("the body does not decrypt under this header") from e


def rewrap(item: dict, keys: Keys, recipients: dict[str, bytes]) -> dict:
    """The author's own item with its key wraps rebuilt for a new roster. Header, body and signature are unchanged.
    The author's own wrap sits outside the signature and anyone can make a wrap for a public seal key, so the key is
    only passed on after it is shown to open the signed body."""
    content_key = unwrap_key(item, keys.member_id, keys.seal_key)
    open_body(item, content_key)
    return {**item, "keys": wrap_keys(content_key, item["header"], recipients)}


def seal_withdrawal(header: dict, keys: Keys) -> dict:
    return {"format": FORMAT, "header": header, "sig": keys.sign(signed_bytes(header, None))}
