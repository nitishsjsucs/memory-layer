"""get_context: the context a task needs in one call, inside the agent's access for one purpose.

On the sample week with the scripted workflow agents' catalog (tests/test_workflows.py): the matching workflow shaped by
the agent's own access, nothing unreviewed, nothing outside the grant in any part, every string masked, one budget
divided so no part starves another, and one receipt that lists every reference once with a breakdown by part.
"""

import json
from collections import Counter
from datetime import timedelta

import pytest

from memoryd.config import REPO_ROOT
from memoryd.db import iso
from memoryd.gate import Release
from memoryd.scope import in_scope
from memoryd.tools import REGISTRY, context, describe_call, scrub_label
from memoryd.tools.context import Found, Shares
from memoryd.workflows.release import NOT_REVIEWED_NOTE, PARTIAL_NOTE

from .conftest import NOW
from .test_release import AUDIO, EMAIL, HELPER, KEY, PHONE, RAW, SCREEN
from .test_workflows import WF, make_rt, published, refund_payload, release_payload, review, rt, run_cycle  # noqa: F401

REFUND = "refund an order that arrived damaged"


def ctx(rt, token, purpose, task, **kw) -> dict:
    return rt.gate.call_tool("get_context", token, {"task": task, "purpose": purpose, **kw})


def parts(out) -> dict:
    return {p["part"]: p for p in out["parts"]}


def receipt(rt, out) -> dict:
    return rt.ledger.receipts.get(out["receipt_id"])


def approved(rt, client: str = "claude_desktop", purpose: str = WF) -> str:
    """An outside agent the owner approved for a purpose (a consent, as in the console)."""
    tok = rt.clients.mint(client)
    c = rt.gate.request_access(tok, purpose, "To help with your work")
    rt.ledger.consent.approve(c["consent_id"], "1h", rt.clock())
    return tok


def test_an_agent_with_full_access_gets_the_workflow_the_task_names(published):
    rt = published
    review(rt)
    out = ctx(rt, approved(rt), WF, REFUND)
    assert out["decision"] == "allow" and [p["part"] for p in out["parts"]] == ["workflows", "recent", "memory"]
    for p in out["parts"]:  # each part says what it is, where it came from and which tool gives more
        assert p["what"] and p["source"] and p["follow_up"] in {"get_workflow", "recent_activity", "search_memory"}
    [w] = parts(out)["workflows"]["items"]
    assert w["workflow"] == "Handle a refund request" and w["shape"] == "full"  # the best match in full: it fits
    assert [len(s["procedure"]) for s in w["steps"]] == [1, 2, 1, 2] and w["timing"]["runs"]
    assert parts(out)["memory"]["items"] and all(i["text"] for i in parts(out)["memory"]["items"])
    blob = json.dumps(out)
    assert "Ship a hotfix release" not in blob  # it does not match the task


def test_the_full_workflow_is_what_get_workflow_gives(published):
    rt = published
    review(rt)
    tok = approved(rt)
    out = ctx(rt, tok, WF, REFUND)
    [w] = parts(out)["workflows"]["items"]
    one = rt.gate.get_workflow(tok, WF, w["id"])["items"][0]
    assert {k: v for k, v in w.items() if k != "shape"} == one


def test_an_agent_with_partial_access_gets_only_the_visible_steps_and_no_title(published):
    """Cursor's coding grant has no Slack and no support or payment sites: no refund workflow at all, and only the release
    steps it could have read itself, without the title the agents wrote from moments it may not see."""
    rt = published
    review(rt)
    tok = rt.clients.mint("cursor")
    out = ctx(rt, tok, "coding_help", "tag and ship the hotfix release")
    [w] = parts(out)["workflows"]["items"]
    assert w["partial"] is True and w["note"] == PARTIAL_NOTE
    assert not {"workflow", "trigger", "outcome", "description"} & set(w)
    assert [s["name"] for s in w["steps"]] == ["Tag the release", "Wait for the release build"] and w["steps_withheld"] == 1
    blob = json.dumps(out)
    assert "orbitpay" not in blob and "refund" not in blob.lower() and "#releases" not in blob and "Ship a hotfix" not in blob
    # a partial workflow is matched on its visible steps only: the withheld title's words find nothing
    out = ctx(rt, tok, "coding_help", "hotfix")
    assert parts(out)["workflows"]["items"] == []


