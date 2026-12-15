"""Grouped searches behind Demand and Trends (04 §4.1 and §4.6, method 1.4).

Every test replaces the Google Ads call with a fake. Nothing here reaches Google.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from engine.collectors import google_ads as gads
from engine.collectors import google_ads_groups as groups
from engine.collectors.base import MarketRef
from engine.collectors.google_ads_demand import GoogleAdsDemandCollector
from engine.collectors.google_ads_taxonomy import (
    GEO_TARGETS,
    PLACE_NAMES,
    PLACE_SEARCHES,
    SEARCH_GROUPS,
    SERVICE_KEYWORDS,
    main_searches,
    searches_for,
)
from engine.collectors.google_ads_trends import GoogleAdsTrendsCollector
from engine.collectors.google_ads_value import basket_searches
from engine.enums import EvidenceStatus, SignalBand, SignalKey
from engine.signals.normalise import about, normalise

TODAY = date(2026, 9, 22)
PERIODS = [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(2024 * 12 + 8, 2026 * 12 + 8)]


def _market(service: str = "plumbing", location: str = "au-qld-brisbane") -> MarketRef:
    return MarketRef(
        market_id="m1",
        market_key=f"{service}@{location}",
        service_slug=service,
        location_slug=location,
        display_name=f"{service} — {location}",
    )


BRISBANE = "au-qld-brisbane"


def _months(prior: int, last: int, bump: int = 0) -> dict[str, int]:
    """24 months ending 2026-08. `bump` nudges one month so a series stays distinct."""
    values = [prior] * 12 + [last] * 12
    values[0] += bump
    values[1] -= bump
    return dict(zip(PERIODS, values, strict=True))


def _series(changes: dict[str, float], prior: int = 1000) -> dict[str, dict[str, int]]:
    """Every search of each trade, moving by that trade's change."""
    return {
        phrase: _months(prior, round(prior * (1 + change)), bump=n)
        for slug, change in changes.items()
        for n, phrase in enumerate(searches_for(slug, BRISBANE))
    }


def _fake(monkeypatch, series):
    calls = []

    def fake(keywords, geo_target_ids, start, end, language_id="1000"):
        calls.append((keywords, geo_target_ids, start, end))
        return series

    monkeypatch.setattr(groups, "fetch_monthly_series", fake)
    return calls


# --- taxonomy ---------------------------------------------------------------


def test_every_trade_has_ten_searches_and_none_is_shared():
    everything = [p for group in SEARCH_GROUPS.values() for p in group]
    assert all(len(group) == 10 for group in SEARCH_GROUPS.values())
    assert len(everything) == len(set(everything))
    assert all(p == p.strip().lower() for p in everything)


def test_every_trade_has_three_searches_that_name_the_place():
    assert set(PLACE_SEARCHES) == set(SEARCH_GROUPS)
    templates = [t for group in PLACE_SEARCHES.values() for t in group]
    assert all(len(group) == 3 for group in PLACE_SEARCHES.values())
    assert len(templates) == len(set(templates))
    assert all(t.endswith(" {}") for t in templates)


def test_every_place_has_a_name_and_a_google_location():
    assert set(PLACE_NAMES) == set(GEO_TARGETS)
    assert all(len(ids) == len(set(ids)) for ids in GEO_TARGETS.values())


def test_darwin_covers_palmerston_and_the_rural_area_without_overlaps():
    """Darwin, Palmerston and Litchfield councils. Google adds overlapping places twice,
    so its own "Darwin" city target (1000322) must never be combined with these."""
    assert GEO_TARGETS["au-nt-darwin"] == ("9112664", "9112712", "9208538")
    searches = searches_for("plumbing", "au-nt-darwin")
    assert {"plumber", "plumber darwin", "plumber palmerston"} <= set(searches)
    assert main_searches("plumbing", "au-nt-darwin") == ("plumber", "plumber darwin")


def test_every_main_search_is_in_the_price_basket():
    """Otherwise a trade could be compared with itself under another name."""
    assert set(SERVICE_KEYWORDS.values()) <= set(basket_searches(BRISBANE))


