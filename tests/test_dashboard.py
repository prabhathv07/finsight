"""Dashboard honesty: freshness badge and no public subscriber count."""

import datetime as dt
from types import SimpleNamespace

from dashboard.page import _is_fresh, render_page


def _briefing(run_date):
    return SimpleNamespace(
        run_date=run_date,
        created_at=None,
        model_name="gemini-2.5-flash",
        llm_output="## Summary\nMarkets steady.",
    )


def test_fresh_briefing_shows_live_badge():
    today = dt.date.today()
    html = render_page(_briefing(today), subscriber_count=4)
    assert ">Live</span>" in html


def test_stale_briefing_never_claims_live():
    stale = dt.date.today() - dt.timedelta(days=7)
    html = render_page(_briefing(stale), subscriber_count=4)
    assert ">Live</span>" not in html
    assert "Last briefing" in html


def test_subscriber_count_is_never_displayed():
    html = render_page(_briefing(dt.date.today()), subscriber_count=4)
    assert "4 subscribers" not in html


def test_monday_accepts_friday_briefing_as_fresh():
    monday = dt.date(2026, 12, 21)  # a Monday
    friday = dt.date(2026, 12, 18)
    assert _is_fresh(_briefing(friday), today=monday)
    assert not _is_fresh(_briefing(dt.date(2026, 12, 15)), today=monday)
