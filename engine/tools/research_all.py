"""Queue research for every supported market, so they can be compared.

    python -m engine.tools.research_all          queue markets with no fresh report
    python -m engine.tools.research_all --run    also process them here, one at a time
    python -m engine.tools.research_all --refresh  research every market again

System runs do not use up an account's monthly quota.
"""

from __future__ import annotations

import sys

from engine import db
from engine.api.deps import current_account
from engine.collectors import live_sources
from engine.collectors.google_ads_taxonomy import GEO_TARGETS, SEARCH_GROUPS
from engine.config import settings
from engine.enums import RunTrigger
from engine.errors import ApiError
from engine.markets import resolver
from engine.pipeline import queue
from engine.pipeline.worker import execute_run


def queue_all(refresh: bool = False) -> int:
    queued = 0
    with db.connection() as conn:
        account = current_account(conn)
        for location in GEO_TARGETS:
            for service in SEARCH_GROUPS:
                market = resolver.resolve_by_key(conn, f"{service}@{location}")
                fresh = queue.find_fresh_run(conn, market.market_id, live_sources())
                if fresh and not refresh:
                    continue
                try:
                    queue.enqueue(conn, market.market_id, str(account["id"]), RunTrigger.SYSTEM)
                except ApiError as exc:
                    if exc.code != "run_in_progress":
                        raise
                    continue
                queued += 1
        conn.commit()
    return queued


def run_queue() -> None:
    while True:
        with db.connection() as conn:
            claimed = queue.claim_next(conn, "research-all")
            conn.commit()
        if claimed is None:
            return
        with db.connection() as conn:
            print(claimed["id"], execute_run(conn, str(claimed["id"])), flush=True)


if __name__ == "__main__":
    if settings.collector_mode != "live":
        sys.exit("Set DVANTORA_COLLECTOR_MODE=live first, so no example data is used.")
    count = queue_all(refresh="--refresh" in sys.argv)
    print(f"queued {count} markets")
    if "--run" in sys.argv:
        run_queue()
    db.close_pool()