def test_every_supported_market_exists_in_the_database(conn):
    services = {r["slug"] for r in conn.execute("SELECT slug FROM services").fetchall()}
    locations = {r["slug"] for r in conn.execute("SELECT slug FROM locations").fetchall()}
    assert set(SEARCH_GROUPS) <= services
    assert set(GEO_TARGETS) <= locations


# --- grouping ---------------------------------------------------------------


def test_month_window_ends_last_complete_month():
    assert groups.month_window(TODAY) == ((2024, 7), (2026, 8))
    assert groups.month_window(date(2026, 1, 5), months=24) == ((2024, 1), (2025, 12))


def test_searches_google_treats_as_one_are_counted_once():
    series = {
        "house painter": _months(100, 200),
        "interior house painting": _months(100, 200),  # identical every month
        "interior painter": _months(50, 60),
    }
    group = groups.build_groups(series, BRISBANE)["painting"]
    assert [k["keyword"] for k in group.keywords] == ["house painter", "interior painter"]
    assert group.last_12m == 12 * (200 + 60)


def test_a_search_with_missing_months_is_left_out_not_filled_in():
    short = _months(100, 100)
    del short["2025-03"]
    series = {"plumber": _months(500, 500), "gas fitter": short}
    group = groups.build_groups(series, BRISBANE)["plumbing"]
    assert [k["keyword"] for k in group.keywords] == ["plumber"]


def test_only_the_newest_24_months_are_used():
    series = {"plumber": {"2024-07": 99999, "2024-08": 99999, **_months(1000, 1000)}}
    assert groups.build_groups(series, BRISBANE)["plumbing"].yoy == pytest.approx(0.0)


def test_no_data_gives_no_groups():
    assert groups.build_groups({}, BRISBANE) == {}
    assert groups.build_groups({"plumber": {}}, BRISBANE) == {}


def test_a_search_naming_the_place_counts_only_there():
    series = {"plumber": _months(100, 100), "plumber darwin": _months(400, 400)}
    darwin = groups.build_groups(series, "au-nt-darwin")["plumbing"]
    brisbane = groups.build_groups(series, BRISBANE)["plumbing"]
    assert (darwin.last_12m, brisbane.last_12m) == (12 * 500, 12 * 100)


# --- demand -----------------------------------------------------------------


def test_demand_adds_up_the_trades_searches(monkeypatch):
    calls = _fake(monkeypatch, _series({"plumbing": 0.0, "roofing": 0.0}))
    [result] = GoogleAdsDemandCollector(today=lambda: TODAY).collect(_market())
    assert result.status is EvidenceStatus.OK
    assert result.payload["monthly_searches"] == 13_000
    assert result.payload["searches_counted"] == result.payload["searches_requested"] == 13
    assert result.payload["keyword_set_version"] == "k2"
    assert (result.payload["period_start"], result.payload["period_end"]) == ("2025-09", "2026-08")
    [(keywords, geo, start, end)] = calls
    assert len(keywords) == 130  # one request covers every trade in the city
    assert (geo, start, end) == (("1000339",), (2024, 7), (2026, 8))


def test_demand_sentence_states_the_measured_number(monkeypatch):
    _fake(monkeypatch, _series({"plumbing": 0.0}))
    [result] = GoogleAdsDemandCollector(today=lambda: TODAY).collect(_market())
    scored = normalise(SignalKey.DEMAND, [result.payload])
    assert "13,000 searches a month" in (scored.detail or "")
    assert "13 common ways" in (scored.detail or "")


def test_counts_are_shown_no_finer_than_google_reports_them():
    assert [about(v) for v in (10762, 5392, 278, 98, 12, 4, 0)] == [
        "11,000", "5,400", "280", "98", "12", "4", "0",
    ]


def test_demand_without_history_is_unavailable(monkeypatch):
    _fake(monkeypatch, _series({"roofing": 0.0}))
    [result] = GoogleAdsDemandCollector(today=lambda: TODAY).collect(_market())
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == "no_search_history"


