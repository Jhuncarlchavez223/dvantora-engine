"""Housekeeping the worker does once a day: delete what must go, then back up the rest.

The purge comes first, so a new backup never contains data that has already expired.
"""

from __future__ import annotations

import logging
import time

from engine.config import settings
from engine.db import Conn, connection
from engine.tools.backup import make_backup_if_due

log = logging.getLogger("dvantora.maintenance")

KEEP_EVENTS_DAYS = 30
KEEP_CHECKS_DAYS = 90
# Looked at hourly, so a failed backup is tried again and a new day is noticed.
LOOK_EVERY_SECONDS = 3600.0

_next_look = 0.0


def purge(conn: Conn) -> dict[str, int]:
    """Delete everything past its time (02 §6). Scores and totals never depend on it."""
    evidence = conn.execute(
        """
        WITH gone AS (DELETE FROM evidence WHERE expires_at < now() RETURNING run_id),
             counted AS (SELECT run_id, count(*) AS n FROM gone GROUP BY run_id)
        UPDATE research_runs r SET evidence_purged = r.evidence_purged + counted.n
          FROM counted WHERE r.id = counted.run_id
        RETURNING counted.n
        """
    ).fetchall()
    # A report carries its own copy of the business names, so that has to go too.
    reports = conn.execute(
        """
        UPDATE reports
           SET payload = jsonb_set(jsonb_set(payload, '{businesses,sample}', 'null'),
                                   '{businesses,available}', 'false')
         WHERE (payload #>> '{businesses,expires_at}')::timestamptz < now()
           AND payload #>> '{businesses,available}' = 'true'
        """
    ).rowcount
    cache = conn.execute("DELETE FROM source_cache WHERE expires_at < now()").rowcount
    events = conn.execute(
        "DELETE FROM events_outbox WHERE created_at < now() - make_interval(days => %s)",
        (KEEP_EVENTS_DAYS,),
    ).rowcount
    checks = conn.execute(
        "DELETE FROM source_checks WHERE checked_at < now() - make_interval(days => %s)",
        (KEEP_CHECKS_DAYS,),
    ).rowcount
    return {
        "evidence": sum(row["n"] for row in evidence),
        "reports": reports,
        "cache": cache,
        "events": events,
        "checks": checks,
    }


def run_if_due() -> None:
    global _next_look
    if time.monotonic() < _next_look:
        return
    _next_look = time.monotonic() + LOOK_EVERY_SECONDS

    with connection() as conn:
        removed = purge(conn)
        conn.commit()
    if any(removed.values()):
        log.info("removed expired data: %s", removed)

    if settings.env == "local":
        try:
            made = make_backup_if_due()
        except Exception:
            log.exception("the backup failed and will be tried again in an hour")
        else:
            if made:
                log.info("backed up to %s", made)
