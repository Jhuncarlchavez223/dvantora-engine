"""Postgres-as-queue (01 §5, 02 §3.6). No Redis, no external broker."""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Json

from engine.config import settings
from engine.db import Conn, require
from engine.enums import ACTIVE_STATUSES, RunStatus, RunTrigger, StageStatus
from engine.errors import run_in_progress
from engine.pipeline import stages

ACTIVE = [status.value for status in ACTIVE_STATUSES]


class RunStopped(Exception):
    """The run was cancelled, or handed to another worker, while this one was busy."""


def find_fresh_run(
    conn: Conn,
    market_id: str,
    required_sources: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """ADR-0005 — the freshness lookup this index exists for.

    `required_sources` maps each signal the engine currently collects live to
    the vendor that collects it, e.g. {"demand": "google_ads"}. A recent run is
    only returned if none of its evidence for those signals came from a
    different vendor. This stops an example-data (fixture) run from being reused
    when live data was expected. With no required sources, any recent run from the
    current scoring method qualifies.

    A run scored by an older method is never reused: the two scores would not mean
    the same thing. Nor is a run where a source failed: trying again may fill the gap.
    """
    required = required_sources or {}
    signals = list(required)
    vendors = [required[s] for s in signals]
    return conn.execute(
        """
        SELECT r.id, r.status, r.completed_at,
               EXTRACT(EPOCH FROM (now() - r.completed_at)) / 3600.0 AS age_hours
        FROM research_runs r
        WHERE r.market_id = %s
          AND r.status IN ('complete','partial')
          AND r.completed_at > now() - make_interval(hours => %s)
          AND NOT EXISTS (
              SELECT 1
              FROM evidence e
              JOIN unnest(%s::text[], %s::text[]) AS req(signal, vendor)
                ON e.signal::text = req.signal
              WHERE e.run_id = r.id
                AND e.vendor <> req.vendor
          )
          AND NOT EXISTS (
              SELECT 1 FROM signals s
              WHERE s.run_id = r.id AND s.method_version <> %s
          )
          AND NOT EXISTS (
              SELECT 1 FROM evidence e WHERE e.run_id = r.id AND e.status = 'error'
          )
        ORDER BY r.completed_at DESC
        LIMIT 1
        """,
        (
            market_id,
            settings.freshness_window_hours,
            signals,
            vendors,
            settings.method_version,
        ),
    ).fetchone()


def enqueue(
    conn: Conn,
    market_id: str,
    account_id: str | None,
    trigger: RunTrigger = RunTrigger.USER,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    if idempotency_key:
        existing = conn.execute(
            "SELECT * FROM research_runs WHERE requested_by = %s AND idempotency_key = %s",
            (account_id, idempotency_key),
        ).fetchone()
        if existing:
            return existing

    active = conn.execute(
        "SELECT id FROM research_runs WHERE market_id = %s AND status IN "
        "('queued','collecting','scoring','analyzing')",
        (market_id,),
    ).fetchone()
    if active:
        raise run_in_progress(str(active["id"]))

    return require(
        conn.execute(
            """
        INSERT INTO research_runs (market_id, requested_by, trigger, budget_cents,
                                   idempotency_key)
        VALUES (%s,%s,%s,%s,%s)
        RETURNING *
        """,
            (market_id, account_id, trigger.value, settings.run_budget_cents, idempotency_key),
        ).fetchone(),
        "inserted run",
    )


def claim_next(conn: Conn, worker_id: str) -> dict[str, Any] | None:
    """The claim query specified in 02 §3.6. SKIP LOCKED is what makes it safe."""
    return conn.execute(
        """
        UPDATE research_runs
           SET status = 'collecting',
               claimed_at = now(),
               claimed_by = %s,
               started_at = COALESCE(started_at, now()),
               attempt = attempt + 1
         WHERE id = (
             SELECT id FROM research_runs
              WHERE status = 'queued'
              ORDER BY requested_at
              FOR UPDATE SKIP LOCKED
              LIMIT 1
         )
        RETURNING *
        """,
        (worker_id,),
    ).fetchone()


def keep_claim(conn: Conn, run_id: str, attempt: int) -> None:
    """Confirm the run is still this worker's, and renew its lease.

    Called before every write, so a cancelled run stops at the next step. It also locks
    the run until the next commit, so a cancel can't slip in halfway through a write.
    """
    held = conn.execute(
        "UPDATE research_runs SET claimed_at = now() WHERE id = %s AND attempt = %s "
        "AND status IN ('collecting','scoring','analyzing') RETURNING id",
        (run_id, attempt),
    ).fetchone()
    if held is None:
        raise RunStopped(run_id)


def cancel(conn: Conn, run_id: str) -> bool:
    """Cancel an unfinished run. False when it had already finished."""
    row = conn.execute(
        "UPDATE research_runs SET status = 'cancelled', completed_at = now() "
        "WHERE id = %s AND status::text = ANY(%s) RETURNING id",
        (run_id, ACTIVE),
    ).fetchone()
    if row is None:
        return False
    stages.close(conn, run_id, StageStatus.SKIPPED)
    return True


def fail(conn: Conn, run_id: str, attempt: int, error_code: str, error_detail: str) -> bool:
    """Fail a run that can't continue. False when it is no longer this attempt's run."""
    row = conn.execute(
        "UPDATE research_runs SET status = 'failed', completed_at = now(), "
        "error_code = %s, error_detail = %s "
        "WHERE id = %s AND attempt = %s AND status::text = ANY(%s) RETURNING id",
        (error_code, error_detail, run_id, attempt, ACTIVE),
    ).fetchone()
    if row is None:
        return False
    stages.close(conn, run_id, StageStatus.FAILED)
    emit_event(conn, "run.failed", {"run_id": run_id, "reason": error_code})
    return True


def reap_stuck(conn: Conn) -> int:
    """02 §3.6 — without this, one worker crash strands a run forever.

    A run that has already used all its attempts is failed instead of queued again.
    """
    worn_out = conn.execute(
        "SELECT id, attempt FROM research_runs "
        "WHERE status IN ('collecting','scoring','analyzing') AND attempt >= %s "
        "AND claimed_at < now() - make_interval(secs => %s) FOR UPDATE SKIP LOCKED",
        (settings.run_max_attempts, settings.run_lease_seconds),
    ).fetchall()
    for row in worn_out:
        fail(
            conn,
            str(row["id"]),
            row["attempt"],
            "too_many_attempts",
            f"the worker stopped during all {row['attempt']} attempts",
        )

    rows = conn.execute(
        """
        UPDATE research_runs
           SET status = 'queued', claimed_at = NULL, claimed_by = NULL
         WHERE status IN ('collecting','scoring','analyzing')
           AND claimed_at < now() - make_interval(secs => %s)
        RETURNING id
        """,
        (settings.run_lease_seconds,),
    ).fetchall()
    return len(rows)


def set_status(
    conn: Conn,
    run_id: str,
    status: RunStatus,
    *,
    stage: str | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE research_runs
           SET status = %s,
               current_stage = COALESCE(%s, current_stage),
               error_code = %s,
               error_detail = %s,
               completed_at = CASE WHEN %s IN ('complete','partial','failed','cancelled')
                                   THEN now() ELSE completed_at END
         WHERE id = %s
        """,
        (status.value, stage, error_code, error_detail, status.value, run_id),
    )


def emit_event(conn: Conn, event_type: str, payload: dict[str, Any]) -> None:
    """ADR-0006: written in the same transaction as the state change.

    With no webhook URLs configured nothing delivers these, and nothing breaks.
    """
    conn.execute(
        "INSERT INTO events_outbox (event_type, payload) VALUES (%s, %s::jsonb)",
        (event_type, Json(payload)),
    )
