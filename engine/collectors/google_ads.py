"""Google Ads keyword-planning requests. Read-only: nothing here creates a campaign."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any

import grpc
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException
from google.api_core.exceptions import GoogleAPICallError
from google.auth.exceptions import GoogleAuthError, TransportError

from engine.collectors.base import SourceUnavailable
from engine.config import settings

# Google allows one keyword-planning request per second per account.
MIN_INTERVAL_SECONDS = 1.1
MAX_ATTEMPTS = 4
# Google's library waits forever unless it is told not to.
TIMEOUT_SECONDS = 60.0

UNAVAILABLE = "google_unavailable"
LIMIT_REACHED = "google_limit_reached"
SIGN_IN_FAILED = "google_sign_in_failed"
REJECTED = "google_error"
# Worth trying again: the next attempt can succeed without anyone changing anything.
TEMPORARY = {UNAVAILABLE, LIMIT_REACHED}
REASONS = {
    grpc.StatusCode.RESOURCE_EXHAUSTED: LIMIT_REACHED,
    grpc.StatusCode.UNAVAILABLE: UNAVAILABLE,
    grpc.StatusCode.DEADLINE_EXCEEDED: UNAVAILABLE,
    grpc.StatusCode.INTERNAL: UNAVAILABLE,
    grpc.StatusCode.UNAUTHENTICATED: SIGN_IN_FAILED,
    grpc.StatusCode.PERMISSION_DENIED: SIGN_IN_FAILED,
}
# Demand and Trends need the same response, so keep it briefly.
SERIES_CACHE_SECONDS = 600

MONTHS = (
    "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
    "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER",
)

_lock = threading.Lock()
_last_call = 0.0
_series_cache: dict[tuple[Any, ...], tuple[float, dict[str, dict[str, int]]]] = {}


@dataclass(frozen=True)
class KeywordMetrics:
    keyword: str
    avg_monthly_searches: int
    competition_index: int | None  # None when Google has too little data
    average_cpc: float
    low_top_of_page_bid: float
    high_top_of_page_bid: float


@dataclass(frozen=True)
class ClicksForecast:
    clicks: float
    cost: float  # AUD


def _optional_int(message: Any, field: str) -> int | None:
    """Read an optional numeric field, keeping "not provided" distinct from 0.

    Google returns nothing (not 0) for competition_index when it lacks data.
    Reading it naively gives 0, which would wrongly mean "no ads at all".
    """
    try:
        present = field in message
    except TypeError:  # message type without presence support: trust the value
        present = True
    return int(getattr(message, field)) if present else None


@contextmanager
def _named_failures() -> Iterator[None]:
    """Turn the three kinds of error Google's library raises into one we can explain.

    A refused request arrives as GoogleAdsException, a dropped connection as
    GoogleAPICallError, and an expired sign-in as GoogleAuthError.
    """
    try:
        yield
    except GoogleAdsException as exc:
        reason = REASONS.get(exc.error.code(), REJECTED)
        raise SourceUnavailable(reason, str(exc)) from exc
    except GoogleAPICallError as exc:
        reason = REASONS.get(exc.grpc_status_code, REJECTED)
        raise SourceUnavailable(reason, str(exc)) from exc
    except TransportError as exc:  # the sign-in server could not be reached
        raise SourceUnavailable(UNAVAILABLE, str(exc)) from exc
    except GoogleAuthError as exc:
        raise SourceUnavailable(SIGN_IN_FAILED, str(exc)) from exc


def _client() -> GoogleAdsClient:
    # Build the Google Ads client from Dvantora's local environment settings.
    with _named_failures():
        return GoogleAdsClient.load_from_dict(
            {
                "client_id": settings.google_ads_client_id,
                "client_secret": settings.google_ads_client_secret,
                "refresh_token": settings.google_ads_refresh_token,
                "use_proto_plus": True,
            }
        )


def _call(method: Callable[..., Any], request: Any) -> Any:
    """Send one request, keeping to Google's pace and retrying temporary failures."""
    global _last_call
    attempt = 1
    while True:
        with _lock:
            wait = _last_call + MIN_INTERVAL_SECONDS - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last_call = time.monotonic()
        try:
            with _named_failures():
                return method(request=request, timeout=TIMEOUT_SECONDS)
        except SourceUnavailable as exc:
            if attempt >= MAX_ATTEMPTS or exc.reason not in TEMPORARY:
                raise
        time.sleep(2**attempt + random.random())
        attempt += 1


def _historical_request(
    client: GoogleAdsClient, keywords: list[str], geo_target_ids: Sequence[str], language_id: str
) -> Any:
    google_ads_service = client.get_service("GoogleAdsService")
    request = client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = settings.google_ads_customer_id
    request.keywords.extend(keywords)
    request.geo_target_constants.extend(
        google_ads_service.geo_target_constant_path(geo) for geo in geo_target_ids
    )
    request.language = google_ads_service.language_constant_path(language_id)
    request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    return request