@pytest.mark.parametrize("collector", [GoogleAdsDemandCollector, GoogleAdsTrendsCollector])
def test_unmapped_market_never_calls_google(monkeypatch, collector):
    def must_not_call(*args, **kwargs):
        raise AssertionError("Google Ads must not be called for unmapped markets")

    monkeypatch.setattr(groups, "fetch_monthly_series", must_not_call)
    for market in (_market(location="au-vic-richmond"), _market(service="tarot")):
        [result] = collector(today=lambda: TODAY).collect(market)
        assert result.status is EvidenceStatus.ABSENT
        assert result.payload["reason"] == "google_ads_market_not_mapped"


# --- trends -----------------------------------------------------------------

OTHERS = ["electrical", "roofing", "painting", "landscaping", "cleaning"]


def _trend(monkeypatch, plumbing: float, others: float, trades: list[str] = OTHERS):
    _fake(monkeypatch, _series({"plumbing": plumbing, **dict.fromkeys(trades, others)}))
    [result] = GoogleAdsTrendsCollector(today=lambda: TODAY).collect(_market())
    return result


def test_a_fall_shared_by_every_trade_is_not_a_declining_market(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.20, others=-0.20)
    assert result.payload["market_yoy"] == pytest.approx(-0.20)
    assert result.payload["yoy_slope"] == pytest.approx(0.0)
    scored = normalise(SignalKey.TRENDS, [result.payload], market_granularity="city")
    assert scored.score == pytest.approx(50.0)
    assert scored.band is SignalBand.MODERATE


def test_falling_faster_than_other_trades_is_declining(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.40, others=-0.20)
    assert result.payload["yoy_slope"] == pytest.approx(-0.25)
    scored = normalise(SignalKey.TRENDS, [result.payload], market_granularity="city")
    assert scored.band is SignalBand.DECLINING
    assert scored.headline == "Falling behind other trades"


def test_falling_slower_than_other_trades_is_growing(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.10, others=-0.25)
    scored = normalise(SignalKey.TRENDS, [result.payload], market_granularity="city")
    assert scored.band is SignalBand.GROWING


def test_small_gaps_are_treated_as_noise(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.26, others=-0.20)  # 7.5% behind
    scored = normalise(SignalKey.TRENDS, [result.payload], market_granularity="city")
    assert scored.band is SignalBand.MODERATE
    assert scored.confidence == pytest.approx(0.50)


def test_both_real_changes_are_shown_to_the_reader(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.40, others=-0.20)
    scored = normalise(SignalKey.TRENDS, [result.payload], market_granularity="city")
    assert "fell 40%" in (scored.detail or "")
    assert "fell 20%" in (scored.detail or "")


def test_too_few_trades_to_compare_is_unavailable(monkeypatch):
    result = _trend(monkeypatch, plumbing=-0.2, others=-0.2, trades=OTHERS[:4])
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == "trend_benchmark_too_small"


def test_low_volume_trend_is_unavailable(monkeypatch):
    series = _series(dict.fromkeys(OTHERS, 0.0))
    series["plumber"] = _months(90, 200)
    _fake(monkeypatch, series)
    [result] = GoogleAdsTrendsCollector(today=lambda: TODAY).collect(_market())
    assert result.payload["reason"] == "trend_volume_too_low"


def test_missing_slope_is_unavailable_not_flat():
    payload = {"measure": "relative_yoy", "yoy_slope": None, "granularity": "city"}
    assert normalise(SignalKey.TRENDS, [payload]).score is None


def test_example_trend_path_is_unchanged():
    result = normalise(
        SignalKey.TRENDS, [{"yoy_slope": 0.12, "granularity": "city"}], market_granularity="city"
    )
    assert result.confidence == pytest.approx(0.70)
    assert result.headline == "Interest trending up"


# --- request plumbing ---------------------------------------------------------


