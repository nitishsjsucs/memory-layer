"""Team spaces (phase T0): identities and cards, the signed and sealed item format, spaces, the local library,
projections, comparison, and what Forget and receipts guarantee.

Three runtimes on separate temporary homes share one temporary folder, the way three teammates share a synced drive.
A has the sample week mapped by the scripted workflow agents (tests/test_workflows.py) and marks the workflows reviewed.
"""

import base64
import copy
import hashlib
import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from memoryd.team import TeamError, TeamService
from memoryd.team import crypto
from memoryd.team.compare import align
from memoryd.team.identity import card_problem
from memoryd.team.projection import WORKFLOW_BLOCKS, ProjectionError, project_workflow

from .test_workflows import at, make_rt, refund_payload, release_payload, republish, run_cycle

ROOT = Path(__file__).resolve().parents[1]

REFUND_PROSE = ["Handle a refund request", "Check the order against the charge", "Compare the order total with the card charge",
                "Confirm the card charge matches", "ask #finance which amount"]
# Captured text the refund workflow cites as evidence or quotes: none of it may leave by default.
QUOTES = ["arrived damaged", "Charge for ORD-20911", "Refund issued for ORD-20911", "order total $64.00", "ORD-20911"]
MOMENT_ONLY = ["Orbit Admin", "Refund request #4801", "Payments — Stripe", "orbitpay.dev", "stripe.com", "pending to card",
               "Dana", "lumen-coffee", "statement in 5 to 10 days"]
MODEL_ONLY = ["Waiting for finance approval", "from request to the #support note", "Only one captured day"]


def reviewed(rt):
    for w in rt.catalog.workflows():
        rt.catalog.edit(w["id"], {"expected_revision": w.get("revision"), "review_status": "reviewed"})


def seed_home(home: str) -> list[str]:
    """For driving homes by hand: the sample week, mapped by the scripted agents, both workflows marked reviewed.
    uv run python -c "from tests.test_team import seed_home; print(seed_home('/tmp/ml-team/a'))"   (no model, no network)"""
    rt = make_rt(Path(home).expanduser())
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    reviewed(rt)
    return [f"{w['id']}  {w['title']}" for w in rt.catalog.workflows()]


def wf_id(rt, title="Handle a refund request"):
    return next(w["id"] for w in rt.catalog.workflows() if w["title"] == title)


def share(rt, source, options=None, space=None):
    pv = rt.team.preview(space, source, options)
    return pv, rt.team.share(space, source, options, confirm=pv["confirm"])


def note(text, project="Refund queue", typ="decision", **kw):
    return {"kind": "note", "type": typ, "project": project, "text": text, **kw}


def files_with(root: Path, needles) -> dict:
    """Byte scan: every file under root that contains any of the needles."""
    hits: dict = {}
    for p in root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            for n in needles:
                if n.encode("utf-8") in data:
                    hits.setdefault(str(p.relative_to(root)), []).append(n)
    return hits


def item_files(space: Path, author: str) -> list[Path]:
    return sorted((space / "items" / author).glob("*.json"))


