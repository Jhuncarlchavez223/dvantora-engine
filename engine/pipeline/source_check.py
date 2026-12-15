"""Checks once a day that Google Ads still answers (02 §3.14).

Without this, an expired sign-in is only noticed when someone's research fails. The worker
does the check, and the app's first page shows the latest result.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from engine.collectors.base import SourceUnavailable
from engine.collectors.google_ads import fetch_keywords_metrics
from engine.collectors.google_ads_taxonomy import AUSTRALIA
from engine.config import settings
from engine.db import Conn, connection

log = logging.getLogger("dvantora.source_check")

SOURCE = "google_ads"
# One search that always has plenty of data, so an empty answer means something is wrong.
TEST_SEARCH = "plumber"
HOURS_AFTER_SUCCESS = 24
HOURS_AFTER_FAILURE = 1
# How often the worker looks at whether a check is due.
LOOK_EVERY_SECONDS = 60.0

_next_look = 0.0


def latest(conn: Conn) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT source, ok, reason, checked_at, "
        "EXTRACT(EPOCH FROM (now() - checked_at)) / 3600.0 AS age_hours "
        "FROM source_checks WHERE source = %s ORDER BY checked_at DESC LIMIT 1",
        (SOURCE,),
    ).fetchone()


def _problem() -> str | None:
    """Ask Google one small question. None means it answered properly."""
    try:
        metrics = fetch_keywords_metrics([TEST_SEARCH], AUSTRALIA)
    except SourceUnavailable as exc:
        log.warning("Google Ads check failed: %s", exc)
        return exc.reason
    except Exception:
        log.exception("Google Ads check failed unexpectedly")
        return "source_error"
    return None if metrics and metrics[0].avg_monthly_searches > 0 else "google_error"


def check_if_due() -> bool:
    """Check Google when the last result is old enough. True when a check was made."""
    global _next_look
    if settings.collector_mode == "fixture" or time.monotonic() < _next_look:
        return False
    _next_look = time.monotonic() + LOOK_EVERY_SECONDS

    with connection() as conn:
        last = latest(conn)
    if last and last["age_hours"] < (HOURS_AFTER_SUCCESS if last["ok"] else HOURS_AFTER_FAILURE):
        return False

    reason = _problem()
    with connection() as conn:
        conn.execute(
            "INSERT INTO source_checks (source, ok, reason) VALUES (%s,%s,%s)",
            (SOURCE, reason is None, reason),
        )
        conn.commit()
    return True
