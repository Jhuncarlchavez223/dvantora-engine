"""Google Ads keyword-planning collector helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.ads.googleads.client import GoogleAdsClient

from engine.config import settings


@dataclass(frozen=True)
class KeywordMetrics:
    keyword: str
    avg_monthly_searches: int
    competition_index: int | None  # None when Google has too little data
    average_cpc: float
    low_top_of_page_bid: float
    high_top_of_page_bid: float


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


def _client() -> GoogleAdsClient:
    # Build the Google Ads client from Dvantora's local environment settings.
    return GoogleAdsClient.load_from_dict(
        {
            "client_id": settings.google_ads_client_id,
            "client_secret": settings.google_ads_client_secret,
            "refresh_token": settings.google_ads_refresh_token,
            "use_proto_plus": True,
        }
    )


def fetch_keyword_metrics(
    keyword: str,
    geo_target_id: str,
    language_id: str = "1000",
) -> KeywordMetrics:
    # Request historical Keyword Planner metrics from the live Google Ads account.
    client = _client()
    google_ads_service = client.get_service("GoogleAdsService")
    keyword_service = client.get_service("KeywordPlanIdeaService")

    request = client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = settings.google_ads_customer_id
    request.keywords.append(keyword)
    request.geo_target_constants.append(
        google_ads_service.geo_target_constant_path(geo_target_id)
    )
    request.language = google_ads_service.language_constant_path(language_id)
    request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    request.historical_metrics_options.include_average_cpc = True

    response = keyword_service.generate_keyword_historical_metrics(request=request)

    if not response.results:
        raise ValueError(f"No Google Ads historical metrics returned for {keyword!r}")

    result = response.results[0]
    metrics = result.keyword_metrics

    return KeywordMetrics(
        keyword=result.text,
        avg_monthly_searches=int(metrics.avg_monthly_searches),
        competition_index=_optional_int(metrics, "competition_index"),
        average_cpc=float(metrics.average_cpc_micros) / 1_000_000,
        low_top_of_page_bid=float(metrics.low_top_of_page_bid_micros) / 1_000_000,
        high_top_of_page_bid=float(metrics.high_top_of_page_bid_micros) / 1_000_000,
    )


def fetch_keywords_metrics(
    keywords: list[str],
    geo_target_id: str,
    language_id: str = "1000",
) -> list[KeywordMetrics]:
    """Historical metrics for several keywords in ONE Google Ads request.

    Used by the Customer Value collector to price a trade and its comparison
    basket together. Keywords Google returns no data for are simply absent from
    the result; callers decide what that means. Kept separate from
    fetch_keyword_metrics so the verified live Demand path is unchanged.
    """
    client = _client()
    google_ads_service = client.get_service("GoogleAdsService")
    keyword_service = client.get_service("KeywordPlanIdeaService")

    request = client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = settings.google_ads_customer_id
    request.keywords.extend(keywords)
    request.geo_target_constants.append(
        google_ads_service.geo_target_constant_path(geo_target_id)
    )
    request.language = google_ads_service.language_constant_path(language_id)
    request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    request.historical_metrics_options.include_average_cpc = True

    response = keyword_service.generate_keyword_historical_metrics(request=request)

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


def fetch_monthly_searches(
    keyword: str,
    geo_target_id: str,
    start: tuple[int, int],
    end: tuple[int, int],
    language_id: str = "1000",
) -> list[tuple[str, int]]:
    """Monthly search counts for one keyword over a (year, month) range, ONE request.

    Returns [("YYYY-MM", searches), ...] oldest first. Months Google returns no
    figure for are left out; callers decide what a short history means. Google
    rounds these counts into buckets, so they are indicative, not exact. Kept
    separate from fetch_keyword_metrics so the verified live Demand path is unchanged.
    """
    client = _client()
    google_ads_service = client.get_service("GoogleAdsService")
    keyword_service = client.get_service("KeywordPlanIdeaService")
    month_enum = client.enums.MonthOfYearEnum

    request = client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = settings.google_ads_customer_id
    request.keywords.append(keyword)
    request.geo_target_constants.append(
        google_ads_service.geo_target_constant_path(geo_target_id)
    )
    request.language = google_ads_service.language_constant_path(language_id)
    request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    names = [
        "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
        "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER",
    ]
    date_range = request.historical_metrics_options.year_month_range
    date_range.start.year = start[0]
    date_range.start.month = getattr(month_enum, names[start[1] - 1])
    date_range.end.year = end[0]
    date_range.end.month = getattr(month_enum, names[end[1] - 1])

    response = keyword_service.generate_keyword_historical_metrics(request=request)
    if not response.results:
        return []

    series: list[tuple[str, int]] = []
    for point in response.results[0].keyword_metrics.monthly_search_volumes:
        name = getattr(point.month, "name", str(point.month))
        if name not in names:
            continue  # UNSPECIFIED / UNKNOWN month: skip, never guess
        period = f"{int(point.year):04d}-{names.index(name) + 1:02d}"
        series.append((period, int(point.monthly_searches)))
    return sorted(series)