def read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def write(p: Path, value: dict) -> None:
    p.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def team(tmp_path, monkeypatch):
    """A (with two reviewed workflows), B and C, each in their own home, and the shared folder. A created the space and
    B joined; A and B pinned each other. C is set up but has not joined."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    a, b, c = (make_rt(tmp_path / n) for n in ("a", "b", "c"))
    run_cycle(a, [refund_payload, release_payload], tamper=False)
    reviewed(a)
    for rt, name in ((a, "Alex"), (b, "Blair"), (c, "Casey")):
        rt.team.create_identity(name)
    space = tmp_path / "space"
    a.team.create_space(space, "Orbit support")
    b.team.join_space(space)
    a.team.pin(None, mid(b))
    b.team.pin(None, mid(a))

    class T:
        pass

    t = T()
    t.a, t.b, t.c, t.space, t.tmp = a, b, c, space, tmp_path
    return t


def mid(rt) -> str:
    return rt.team.identity()["member_id"]


# ---------------------------------------------------------------------------------------------- identity and cards
def test_identity_is_a_signed_card_whose_id_is_its_key(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    rt = make_rt(tmp_path / "a")
    assert rt.team.identity() is None
    ident = rt.team.create_identity("  Alex \n Rivera ")
    card = ident["card"]
    assert ident["name"] == "Alex Rivera" and card_problem(card) is None
    sign_pub = base64.b64decode(card["sign_pub"])
    assert card["member_id"] == __import__("hashlib").sha256(sign_pub).digest()[:16].hex() == ident["member_id"]
    assert ident["fingerprint"].replace(" ", "") == ident["member_id"] and len(ident["fingerprint"].split()) == 8
    path = tmp_path / "a" / "team" / "identity.json"
    assert path.stat().st_mode & 0o777 == 0o600 and (tmp_path / "a" / "team").stat().st_mode & 0o777 == 0o700
    with pytest.raises(TeamError):
        rt.team.create_identity("Someone else")
    # a card cannot be renamed, re-keyed or filed under another id without its key
    assert "signature" in card_problem({**card, "name": "Mallory"})
    other = crypto.Keys.generate()
    assert "hash of its signing key" in card_problem({**card, "sign_pub": crypto.b64e(other.sign_pub)})
    assert "signature" in card_problem({**card, "seal_pub": crypto.b64e(other.seal_pub)})
    assert "another member" in card_problem(card, "0" * 32)


# ---------------------------------------------------------------------------------------------- the round trip
def test_round_trip_share_scan_withdraw_leaves_no_bytes_behind(team):
    a, b = team.a, team.b
    assert [m["pinned"] for m in b.team.members()["members"]] == [False, True]  # you first; Alex pinned
    pv, out = share(a, {"kind": "workflow", "id": wf_id(a)})
    assert out["recipients"] == sorted([mid(a), mid(b)]) and out["size"] == pv["size"]
    rep = b.team.scan()
    assert rep["added"] == 1 and rep["rejected"] == 0
    [entry] = b.team.library_items()
    assert entry["title"] == "Handle a refund request" and entry["author_name"] == "Alex" and not entry["own"]
    full = b.team.item(entry["id"])
    assert full["content"] == pv["body"]  # the reader opens exactly the bytes the owner previewed
    assert "shared by Alex" in full["rendering"] and "not execution-tested" in full["rendering"]
    assert b.team.library_items(q="refund charge", kind="workflow") and not b.team.library_items(q="hotfix")
    assert b.team.library_items(author="Alex") and b.team.library_items(author=mid(a)[:6]) and not b.team.library_items(author="Casey")
    assert files_with(team.tmp / "b", REFUND_PROSE)  # the scan below would see the copy if it were still there
    assert any(e["kind"] == "team" and e["change"] == "library" for e in b.events._recent)

    w = a.team.withdraw(out["item_id"])
    assert w["folder_written"] and not item_files(team.space, mid(a))
    assert (team.space / "withdrawn" / mid(a) / f"{out['item_id']}.json").exists()
    assert b.team.scan()["removed"] == 1 and b.team.library_items() == []
    assert files_with(team.tmp / "b", REFUND_PROSE) == {}
    assert files_with(team.tmp / "a" / "team", REFUND_PROSE) == {}  # the owner's own copy and record went too


def test_an_unreviewed_workflow_cannot_be_shared(tmp_path, monkeypatch):
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    a = make_rt(tmp_path / "a")
    run_cycle(a, [refund_payload], tamper=False)
    a.team.create_identity("Alex")
    a.team.create_space(tmp_path / "space", "Orbit")
    src = {"kind": "workflow", "id": wf_id(a)}
    with pytest.raises(TeamError, match="reviewed"):
        a.team.preview(None, src)
    with pytest.raises(TeamError, match="reviewed"):
        a.team.share(None, src, confirm=f"{'0' * 32}.1.{'0' * 64}")
    a.drafts.recorded = {"Handle a refund request": {"skill": {"name": "refund", "description": "Refunds.", "instructions": "Do it."}}}
    a.drafts.generate("skill", a.catalog.get(src["id"]), "sonnet")
    with pytest.raises(TeamError, match="reviewed"):  # a skill drafted from an unreviewed map is not shared either
        a.team.preview(None, {"kind": "skill", "id": src["id"]})
    assert not (tmp_path / "space" / "items").exists() and a.ledger.receipts.read()[-1]["tool"] != "team_share"


# ---------------------------------------------------------------------------------------------- what leaves
PLANTED = {"window": "WINDOWMARK title", "url": "https://urlmark.example/page", "detail": "MOMENTMARK text by zed@planted.example",
           "speaker": "SPEAKERMARK", "frame": "frames/FRAMEMARK.jpg"}


def planted(w: dict) -> dict:
    """The workflow as the catalog might hold it with markers in every place captured text can sit: a quote with an
    unmasked email and phone number (say the policy changed later), and evidence carrying window, URL, text and frame."""
    w = copy.deepcopy(w)
    w["stages"][0]["procedure"][0]["quote"] = "QUOTEMARK call 415-555-0134 or ops@planted.example"
    for s in w["stages"]:
        for e in s["evidence"]:
            e.update(PLANTED)
    for e in w["evidence"]:
        e.update(PLANTED)
    w["people"], w["limitations"] = ["PEOPLEMARK"], ["LIMITMARK"]
    w["userCorrection"], w["reviewNote"] = "CORRECTIONMARK", "REVIEWMARK"
    return w


NEVER = ["WINDOWMARK", "urlmark", "MOMENTMARK", "SPEAKERMARK", "FRAMEMARK", "PEOPLEMARK", "LIMITMARK", "CORRECTIONMARK",
         "REVIEWMARK", "zed@", "@planted", "415-555", "ax:"]


def test_default_projection_carries_no_quote_timing_window_email_or_moment_text(team):
    a, b = team.a, team.b
    w = a.catalog.get(wf_id(a))
    real = a.team._workflow_get
    a.team._workflow_get = lambda wid: planted(real(wid))
    pv, out = share(a, {"kind": "workflow", "id": w["id"]})
    b.team.scan()
    [path] = item_files(team.space, mid(a))
    raw = read(path)
    key = crypto.unwrap_key(raw, mid(b), b.team._ident().keys.seal_key)
    plaintext = crypto.open_body(raw, key).decode("utf-8")
    assert plaintext == pv["plaintext"]
    for marker in [*NEVER, "QUOTEMARK", *QUOTES, *MOMENT_ONLY, *MODEL_ONLY, "@", "minutes", "timing", "#4801", "Do partial refunds"]:
        assert marker not in plaintext, marker
    days = {t[:10] for s in w["stages"] for e in s["evidence"] for t in [e["timestamp"]]}
    assert days and not any(d in plaintext for d in days)  # no timestamps either
    assert all(p in plaintext for p in REFUND_PROSE)
    assert json.loads(plaintext)["blocks"] == ["overview", "steps", "variations", "handoffs"]

    # with quotes on, the quotes travel, masked; the evidence still never does
    pv = a.team.preview(None, {"kind": "workflow", "id": w["id"]}, {"blocks": {"quotes": True}})
    assert "QUOTEMARK call [PHONE] or [EMAIL]" in pv["plaintext"] and "arrived damaged" not in pv["plaintext"]
    assert "Charge for ORD-20911" in pv["plaintext"] and pv["mask_counts"] == {"PHONE": 1, "EMAIL": 1}
    assert all(m not in pv["plaintext"] for m in NEVER)
    assert {q["ref"] for q in pv["quotes"]} == {p["ref"] for s in w["stages"][1:] for p in s["procedure"]} | {w["stages"][0]["procedure"][0]["ref"]}


def test_no_option_combination_lets_memory_through(team):
    """Every one of the 512 block choices: evidence never appears; quotes only with their block (and the steps)."""
    w = planted(team.a.catalog.get(wf_id(team.a)))
    days = {e["timestamp"][:10] for s in w["stages"] for e in s["evidence"]}
    ids = [b.id for b in WORKFLOW_BLOCKS]
    for bits in itertools.product((False, True), repeat=len(ids)):
        choice = dict(zip(ids, bits))
        try:
            p = project_workflow(w, {"blocks": choice})
        except ProjectionError:
            assert not choice["overview"] and not choice["steps"]
            continue
        text = json.dumps(p.content, ensure_ascii=False)
        assert not any(m in text for m in NEVER) and not any(d in text for d in days), choice
        assert ("QUOTEMARK" in text) == (choice["quotes"] and choice["steps"]), choice
        assert ("minutes" in text) == choice["timing"], choice


def test_edits_are_masked_mark_the_item_and_detach_quotes(team):
    a = team.a
    w = a.catalog.get(wf_id(a))
    base = a.team.preview(None, {"kind": "workflow", "id": w["id"]}, {"blocks": {"quotes": True}})
    steps = copy.deepcopy(next(b["value"] for b in base["blocks"] if b["id"] == "steps"))
    steps[1]["procedure"][0]["text"] = "Open the order (ask billing@orbit.example if it is missing)"
    opts = {"blocks": {"quotes": True}, "edits": {"steps": steps, "overview": {"title": "Refunds, the way I do them"}}}
    pv = a.team.preview(None, {"kind": "workflow", "id": w["id"]}, opts)
    body = pv["body"]
    assert body["edited"] and body["edited_blocks"] == ["overview", "steps"] and "Edited by the author" in pv["rendering"]
    edited = body["workflow"]["steps"][1]["procedure"]
    assert edited[0]["text"] == "Open the order (ask [EMAIL] if it is missing)" and "quote" not in edited[0]
    assert edited[1]["quote"] == "Charge for ORD-20911 · $64.00 · succeeded"  # the unedited detail keeps its verified quote
    assert body["workflow"]["title"] == "Refunds, the way I do them" and pv["mask_counts"]["EMAIL"] == 1
    assert len(pv["quotes"]) == len(base["quotes"]) - 1
    for bad in ({"edits": {"quotes": []}}, {"edits": {"timing": {}}}, {"edits": {"steps": [{"name": "x", "quote": "made up"}]}},
                {"blocks": {"evidence": True}}, {"edits": {"steps": [{"name": "x", "procedure": [{"kind": "action", "text": "y", "timestamp": "z"}]}]}}):
        with pytest.raises(TeamError):
            a.team.preview(None, {"kind": "workflow", "id": w["id"]}, bad)
    # identical edits are not edits
    same = a.team.preview(None, {"kind": "workflow", "id": w["id"]}, {"edits": {"steps": next(b["value"] for b in base["blocks"] if b["id"] == "steps")}})
    assert same["body"]["edited"] is False


def test_urls_in_shared_text_lose_their_query_values_and_fragment(team):
    """Every projected string goes through ingest's own URL cleaning (ingest.clean_url), not a second one."""
    a = team.a
    w = a.catalog.get(wf_id(a))
    real = a.team._workflow_get

    def with_link(wid):
        x = copy.deepcopy(real(wid))
        x["description"] = ("Open https://admin.orbit.example/refunds/4801?session=QZX81TOKEN&order=4801#reply and check "
                            "the order (orbit.example/reset?code=771166).")
        return x

    a.team._workflow_get = with_link
    pv = a.team.preview(None, {"kind": "workflow", "id": w["id"]},
                        {"edits": {"handoffs": ["Send it on: https://u:pw@orbit.example/hand?to=TOKEN2X#now"]}})
    text = pv["plaintext"]
    for secret in ("QZX81TOKEN", "771166", "#reply", "TOKEN2X", "#now", "u:pw@"):
        assert secret not in text, secret
    assert "https://admin.orbit.example/refunds/4801?session&order and check" in text
    assert "(orbit.example/reset?code)." in text and "https://orbit.example/hand?to" in text
    assert pv["mask_counts"] == {"URL": 3}
    _, n = share(a, note("Runbook at https://wiki.orbit.example/refunds?share=ABCSECRET9#top."))
    assert "ABCSECRET9" not in json.dumps(a.team.item(n["item_id"])["content"])


