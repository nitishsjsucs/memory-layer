"""The console's read-only views (memoryd/console_views.py): Home, the Forget preview, receipt filters, references and
whether a workflow is shared. Each must answer from the same rules the gate and Forget apply, and change nothing."""

import hashlib
import json
from datetime import datetime, timedelta

from starlette.testclient import TestClient

from memoryd.db import iso
from memoryd.server import build_app

from .test_workflows import TOKENS, WF, at, published, republish, review, rt  # noqa: F401 - fixtures


def console(rt):
    return TestClient(build_app(rt, "mlc_t"), base_url="http://127.0.0.1:7341", headers={"Authorization": "Bearer mlc_t"})


def files(rt) -> dict:
    """Every byte the stores hold, so a test can prove a read changed nothing."""
    home = rt.settings.home
    out = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((home / "workflows").glob("*")) if p.is_file()}
    out["moments"] = rt.index.db.conn().execute("SELECT count(*), group_concat(ref) FROM moments").fetchone()[:]
    out["receipts"] = rt.ledger.receipts.count()
    return out


def test_the_forget_preview_matches_what_forget_removes_and_changes_nothing(published):
    rt, c = published, console(published)
    review(rt)
    lo, hi = iso(at(-4, "00:00:00")), iso(at(-4, "23:59:59"))
    before = files(rt)
    prev = c.get("/v1/forget/preview", params={"from": lo, "to": hi}).json()
    assert files(rt) == before  # a preview deletes nothing and writes no receipt
    assert prev["moments"] > 0 and prev["workflows"], prev
    refund = next(w for w in prev["workflows"] if w["title"] == "Handle a refund request")
    assert refund["shared"] is True and refund["deleted"] is False and refund["moments"] >= 1
    out = c.post("/v1/forget", json={"from": lo, "to": hi}).json()
    assert out["index"]["moments"] == prev["moments"] and out["index"]["by_source"] == prev["by_source"]
    assert out["index"]["workflow_citations"]["workflows"] >= len(prev["workflows"])
    listed = {w["id"]: w for w in c.get("/v1/workflows").json()["workflows"]}
    for w in prev["workflows"]:  # every workflow the preview named lost evidence, and stops being shared until reviewed
        assert listed[w["id"]]["evidenceDeleted"]["count"] >= 1
        assert listed[w["id"]]["sharing"] == {"shared": False, "reason": "unreviewed"}
    assert c.get("/v1/forget/preview", params={"from": hi, "to": lo}).status_code == 400
    assert c.get("/v1/forget/preview").status_code == 400


def test_home_counts_outside_agents_only_and_says_what_waits_for_the_owner(published):
    rt, c = published, console(published)
    g = rt.gate
    assert g.search_memory(TOKENS["cursor"], "coding_help", "webhook")["decision"] == "allow"
    pending = g.search_memory(TOKENS["claude_desktop"], "coding_help", "webhook deploy failed")
    home = c.get("/v1/home").json()
    # the workflow agents read and wrote all through the cycle, but they are Memory Layer's own: never counted here
    assert {a["id"] for a in home["agents_today"]} == {"cursor", "claude_desktop"}
    cursor = next(a for a in home["agents_today"] if a["id"] == "cursor")
    assert cursor["requests"] == 1 and cursor["allowed"] == 1 and cursor["tools"] == {"search_memory": 1} and cursor["released"] > 0
    assert cursor["last"]["decision"] == "allow"
    needs = home["needs_you"]
    assert needs["consent"]["count"] == 1 and needs["consent"]["items"][0]["id"] == pending["consent_id"]
    assert needs["unreviewed"]["count"] == 2 and needs["changed"]["count"] == 0
    assert home["workflows"]["count"] == 2 and home["workflows"]["shared"] == 0 and home["workflows"]["resumable"] is False
    st = c.get("/v1/status").json()
    assert st["agents"] == 2 and st["workflows"]["unreviewed"] == 2 and st["workflows"]["running"] is False
    revision = st["workflows"]["revision"]
    # reviewed and then changed by the agents: it moves to "changed since your review", and the status revision moves
    review(rt, "Handle a refund request")
    wid = next(w["id"] for w in rt.catalog.workflows() if w["title"] == "Handle a refund request")

    def reword(p):
        p["stages"][2]["procedure"][0]["text"] = "Refund the full order total to the card, shipping included"

    republish(rt, wid, reword)
    needs = c.get("/v1/home").json()["needs_you"]
    assert needs["changed"]["count"] == 1 and needs["changed"]["items"][0]["id"] == wid and needs["unreviewed"]["count"] == 1
    assert c.get("/v1/status").json()["workflows"]["revision"] > revision