def test_an_unreviewed_workflow_never_appears(published):
    rt = published
    tok = approved(rt)
    out = ctx(rt, tok, WF, REFUND)
    wf = parts(out)["workflows"]
    assert wf["items"] == [] and wf["note"] == NOT_REVIEWED_NOTE
    r = receipt(rt, out)
    assert r["derived_from"]["parts"]["workflows"]["not_reviewed"] == 2 and r["derived_from"]["parts"]["workflows"]["workflows"] == []
    blob = json.dumps(out) + json.dumps(r)
    assert "Handle a refund request" not in blob and "Ship a hotfix release" not in blob
    review(rt, "Ship a hotfix release")
    for task in (REFUND, "ship a hotfix release"):
        names = [w.get("workflow") for w in parts(ctx(rt, tok, WF, task))["workflows"]["items"]]
        assert "Handle a refund request" not in names
    assert [w["workflow"] for w in parts(ctx(rt, tok, WF, "ship a hotfix release"))["workflows"]["items"]] == ["Ship a hotfix release"]


@pytest.mark.parametrize("who,purpose,task,time_range", [
    ("cursor", "coding_help", "fix the stripe webhook signature error", None),
    ("cursor", "coding_help", "tag and ship the hotfix release", "last_24h"),
    ("claude_desktop", "meeting_recap", "what did we agree in stand-up about refunds", None),
    ("consented", WF, REFUND, None),
    ("consented", WF, "approve a new merchant for payouts", "last_7d"),
])
def test_nothing_outside_the_grant_appears_in_any_part(published, who, purpose, task, time_range):
    rt = published
    review(rt)
    tok = approved(rt) if who == "consented" else rt.clients.mint(who)
    out = ctx(rt, tok, purpose, task, **({"time_range": time_range} if time_range else {}))
    assert out["decision"] == "allow"
    pol = rt.gate.policy()
    res = rt.gate.resolve(rt.clients.authenticate(tok), purpose, pol)
    g = res.grant
    full = rt.gate.window(g, None)
    narrowed = rt.gate.window(g, time_range)
    r = receipt(rt, out)
    assert (r["scope"]["from"], r["scope"]["to"]) == (iso(narrowed[0]), iso(narrowed[1]))
    refs = {x["ref"] for x in r["released"]}
    assert refs, "something must be released for this check to mean anything"
    moments = rt.index.moments_by_refs(refs)
    assert set(moments) == refs
    for name, p in r["derived_from"]["parts"].items():
        lo, hi = full if name == "workflows" else narrowed  # workflows are shaped by the grant's own window
        for x in p["released"]:
            ok, why = in_scope(moments[x["ref"]], g, lo, hi, pol.ingest.exclude)
            assert ok, (name, x, why)
    for p in out["parts"]:  # and the items themselves carry only granted fields and apps
        for i in p["items"]:
            if p["part"] == "workflows":
                continue
            assert set(i) <= set(g.fields), (p["part"], i)
            if "app" in i and g.allow_apps is not None:
                assert i["app"].lower() in {a.lower() for a in g.allow_apps}


