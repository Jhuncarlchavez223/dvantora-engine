"""Google Ads collector for the Market trends signal (04 §4.6, method 1.2).

Uses Keyword Planner monthly search counts for the service keyword in the
market's city. Trend = (searches in the latest 12 months ÷ searches in the 12
months before) − 1. Comparing whole years cancels seasonal swings. Google rounds
monthly counts into buckets, so the scorer gives this a lower confidence (0.60).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal

from engine.collectors.base import Collector, CollectorResult, MarketRef
from engine.collectors.google_ads import fetch_monthly_searches
from engine.collectors.google_ads_demand import GEO_TARGETS, SERVICE_KEYWORDS
from engine.enums import EvidenceStatus, SignalKey

ENDPOINT = "KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics"
HISTORY_MONTHS = 24
# Ask for two spare months: Google's newest month can lag behind the calendar.
REQUEST_MONTHS = HISTORY_MONTHS + 2
# Below ~100 searches a month, bucket rounding swamps any real change.
MIN_YEAR_SEARCHES = 1200
# Google Ads geo target 1000339 (Brisbane) is a city-level target.
GEO_GRANULARITY = "city"


def _hash(*parts: str) -> str:
    # Stable request identifier built only from non-secret request details.
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _utc_today() -> date:
    return datetime.now(UTC).date()


YearMonth = tuple[int, int]


def month_window(today: date, months: int = REQUEST_MONTHS) -> tuple[YearMonth, YearMonth]:
    """(start, end) as (year, month): `months` whole months ending last month."""
    end_index = today.year * 12 + (today.month - 1) - 1  # last complete month
    start_index = end_index - (months - 1)
    return (start_index // 12, start_index % 12 + 1), (end_index // 12, end_index % 12 + 1)


class GoogleAdsTrendsCollector(Collector):
    signal = SignalKey.TRENDS
    name = "google_ads.trends"
    vendor = "google_ads"

    def __init__(self, today: Callable[[], date] = _utc_today) -> None:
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
        keyword = SERVICE_KEYWORDS.get(market.service_slug)
        geo_target_id = GEO_TARGETS.get(market.location_slug)

        if keyword is None or geo_target_id is None:
            # Unsupported market: never call Google.
            return [
                self._absent(
                    _hash(self.vendor, "trends", market.service_slug, market.location_slug),
                    "google_ads_market_not_mapped",
                )
            ]

        start, end = month_window(self._today())
        request_hash = _hash(
            self.vendor, "trends", keyword, geo_target_id, f"{start}", f"{end}"
        )
        series = fetch_monthly_searches(keyword, geo_target_id, start, end)

        # Newest 24 months Google actually returned.
        recent = series[-HISTORY_MONTHS:]
        if len(recent) < HISTORY_MONTHS:
            return [self._absent(request_hash, "trend_history_too_short")]

        prior_12m = sum(value for _, value in recent[:12])
        last_12m = sum(value for _, value in recent[12:])
        if min(prior_12m, last_12m) < MIN_YEAR_SEARCHES:
            return [self._absent(request_hash, "trend_volume_too_low")]

        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK,
                vendor=self.vendor,
                endpoint=ENDPOINT,
                request_hash=request_hash,
                payload={
                    "yoy_slope": round(last_12m / prior_12m - 1.0, 4),
                    "granularity": GEO_GRANULARITY,
                    "measure": "search_volume_yoy",
                    "keyword": keyword,
                    "last_12m": last_12m,
                    "prior_12m": prior_12m,
                    "series": [{"period": period, "value": value} for period, value in recent],
                },
                cost_cents=Decimal("0"),
            )
        ]
