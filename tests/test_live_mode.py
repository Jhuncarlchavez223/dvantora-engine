"""Live mode end to end: real sources only, with Google replaced by fakes.

Covers the rule that matters most: example data must never reach a live report.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from engine import db
from engine.collectors import (
    build_collectors,
    google_ads_advertising,
    google_ads_forecast,
    google_ads_groups,
    google_ads_jobs,
    google_ads_value,
    live_sources,
)
from engine.collectors.google_ads import ClicksForecast, KeywordMetrics
from engine.collectors.google_ads_taxonomy import GEO_TARGETS, SEARCH_GROUPS, searches_for
from engine.config import settings
from engine.enums import SignalKey
from engine.pipeline import queue
from engine.pipeline.worker import execute_run

PLUMBING = {"service": "Plumbing", "location": "Brisbane, QLD"}
ROOFING = {"service": "Roofing", "location": "Sydney, NSW"}


def _metrics(keyword: str) -> KeywordMetrics:
    cpc = 40.0 if keyword in searches_for("plumbing", "au-qld-brisbane") else 20.0
    return KeywordMetrics(keyword, 1000, 50, cpc, cpc / 2, cpc * 2)


def _series(keywords, geo_target_ids, start, end, language_id="1000"):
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
    monkeypatch.setattr(google_ads_jobs, "fetch_monthly_series", _series)
    for module in (google_ads_advertising, google_ads_value):
        monkeypatch.setattr(
            module, "fetch_keywords_metrics", lambda ks, g: [_metrics(k) for k in ks]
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
    assert {c.vendor for c in build_collectors()} == {"google_ads", "abs", "none"}
    assert live_sources() == {
        "demand": "google_ads",
        "customer_value": "google_ads",
        "advertising": "google_ads",
        "trends": "google_ads",
        "competition": "none",
        "density": "abs",
    }


def test_live_report_scores_five_signals_and_names_the_missing_one(client, live):
    run_id = _run(client)
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    by_signal = {s["signal"]: s for s in report["signals"]}
    assert [k for k, s in by_signal.items() if s["score"] is None] == ["competition"]
    assert "Not measured yet" in by_signal["competition"]["notes"]
    assert report["provenance"]["coverage"] == pytest.approx(0.80)
    assert {s["vendor"] for s in report["provenance"]["sources"]} == {"google_ads", "abs"}
    assert "Queensland" in by_signal["density"]["headline"]
    assert len(report["data_month"]) == 7  # "YYYY-MM"
    page = client.get(f"/app/runs/{run_id}/report").text
    assert "Newest month in Google" in page and "Averages over the 12 months to" in page
    caveats = " ".join(report["analysis"]["caveats"])
    assert "Competition was not measured" in caveats
    assert "Business density was not measured" not in caveats
    assert "Australian Bureau of Statistics" in page


def test_pursue_is_out_of_reach_without_competition(client, live):
    """Five signals clear the evidence gate, but Competition is still missing."""
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    assert report["score"]["opportunity_score"] >= 70
    assert report["score"]["confidence"] >= 0.5
    assert report["score"]["verdict"] == "watch"
    assert report["provenance"]["gates_applied"] == ["G5_no_competition_evidence"]


def test_unconnected_signals_show_as_not_measured_in_the_app(client, live):
    run_id = _run(client)
    run_page = client.get(f"/app/runs/{run_id}").text
    assert run_page.count("not measured yet") == 1
    html = client.get(f"/app/runs/{run_id}/report").text
    assert "Real data, 5 of 6 signals." in html
    assert "Example data" not in html
    assert html.count("Not measured yet</span>") == 1
    assert html.count("<td>Not measured yet</td>") == 1


def test_report_shows_searches_budget_and_chart(client, live):
    run_id = _run(client)
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    assert len(report["searches"]) == 13
    assert all(k["average_cpc"] == 40.0 for k in report["searches"])
    html = client.get(f"/app/runs/{run_id}/report").text
    assert "What an ad budget could buy" in html
    assert "not a promise" in html
    assert "<polyline" in html


def test_budget_range_uses_paid_prices_and_googles_forecast(client, live):
    report = client.get(f"/api/v1/runs/{_run(client)}/report").json()
    assert [o["budget"] for o in report["budget"]["options"]] == [500, 1000, 2500, 5000]
    first = report["budget"]["options"][1]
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
    options = report["budget"]["options"]
    # $500 fits; $1,000 can't be spent, so $2,500 and $5,000 would only repeat it.
    assert [o["budget"] for o in options] == [500, 1000]
    big = options[-1]
    assert (big["expected_spend"], big["demand_limited"]) == (840, True)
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
    context = {r["payload"]["kind"]: r["payload"] for r in rows if r["signal"] is None}
    assert context == {
        "budget_forecast": with_forecast["budget"],
        "job_mix": with_forecast["jobs"],
    }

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
        "2026-12-17",
        "2027-01-15",
    )


@pytest.mark.parametrize("zone", ["Australia/Darwin", "Pacific/Kiritimati", "Pacific/Pago_Pago"])
def test_forecast_starts_in_the_future_wherever_the_account_is(live, zone):
    """Google refuses a start date that has already arrived in the account's time zone."""
    from tests.test_google_ads_groups import _market

    searches = [{"keyword": "plumber", "monthly_searches": 100, "average_cpc": 10.0}]
    for hour in range(24):
        now = datetime(2026, 12, 15, hour, 59, tzinfo=UTC)
        result = google_ads_forecast.collect_budget_forecast(
            _market(), searches, today=now.date
        )
        assert result is not None
        start = date.fromisoformat(result.payload["period_start"])
        assert start > now.astimezone(ZoneInfo(zone)).date()