def test_a_quote_whose_moment_is_gone_is_not_shared(team):
    """Quotes are projected from the catalog's owner record, which drops a quote whose moment left the index."""
    a = team.a
    w = a.catalog.get(wf_id(a))
    gone = w["stages"][0]["procedure"][0]["ref"]
    real = a.catalog.live
    a.catalog.live = lambda rec: {k: v for k, v in (real(rec) or {}).items() if k != gone}
    pv = a.team.preview(None, {"kind": "workflow", "id": w["id"]}, {"blocks": {"quotes": True}})
    assert "arrived damaged" not in pv["plaintext"] and "Charge for ORD-20911" in pv["plaintext"]
    assert gone not in {q["ref"] for q in pv["quotes"]} and len(pv["quotes"]) == 5


def test_the_folder_holds_no_title_project_or_step_text_in_the_clear(team):
    a, b = team.a, team.b
    share(a, {"kind": "workflow", "id": wf_id(a)}, {"project": "Refunds revamp"})
    share(a, {"kind": "workflow", "id": wf_id(a, "Ship a hotfix release")}, {"blocks": {"quotes": True, "timing": True}})
    share(a, note("We refund damaged items without asking for photos", project="Refunds revamp"))
    share(b, note("Picked up the hotfix rotation", project="Release train", typ="status", state="in_progress"))
    needles = [*REFUND_PROSE, "Refunds revamp", "Release train", "photos", "hotfix", "Tag the release", "rotation", "release", "Refund"]
    hits = files_with(team.space, needles)
    assert hits == {}, hits
    names = sorted(p.relative_to(team.space).as_posix() for p in team.space.rglob("*") if p.is_file())
    assert all(n == "team.json" or n.startswith(("members/", "items/")) for n in names)
    header = read(item_files(team.space, mid(a))[0])["header"]
    assert set(header) == {"space", "id", "version", "kind", "author", "created"}


# ---------------------------------------------------------------------------------------------- who can read what
def test_a_member_nobody_pinned_cannot_read_and_is_ignored(team):
    a, b, c = team.a, team.b, team.c
    c.team.join_space(team.space)
    c.team.pin(None, mid(a))  # Casey trusts Alex, but Alex never pinned Casey
    rep = a.team.scan()
    assert [m["name"] for m in rep["spaces"][0]["new_members"]] == ["Casey"]
    assert a.team.scan()["spaces"][0]["new_members"] == [] and a.team.scan()["spaces"][0]["unpinned"] == 1  # reported once
    _, out = share(a, {"kind": "workflow", "id": wf_id(a)})
    assert mid(c) not in read(item_files(team.space, mid(a))[0])["keys"]
    rep = c.team.scan()["spaces"][0]
    assert rep["added"] == 0 and [r["code"] for r in rep["rejected"]] == ["no_key"] and c.team.library_items() == []
    share(c, note("Casey's note to everyone"))
    rep = a.team.scan()["spaces"][0]
    assert [(r["code"], r["file"].split("/")[1]) for r in rep["rejected"]] == [("unpinned", mid(c))]
    assert all(e["author"] != mid(c) for e in a.team.library_items()) and not files_with(team.tmp / "a", ["Casey's note"])
    assert b.team.scan()["spaces"][0]["rejected"][0]["code"] == "unpinned"  # Blair did not pin Casey either


def test_pinning_rewraps_existing_items_and_unpinning_stops_wrapping(team):
    a, c = team.a, team.c
    c.team.join_space(team.space)
    c.team.pin(None, mid(a))
    _, first = share(a, {"kind": "workflow", "id": wf_id(a)})
    assert c.team.scan()["spaces"][0]["rejected"][0]["code"] == "no_key"
    before = a.ledger.receipts.count()
    out = a.team.pin(None, mid(c)[:8])
    assert out["rewrapped"] == [first["item_id"]] and a.ledger.receipts.count() == before + 1
    r = a.ledger.receipts.read()[-1]
    assert r["tool"] == "team_pin" and r["member"] == mid(c) and r["items"][0]["item"] == first["item_id"]
    raw = read(item_files(team.space, mid(a))[0])
    assert set(raw["keys"]) == {mid(a), team.b.team.identity()["member_id"], mid(c)}
    assert c.team.scan()["added"] == 1 and c.team.library_items()[0]["id"] == first["item_id"]

    a.team.unpin(None, mid(c))
    assert mid(c) not in read(item_files(team.space, mid(a))[0])["keys"]  # existing items are no longer sealed for Casey
    _, second = share(a, note("After unpinning Casey"))
    assert mid(c) not in read(team.space / "items" / mid(a) / f"{second['item_id']}.json")["keys"]
    rep = c.team.scan()["spaces"][0]
    assert [r["code"] for r in rep["rejected"]] == ["no_key"] and len(c.team.library_items()) == 1  # what was read stays


