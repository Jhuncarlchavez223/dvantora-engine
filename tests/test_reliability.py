"""What happens when something goes wrong (01 §5, 02 §3.6).

Each test is a fault found in the December 2026 audit. Google is never called: the sources
are stand-ins that answer, fail or wait on request.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.auth.exceptions import RefreshError, TransportError

from engine import db
from engine.collectors import google_ads as gads
from engine.collectors.base import CollectorResult, SourceUnavailable
from engine.config import settings
from engine.enums import NOT_CONNECTED, EvidenceStatus, SignalKey
from engine.pipeline import queue, source_check, worker
from engine.signals.normalise import normalise

PLUMBING = {"service": "Plumbing", "location": "Brisbane, QLD"}
ANSWERS = {
    SignalKey.DEMAND: {"monthly_searches": 5000},
    SignalKey.CUSTOMER_VALUE: {"cpc": 20.0, "cpc_basket_median": 10.0},
    SignalKey.ADVERTISING: {"competition_index": 50},
    SignalKey.TRENDS: {"yoy_slope": 0.0, "granularity": "city"},
}
SOURCES = {s.value: "google_ads" if s in ANSWERS else "none" for s in SignalKey}


class FakeSource:
    def __init__(self, signal, failure=None, before=None):
        self.signal = signal
        self.name = f"fake.{signal.value}"
        self.vendor = SOURCES[signal.value]
        self._failure = failure
        self._before = before

    def collect(self, market):
        if self._before:
            self._before()
        if self._failure:
            raise self._failure
        answer = ANSWERS.get(self.signal)
        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK if answer else EvidenceStatus.ABSENT,
                vendor=self.vendor,
                endpoint="fake",
                request_hash="fake",
                payload=answer or {"reason": NOT_CONNECTED},
            )
        ]


@pytest.fixture
def sources(monkeypatch):
    """Choose which signals fail, and what runs just before one is collected."""

    def use(failing=(), reason="google_unavailable", before=None):
        monkeypatch.setattr(
            worker,
            "build_collectors",
            lambda: [
                FakeSource(
                    s,
                    SourceUnavailable(reason, "detail for the log") if s in failing else None,
                    (before or {}).get(s),
                )
                for s in SignalKey
            ],
        )

    return use


def _start(client) -> str:
    return client.post("/api/v1/runs", json={**PLUMBING, "force_refresh": True}).json()["run_id"]


def _work() -> str:
    with db.connection() as conn:
        claimed = queue.claim_next(conn, "worker-test")
        conn.commit()
    assert claimed is not None
    return worker.process(claimed)


def _run(client) -> tuple[str, str]:
    run_id = _start(client)
    return run_id, _work()


def _one(sql: str, *args):
    with db.connection() as conn:
        return conn.execute(sql, args).fetchone()


def _reusable(run_id: str) -> bool:
    market = _one("SELECT market_id FROM research_runs WHERE id=%s", run_id)["market_id"]
    with db.connection() as conn:
        return queue.find_fresh_run(conn, str(market), SOURCES) is not None


# --- a source fails ----------------------------------------------------------------------


def test_report_with_no_failures_is_reused(client, sources):
    sources()
    run_id, status = _run(client)
    assert status == "partial"  # two signals have no source, which is not a failure
    assert _reusable(run_id)


@pytest.mark.parametrize("signal", [SignalKey.TRENDS, SignalKey.ADVERTISING])
def test_report_with_a_failed_source_is_not_reused(client, sources, signal):
    sources(failing=[signal])
    run_id, status = _run(client)
    assert status == "partial"
    assert not _reusable(run_id)

    row = _one("SELECT * FROM evidence WHERE run_id=%s AND signal=%s", run_id, signal.value)
    assert (row["status"], row["vendor"]) == ("error", "google_ads")
    assert row["payload"] == {"reason": "google_unavailable"}

    report = client.get(f"/api/v1/runs/{run_id}/report").json()
    notes = next(s["notes"] for s in report["signals"] if s["signal"] == signal.value)
    assert "Google didn't answer" in notes


def test_failed_budget_estimate_is_not_kept_for_a_week(client, sources, monkeypatch):
    sources()
    monkeypatch.setitem(
        ANSWERS,
        SignalKey.DEMAND,
        {"monthly_searches": 5000, "keywords": [{"keyword": "plumber", "monthly_searches": 1}]},
    )

    def fail(*_):
        raise SourceUnavailable("google_unavailable")

    monkeypatch.setattr(worker, "collect_budget_forecast", fail)
    monkeypatch.setattr(worker, "collect_job_mix", lambda market: None)
    run_id, status = _run(client)
    assert status == "partial"
    assert not _reusable(run_id)


def test_total_failure_names_the_real_problem(client, sources):
    sources(failing=list(ANSWERS), reason="google_sign_in_failed")
    run_id, status = _run(client)
    assert status == "failed"
    assert client.get(f"/api/v1/runs/{run_id}").json()["error_code"] == "google_sign_in_failed"
    page = client.get(f"/app/runs/{run_id}").text
    assert "Google refused Dvantora" in page
    assert "This page refreshes" not in page


def test_comparison_prefers_a_report_without_failures(client, sources):
    sources()
    good, _ = _run(client)
    sources(failing=[SignalKey.TRENDS])
    _run(client)
    items = client.get("/api/v1/compare").json()["items"]
    assert [i["run_id"] for i in items] == [good]


# --- while a run is going ----------------------------------------------------------------


def test_progress_is_visible_during_a_run(client, sources):
    run_id = _start(client)
    seen = {}

    def look():
        seen.update(client.get(f"/api/v1/runs/{run_id}").json())

    sources(before={SignalKey.ADVERTISING: look})
    _work()
    stages = {s["stage"]: s["status"] for s in seen["stages"]}
    assert seen["current_stage"] == "collect_advertising"
    assert stages["collect_demand"] == "ok"
    assert stages["collect_advertising"] == "running"
    assert stages["collect_trends"] == "pending"


def test_cancelling_stops_the_run_at_once(client, sources):
    run_id = _start(client)
    answers = []

    def cancel():
        # From another thread, as the app would, so a lock held by the worker would hang it.
        caller = threading.Thread(
            target=lambda: answers.append(client.post(f"/api/v1/runs/{run_id}/cancel"))
        )
        caller.start()
        caller.join(timeout=5)

    sources(before={SignalKey.ADVERTISING: cancel})
    assert _work() == "cancelled"
    assert answers[0].status_code == 200

    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["status"] == "cancelled"
    assert {s["status"] for s in run["stages"]} <= {"ok", "failed", "skipped"}
    assert _one("SELECT count(*) AS n FROM reports WHERE run_id=%s", run_id)["n"] == 0


def test_a_finished_run_cannot_be_cancelled(client, sources):
    sources()
    run_id, status = _run(client)
    assert client.post(f"/api/v1/runs/{run_id}/cancel").status_code == 400
    assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == status


# --- the worker dies ---------------------------------------------------------------------


def _strand(run_id: str) -> None:
    """Make the worker that claimed this run look as if it died hours ago."""
    with db.connection() as conn:
        conn.execute(
            "UPDATE research_runs SET claimed_at = now() - interval '2 hours' WHERE id=%s",
            (run_id,),
        )
        queue.reap_stuck(conn)
        conn.commit()


def test_a_run_that_keeps_dying_is_given_up(client):
    run_id = _start(client)
    for attempt in range(1, settings.run_max_attempts + 1):
        with db.connection() as conn:
            claimed = queue.claim_next(conn, "worker-dies")
            conn.commit()
        assert claimed is not None and claimed["attempt"] == attempt
        _strand(run_id)
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert (run["status"], run["error_code"]) == ("failed", "too_many_attempts")


def test_a_retry_never_doubles_the_evidence(client, sources, monkeypatch):
    run_id = _start(client)

    def die():
        raise KeyboardInterrupt  # ends the worker, unlike an ordinary error

    sources(before={SignalKey.ADVERTISING: die})
    with pytest.raises(KeyboardInterrupt):
        _work()
    assert _one("SELECT count(*) AS n FROM evidence WHERE run_id=%s", run_id)["n"] > 0

    _strand(run_id)
    sources()
    assert _work() == "partial"
    assert _one("SELECT count(*) AS n FROM evidence WHERE run_id=%s", run_id)["n"] == 6


def test_a_slow_worker_cannot_overwrite_the_retry(client, sources):
    """The first worker comes back after its run was handed to a second one."""
    run_id = _start(client)

    def handed_over():
        _strand(run_id)
        with db.connection() as conn:
            assert queue.claim_next(conn, "worker-2") is not None
            conn.commit()

    sources(before={SignalKey.ADVERTISING: handed_over})
    assert _work() == "collecting"  # it stopped, and left the run to worker-2
    assert _one("SELECT count(*) AS n FROM reports WHERE run_id=%s", run_id)["n"] == 0


def test_a_crash_fails_the_run_but_not_the_worker(client, sources, monkeypatch):
    sources()

    def broken(normalised):
        raise ZeroDivisionError("bug")

    monkeypatch.setattr(worker, "compute", broken)
    run_id, status = _run(client)
    assert status == "failed"
    run = client.get(f"/api/v1/runs/{run_id}").json()
    assert run["error_code"] == "worker_error"
    assert "running" not in {s["status"] for s in run["stages"]}


# --- Google's errors ---------------------------------------------------------------------


def _ads_error(code):
    exc = gads.GoogleAdsException.__new__(gads.GoogleAdsException)
    exc.error = SimpleNamespace(code=lambda: code)
    return exc


@pytest.mark.parametrize(
    ("raised", "reason", "tries"),
    [
        (ServiceUnavailable("no internet"), "google_unavailable", gads.MAX_ATTEMPTS),
        (TransportError("no internet"), "google_unavailable", gads.MAX_ATTEMPTS),
        (RefreshError("invalid_grant"), "google_sign_in_failed", 1),
        (_ads_error(gads.grpc.StatusCode.UNAUTHENTICATED), "google_sign_in_failed", 1),
        (_ads_error(gads.grpc.StatusCode.INVALID_ARGUMENT), "google_error", 1),
        (
            _ads_error(gads.grpc.StatusCode.RESOURCE_EXHAUSTED),
            "google_limit_reached",
            gads.MAX_ATTEMPTS,
        ),
    ],
)
def test_google_errors_are_named_and_only_temporary_ones_retried(
    monkeypatch, raised, reason, tries
):
    monkeypatch.setattr(gads.time, "sleep", lambda seconds: None)
    timeouts = []

    def method(request, timeout):
        timeouts.append(timeout)
        raise raised

    with pytest.raises(SourceUnavailable) as caught:
        gads._call(method, "request")
    assert caught.value.reason == reason
    assert timeouts == [gads.TIMEOUT_SECONDS] * tries  # never waits forever


# --- no invented figures -----------------------------------------------------------------


@pytest.mark.parametrize("signal", list(SignalKey))
def test_a_missing_figure_never_becomes_a_score(signal):
    result = normalise(signal, [{}], 2_000_000, "city")
    assert result.score is None
    assert result.confidence == 0.0


def test_one_missing_competition_figure_is_enough():
    complete = {"aggregator_share": 0.2, "paid_slots": 1, "distinct_domains": 8}
    assert normalise(SignalKey.COMPETITION, [complete]).score is not None
    for figure in complete:
        partial = {k: v for k, v in complete.items() if k != figure}
        assert normalise(SignalKey.COMPETITION, [partial]).score is None


# --- the daily check ---------------------------------------------------------------------


@pytest.fixture
def checks(monkeypatch):
    monkeypatch.setattr(settings, "collector_mode", "live")
    monkeypatch.setattr(source_check, "LOOK_EVERY_SECONDS", 0.0)
    monkeypatch.setattr(source_check, "_next_look", 0.0)
    with db.connection() as conn:
        conn.execute("TRUNCATE source_checks")
        conn.commit()

    def google_answers(searches=1000, failure=None):
        def fetch(keywords, geo):
            if failure:
                raise SourceUnavailable(failure)
            return [SimpleNamespace(avg_monthly_searches=searches)]

        monkeypatch.setattr(source_check, "fetch_keywords_metrics", fetch)

    return google_answers


def _age_last_check(hours: int) -> None:
    with db.connection() as conn:
        conn.execute(
            "UPDATE source_checks SET checked_at = checked_at - make_interval(hours => %s)",
            (hours,),
        )
        conn.commit()


def test_a_working_connection_is_checked_once_a_day(client, checks):
    checks()
    assert source_check.check_if_due() is True
    assert source_check.check_if_due() is False
    assert "Google Ads connection: working. Last checked just now." in client.get("/app").text
    _age_last_check(25)
    assert source_check.check_if_due() is True


def test_a_broken_connection_is_shown_and_checked_again_sooner(client, checks):
    checks(failure="google_sign_in_failed")
    assert source_check.check_if_due() is True
    page = client.get("/app").text
    assert "Google Ads isn&#39;t working." in page or "Google Ads isn't working." in page
    assert "needs to be renewed" in page
    _age_last_check(2)
    checks()
    assert source_check.check_if_due() is True
    assert "connection: working" in client.get("/app").text


def test_an_empty_answer_counts_as_broken(client, checks):
    checks(searches=0)
    source_check.check_if_due()
    assert client.get("/api/v1/sources/status").json()["items"][0]["ok"] is False


def test_example_data_mode_never_checks_google(monkeypatch):
    def never(*_):
        raise AssertionError("Google was called")

    monkeypatch.setattr(source_check, "_next_look", 0.0)
    monkeypatch.setattr(source_check, "fetch_keywords_metrics", never)
    assert source_check.check_if_due() is False
