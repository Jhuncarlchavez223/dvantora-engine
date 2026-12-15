"""Live mode end to end: real sources only, with Google replaced by fakes.

Covers the rule that matters most: example data must never reach a live report.
"""

from __future__ import annotations

from datetime import date

import pytest

from engine import db
from engine.collectors import (
    build_collectors,
    google_ads_advertising,
    google_ads_forecast,
    google_ads_groups,
    google_ads_value,
    live_sources,
)
from engine.collectors.google_ads import ClicksForecast, KeywordMetrics
from engine.collectors.google_ads_taxonomy import SEARCH_GROUPS
from engine.collectors.google_ads_value import CPC_BASKET
from engine.config import settings
from engine.enums import SignalKey
from engine.pipeline import queue
from engine.pipeline.worker import execute_run

PLUMBING = {"service": "Plumbing", "location": "Brisbane, QLD"}
ROOFING = {"service": "Roofing", "location": "Sydney, NSW"}


def _metrics(keyword: str) -> KeywordMetrics:
    cpc = 40.0 if keyword in SEARCH_GROUPS["plumbing"] else 20.0
    return KeywordMetrics(keyword, 1000, 50, cpc, cpc / 2, cpc * 2)


def _series(keywords, geo_target_id, start, end, language_id="1000"):
    first = start[0] * 12 + start[1] - 1
    last = end[0] * 12 + end[1] - 1
    return {
        keyword: {
            f"{i // 12:04d}-{i % 12 + 1:02d}": 1000 + n + (i % 12) for i in range(first, last + 1)
        }
        for n, keyword in enumerate(keywords)
    }


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(settings, "collector_mode", "live")
    monkeypatch.setattr(google_ads_groups, "fetch_monthly_series", _series)
    monkeypatch.setattr(google_ads_advertising, "fetch_keyword_metrics", lambda k, g: _metrics(k))
    monkeypatch.setattr(
        google_ads_value, "fetch_keywords_metrics", lambda ks, g: [_metrics(k) for k in ks]
    )
    monkeypatch.setattr(
        google_ads_forecast,
        "fetch_clicks_forecast",
        lambda ks, g, daily, start, end: ClicksForecast(clicks=daily * 2, cost=daily * 30),
    )


def _drain() -> list[str]:
    finished = []
    while True:
        with db.connection() as conn:
            claimed = queue.claim_next(conn, "worker-test")
            conn.commit()
        if claimed is None:
            return finished
        with db.connection() as conn:
            finished.append(execute_run(conn, str(claimed["id"])))


def _run(client, market=PLUMBING) -> str:
    run_id = client.post("/api/v1/runs", json=market).json()["run_id"]
    assert _drain() == ["partial"]
    return run_id


def test_live_mode_never_uses_example_data(monkeypatch):
    monkeypatch.setattr(settings, "collector_mode", "live")
    assert {c.vendor for c in build_collectors()} == {"google_ads", "none"}
    assert live_sources() == {
        "demand": "google_ads",
        "customer_value": "google_ads",
        "advertising": "google_ads",
        "trends": "google_ads",
        "competition": "none",
        "density": "none",
    }


def test_live_report_scores_four_signals_and_names_the_other_two(client, live):
    run_id = _run(client)
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    by_signal = {s["signal"]: s for s in report["signals"]}
    assert [k for k, s in by_signal.items() if s["score"] is None] == ["competition", "density"]
    assert "Not measured yet" in by_signal["competition"]["notes"]
    assert report["provenance"]["coverage"] == pytest.approx(0.65)
    assert {s["vendor"] for s in report["provenance"]["sources"]} == {"google_ads"}
    caveats = " ".join(report["analysis"]["caveats"])
    assert "Competition was not measured" in caveats
    assert "Business density was not measured" in caveats


def test_pursue_is_out_of_reach_without_enough_evidence(client, live):
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    assert report["score"]["confidence"] < 0.5
    assert report["score"]["verdict"] != "pursue"
    assert "G2_low_confidence" in report["provenance"]["gates_applied"]


def test_unconnected_signals_show_as_not_measured_in_the_app(client, live):
    run_id = _run(client)
    run_page = client.get(f"/app/runs/{run_id}").text
    assert run_page.count("not measured yet") == 2
    html = client.get(f"/app/runs/{run_id}/report").text
    assert "Real data, 4 of 6 signals." in html
    assert "Example data" not in html
    assert html.count("Not measured yet</span>") == 2
    assert html.count("<td>Not measured yet</td>") == 2