def test_a_new_card_needs_a_new_pin_and_then_existing_items_follow_the_new_key(team):
    from memoryd.team.identity import make_card

    a, b = team.a, team.b
    _, out = share(a, {"kind": "workflow", "id": wf_id(a)})
    # Blair keeps the signing key (so the same member id) but signs a new card with a new sealing key
    ident = b.team._ident()
    keys = crypto.Keys(ident.keys.sign_key, crypto.Keys.generate().seal_key)
    ident.keys, ident.card = keys, make_card(keys, "Blair", ident.created)
    ident.save(b.team.identity_path)
    b.team.join_space(team.space)  # writes the new card
    assert b.team.scan()["spaces"][0]["rejected"][0]["code"] == "no_key"  # still sealed for the old key
    assert a.team.scan()["spaces"][0]["changed_cards"] == [mid(b)]
    assert [m["card_changed"] for m in a.team.members()["members"] if m["member_id"] == mid(b)] == [True]
    assert a.team.pin(None, mid(b))["rewrapped"] == [out["item_id"]]  # the owner accepts the new card
    assert b.team.scan()["added"] == 1

    # an unpin while the folder is away takes effect on the next scan that reaches it
    team.space.rename(team.tmp / "away")
    assert a.team.unpin(None, mid(b))["folder_reachable"] is False
    (team.tmp / "away").rename(team.space)
    assert mid(b) in read(item_files(team.space, mid(a))[0])["keys"]
    a.team.scan()
    assert mid(b) not in read(item_files(team.space, mid(a))[0])["keys"]


def test_a_planted_wrap_for_the_author_is_never_passed_on(team):
    """Anyone can make a wrap for a public seal key. If someone swaps the author's own wrap for one of a key they chose,
    pinning must not hand that key to the roster (every reader would then fail to open the item)."""
    a, b, c = team.a, team.b, team.c
    c.team.join_space(team.space)
    _, out = share(a, note("Swap target"))
    p = team.space / "items" / mid(a) / f"{out['item_id']}.json"
    raw = read(p)
    raw["keys"][mid(a)] = crypto.wrap_key(b"\x07" * 32, raw["header"], a.team._ident().keys.seal_pub)
    write(p, raw)
    assert a.team.pin(None, mid(c))["rewrapped"] == []
    assert mid(c) not in read(p)["keys"] and b.team.scan()["added"] == 1  # Blair's own wrap was never touched


# ---------------------------------------------------------------------------------------------- tampering and rollback
def test_tampered_items_are_rejected_each_with_a_reason(team):
    a, b = team.a, team.b
    keys, bkeys = a.team._ident().keys, b.team._ident().keys
    ids = [share(a, note(f"Decision number {i}"))[1]["item_id"] for i in range(8)]
    path = {i: team.space / "items" / mid(a) / f"{i}.json" for i in ids}
    items = {i: read(path[i]) for i in ids}
    i0, i1, i2, i3, i4, i5, i6, donor = ids

    def flip(b64):
        raw = bytearray(base64.b64decode(b64))
        raw[5] ^= 1
        return base64.b64encode(bytes(raw)).decode()

    # 1. the ciphertext changed in the folder (the signature covers the body)
    write(path[i0], {**items[i0], "body": {**items[i0]["body"], "ciphertext": flip(items[i0]["body"]["ciphertext"])}})
    # 2. another item's signature
    write(path[i1], {**items[i1], "sig": items[i2]["sig"]})
    # 3. the header changed
    write(path[i2], {**items[i2], "header": {**items[i2]["header"], "version": 9}})
    # 4. another item's body under this header, with this header's signature
    write(path[i3], {**items[i3], "body": items[donor]["body"]})
    # 5. the same swap signed by the author's own key (a buggy or stolen signer), with a wrap of the moved body's
    #    content key and its key commitment made for this header: the header is the body's associated data, so it
    #    still does not open
    k = crypto.unwrap_key(items[donor], mid(b), bkeys.seal_key)
    h4 = items[i4]["header"]
    moved = {**items[donor]["body"], "commit": crypto.b64e(crypto.key_commitment(k, h4))}
    write(path[i4], {**items[i4], "body": moved, "keys": crypto.wrap_keys(k, h4, {mid(b): bkeys.seal_pub}),
                     "sig": keys.sign(crypto.signed_bytes(h4, moved))})
    # 6. a body whose own id is not its header's, sealed and signed by the author
    plaintext = crypto.canonical({"format": 1, "kind": "note", "id": donor, "author": mid(a), "version": 1, "blocks": ["note"],
                                  "edited": False, "note": {"type": "decision", "project": "x", "text": "y"}})
    write(path[i5], crypto.seal(items[i5]["header"], plaintext, {mid(b): bkeys.seal_pub}, keys))
    # 7. this reader's key wrap removed
    write(path[i6], {**items[i6], "keys": {k: v for k, v in items[i6]["keys"].items() if k != mid(b)}})

    rep = b.team.scan()["spaces"][0]
    got = {r["file"].split("/")[-1][:-5]: (r["code"], r["reason"]) for r in rep["rejected"]}
    assert {k: v[0] for k, v in got.items()} == {i0: "bad_signature", i1: "bad_signature", i2: "bad_signature", i3: "bad_signature",
                                                 i4: "bad_body", i5: "mismatch", i6: "no_key"}
    assert "does not decrypt under this header" in got[i4][1] and all(reason for _, reason in got.values())
    assert rep["added"] == 1 and [e["id"] for e in b.team.library_items()] == [donor]
    # files that are not items at all, and an item filed under its author's folder with another id
    (team.space / "items" / mid(a) / "notes.json").write_text("not json")
    (team.space / "items" / mid(a) / ("f" * 32 + ".json")).symlink_to(team.tmp / "a" / "team" / "identity.json")
    write(team.space / "items" / mid(a) / ("e" * 32 + ".json"), items[donor])
    got = {r["file"].split("/")[-1]: r["code"] for r in b.team.scan()["spaces"][0]["rejected"]}
    assert got["notes.json"] == "malformed" and got["f" * 32 + ".json"] == "unreadable" and got["e" * 32 + ".json"] == "wrong_place"


