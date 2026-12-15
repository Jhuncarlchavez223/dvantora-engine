"""Google Ads collector for the Customer Value signal (04 §4.5).

Customer Value compares what advertisers pay per click for this trade against
the median of a fixed basket of other local trades in the same location. The
ratio is a proxy for how much a job is worth: advertisers bid roughly in line
with what a customer is worth to them. It also reflects advertiser competition,
which is why the scorer caps this signal's confidence (07 §6.5).

Each trade is priced on its main search with and without the place name ("plumber" and
"plumber darwin"), and the busier one counts for more. In a small city Google often has a
price only for the search that names the place.

The trade and its whole basket are priced in ONE Google Ads request.
"""

from __future__ import annotations

import hashlib
import statistics
from decimal import Decimal

from engine.collectors.base import Collector, CollectorResult, MarketRef
from engine.collectors.google_ads import (
    KeywordMetrics,
    fetch_keywords_metrics,
    weighted_average,
)
from engine.collectors.google_ads_taxonomy import (
    GEO_TARGETS,
    PLACE_NAMES,
    SEARCH_GROUPS,
    SERVICE_KEYWORDS,
    main_searches,
    searches_for,
)
from engine.enums import EvidenceStatus, SignalKey

# Comparison basket. Changing this list changes every Customer Value score, so bump
# BASKET_VERSION whenever it changes; the version is stored with each piece of evidence.
# v2 (2026-12-15) uses "house painter": plain "painter" also matches art. v3 (2026-12-15)
# adds each trade's main search with the place name.
BASKET_VERSION = "v3"
# Priced for comparison only: Dvantora doesn't research these two.
EXTRA_TRADES: tuple[str, ...] = ("concreter", "tiler")


def basket_searches(location_slug: str) -> dict[str, tuple[str, str]]:
    """{trade's main search: (without, with) the place name} for the 12 trades."""
    place = PLACE_NAMES[location_slug][0]
    return {
        **{SERVICE_KEYWORDS[slug]: main_searches(slug, location_slug) for slug in SEARCH_GROUPS},
        **{trade: (trade, f"{trade} {place}") for trade in EXTRA_TRADES},
    }


def _price(searches: tuple[str, str], metrics: dict[str, KeywordMetrics]) -> float | None:
    """Average price per click over a trade's main searches, or None without a price."""
    found = [metrics[s] for s in searches if s in metrics and metrics[s].average_cpc > 0]
    return weighted_average((m.average_cpc, m.avg_monthly_searches) for m in found)


# Fewer priced basket trades than this and the median isn't trustworthy.
MIN_BASKET_SIZE = 8

ENDPOINT = "KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics"


def _hash(*parts: str) -> str:
    # Stable request identifier built only from non-secret request details.
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


class GoogleAdsCustomerValueCollector(Collector):
    signal = SignalKey.CUSTOMER_VALUE
    name = "google_ads.customer_value"
    vendor = "google_ads"

    def _absent(self, request_hash: str, reason: str, **extra: object) -> CollectorResult:
        return CollectorResult(
            signal=self.signal,
            status=EvidenceStatus.ABSENT,
            vendor=self.vendor,
            endpoint=ENDPOINT,
            request_hash=request_hash,
            payload={"reason": reason, **extra},
            error=reason,
        )

    def collect(self, market: MarketRef) -> list[CollectorResult]:
        keyword = SERVICE_KEYWORDS.get(market.service_slug)
        geo_target_ids = GEO_TARGETS.get(market.location_slug)

        if keyword is None or geo_target_ids is None:
            # Unsupported market: never call Google.
            return [
                self._absent(
                    _hash(self.vendor, "value", market.service_slug, market.location_slug),
                    "google_ads_market_not_mapped",
                )
            ]

        basket = basket_searches(market.location_slug)
        # The trade is compared against the OTHER trades, never partly itself.
        own = basket.pop(keyword)
        request_hash = _hash(self.vendor, "value", BASKET_VERSION, keyword, *geo_target_ids)

        # The trade's other searches are priced too, for the report only.
        group = searches_for(market.service_slug, market.location_slug)
        wanted = dict.fromkeys([*own, *(s for pair in basket.values() for s in pair), *group])
        metrics = {
            m.keyword.strip().lower(): m
            for m in fetch_keywords_metrics(list(wanted), geo_target_ids)
        }

        cpc = _price(own, metrics)
        if cpc is None:
            return [self._absent(request_hash, "no_cpc_for_service", keyword=keyword)]

        priced = {
            trade: price
            for trade, searches in basket.items()
            if (price := _price(searches, metrics)) is not None
        }
        if len(priced) < MIN_BASKET_SIZE:
            return [
                self._absent(
                    request_hash,
                    "cpc_basket_too_small",
                    basket_size=len(priced),
                    min_basket_size=MIN_BASKET_SIZE,
                )
            ]

        median = statistics.median(priced.values())

        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK,
                vendor=self.vendor,
                endpoint=ENDPOINT,
                request_hash=request_hash,
                # Aggregates only — no business identities — so no retention limit.
                payload={
                    "cpc": round(cpc, 6),
                    "cpc_basket_median": round(median, 6),
                    "keyword": keyword,
                    "searches_priced": [
                        s for s in own if s in metrics and metrics[s].average_cpc > 0
                    ],
                    "basket_version": BASKET_VERSION,
                    "basket_size": len(priced),
                    "search_prices": {
                        k: round(metrics[k].average_cpc, 2)
                        for k in group
                        if k in metrics and metrics[k].average_cpc > 0
                    },
                    "basket": [
                        {"keyword": trade, "average_cpc": round(price, 6)}
                        for trade, price in priced.items()
                    ],
                },
                cost_cents=Decimal("0"),
            )
        ]
