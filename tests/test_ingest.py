"""Ingest: time cursors, de-duplication, exclusion re-check (and purge), redaction before storage."""

from dataclasses import replace
from datetime import timedelta

from memoryd.policy import Exclusions, IngestRules

from .conftest import NOW


def test_cursors_advance_and_rereads_never_duplicate(ienv):
    idx, ing = ienv["index"], ienv["ingestor"]
    first = idx.stats()
    assert first["moments"] == 17 and set(first["cursors"]) == {"ocr", "accessibility", "audio", "input"}
    rep = ing.run_once()
    assert rep.added == 0 and idx.stats()["moments"] == 17
    assert idx.cursor("ocr") <= NOW and idx.cursor("audio") < idx.cursor("ocr")


def test_excluded_apps_are_never_stored(ienv):
    raw = ienv["index"].raw_dump()
    assert "1Password" not in raw and "Tr0ub4dor" not in raw
    assert ienv["index"].stats()["excluded_total"] == 1


def test_keys_and_cards_are_masked_before_storage(ienv):
    raw = ienv["index"].raw_dump()
    assert "whsec_" not in raw and "4242 4242" not in raw
    assert "STRIPE_WEBHOOK_SECRET=[API_KEY]" in raw and "[CARD]" in raw
    assert "devops@orbitpay.dev" in raw  # emails are the grant's business: masked on release, not at ingest


def test_new_exclusions_purge_what_was_already_stored(ienv):
    p = ienv["policy"]["p"]
    ienv["policy"]["p"] = replace(p, ingest=IngestRules(redact=p.ingest.redact, exclude=Exclusions(apps=frozenset({"figma", "1password"}), url_domains=frozenset({"stripe.com"}))))
    rep = ienv["ingestor"].run_once()
    assert rep.purged == 2  # the Figma frame and the Stripe dashboard (a subdomain of stripe.com)
    raw = ienv["index"].raw_dump()
    assert "Checkout redesign" not in raw and "38 failed deliveries" not in raw
    assert ienv["index"].stats()["moments"] == 15


def test_capture_outage_keeps_cursors_and_reports_errors(ienv):
    from memoryd.capture import CaptureClient, CaptureError

    class Down(CaptureClient):
        def search(self, *a, **kw):
            raise CaptureError("capture service unreachable")

    before = ienv["index"].cursor("ocr")
    ienv["ingestor"].capture = Down("http://127.0.0.1:9", "k")
    ienv["clock"]["now"] = NOW + timedelta(hours=1)
    rep = ienv["ingestor"].run_once()
    assert len(rep.errors) == 4 and ienv["index"].cursor("ocr") == before
    out = ienv["gate"].search_memory(ienv["tokens"]["cursor"], "coding_help", "webhook signature")
    assert out["decision"] == "allow" and out["items"]  # agents are still answered from the index


def test_contentless_input_events_are_not_moments():
    from memoryd.capture import parse_hit

    base = {"id": 1, "timestamp": "2026-12-03T22:00:00Z", "app_name": "Claude", "window_title": "Claude"}
    for ev, text in [("click", ""), ("scroll", "scroll"), ("app_switch", "Claude"), ("click", None)]:
        assert parse_hit({"type": "Input", "content": {**base, "event_type": ev, "text_content": text}}) is None
    kept = parse_hit({"type": "Input", "content": {**base, "event_type": "clipboard", "text_content": "payload = await request.body()"}})
    assert kept is not None and kept.text == "payload = await request.body()"