def test_report_shows_searches_budget_and_chart(client, live):
    run_id = _run(client)
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    assert len(report["searches"]) == 10
    assert all(k["average_cpc"] == 40.0 for k in report["searches"])
    html = client.get(f"/app/runs/{run_id}/report").text
    assert "What an ad budget could buy" in html
    assert "not a promise" in html
    assert "<polyline" in html


def test_budget_range_uses_paid_prices_and_googles_forecast(client, live):
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    first = report["budget"]["options"][0]
    assert report["budget"]["typical_cpc"] == 40.0
    assert first["budget"] == 1000
    assert (first["clicks_low"], first["clicks_high"]) == (25, 67)  # 1000 / $40, and 2 a day
    assert first["demand_limited"] is False


def test_budget_never_claims_to_spend_more_than_searches_allow(client, live, monkeypatch):
    monkeypatch.setattr(
        google_ads_forecast,
        "fetch_clicks_forecast",
        lambda ks, g, daily, start, end: ClicksForecast(clicks=30, cost=840),
    )
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    big = report["budget"]["options"][-1]
    assert (big["budget"], big["expected_spend"], big["demand_limited"]) == (5000, 840, True)
    assert (big["clicks_low"], big["clicks_high"]) == (21, 30)


def test_forecast_failure_never_fails_the_run(client, live, monkeypatch):
    def broken(*args):
        raise RuntimeError("Google is down")

    monkeypatch.setattr(google_ads_forecast, "fetch_clicks_forecast", broken)
    run_id = _run(client)
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    assert report["budget"] is None
    assert "What an ad budget could buy" not in client.get(f"/app/runs/{run_id}/report").text


def test_forecast_is_stored_as_evidence_but_never_scored(client, live, monkeypatch):
    with_forecast = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    run_id = with_forecast["run_id"]
    rows = client.get(f"/api/v1/runs/{run_id}/evidence").json()["items"]
    [row] = [r for r in rows if r["signal"] is None]
    assert row["payload"] == with_forecast["budget"]

    monkeypatch.setattr(google_ads_forecast, "fetch_clicks_forecast", lambda *a: None)
    again = client.post("/api/v1/runs", json={**PLUMBING, "force_refresh": True}).json()["run_id"]
    _drain()
    without = client.get(f"/api/v1/runs/{again}/report").json()
    assert without["budget"] is None
    assert without["score"] == with_forecast["score"]


def test_forecast_needs_a_click_price():
    unpriced = [{"keyword": "plumber", "monthly_searches": 100, "average_cpc": None}]
    assert google_ads_forecast.typical_click_price(unpriced) is None


def test_click_price_is_weighted_by_searches():
    keywords = [
        {"keyword": "a", "monthly_searches": 900, "average_cpc": 10.0},
        {"keyword": "b", "monthly_searches": 100, "average_cpc": 110.0},
    ]
    assert google_ads_forecast.typical_click_price(keywords) == pytest.approx(20.0)


def test_forecast_covers_the_next_30_days(live):
    from tests.test_google_ads_groups import _market

    searches = [{"keyword": "plumber", "monthly_searches": 100, "average_cpc": 10.0}]
    result = google_ads_forecast.collect_budget_forecast(
        _market(), searches, today=lambda: date(2026, 12, 15)
    )
    assert result is not None
    assert result.signal is None
    assert (result.payload["period_start"], result.payload["period_end"]) == (
        "2026-12-16",
        "2027-01-14",
    )


# --- reuse ------------------------------------------------------------------


def test_live_run_is_reused_within_the_window(client, live):
    run_id = _run(client)
    again = client.post("/api/v1/runs", json=PLUMBING).json()
    assert (again["reused"], again["run_id"]) == (True, run_id)


def test_example_run_is_never_reused_in_live_mode(client, monkeypatch):
    client.post("/api/v1/runs", json=PLUMBING)
    assert _drain() == ["complete"]  # fixture mode
    monkeypatch.setattr(settings, "collector_mode", "live")
    assert client.post("/api/v1/runs", json=PLUMBING).json()["reused"] is False