def test_a_pinned_author_cannot_make_one_item_open_differently_for_different_readers(team):
    """The signed body commits to its content key (HMAC-SHA256 keyed by it over the canonical header). A reader checks
    that after unwrapping and before decrypting, so a wrap of any other key is refused, even one that decrypts the body:
    every reader who opens an item opens the same bytes."""
    a, b = team.a, team.b
    keys, bkeys = a.team._ident().keys, b.team._ident().keys
    _, out = share(a, note("Commitment target"))
    p = team.space / "items" / mid(a) / f"{out['item_id']}.json"
    raw = read(p)
    h = raw["header"]
    assert set(raw["body"]) == {"alg", "nonce", "ciphertext", "commit"}
    plaintext = crypto.open_body(raw, crypto.unwrap_key(raw, mid(a), keys.seal_key))
    committed, other = os.urandom(32), os.urandom(32)
    nonce = os.urandom(12)
    body = {"alg": crypto.ALG, "nonce": crypto.b64e(nonce),
            "ciphertext": crypto.b64e(ChaCha20Poly1305(other).encrypt(nonce, plaintext, crypto.canonical(h))),
            "commit": crypto.b64e(crypto.key_commitment(committed, h))}
    # signed by the pinned author; Blair's wrap holds a key that really decrypts the body, but not the committed one
    write(p, {**raw, "body": body, "keys": crypto.wrap_keys(other, h, {mid(b): bkeys.seal_pub}),
              "sig": keys.sign(crypto.signed_bytes(h, body))})
    assert ChaCha20Poly1305(other).decrypt(nonce, base64.b64decode(body["ciphertext"]), crypto.canonical(h)) == plaintext
    [r] = b.team.scan()["spaces"][0]["rejected"]
    assert r["code"] == "bad_key" and "commits to" in r["reason"] and b.team.library_items() == []
    # the author's own re-wrap refuses it too: the author's key must be the committed one before it is passed on
    with pytest.raises(crypto.CryptoError):
        crypto.rewrap(read(p), keys, {mid(a): keys.seal_pub})
    # a body without its commitment is not a body in this format
    write(p, {**raw, "body": {k: v for k, v in raw["body"].items() if k != "commit"},
              "sig": keys.sign(crypto.signed_bytes(h, {k: v for k, v in raw["body"].items() if k != "commit"}))})
    assert b.team.scan()["spaces"][0]["rejected"][0]["code"] == "bad_body"
    write(p, raw)
    assert b.team.scan()["added"] == 1


def test_a_key_wrap_is_bound_to_its_ephemeral_key_and_its_recipient():
    """HKDF info is the constant label, then the raw ephemeral public key, then the raw recipient seal key."""
    reader = crypto.Keys.generate()
    header = {"space": "a" * 32, "id": "b" * 32, "version": 1, "kind": "note", "author": "c" * 32, "created": "2026-12-03T10:00:00Z"}
    content_key = os.urandom(32)

    def wrap_with(info):
        eph = X25519PrivateKey.generate()
        epk = eph.public_key().public_bytes(crypto._RAW, crypto._RAW_PUB)
        shared = eph.exchange(X25519PublicKey.from_public_bytes(reader.seal_pub))
        kek = HKDF(algorithm=hashes.SHA256(), length=32, salt=hashlib.sha256(crypto.canonical(header)).digest(),
                   info=info(epk)).derive(shared)
        nonce = os.urandom(12)
        w = {"epk": crypto.b64e(epk), "nonce": crypto.b64e(nonce), "wrapped": crypto.b64e(ChaCha20Poly1305(kek).encrypt(nonce, content_key, None))}
        return {"header": header, "keys": {reader.member_id: w}}

    opened = lambda item: crypto.unwrap_key(item, reader.member_id, reader.seal_key)  # noqa: E731
    assert opened({"header": header, "keys": crypto.wrap_keys(content_key, header, {reader.member_id: reader.seal_pub})}) == content_key
    assert opened(wrap_with(lambda epk: crypto.HKDF_INFO + epk + reader.seal_pub)) == content_key
    for unbound in (lambda epk: crypto.HKDF_INFO, lambda epk: crypto.HKDF_INFO + epk, lambda epk: crypto.HKDF_INFO + reader.seal_pub + epk):
        with pytest.raises(crypto.CryptoError, match="does not open"):
            opened(wrap_with(unbound))


def test_a_rollback_is_ignored_and_a_withdrawal_is_permanent(team):
    a, b = team.a, team.b
    _, v1 = share(a, note("Clearing the damaged-item refunds", typ="status", state="in_progress"))
    assert b.team.scan()["added"] == 1
    path = team.space / "items" / mid(a) / f"{v1['item_id']}.json"
    old = path.read_bytes()
    _, v2 = share(a, note("All damaged-item refunds are done", typ="status", state="done"))
    assert v2["item_id"] == v1["item_id"] and v2["version"] == 2  # a newer status replaces the older one
    assert b.team.scan()["updated"] == 1
    path.write_bytes(old)  # someone with write access puts version 1 back
    rep = b.team.scan()["spaces"][0]
    assert [r["code"] for r in rep["rejected"]] == ["rollback"]
    [e] = b.team.library_items()
    assert e["version"] == 2 and "done" in b.team.item(e["id"])["content"]["note"]["text"]

    newer = path.read_bytes() if path.exists() else None
    a.team.withdraw(v1["item_id"])
    assert b.team.scan()["removed"] == 1
    (team.space / "withdrawn" / mid(a) / f"{v1['item_id']}.json").unlink()  # the withdrawal is deleted ...
    path.write_bytes(newer or old)  # ... and the item put back
    rep = b.team.scan()["spaces"][0]
    assert [r["code"] for r in rep["rejected"]] == ["withdrawn"] and b.team.library_items() == []


# ---------------------------------------------------------------------------------------------- Forget and receipts
def test_forget_withdraws_what_a_shared_workflow_cited(team):
    a, b = team.a, team.b
    _, wf = share(a, {"kind": "workflow", "id": wf_id(a)})
    _, n = share(a, note("Hand-written, cites nothing"))
    b.team.scan()
    assert a.forget(at(-6, "00:00:00"), at(-5, "23:59:59")).get("stores") is None  # a range the workflow did not cite
    out = a.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert out["stores"]["team"] == {"withdrawn": 1, "pending": 0}
    rs = a.ledger.receipts.read()
    w = [r for r in rs if r["tool"] == "team_withdraw"]
    assert len(w) == 1 and w[0]["item"] == wf["item_id"] and w[0]["reason"] == "owner_forget" and w[0]["folder_written"]
    assert rs[-1]["tool"] == "forget" and rs[-1]["deleted"]["stores"]["team"]["withdrawn"] == 1
    assert [s["id"] for s in a.team.shared()] == [n["item_id"]]
    day = at(-4, "12:00:00").astimezone().date().isoformat()
    shared = (team.tmp / "a" / "team" / "shared.json").read_text()
    assert wf["item_id"] not in shared and f'"{day}' not in shared
    assert files_with(team.tmp / "a" / "team", REFUND_PROSE) == {}
    assert b.team.scan()["removed"] == 1 and [e["id"] for e in b.team.library_items()] == [n["item_id"]]


