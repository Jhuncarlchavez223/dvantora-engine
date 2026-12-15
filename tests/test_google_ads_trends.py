"""Market trends from Google Ads monthly search counts (method 1.2).

Every test replaces the Google Ads call with a fake. Nothing here reaches Google.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from engine.collectors import build_collectors
from engine.collectors import google_ads as gads
from engine.collectors import google_ads_trends as trends
from engine.collectors.base import MarketRef
from engine.config import settings
from engine.enums import EvidenceStatus, SignalKey
from engine.signals.normalise import normalise

BRISBANE_PLUMBING = MarketRef(
    market_id="m1",
    market_key="plumbing@au-qld-brisbane",
    service_slug="plumbing",
    location_slug="au-qld-brisbane",
    display_name="Plumbing — Brisbane, QLD",
    population=2_568_900,
)
TODAY = date(2026, 9, 22)


def _months(prior: int, last: int, count: int = 24) -> list[tuple[str, int]]:
    """`count` months ending 2026-08: the older year at `prior`, the newer at `last`."""
    out = []
    for i in range(count):
        index = 2026 * 12 + 7 - (count - 1 - i)  # 2026-08 is the newest
        value = last if i >= count - 12 else prior
        out.append((f"{index // 12:04d}-{index % 12 + 1:02d}", value))
    return out


def _collector(monkeypatch, series):
    calls = []

    def fake(keyword, geo_target_id, start, end, language_id="1000"):
        calls.append((keyword, geo_target_id, start, end))
        return series

    monkeypatch.setattr(trends, "fetch_monthly_searches", fake)
    return trends.GoogleAdsTrendsCollector(today=lambda: TODAY), calls


# --- collector -------------------------------------------------------------


def test_month_window_ends_last_complete_month():
    assert trends.month_window(TODAY) == ((2024, 7), (2026, 8))
    assert trends.month_window(date(2026, 1, 5), months=24) == ((2024, 1), (2025, 12))


def test_year_on_year_change_becomes_the_slope(monkeypatch):
    collector, calls = _collector(monkeypatch, _months(prior=1000, last=1120))
    [result] = collector.collect(BRISBANE_PLUMBING)
    assert result.status is EvidenceStatus.OK
    assert result.vendor == "google_ads"
    assert result.signal is SignalKey.TRENDS
    assert result.payload["yoy_slope"] == pytest.approx(0.12)
    assert result.payload["prior_12m"] == 12000
    assert result.payload["last_12m"] == 13440
    assert result.payload["granularity"] == "city"
    assert len(result.payload["series"]) == 24
    assert calls == [("plumber", "1000339", (2024, 7), (2026, 8))]


def test_only_the_newest_24_months_are_used(monkeypatch):
    # 26 months back: the two oldest (huge) months must be ignored.
    series = [("2024-07", 99999), ("2024-08", 99999)] + _months(prior=1000, last=1000)
    collector, _ = _collector(monkeypatch, series)
    [result] = collector.collect(BRISBANE_PLUMBING)
    assert result.payload["yoy_slope"] == pytest.approx(0.0)


def test_short_history_is_unavailable(monkeypatch):
    collector, _ = _collector(monkeypatch, _months(prior=1000, last=1000, count=23))
    [result] = collector.collect(BRISBANE_PLUMBING)
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == "trend_history_too_short"


def test_low_volume_is_unavailable(monkeypatch):
    collector, _ = _collector(monkeypatch, _months(prior=90, last=200))
    [result] = collector.collect(BRISBANE_PLUMBING)
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == "trend_volume_too_low"


def test_unmapped_market_never_calls_google(monkeypatch):
    def must_not_call(*args, **kwargs):
        raise AssertionError("Google Ads must not be called for unmapped markets")

    monkeypatch.setattr(trends, "fetch_monthly_searches", must_not_call)
    richmond = MarketRef(
        market_id="m2",
        market_key="plumbing@au-vic-richmond",
        service_slug="plumbing",
        location_slug="au-vic-richmond",
        display_name="Plumbing — Richmond, VIC",
    )
    [result] = trends.GoogleAdsTrendsCollector(today=lambda: TODAY).collect(richmond)
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == "google_ads_market_not_mapped"


# --- scorer (method 1.2) ----------------------------------------------------


def _live(slope):
    return {"yoy_slope": slope, "granularity": "city", "measure": "search_volume_yoy"}


def test_live_trend_uses_existing_curve_with_lower_confidence():
    result = normalise(SignalKey.TRENDS, [_live(0.12)], market_granularity="city")
    assert result.score == pytest.approx(74.0)
    assert result.confidence == pytest.approx(0.60)
    assert "Google search counts" in (result.notes or "")
    down = normalise(SignalKey.TRENDS, [_live(-0.04)], market_granularity="city")
    assert down.score == pytest.approx(42.0)
    assert down.headline == "Interest declining"


def test_fixture_trend_confidence_is_unchanged():
    result = normalise(
        SignalKey.TRENDS, [{"yoy_slope": 0.12, "granularity": "city"}], market_granularity="city"
    )
    assert result.confidence == pytest.approx(0.70)


def test_missing_live_slope_is_unavailable_not_flat():
    result = normalise(SignalKey.TRENDS, [_live(None)])
    assert result.score is None


# --- plumbing -----------------------------------------------------------------


class _FakeClient:
    """Just enough of GoogleAdsClient to build and answer one request."""

    def __init__(self, points):
        self.request = SimpleNamespace(
            keywords=[],
            geo_target_constants=[],
            historical_metrics_options=SimpleNamespace(
                year_month_range=SimpleNamespace(
                    start=SimpleNamespace(), end=SimpleNamespace()
                )
            ),
        )
        months = {
            name: SimpleNamespace(name=name)
            for name in ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY",
                         "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]
        }
        self.enums = SimpleNamespace(
            MonthOfYearEnum=SimpleNamespace(**months),
            KeywordPlanNetworkEnum=SimpleNamespace(GOOGLE_SEARCH="GOOGLE_SEARCH"),
        )
        self._points = [
            SimpleNamespace(year=y, month=months[m], monthly_searches=v) for y, m, v in points
        ]
        self._points.append(
            SimpleNamespace(year=2026, month=SimpleNamespace(name="UNKNOWN"), monthly_searches=5)
        )

    def get_type(self, name):
        return self.request

    def get_service(self, name):
        client = self
        return SimpleNamespace(
            geo_target_constant_path=lambda geo: f"geoTargetConstants/{geo}",
            language_constant_path=lambda lang: f"languageConstants/{lang}",
            generate_keyword_historical_metrics=lambda request: SimpleNamespace(
                results=[
                    SimpleNamespace(
                        keyword_metrics=SimpleNamespace(monthly_search_volumes=client._points)
                    )
                ]
            ),
        )


def test_fetch_monthly_searches_builds_range_and_parses_months(monkeypatch):
    fake = _FakeClient([(2026, "AUGUST", 4400), (2025, "DECEMBER", 3600)])
    monkeypatch.setattr(gads, "_client", lambda: fake)
    series = gads.fetch_monthly_searches("plumber", "1000339", (2024, 7), (2026, 8))
    assert series == [("2025-12", 3600), ("2026-08", 4400)]  # oldest first; UNKNOWN skipped
    date_range = fake.request.historical_metrics_options.year_month_range
    assert (date_range.start.year, date_range.start.month.name) == (2024, "JULY")
    assert (date_range.end.year, date_range.end.month.name) == (2026, "AUGUST")


def test_hybrid_mode_uses_live_trends(monkeypatch):
    monkeypatch.setattr(settings, "collector_mode", "hybrid")
    by_signal = {c.signal: c for c in build_collectors()}
    assert isinstance(by_signal[SignalKey.TRENDS], trends.GoogleAdsTrendsCollector)