def test_run_scored_by_an_older_method_is_not_reused(client, live):
    run_id = _run(client)
    with db.connection() as conn:
        conn.execute("UPDATE signals SET method_version='1.2' WHERE run_id=%s", (run_id,))
        conn.commit()
    assert client.post("/api/v1/runs", json=PLUMBING).json()["reused"] is False


def test_system_runs_do_not_use_up_the_quota(client, live):
    run_id = _run(client)
    with db.connection() as conn:
        conn.execute("UPDATE accounts SET run_quota_month = 1")
        conn.execute("UPDATE research_runs SET trigger='system' WHERE id=%s", (run_id,))
        conn.commit()
    try:
        assert client.post("/api/v1/runs", json=ROOFING).status_code == 202
    finally:
        with db.connection() as conn:
            conn.execute("UPDATE accounts SET run_quota_month = 50")
            conn.commit()


# --- comparison ---------------------------------------------------------------


def test_compare_ranks_live_markets_best_first(client, live):
    _run(client)
    _run(client, ROOFING)
    items = client.get("/api/v1/compare").json()["items"]
    assert [i["market"]["market_key"] for i in items] == [
        "plumbing@au-qld-brisbane",
        "roofing@au-nsw-sydney",
    ]
    assert items[0]["opportunity_score"] > items[1]["opportunity_score"]
    html = client.get("/app/compare").text
    assert html.index("Plumbing, Brisbane, QLD") < html.index("Roofing, Sydney, NSW")
    assert "4 of 6" in html


def test_compare_filters_by_service_and_location(client, live):
    _run(client)
    _run(client, ROOFING)
    by_service = client.get("/api/v1/compare", params={"service": "roofing"}).json()["items"]
    assert [i["market"]["market_key"] for i in by_service] == ["roofing@au-nsw-sydney"]
    nowhere = client.get("/app/compare", params={"location": "au-wa-perth"}).text
    assert "No live research to compare yet" in nowhere


def test_compare_uses_only_the_newest_report_per_market(client, live):
    _run(client)
    newest = client.post("/api/v1/runs", json={**PLUMBING, "force_refresh": True}).json()["run_id"]
    _drain()
    items = client.get("/api/v1/compare").json()["items"]
    assert [i["run_id"] for i in items] == [newest]


def test_compare_leaves_out_example_data_and_older_methods(client, live, monkeypatch):
    run_id = _run(client)
    monkeypatch.setattr(settings, "collector_mode", "fixture")
    client.post("/api/v1/runs", json={"service": "Electrical", "location": "Brisbane, QLD"})
    _drain()
    assert len(client.get("/api/v1/compare").json()["items"]) == 1
    with db.connection() as conn:
        conn.execute("UPDATE signals SET method_version='1.2' WHERE run_id=%s", (run_id,))
        conn.commit()
    assert client.get("/api/v1/compare").json()["items"] == []


def test_supported_markets_fill_the_form(client):
    supported = client.get("/api/v1/markets/supported").json()
    assert (len(supported["services"]), len(supported["locations"])) == (10, 5)
    html = client.get("/app").text
    assert '<option value="Pest control">' in html
    assert '<option value="Melbourne, VIC">' in html
    assert "Richmond" not in html  # known to the resolver, but has no live source


def test_every_supported_pair_resolves_from_its_display_name(client):
    supported = client.get("/api/v1/markets/supported").json()
    for service in supported["services"]:
        for location in supported["locations"]:
            body = {"service": service["display_name"], "location": location["display_name"]}
            answer = client.post("/api/v1/markets/resolve", json=body)
            assert answer.status_code == 200, (body, answer.text)
            key = answer.json()["market"]["market_key"]
            assert key == f"{service['slug']}@{location['slug']}"


def test_all_signals_are_always_present(client, live):
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    assert [s["signal"] for s in report["signals"]] == [s.value for s in SignalKey]


def test_price_basket_is_version_two():
    assert "house painter" in CPC_BASKET
    assert "painter" not in CPC_BASKET


def test_live_report_does_not_claim_published_prices(client, live):
    html = client.get(f"/app/runs/{_run(client)}/report").text
    assert "published pricing" not in html


def test_site_root_opens_the_app(client):
    response = client.get("/", follow_redirects=False)
    assert response.headers["location"] == "/app"