def test_the_forget_preview_names_the_shared_items_forget_would_withdraw(team):
    """The preview and Forget agree: the same item, by title and space, and nothing changes until Forget runs."""
    from memoryd.console_views import forget_preview

    a = team.a
    _, wf = share(a, {"kind": "workflow", "id": wf_id(a)})
    share(a, note("Hand-written, cites nothing"))
    assert forget_preview(a, at(-6, "00:00:00"), at(-5, "23:59:59"))["team"] == []
    prev = forget_preview(a, at(-4, "00:00:00"), at(-4, "23:59:59"))["team"]
    assert prev == [{"id": wf["item_id"], "kind": "workflow", "title": "Handle a refund request", "space": "Orbit support"}]
    assert len(a.team.shared()) == 2  # a preview changes nothing
    out = a.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert out["stores"]["team"]["withdrawn"] == len(prev)


def test_forget_with_the_folder_away_keeps_a_content_free_pending_withdrawal(team):
    a, b = team.a, team.b
    _, wf = share(a, {"kind": "workflow", "id": wf_id(a)})
    b.team.scan()
    away = team.tmp / "space-unmounted"
    team.space.rename(away)
    out = a.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))
    assert out["stores"]["team"] == {"withdrawn": 0, "pending": 1}
    shared = json.loads((team.tmp / "a" / "team" / "shared.json").read_text())
    assert shared["items"] == {} and shared["pending"] == [{"space": shared["pending"][0]["space"], "item": wf["item_id"],
                                                             "version": 1, "kind": "workflow"}]
    assert files_with(team.tmp / "a" / "team", REFUND_PROSE) == {}
    away.rename(team.space)
    a.team.scan()
    assert json.loads((team.tmp / "a" / "team" / "shared.json").read_text())["pending"] == []
    assert b.team.scan()["removed"] == 1


def test_a_new_exclusion_withdraws_items_citing_purged_moments(team):
    a = team.a
    _, wf = share(a, {"kind": "workflow", "id": wf_id(a)})
    real = a.team.resolve_refs
    a.team.resolve_refs = lambda refs: set(real(refs)) - {"ax:20"}  # one cited moment is gone
    assert a.team.reconcile("expired") is None and a.team.shared()  # retention: kept, the ref is no longer tracked
    a.team.resolve_refs = lambda refs: set(real(refs)) - {"ax:21"}
    assert a.team.reconcile("excluded") == {"withdrawn": 1} and a.team.shared() == []
    assert a.ledger.receipts.read()[-1]["reason"] == "excluded"


def test_forget_withdraws_a_shared_workflow_whose_prose_it_scrubbed_without_a_citation(team):
    """The agents' prose can repeat a moment it does not cite. The catalog's Forget scrubs that prose; the copy already
    shared holds it too, so the team store withdraws it even though its citations miss the range."""
    a, b = team.a, team.b
    wid = wf_id(a)

    def aside(p):
        p["variations"] = [*(p.get("variations") or []), "Merchants onboarded that week, like MER-1203, refund through the same queue."]

    republish(a, wid, aside)
    reviewed(a)
    _, wf = share(a, {"kind": "workflow", "id": wid})
    b.team.scan()
    assert "MER-1203" in json.dumps(b.team.item(wf["item_id"])["content"])
    start, end = at(-3, "00:00:00"), at(-3, "23:59:59")
    rec = json.loads((team.tmp / "a" / "team" / "shared.json").read_text())["items"][wf["item_id"]]
    assert not any(start.isoformat()[:10] in t for t in rec["timestamps"])  # the workflow cites nothing that day
    out = a.forget(start, end)
    w = a.catalog.get(wid)
    assert w["textRemoved"]["reason"] == "forget" and not any("MER-1203" in v for v in w["variations"])
    assert out["stores"]["team"] == {"withdrawn": 1, "pending": 0} and a.team.shared() == []
    assert b.team.scan()["removed"] == 1 and b.team.library_items() == []
    assert files_with(team.tmp / "b" / "team", ["MER-1203"]) == {} and files_with(team.space, ["MER-1203"]) == {}


def test_a_shared_item_whose_source_loses_its_review_stays_at_the_version_that_was_reviewed(team):
    """An agent rewrite resets the workflow to not reviewed. The shared copy stays as it was reviewed and shared, the
    sharer's list marks it changed, and nothing new is published until the owner reviews it and shares it again."""
    from memoryd.cli import main

    a, b = team.a, team.b
    wid = wf_id(a)
    _, v1 = share(a, {"kind": "workflow", "id": wid})
    b.team.scan()
    [s] = a.team.shared()
    assert s["changed_since_shared"] is False and s["change"] is None
    path = team.space / "items" / mid(a) / f"{v1['item_id']}.json"
    before = path.read_bytes()

    def reword(p):
        p["stages"][2]["procedure"][0]["text"] = "Refund the full order total to the card, shipping included"

    w = republish(a, wid, reword)
    assert w["reviewStatus"] == "unreviewed" and w["reviewReset"]["reason"] == "changed"
    [s] = a.team.shared()
    assert s["changed_since_shared"] and s["change"]["reason"] == "changed" and s["version"] == 1
    assert "teammates keep the version you shared" in s["change"]["note"]
    assert main(["team", "shared", "--home", str(team.tmp / "a")]) == 0
    with pytest.raises(TeamError, match="reviewed"):
        a.team.preview(None, {"kind": "workflow", "id": wid})
    a.team.scan()
    a.team.pin(None, mid(b))
    assert path.read_bytes() == before  # nothing re-sealed: the reviewed version stays as it was
    assert b.team.scan()["spaces"][0]["unchanged"] == 1
    assert "shipping included" not in json.dumps(b.team.item(v1["item_id"])["content"])
    # reviewed again: still marked until it is shared again, then the teammate gets the new version
    a.catalog.edit(wid, {"review_status": "reviewed", "expected_revision": w["revision"]})
    assert a.team.shared()[0]["change"]["reason"] == "edited"
    _, v2 = share(a, {"kind": "workflow", "id": wid})
    assert (v2["item_id"], v2["version"]) == (v1["item_id"], 2) and a.team.shared()[0]["changed_since_shared"] is False
    assert b.team.scan()["updated"] == 1 and "shipping included" in json.dumps(b.team.item(v1["item_id"])["content"])
    # Forget still withdraws it
    assert a.forget(at(-4, "00:00:00"), at(-4, "23:59:59"))["stores"]["team"]["withdrawn"] == 1


