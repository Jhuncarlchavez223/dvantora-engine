"""Google Ads collector for the Demand signal (04 §4.1, method 1.4).

Demand is the monthly average, over the latest 12 months, of the searches people use to
hire this trade in this place, with and without the place name, duplicates removed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from engine.collectors.base import Collector, CollectorResult, MarketRef
from engine.collectors.google_ads_groups import ENDPOINT, city_groups, utc_today
from engine.collectors.google_ads_taxonomy import (
    GEO_TARGETS,
    KEYWORD_SET_VERSION,
    SEARCH_GROUPS,
    searches_for,
)
from engine.enums import EvidenceStatus, SignalKey


def _hash(*parts: str) -> str:
    # Stable request identifier built only from non-secret request details.
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


class GoogleAdsDemandCollector(Collector):
    signal = SignalKey.DEMAND
    name = "google_ads.demand"
    vendor = "google_ads"

    def __init__(self, today: Callable[[], date] = utc_today) -> None:
        self._today = today

    def _absent(self, request_hash: str, reason: str) -> CollectorResult:
        return CollectorResult(
            signal=self.signal,
            status=EvidenceStatus.ABSENT,
            vendor=self.vendor,
            endpoint=ENDPOINT,
            request_hash=request_hash,
            payload={"reason": reason},
            error=reason,
        )

    def collect(self, market: MarketRef) -> list[CollectorResult]:
        today = self._today()
        request_hash = _hash(
            self.vendor, "demand", KEYWORD_SET_VERSION, market.market_key, f"{today:%Y-%m}"
        )
        if market.service_slug not in SEARCH_GROUPS or market.location_slug not in GEO_TARGETS:
            # Unsupported market: never call Google.
            return [self._absent(request_hash, "google_ads_market_not_mapped")]

        group = city_groups(market.location_slug, today).get(market.service_slug)
        if group is None:
            return [self._absent(request_hash, "no_search_history")]

        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK,
                vendor=self.vendor,
                endpoint=ENDPOINT,
                request_hash=request_hash,
                payload={
                    "monthly_searches": round(group.last_12m / 12),
                    "measure": "search_group",
                    "keyword_set_version": KEYWORD_SET_VERSION,
                    "searches_counted": len(group.keywords),
                    "searches_requested": len(
                        searches_for(market.service_slug, market.location_slug)
                    ),
                    "period_start": group.periods[12],
                    "period_end": group.periods[-1],
                    "keywords": group.keywords,
                    # What the total was worked out from, so it can be checked later and
                    # Google's history builds up here beyond the months it returns.
                    "history": {"periods": group.periods, "searches": group.history},
                },
                cost_cents=Decimal("0"),
            )
        ]