@pytest.fixture
def planted(tmp_path, monkeypatch):
    """The sample week, the scripted agents' catalog (reviewed), the planted moments of test_release, a planted email,
    phone and key in the owner's own words on the refund workflow, and an outside agent granted every field on the apps
    and sites the refund workflow cites (so it is released in full, with its description)."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    helper = HELPER.replace("allow_apps: [Google Chrome]", "allow_apps: [Google Chrome, Slack, Notion]") \
                   .replace("allow_url_domains: [orbitpay.dev]", "allow_url_domains: [orbitpay.dev, stripe.com, notion.so]")
    (tmp_path / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text() + helper)
    rt = make_rt(tmp_path)
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    review(rt)
    w = next(w for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")
    rt.catalog.edit(w["id"], {"expected_revision": w["revision"],
                              "description": f"Refund the quokka invoice orders; escalate to {EMAIL} or {PHONE}, key {KEY}."})
    rt.index.add([SCREEN, AUDIO], now=NOW)
    return rt


def test_masking_applies_to_every_string_in_every_part(planted):
    rt = planted
    out = ctx(rt, rt.clients.mint("orbit_helper"), WF, "refund the quokka invoice order")
    blob = json.dumps(out, ensure_ascii=False)
    assert not [v for v in RAW if v in blob]
    p = parts(out)
    [w] = p["workflows"]["items"]
    assert "[EMAIL]" in w["description"] and "[PHONE]" in w["description"] and "[API_KEY]" in w["description"]
    moments = p["recent"]["items"] + p["memory"]["items"]
    planted_screen = next(i for i in moments if "Quokka invoice reconciliation" in i["text"])
    assert planted_screen["window"] == "Invoice for [EMAIL] · Orbit Admin"
    assert planted_screen["url"].startswith("https://admin.orbitpay.dev/keys/[API_KEY]/view")
    assert any(i.get("speaker") == "Kai [PHONE]" for i in moments)
    masked = receipt(rt, out)["masked"]
    assert masked["EMAIL"] >= 2 and masked["PHONE"] >= 2 and masked["API_KEY"] >= 2  # the workflow part and the moments


def test_the_budget_holds_across_parts_and_no_part_starves(tmp_path, monkeypatch):
    """A 1,000-character, 6-item grant that sees the whole refund workflow: the workflow alone would fill it, but it may
    take only its share, so the moments still get theirs; every entry is whole and the cut is said."""
    monkeypatch.delenv("MEMORYLAYER_POLICY", raising=False)
    helper = HELPER.replace("allow_apps: [Google Chrome]", "allow_apps: [Google Chrome, Slack, Notion]") \
                   .replace("allow_url_domains: [orbitpay.dev]", "allow_url_domains: [orbitpay.dev, stripe.com, notion.so]") \
                   .replace("fields: [time, source, app, window, url, speaker, text]", "fields: [time, app, text]") \
                   .replace("max_items: 20", "max_items: 6").replace("max_chars: 20000", "max_chars: 1000")
    (tmp_path / "policy.yaml").write_text((REPO_ROOT / "policy" / "policy.yaml").read_text() + helper)
    rt = make_rt(tmp_path)
    run_cycle(rt, [refund_payload, release_payload], tamper=False)
    review(rt)
    out = ctx(rt, rt.clients.mint("orbit_helper"), WF, REFUND)
    r = receipt(rt, out)
    used = {name: p["chars"] for name, p in r["derived_from"]["parts"].items()}
    assert int(r["budget"]["chars"].split("/")[0]) == sum(used.values()) <= 1000
    assert int(r["budget"]["items"].split("/")[0]) == sum(len(p["items"]) for p in out["parts"]) <= 6
    assert used["workflows"] <= 500  # its share: weight 2 of 4
    p = parts(out)
    [w] = p["workflows"]["items"]
    assert w["shape"] == "outline" and w["workflow"] == "Handle a refund request"  # in full it would not fit its share
    assert p["memory"]["items"], "the workflow must not starve the moments"
    assert out["truncated"] is True and r["budget"]["truncated"] is True
    for part in out["parts"]:
        for i in part["items"]:
            if part["part"] != "workflows":
                assert {"time", "text"} <= set(i) <= {"time", "app", "text"} and i["text"]  # whole entries (audio has no app)


def test_shares_never_let_an_earlier_part_starve_a_later_one():
    s = Shares(1200, [2, 1, 1])
    assert s.offer() == 600
    s.take(0)  # unused share flows on
    assert s.offer() == 600
    s.take(600)
    assert s.offer() == 600
    items = Shares(5, [2, 1, 1], floor_one=True)
    got = []
    for _ in range(3):
        got.append(items.offer())
        items.take(got[-1])
    assert got == [2, 1, 2] and sum(got) == 5
    items = Shares(3, [2, 1, 1], floor_one=True)
    got = []
    for _ in range(3):
        got.append(items.offer())
        items.take(got[-1])
    assert got == [1, 1, 1]


def test_one_receipt_lists_every_reference_once_with_a_breakdown_by_part(published):
    rt = published
    review(rt)
    tok = approved(rt)
    before = rt.ledger.receipts.count()
    out = ctx(rt, tok, WF, REFUND)
    assert rt.ledger.receipts.count() == before + 1
    r = receipt(rt, out)
    assert r["tool"] == "get_context" and r["decision"] == "allow" and r["grant"].startswith("consent:")
    assert "query_sha256" in r and REFUND not in json.dumps(r)  # the task is hashed, never stored
    refs = [x["ref"] for x in r["released"]]
    assert len(refs) == len(set(refs))
    by_ref: Counter = Counter()
    for p in r["derived_from"]["parts"].values():
        for x in p["released"]:
            by_ref[x["ref"]] += x["chars"]
    assert by_ref == Counter({x["ref"]: x["chars"] for x in r["released"]}) + Counter()  # zero-char refs drop out of both
    assert set(by_ref) | {x["ref"] for x in r["released"] if not x["chars"]} == set(refs)
    assert set(r["derived_from"]["parts"]) == {"workflows", "recent", "memory"}
    wf = r["derived_from"]["parts"]["workflows"]
    assert wf["workflows"] == [parts(out)["workflows"]["items"][0]["id"]] and wf["catalog_revision"] == rt.catalog.read()["revision"]
    # a moment a part already gave or quoted is not given again by a later one
    quoted = {x["ref"] for x in wf["released"] if x["chars"]}
    memory = {x["ref"] for x in r["derived_from"]["parts"]["memory"]["released"]}
    recent = {x["ref"] for x in r["derived_from"]["parts"]["recent"]["released"]}
    assert not (quoted & memory) and not (recent & memory)


def test_consent_pending_and_denials_are_the_same_as_any_tool(published):
    rt = published
    review(rt)
    tok = rt.clients.mint("claude_desktop")  # holds meeting_recap only; may request coding_help
    before = rt.ledger.receipts.count()
    out = ctx(rt, tok, "coding_help", "fix the stripe webhook")
    assert out["decision"] == "consent_pending" and out["consent_id"] and out["retry_after_s"] and "parts" not in out
    assert out["items"] == []
    r = receipt(rt, out)
    assert rt.ledger.receipts.count() == before + 1 and (r["decision"], r["released"]) == ("pending", [])
    assert ctx(rt, tok, "writing_help", "draft a reply")["reason"] == "purpose_not_granted"
    assert ctx(rt, "ml_not-a-token", WF, REFUND)["reason"] == "unknown_client"
    rt.ledger.pause.pause(rt.clock(), 15)
    assert ctx(rt, rt.clients.mint("cursor"), "coding_help", "fix the stripe webhook")["reason"] == "paused"


def test_a_part_is_added_by_registering_it(published, monkeypatch):
    """A later part (a teammate's published work, say) needs no change to the tool: it registers, gets its share of the
    budget, releases through the shared Release and appears in the answer and the receipt's breakdown."""
    rt = published
    review(rt)

    class Notes:
        name, weight, max_items = "notes", 1, None
        what, source, follow_up = "A test part.", "This test.", "search_memory"

        def gather(self, ask, rel: Release, items: int) -> Found:
            text = rel.put(f"call {EMAIL} about the refund", 200)
            return Found(items=[{"text": text}] if text else [], derived={"notes": 1})

    monkeypatch.setattr(context, "PARTS", list(context.PARTS))
    context.register(Notes())
    with pytest.raises(ValueError, match="twice"):
        context.register(Notes())
    out = ctx(rt, approved(rt), WF, REFUND)
    p = parts(out)
    assert list(p) == ["workflows", "recent", "memory", "notes"]
    assert p["notes"]["items"] == [{"text": "call [EMAIL] about the refund"}]
    r = receipt(rt, out)
    assert r["derived_from"]["parts"]["notes"]["notes"] == 1 and r["masked"]["EMAIL"] >= 1


def test_the_tool_is_declared_once_with_both_label_forms():
    t = REGISTRY.tools["get_context"]
    assert [a.name for a in t.args] == ["task", "purpose", "time_range"] and t.read_only
    assert describe_call("get_context", {"task": "refund order ORD-20911"}) == "Getting context for “refund order ORD-20911”"
    assert scrub_label(describe_call("get_context", {"task": "refund order ORD-20911"})) == "Getting context"
    assert "get_context" in REGISTRY.instructions(tuple(REGISTRY))
    assert timedelta(hours=24) == context.RECENT