def test_share_and_withdraw_each_leave_one_receipt_without_content(team):
    a = team.a
    w = a.catalog.get(wf_id(a))
    n0 = a.ledger.receipts.count()
    pv, out = share(a, {"kind": "workflow", "id": w["id"]}, {"blocks": {"quotes": True}})
    assert a.ledger.receipts.count() == n0 + 1
    r = a.ledger.receipts.read()[-1]
    assert (r["tool"], r["client_id"], r["reason"], r["item"], r["kind"], r["size"]) == \
        ("team_share", "owner", "owner_share", out["item_id"], "workflow", pv["size"])
    assert r["space"] == out["space"] and len(r["released"]) == 6 and all(set(q) == {"ref", "ts", "chars"} for q in r["released"])
    a.team.withdraw(out["item_id"][:8])
    assert a.ledger.receipts.count() == n0 + 2
    r2 = a.ledger.receipts.read()[-1]
    assert (r2["tool"], r2["item"], r2["released"]) == ("team_withdraw", out["item_id"], [])
    text = json.dumps([r, r2], ensure_ascii=False)
    assert not any(s in text for s in [*REFUND_PROSE, *QUOTES, "Orbit support"])
    assert a.ledger.receipts.verify().ok


def test_share_needs_the_preview_it_confirms_and_stays_under_the_size_limit(team):
    a = team.a
    src = {"kind": "workflow", "id": wf_id(a)}
    pv = a.team.preview(None, src)
    with pytest.raises(TeamError, match="changed"):  # the owner previewed different blocks
        a.team.share(None, src, {"blocks": {"quotes": True}}, confirm=pv["confirm"])
    with pytest.raises(TeamError):
        a.team.share(None, src, confirm="yes")
    real = a.team._workflow_get

    def huge(wid):
        w = copy.deepcopy(real(wid))
        w["stages"] = [{**w["stages"][0], "name": f"Step {i}", "description": "x" * 7000} for i in range(60)]
        return w

    a.team._workflow_get = huge
    big = a.team.preview(None, src)
    assert big["too_large"] and big["size"] > crypto.MAX_PLAINTEXT
    with pytest.raises(TeamError) as e:
        a.team.share(None, src, confirm=big["confirm"])
    assert e.value.status == 413 and not (team.space / "items").exists()


# ---------------------------------------------------------------------------------------------- skills, notes, stores
def test_a_skill_draft_and_notes_arrive_as_drafts_and_project_context(team):
    a, b = team.a, team.b
    w = a.catalog.get(wf_id(a))
    a.drafts.recorded = {w["title"]: {"skill": {"name": "refund", "description": "Handle refunds.",
                                                 "instructions": "Draft — not execution-tested\n1. Check the charge."}}}
    a.drafts.generate("skill", w, "sonnet")
    pv, _ = share(a, {"kind": "skill", "id": w["id"]})
    assert "Memory Layer source" not in pv["plaintext"] and "get_workflow" not in pv["plaintext"]
    share(a, note("Use the refunds macro for damaged items", project="Refund queue"))
    share(a, note("Pick up the finance approvals", typ="handoff", to="Blair", project="Refund queue"))
    with pytest.raises(TeamError, match="project"):
        a.team.preview(None, note("No project", project=""))
    with pytest.raises(TeamError, match="status"):
        a.team.preview(None, note("Missing state", typ="status"))
    b.team.scan()
    assert {e["kind"] for e in b.team.library_items()} == {"skill", "note"}
    assert len(b.team.library_items(project="refund queue")) == 2
    skill = b.team.item(b.team.library_items(kind="skill")[0]["id"])
    assert skill["content"]["skill"]["name"] == "refund" and "never installed automatically" in skill["rendering"]
    assert not list((team.tmp / "b").rglob("SKILL.md"))  # arrives as a draft, never installed


def test_the_team_store_is_registered_for_forget(team):
    a = team.a
    share(a, {"kind": "workflow", "id": wf_id(a)})
    d = {s["name"]: s for s in a.stores.describe()}
    assert [s["name"] for s in a.stores.describe()][:4] == ["workflows", "index", "team", "routines"]
    assert {"skills", "automations", "assistant"} <= {s["name"] for s in a.stores.describe()}
    assert d["team"]["holds"] == "memory" and d["team"]["forget"] and d["team"]["reconcile"]
    assert any(p.endswith("shared.json") for p in d["team"]["paths"]) and any("/library/" in p for p in d["team"]["paths"])


# ---------------------------------------------------------------------------------------------- comparison
def _wf(*steps, minutes=None):
    out = {"title": "Handle a refund", "steps": [{"n": i, "name": n, "description": d, "procedure": [{"kind": "action", "text": p}],
                                                  **({"timing": {"average_minutes": m}} if m else {})}
                                                 for i, (n, d, p, m) in enumerate(steps, start=1)]}
    if minutes:
        out["timing"] = {"average_minutes": minutes}
    return out


def test_compare_aligns_steps_in_order_and_is_deterministic():
    mine = _wf(("Read the refund request", "Open the ticket", "Note the order number", 1.0),
               ("Check the order against the charge", "Compare totals", "Open the payment", 2.0),
               ("Issue the refund", "Refund to card", "Press refund", None),
               ("Tell the customer", "Reply on the ticket", "Send the reply", None), minutes=6.0)
    theirs = _wf(("Read the refund ticket", "Open the ticket and note the order", "Note the order", 1.5),
                 ("Check the refund policy", "Policy page for damaged items", "Read the policy", None),
                 ("Issue the refund in payments", "Refund to the card", "Press refund", None),
                 ("Tell the customer and log it", "Reply on the ticket, post in #support", "Send the reply", None), minutes=4.5)
    out = align(mine, theirs, labels=("yours", "Alex"))
    assert out == align(mine, theirs, labels=("yours", "Alex"))
    assert [(b["left"], b["right"]) for b in out["both"]] == [(1, 1), (3, 3), (4, 4)]
    assert out["left_only"] == [2] and out["right_only"] == [2]
    assert [r["status"] for r in out["rows"]] == ["both", "left_only", "right_only", "both", "both"] or \
        [r["status"] for r in out["rows"]] == ["both", "right_only", "left_only", "both", "both"]
    assert out["rows"][0]["timing"] == {"left_minutes": 1.0, "right_minutes": 1.5, "difference_minutes": 0.5}
    assert out["timing"]["difference_minutes"] == -1.5 and "Alex takes about 1.5 min less per run" in out["summary"]
    # an embedding hook can only add evidence, never reorder: crossings stay impossible
    out2 = align(mine, theirs, embed=lambda texts: [[1.0, 0.0] for _ in texts])
    assert out2["method"] == "tokens+embedding" and [b["left"] for b in out2["both"]] == sorted(b["left"] for b in out2["both"])
    assert align({"steps": []}, theirs)["right_only"] == [1, 2, 3, 4]