def test_forgotten_evidence_puts_a_workflow_on_home_until_the_owner_reviews_it(published):
    rt, c = published, console(published)
    review(rt)
    c.post("/v1/forget", json={"from": iso(at(-4, "00:00:00")), "to": iso(at(-4, "23:59:59"))})
    ev = c.get("/v1/home").json()["needs_you"]["evidence"]
    assert ev["count"] >= 1 and ev["items"][0]["reviewReset"]["reason"] == "evidence_deleted"
    w = rt.catalog.get(ev["items"][0]["id"])
    rt.catalog.edit(w["id"], {"review_status": "reviewed", "expected_revision": w["revision"]})
    assert w["id"] not in {x["id"] for x in c.get("/v1/home").json()["needs_you"]["evidence"]["items"]}


def test_reserved_ids_cannot_be_connected_and_agents_say_whose_they_are(published):
    rt, c = published, console(published)
    for cid in ("workflow_review", "workflow_new_helper", "owner"):
        r = c.post("/v1/agents", json={"id": cid, "name": "Mine"})
        assert r.status_code == 400 and "reserved" in r.json()["error"]
    listed = c.get("/v1/agents").json()
    kinds = {a["id"]: a["kind"] for a in listed["agents"]}
    assert kinds["cursor"] == "agent" and kinds["workflow_review"] == "memory_layer"
    assert listed["own_prefixes"] == ["workflow_", "ml_"]  # the Agents screen names them from here, not from a copy


def test_receipt_filters_and_one_receipt(published):
    rt, c = published, console(published)
    g = rt.gate
    review(rt)
    pending = g.find_workflows(TOKENS["claude_desktop"], WF)
    rt.ledger.consent.approve(pending["consent_id"], "1h", rt.clock())
    wid = rt.catalog.workflows()[0]["id"]
    got = g.get_workflow(TOKENS["claude_desktop"], WF, wid)
    rows = lambda **p: c.get("/v1/receipts", params={"limit": 1000, **p}).json()["receipts"]  # noqa: E731
    assert rows() and {r["client_id"] for r in rows(who="agent")} == {"claude_desktop"}
    assert {r["client_id"] for r in rows(who="memory_layer")} == {f"workflow_{t}" for t in ("discover", "deepen", "review", "maintain")}
    assert rows(who="owner") == []
    reads = rows(workflow=wid, who="agent")
    assert [r["seq"] for r in reads] == [got["receipt_id"]] and reads[0]["derived_from"]["workflow"] == wid
    assert any(r["tool"] == "workflow_workspace" for r in rows(workflow=wid))  # the agents' publish of it
    under = rows(consent=pending["consent_id"])
    assert {r["decision"] for r in under} == {"pending", "allow"}
    assert c.get(f"/v1/receipts/{got['receipt_id']}").json()["seq"] == got["receipt_id"]
    assert c.get("/v1/receipts/99999").status_code == 404
    assert c.get("/v1/receipts", params={"who": "everyone"}).status_code == 400


def test_references_resolve_to_moments_until_memory_no_longer_holds_them(published):
    rt, c = published, console(published)
    m = c.get("/v1/search", params={"q": "ORD-20911"}).json()["results"][0]
    found = c.get("/v1/moments", params={"refs": f"{m['ref']},frame:999999"}).json()["moments"]
    assert found == {m["ref"]: {"id": m["id"], "ref": m["ref"], "ts": m["ts"]}}
    end = iso(datetime.fromisoformat(m["ts"].replace("Z", "+00:00")) + timedelta(seconds=1))
    assert c.post("/v1/forget", json={"from": m["ts"], "to": end}).json()["index"]["moments"] >= 1
    assert c.get("/v1/moments", params={"refs": m["ref"]}).json()["moments"] == {}


def test_each_workflow_says_whether_it_is_shared_and_which_steps_could_be(published):
    rt, c = published, console(published)
    wf = c.get("/v1/workflows").json()["workflows"][0]
    assert wf["sharing"] == {"shared": False, "reason": "unreviewed"}
    one = c.get(f"/v1/workflows/{wf['id']}").json()
    assert one["sharing"]["shared"] is False and len(one["sharing"]["steps"]) == len(one["workflow"]["stages"])
    c.post(f"/v1/workflows/{wf['id']}/edit", json={"review_status": "needs_edits", "expected_revision": one["workflow"]["revision"]})
    assert c.get("/v1/workflows").json()["workflows"][0]["sharing"]["reason"] == "needs_edits"
    review(rt)
    one = c.get(f"/v1/workflows/{wf['id']}").json()
    assert one["sharing"]["shared"] is True and all(one["sharing"]["steps"])
    assert json.loads(json.dumps(one["sharing"])) == one["sharing"]