class _FakeClient:
    """Just enough of GoogleAdsClient to build and answer one request."""

    def __init__(self, results):
        self.sent = 0
        self.results = results
        self.request = SimpleNamespace(
            keywords=[],
            geo_target_constants=[],
            historical_metrics_options=SimpleNamespace(
                year_month_range=SimpleNamespace(start=SimpleNamespace(), end=SimpleNamespace())
            ),
        )
        self.enums = SimpleNamespace(
            MonthOfYearEnum=SimpleNamespace(**{m: SimpleNamespace(name=m) for m in gads.MONTHS}),
            KeywordPlanNetworkEnum=SimpleNamespace(GOOGLE_SEARCH="GOOGLE_SEARCH"),
        )

    def get_type(self, name):
        return self.request

    def get_service(self, name):
        return SimpleNamespace(
            geo_target_constant_path=lambda geo: f"geoTargetConstants/{geo}",
            language_constant_path=lambda lang: f"languageConstants/{lang}",
            generate_keyword_historical_metrics=self._answer,
        )

    def _answer(self, request, timeout):
        self.sent += 1
        return SimpleNamespace(results=self.results)


def _result(text, points):
    return SimpleNamespace(
        text=text,
        keyword_metrics=SimpleNamespace(
            monthly_search_volumes=[
                SimpleNamespace(year=y, month=SimpleNamespace(name=m), monthly_searches=v)
                for y, m, v in points
            ]
        ),
    )


@pytest.fixture(autouse=True)
def _fresh_request_state(monkeypatch):
    monkeypatch.setattr(gads, "MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(gads, "_series_cache", {})


def test_series_request_is_built_parsed_and_cached(monkeypatch):
    fake = _FakeClient(
        [
            _result("Plumber", [(2026, "AUGUST", 4400), (2025, "DECEMBER", 3600)]),
            _result("gas fitter", [(2026, "AUGUST", 260), (2026, "UNKNOWN", 5)]),
        ]
    )
    monkeypatch.setattr(gads, "_client", lambda: fake)
    args = (["plumber", "gas fitter"], ("1", "2"), (2024, 7), (2026, 8))
    series = gads.fetch_monthly_series(*args)
    assert series == {
        "plumber": {"2026-08": 4400, "2025-12": 3600},
        "gas fitter": {"2026-08": 260},  # UNKNOWN month skipped
    }
    assert fake.request.geo_target_constants == ["geoTargetConstants/1", "geoTargetConstants/2"]
    date_range = fake.request.historical_metrics_options.year_month_range
    assert (date_range.start.year, date_range.start.month.name) == (2024, "JULY")
    assert (date_range.end.year, date_range.end.month.name) == (2026, "AUGUST")
    assert gads.fetch_monthly_series(*args) == series
    assert fake.sent == 1  # Trends reuses what Demand just fetched


def _google_error(code):
    exc = gads.GoogleAdsException.__new__(gads.GoogleAdsException)
    exc.error = SimpleNamespace(code=lambda: code)
    return exc


def test_temporary_failures_are_retried(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(gads.time, "sleep", waits.append)
    attempts = iter([_google_error(gads.grpc.StatusCode.RESOURCE_EXHAUSTED), None])

    def method(request, timeout):
        failure = next(attempts)
        if failure:
            raise failure
        return "answer"

    assert gads._call(method, "request") == "answer"
    assert len(waits) == 1


def test_permanent_failures_are_not_retried(monkeypatch):
    calls = []

    def method(request, timeout):
        calls.append(request)
        raise _google_error(gads.grpc.StatusCode.PERMISSION_DENIED)

    with pytest.raises(gads.SourceUnavailable):
        gads._call(method, "request")
    assert len(calls) == 1


def test_retries_stop_eventually(monkeypatch):
    monkeypatch.setattr(gads.time, "sleep", lambda seconds: None)
    calls = []

    def method(request, timeout):
        calls.append(request)
        raise _google_error(gads.grpc.StatusCode.UNAVAILABLE)

    with pytest.raises(gads.SourceUnavailable):
        gads._call(method, "request")
    assert len(calls) == gads.MAX_ATTEMPTS
