import json

import pytest

from memoryd.clients import ClientRegistry
from memoryd.config import REPO_ROOT
from memoryd.ledger import Ledger
from memoryd.policy import PolicyError, load_policy, scope_lines

POLICY = REPO_ROOT / "policy" / "policy.yaml"


def test_policy_is_deny_by_default():
    p = load_policy(POLICY)
    assert p.decide(None, "coding_help").reason == "unknown_client"
    assert p.decide("cursor", "astrology").reason == "purpose_unknown"
    assert p.decide("claude_desktop", "coding_help").reason == "purpose_not_granted"
    assert p.decide("someone_new", "coding_help").reason == "purpose_not_granted"
    d = p.decide("cursor", "coding_help")
    assert d.allow and d.grant.sources == {"screen"}
    assert p.requestable("coding_help") and p.requestable("meeting_recap") and not p.requestable("writing_help")
    assert "1password" in p.ingest.exclude.apps and p.ingest.redact == ("API_KEY", "CARD")
    assert scope_lines(p.consent_grants["coding_help"])[:2] == ["Screen text only", "Apps: Code, Cursor, Terminal, iTerm2"]


@pytest.mark.parametrize(
    "body, msg",
    [
        ("default: allow\n", "default must be 'deny'"),
        ("purposes: {p: {}}\nclients: {a: {grants: {p: {sources: [screen], max_lookback_hours: 2160}}}}\n", "max_lookback_hours"),
        ("purposes: {p: {}}\nclients: {a: {grants: {p: {sources: [screen], window_title: x}}}}\n", "unknown field"),
        ("purposes: {p: {}}\nclients: {a: {grants: {q: {sources: [screen]}}}}\n", "not in the catalogue"),
        ("purposes: {p: {}}\nclients: {a: {grants: {p: {sources: [screen], fields: [app]}}}}\n", "must include 'text'"),
        ("purposes: {p: {}}\nclients: {a: {grants: {p: {sources: [screen], allow_url_domains: ['https://github.com']}}}}\n", "plain domain"),
        ("purposes: {p: {}}\nclients: {a: {grants: {p: {sources: [screen], redact: [SSN]}}}}\n", "redact may only use"),
        ("purposes: {p: {consent_grant: {sources: [video]}}}\n", "non-empty subset"),
        ("purposes: {p: {ask: yes}}\n", "unknown field"),
        ("ingest: {exclude: {apps: [x], titles: [y]}}\n", "may only contain apps"),
    ],
)
def test_invalid_policies_are_rejected(tmp_path, body, msg):
    f = tmp_path / "policy.yaml"
    f.write_text(body)
    with pytest.raises(PolicyError, match=msg):
        load_policy(f)


def test_tokens_are_stored_only_as_hashes_and_can_be_revoked(tmp_path):
    reg = ClientRegistry(tmp_path / "clients.json")
    token = reg.mint("cursor", "Cursor")
    assert token not in (tmp_path / "clients.json").read_text()
    assert reg.authenticate(token) == "cursor"
    assert reg.authenticate("ml_wrong") is None and reg.authenticate(None) is None
    reg.revoke("cursor")
    assert reg.authenticate(token) is None
    assert reg.authenticate(reg.mint("cursor")) == "cursor"  # rotation issues a new working token


def _ledger_with_receipts(tmp_path, n=4):
    led = Ledger(tmp_path / "ledger.sqlite")
    for i in range(n):
        led.receipts.append({"tool": "search_memory", "client_id": "cursor", "decision": "allow" if i % 2 else "deny", "i": i})
    return led


def test_receipt_chain_verifies(tmp_path):
    led = _ledger_with_receipts(tmp_path)
    v = led.receipts.verify()
    assert v.ok and v.count == 4 and v.head == led.receipts.read()[-1]["record_hash"]
    assert [r["seq"] for r in led.receipts.read(2)] == [3, 4] and led.receipts.read(1, newest_first=True)[0]["seq"] == 4
    out = tmp_path / "r.jsonl"
    assert led.receipts.export_jsonl(out) == 4 and len(out.read_text().splitlines()) == 4


@pytest.mark.parametrize(
    "tamper, bad_seq",
    [
        ("UPDATE receipts SET body = replace(body, '\"decision\":\"deny\"', '\"decision\":\"allow\"'), decision = 'allow' WHERE seq = 3", 3),
        ("UPDATE receipts SET decision = 'allow' WHERE seq = 1", 1),  # a column edited without the body
        ("DELETE FROM receipts WHERE seq = 2", 3),
        ("UPDATE receipts SET seq = seq + 10 WHERE seq = 4", 14),
    ],
)
def test_receipt_chain_detects_tampering(tmp_path, tamper, bad_seq):
    led = _ledger_with_receipts(tmp_path)
    led.db.conn().execute(tamper)
    v = led.receipts.verify()
    assert not v.ok and v.first_bad_seq == bad_seq, v


def test_concurrent_appends_keep_one_chain(tmp_path):
    import threading

    led = Ledger(tmp_path / "ledger.sqlite")
    threads = [threading.Thread(target=lambda: [led.receipts.append({"tool": "t", "n": k}) for k in range(25)]) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    v = led.receipts.verify()
    assert v.ok and v.count == 100
