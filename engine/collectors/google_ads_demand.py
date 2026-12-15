"""Google Ads collector for the Demand signal (04 §4.1, method 1.3).

Demand is the monthly average, over the latest 12 months, of ten searches people use
to hire this trade in this city, with duplicates removed.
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
        phrases = SEARCH_GROUPS.get(market.service_slug)
        geo_target_id = GEO_TARGETS.get(market.location_slug)
        today = self._today()
        request_hash = _hash(
            self.vendor, "demand", KEYWORD_SET_VERSION, market.market_key, f"{today:%Y-%m}"
        )
        if phrases is None or geo_target_id is None:
            # Unsupported market: never call Google.
            return [self._absent(request_hash, "google_ads_market_not_mapped")]

        group = city_groups(geo_target_id, today).get(market.service_slug)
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
                    "searches_requested": len(phrases),
                    "period_start": group.periods[12],
                    "period_end": group.periods[-1],
                    "keywords": group.keywords,
                },
                cost_cents=Decimal("0"),
            )
        ]
