"""What an ad budget could buy in a market (04 §9). Context only: never scored.

Two estimates, shown as a range, because Google's forecast alone is flattering:

- low: the budget divided by what these searches have actually cost per click;
- high: Google's own forecast for the same searches, matched exactly.

Nothing here predicts enquiries or sales. Dvantora has no evidence for those.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from engine.collectors.base import CollectorResult, MarketRef
from engine.collectors.google_ads import fetch_clicks_forecast, weighted_average
from engine.collectors.google_ads_groups import utc_today
from engine.collectors.google_ads_taxonomy import GEO_TARGETS, KEYWORD_SET_VERSION
from engine.enums import EvidenceStatus

ENDPOINT = "KeywordPlanIdeaService.GenerateKeywordForecastMetrics"
NAME = "google_ads.budget_forecast"
MONTHLY_BUDGETS_AUD = (500, 1000, 2500, 5000)
FORECAST_DAYS = 30
# Google wants a start date that is still in the future in the account's own time zone.
# No time zone is more than a day ahead of UTC, so two days is always far enough.
START_IN_DAYS = 2


def typical_click_price(keywords: list[dict[str, Any]]) -> float | None:
    """Average price per click, weighted by how often each search is made."""
    return weighted_average(
        (float(k["average_cpc"]), int(k["monthly_searches"]))
        for k in keywords
        if k.get("average_cpc")
    )


def collect_budget_forecast(
    market: MarketRef,
    keywords: list[dict[str, Any]],
    today: Callable[[], date] = utc_today,
) -> CollectorResult | None:
    """One evidence row, or None when there is nothing reliable to show.

    `keywords` are the market's counted searches with `monthly_searches` and
    `average_cpc`, already collected for Demand and Customer value.
    """
    geo_target_ids = GEO_TARGETS.get(market.location_slug)
    price = typical_click_price(keywords)
    if geo_target_ids is None or price is None:
        return None

    phrases = [str(k["keyword"]) for k in keywords]
    start = today() + timedelta(days=START_IN_DAYS)
    end = start + timedelta(days=FORECAST_DAYS - 1)

    options = []
    for budget in MONTHLY_BUDGETS_AUD:
        forecast = fetch_clicks_forecast(
            phrases, geo_target_ids, budget / FORECAST_DAYS, start, end
        )
        if forecast is None:
            continue
        spend = min(float(budget), forecast.cost)
        low, high = sorted((spend / price, forecast.clicks))
        # Too few people search for this to spend the whole budget.
        demand_limited = forecast.cost < budget * 0.95
        options.append(
            {
                "budget": budget,
                "expected_spend": round(spend),
                "clicks_low": round(low),
                "clicks_high": round(high),
                "demand_limited": demand_limited,
            }
        )
        if demand_limited:
            break  # a bigger budget would buy the same clicks
    if not options:
        return None

    key = "|".join(["google_ads", "forecast", KEYWORD_SET_VERSION, market.market_key, str(start)])
    return CollectorResult(
        signal=None,
        status=EvidenceStatus.OK,
        vendor="google_ads",
        endpoint=ENDPOINT,
        request_hash=hashlib.sha256(key.encode()).hexdigest()[:32],
        payload={
            "kind": "budget_forecast",
            "currency": "AUD",
            "period_days": FORECAST_DAYS,
            "period_start": str(start),
            "period_end": str(end),
            "typical_cpc": round(price, 2),
            "keyword_set_version": KEYWORD_SET_VERSION,
            "options": options,
        },
        cost_cents=Decimal("0"),
    )
