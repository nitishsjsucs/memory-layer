"""The sample day must work whatever time it is when someone demos it."""

import json
from datetime import datetime, timedelta

import pytest

from memoryd.fixture_capture import DEFAULT_FIXTURE, _place


@pytest.mark.parametrize("hhmm", ["08:05", "11:00", "15:00", "16:30", "23:59"])
def test_sample_day_is_today_in_the_past_and_keeps_its_gaps(hhmm):
    h, m = map(int, hhmm.split(":"))
    now = datetime.now().astimezone().replace(hour=h, minute=m, second=0, microsecond=0)
    raw = json.loads(DEFAULT_FIXTURE.read_text())["moments"]
    placed = _place(raw, now)
    ts = [p["ts"] for p in placed]
    assert max(ts) < now and now - max(ts) <= timedelta(hours=9)
    meeting = [p["ts"] for p in placed if p["type"] == "Audio"]
    assert all(now - t < timedelta(hours=24) for t in meeting)  # meeting_recap's 24-hour look-back reaches it
    first, last = min(ts), max(ts)
    assert last - first == timedelta(hours=15, minutes=1, seconds=9) - timedelta(hours=9, minutes=12, seconds=4)
