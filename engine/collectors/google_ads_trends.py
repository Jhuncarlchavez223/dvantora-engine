"""Google Ads collector for the Market trends signal (04 §4.6, method 1.3).

In December 2026 Google's search counts were down on the year for 48 of the 50 trade
and city pairs checked, usually by 10-30%. A trade's own change therefore says more
about Google than about the market. This compares the trade with the other trades in
the same city:

    relative change = (1 + this trade's change) / (1 + typical change) - 1

Both underlying changes are stored, and the report shows them.
"""

from __future__ import annotations

import hashlib
import statistics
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

# Below ~100 searches a month, bucket rounding swamps any real change.
MIN_YEAR_SEARCHES = 1200
# Fewer comparison trades than this and "typical" isn't trustworthy.
MIN_BENCHMARK_TRADES = 5
GEO_GRANULARITY = "city"


def _hash(*parts: str) -> str:
    # Stable request identifier built only from non-secret request details.
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


class GoogleAdsTrendsCollector(Collector):
    signal = SignalKey.TRENDS
    name = "google_ads.trends"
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
        geo_target_id = GEO_TARGETS.get(market.location_slug)
        today = self._today()
        request_hash = _hash(
            self.vendor, "trends", KEYWORD_SET_VERSION, market.market_key, f"{today:%Y-%m}"
        )
        if market.service_slug not in SEARCH_GROUPS or geo_target_id is None:
            # Unsupported market: never call Google.
            return [self._absent(request_hash, "google_ads_market_not_mapped")]

        groups = city_groups(geo_target_id, today)
        group = groups.get(market.service_slug)
        if group is None:
            return [self._absent(request_hash, "trend_history_too_short")]
        if min(group.prior_12m, group.last_12m) < MIN_YEAR_SEARCHES or group.yoy is None:
            return [self._absent(request_hash, "trend_volume_too_low")]

        others = [
            other.yoy
            for slug, other in groups.items()
            if slug != market.service_slug
            and other.yoy is not None
            and min(other.prior_12m, other.last_12m) >= MIN_YEAR_SEARCHES
        ]
        if len(others) < MIN_BENCHMARK_TRADES:
            return [self._absent(request_hash, "trend_benchmark_too_small")]
        benchmark = statistics.median(others)

        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK,
                vendor=self.vendor,
                endpoint=ENDPOINT,
                request_hash=request_hash,
                payload={
                    "measure": "relative_yoy",
                    "yoy_slope": round((1.0 + group.yoy) / (1.0 + benchmark) - 1.0, 4),
                    "market_yoy": round(group.yoy, 4),
                    "benchmark_yoy": round(benchmark, 4),
                    "benchmark_trades": len(others),
                    "keyword_set_version": KEYWORD_SET_VERSION,
                    "granularity": GEO_GRANULARITY,
                    "last_12m": group.last_12m,
                    "prior_12m": group.prior_12m,
                    "series": [
                        {"period": period, "value": value}
                        for period, value in zip(group.periods, group.totals, strict=True)
                    ],
                },
                cost_cents=Decimal("0"),
            )
        ]