def test_compare_your_workflow_with_a_teammates_item(team, monkeypatch):
    a, b = team.a, team.b
    run_cycle(b, [refund_payload], tamper=False)
    reviewed(b)
    bw = b.catalog.get(wf_id(b))
    bsteps = copy.deepcopy(next(x["value"] for x in b.team.preview(None, {"kind": "workflow", "id": bw["id"]})["blocks"] if x["id"] == "steps"))
    bsteps.insert(2, {"name": "Check the refund policy for damaged items", "description": "Read the policy page first.",
                      "procedure": [{"kind": "check", "text": "The policy allows a refund without photos"}]})
    del bsteps[4]  # Blair does not log in #support
    _, out = share(b, {"kind": "workflow", "id": bw["id"]}, {"blocks": {"timing": True}, "edits": {"steps": bsteps}})
    a.team.scan()
    cmp = a.team.compare({"workflow": wf_id(a)}, {"item": out["item_id"]})
    assert cmp["labels"] == {"left": "yours", "right": "Blair"} and cmp["left_source"] == {"workflow": wf_id(a)}
    assert [(x["left"], x["right"]) for x in cmp["both"]] == [(1, 1), (2, 2), (3, 4)]
    assert cmp["right_only"] == [3] and cmp["left_only"] == [4] and cmp["timing"] is not None
    rel = a.team.related(wf_id(a))
    assert rel[0]["id"] == out["item_id"] and rel[0]["overlap"] > 0.5
    assert a.team.related(wf_id(a, "Ship a hotfix release"))[0]["overlap"] < rel[0]["overlap"]


# ---------------------------------------------------------------------------------------------- the command
def test_the_team_command_drives_two_homes(team, capsys, monkeypatch):
    from memoryd.cli import main

    a_home, b_home, space = str(team.tmp / "a"), str(team.tmp / "c"), str(team.tmp / "space2")
    monkeypatch.setenv("MEMORYLAYER_HOME", str(team.tmp / "nowhere"))

    def run(home, *args):
        code = main(["team", *args, "--home", home])
        return code, capsys.readouterr()

    assert run(a_home, "create", space, "--name", "Second space")[0] == 0
    code, out = run(b_home, "join", space)
    assert code == 0 and "Joined space Second space" in out.out
    code, out = run(a_home, "members", "--space", read(Path(space) / "team.json")["id"][:6])
    assert "Casey" in out.out and "not pinned" in out.out
    sid = read(Path(space) / "team.json")["id"]
    assert run(a_home, "pin", mid(team.c)[:8], "--space", sid, "--yes")[0] == 0
    assert run(b_home, "pin", mid(team.a)[:8], "--yes")[0] == 0
    code, out = run(a_home, "share", "workflow", wf_id(team.a)[3:11], "--space", sid, "--with", "timing", "--yes")
    assert code == 0 and "Handle a refund request" in out.out and "[x] timing" in out.out and "Shared workflow" in out.out
    code, out = run(b_home, "scan")
    assert code == 0 and "added 1" in out.out
    code, out = run(b_home, "--json", "library")
    [entry] = json.loads(out.out)
    assert entry["title"] == "Handle a refund request"
    code, out = run(b_home, "show", entry["id"][:8])
    assert "## 2. Check the order against the charge" in out.out
    code, out = run(a_home, "withdraw", entry["id"][:8], "--yes")
    assert code == 0 and "Receipt #" in out.out
    assert "removed 1" in run(b_home, "scan")[1].out
    code, out = run(b_home, "share", "workflow", "nope", "--yes")
    assert code == 1 and "not found" in out.err.lower()


CHILD = r"""
import sys, time
from pathlib import Path
from memoryd.team import TeamService
home, tag, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
t = TeamService(home / "team")
(home / f"ready-{tag}").touch()
while not (home / "go").exists():
    time.sleep(0.002)
for i in range(n):
    src = {"kind": "note", "type": "decision", "project": "Refund queue", "text": f"{tag} decision {i}"}
    t.share(None, src, confirm=t.preview(None, src)["confirm"])
    t.scan()
"""


def test_two_processes_on_one_home_never_lose_each_others_writes(tmp_path):
    """A running memoryd and the command on the same home: every write of the team state holds one file lock."""
    home, space, n = tmp_path / "home", tmp_path / "space", 12
    t = TeamService(home / "team")
    t.create_identity("Alex")
    t.create_space(space, "Orbit support")
    procs = [subprocess.Popen([sys.executable, "-c", CHILD, str(home), tag, str(n)], cwd=ROOT, stderr=subprocess.PIPE, text=True)
             for tag in ("memoryd", "command")]
    deadline = time.monotonic() + 60
    while not all((home / f"ready-{tag}").exists() for tag in ("memoryd", "command")):
        assert time.monotonic() < deadline and all(p.poll() is None for p in procs), [p.stderr.read() for p in procs if p.poll() is not None]
        time.sleep(0.01)
    (home / "go").touch()
    for p in procs:
        assert p.wait(timeout=120) == 0, p.stderr.read()
    shared = read(home / "team" / "shared.json")["items"]
    state = read(home / "team" / "spaces.json")["spaces"]
    [st] = state.values()
    files = item_files(space, t.identity()["member_id"])
    assert len(shared) == len(files) == len(st["accepted"]) == len(st["seen"]) == 2 * n
    assert {f.stem for f in files} == set(shared) and len(t.library_items(limit=None)) == 2 * n
    assert (home / "team" / ".lock").stat().st_size == 0  # the lock file holds nothing


def test_a_writer_waits_for_the_other_process_and_gives_up_with_a_message(tmp_path):
    import fcntl

    t = TeamService(tmp_path / "team", lock_wait=0.2)
    t.create_identity("Alex")
    t.create_space(tmp_path / "space", "Orbit support")
    fd = os.open(t.lock_path, os.O_RDWR)  # another open file: flock treats it as another process
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        src = note("Blocked for a moment")
        pv = t.preview(None, src)  # reading needs no lock
        with pytest.raises(TeamError, match="Another Memory Layer process") as e:
            t.share(None, src, confirm=pv["confirm"])
        assert e.value.status == 409 and t.shared() == []
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert t.share(None, src, confirm=pv["confirm"])["version"] == 1


def test_a_confirmation_that_meets_end_of_input_is_a_no(team, capsys, monkeypatch):
    import io

    from memoryd.cli import main

    a_home = str(team.tmp / "a")
    monkeypatch.setenv("MEMORYLAYER_HOME", str(team.tmp / "nowhere"))
    _, out = share(team.a, note("Keep this one"))
    team.c.team.join_space(team.space)
    capsys.readouterr()
    for args, refused in ((["pin", mid(team.c)[:8]], "Not pinned."),
                          (["share", "note", "--type", "decision", "--project", "Refund queue", "--text", "Ask first"], "Nothing shared."),
                          (["withdraw", out["item_id"][:8]], "Nothing withdrawn.")):
        monkeypatch.setattr("sys.stdin", io.StringIO(""))
        assert main(["team", *args, "--home", a_home]) == 1
        got = capsys.readouterr()
        assert refused in got.out and "No answer: taken as no." in got.err and "Traceback" not in got.err + got.out
    assert [s["id"] for s in team.a.team.shared()] == [out["item_id"]]
    assert not any(m["pinned"] for m in team.a.team.members()["members"] if m["member_id"] == mid(team.c))