def fetch_keywords_metrics(
    keywords: list[str],
    geo_target_ids: Sequence[str],
    language_id: str = "1000",
) -> list[KeywordMetrics]:
    """Latest 12-month metrics for several keywords in ONE Google Ads request.

    Keywords Google returns no data for are simply absent from the result; callers
    decide what that means.
    """
    client = _client()
    request = _historical_request(client, keywords, geo_target_ids, language_id)
    request.historical_metrics_options.include_average_cpc = True
    service = client.get_service("KeywordPlanIdeaService")
    response = _call(service.generate_keyword_historical_metrics, request)

    results: list[KeywordMetrics] = []
    for result in response.results:
        metrics = result.keyword_metrics
        results.append(
            KeywordMetrics(
                keyword=result.text,
                avg_monthly_searches=int(metrics.avg_monthly_searches),
                competition_index=_optional_int(metrics, "competition_index"),
                average_cpc=float(metrics.average_cpc_micros) / 1_000_000,
                low_top_of_page_bid=float(metrics.low_top_of_page_bid_micros) / 1_000_000,
                high_top_of_page_bid=float(metrics.high_top_of_page_bid_micros) / 1_000_000,
            )
        )
    return results


def weighted_average(pairs: Iterable[tuple[float, int]]) -> float | None:
    """Average of (value, searches) pairs, counting busier searches for more."""
    used = [(value, searches) for value, searches in pairs if searches > 0]
    weight = sum(searches for _, searches in used)
    return sum(value * searches for value, searches in used) / weight if weight else None


def fetch_monthly_series(
    keywords: list[str],
    geo_target_ids: Sequence[str],
    start: tuple[int, int],
    end: tuple[int, int],
    language_id: str = "1000",
) -> dict[str, dict[str, int]]:
    """{search: {"YYYY-MM": count}} for a (year, month) range, in ONE request.

    Searches and months Google returns nothing for are left out; callers decide what a
    short history means. Google rounds these counts, so they are indicative, not exact.
    """
    key = (tuple(keywords), tuple(geo_target_ids), start, end, language_id)
    cached = _series_cache.get(key)
    if cached and time.monotonic() - cached[0] < SERIES_CACHE_SECONDS:
        return cached[1]

    client = _client()
    month_enum = client.enums.MonthOfYearEnum
    request = _historical_request(client, keywords, geo_target_ids, language_id)
    date_range = request.historical_metrics_options.year_month_range
    date_range.start.year = start[0]
    date_range.start.month = getattr(month_enum, MONTHS[start[1] - 1])
    date_range.end.year = end[0]
    date_range.end.month = getattr(month_enum, MONTHS[end[1] - 1])

    service = client.get_service("KeywordPlanIdeaService")
    response = _call(service.generate_keyword_historical_metrics, request)

    series: dict[str, dict[str, int]] = {}
    for result in response.results:
        months: dict[str, int] = {}
        for point in result.keyword_metrics.monthly_search_volumes:
            name = getattr(point.month, "name", str(point.month))
            if name not in MONTHS:
                continue  # UNSPECIFIED / UNKNOWN month: skip, never guess
            period = f"{int(point.year):04d}-{MONTHS.index(name) + 1:02d}"
            months[period] = int(point.monthly_searches)
        series[result.text.strip().lower()] = months

    _series_cache[key] = (time.monotonic(), series)
    return series


def fetch_clicks_forecast(
    keywords: list[str],
    geo_target_ids: Sequence[str],
    daily_budget: float,
    start: date,
    end: date,
    language_id: str = "1000",
) -> ClicksForecast | None:
    """Google's forecast of clicks and cost in AUD, or None if it gives none.

    Exact match on purpose: broader matching fills the forecast with cheap, loosely
    related clicks.
    """
    client = _client()
    google_ads_service = client.get_service("GoogleAdsService")

    request = client.get_type("GenerateKeywordForecastMetricsRequest")
    request.customer_id = settings.google_ads_customer_id
    request.currency_code = "AUD"
    request.forecast_period.start_date = start.isoformat()
    request.forecast_period.end_date = end.isoformat()
    campaign = request.campaign
    campaign.language_constants.append(google_ads_service.language_constant_path(language_id))
    campaign.geo_target_constants.extend(
        google_ads_service.geo_target_constant_path(geo) for geo in geo_target_ids
    )
    # Micros must be a whole number of cents.
    campaign.bidding_strategy.maximize_clicks_bidding_strategy.daily_target_spend_micros = (
        round(daily_budget * 100) * 10_000
    )
    ad_group = client.get_type("ForecastAdGroup")
    for keyword in keywords:
        info = client.get_type("KeywordInfo")
        info.text = keyword
        info.match_type = client.enums.KeywordMatchTypeEnum.EXACT
        ad_group.keywords.append(info)
    campaign.ad_groups.append(ad_group)

    service = client.get_service("KeywordPlanIdeaService")
    response = _call(service.generate_keyword_forecast_metrics, request)
    metrics = response.campaign_forecast_metrics
    if not metrics.clicks or not metrics.cost_micros:
        return None
    return ClicksForecast(clicks=float(metrics.clicks), cost=metrics.cost_micros / 1_000_000)