# --- jobs people look for ---------------------------------------------------


def test_every_trade_has_jobs_with_five_searches_each():
    """A longer list would push a job up the ranking."""
    assert set(google_ads_jobs.JOBS) == set(SEARCH_GROUPS)
    for jobs in google_ads_jobs.JOBS.values():
        phrases = [phrase for group in jobs.values() for phrase in group]
        assert all(len(group) == 5 for group in jobs.values())
        assert len(phrases) == len(set(phrases))


def _job_series(local: int):
    """Australia-wide, "no hot water" leads. Locally, "blocked drain" does."""

    def fake(keywords, geo_target_ids, start, end, language_id="1000"):
        series = _series(keywords, geo_target_ids, start, end)
        national = geo_target_ids == ("2036",)
        leader = "no hot water" if national else "blocked drain"
        base = 1000 if national else local
        return {
            k: {m: (base * 100 if k == leader else base) + n for m in months}
            for n, (k, months) in enumerate(series.items())
        }

    return fake


@pytest.mark.parametrize(
    ("local", "ranked_by", "first"),
    [(0, "australia", "Hot water"), (1000, "local", "Blocked drains and toilets")],
)
def test_jobs_are_ranked_locally_only_when_enough_people_search(
    client, live, monkeypatch, local, ranked_by, first
):
    monkeypatch.setattr(google_ads_jobs, "fetch_monthly_series", _job_series(local))
    run_id = _run(client)
    jobs = client.get(f"/api/v1/runs/{run_id}/report").json()["jobs"]
    assert (jobs["ranked_by"], jobs["jobs"][0]["job"]) == (ranked_by, first)
    assert sum(j["national_share"] for j in jobs["jobs"]) == pytest.approx(1.0, abs=0.01)
    html = client.get(f"/app/runs/{run_id}/report").text
    assert "Jobs people look for" in html
    assert ("Too few people in Brisbane" in html) is (ranked_by == "australia")
    assert "not how many" in html


def test_job_failure_never_fails_the_run(client, live, monkeypatch):
    def broken(*args):
        raise RuntimeError("Google is down")

    monkeypatch.setattr(google_ads_jobs, "fetch_monthly_series", broken)
    run_id = _run(client)
    assert client.get(f"/api/v1/runs/{run_id}/report").json()["jobs"] is None
    assert "Jobs people look for" not in client.get(f"/app/runs/{run_id}/report").text


def test_darwin_can_be_researched(client, live):
    run_id = _run(client, {"service": "Plumbing", "location": "Darwin, NT"})
    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    assert report["market"]["market_key"] == "plumbing@au-nt-darwin"
    assert "plumber palmerston" in {k["keyword"] for k in report["searches"]}
    assert "Covers Darwin, Palmerston" in client.get(f"/app/runs/{run_id}/report").text
    assert "Covers" not in client.get(f"/app/runs/{_run(client)}/report").text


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
    assert "5 of 6" in html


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
    assert (len(supported["services"]), len(supported["locations"])) == (10, len(GEO_TARGETS))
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


def test_live_report_does_not_claim_published_prices(client, live):
    html = client.get(f"/app/runs/{_run(client)}/report").text
    assert "published pricing" not in html


def test_site_root_opens_the_app(client):
    response = client.get("/", follow_redirects=False)
    assert response.headers["location"] == "/app"
