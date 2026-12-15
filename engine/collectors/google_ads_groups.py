"""Month-by-month searches for every trade in one city (04 §4.1 and §4.6).

Demand and Trends read the same numbers, and Trends compares a trade with the other
trades in its city, so one request covers all of them.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from engine.collectors.google_ads import fetch_monthly_series
from engine.collectors.google_ads_taxonomy import SEARCH_GROUPS

ENDPOINT = "KeywordPlanIdeaService.GenerateKeywordHistoricalMetrics"
HISTORY_MONTHS = 24
# Ask for two spare months: Google's newest month can lag behind the calendar.
REQUEST_MONTHS = HISTORY_MONTHS + 2

YearMonth = tuple[int, int]


@dataclass(frozen=True)
class SearchGroup:
    """One trade's searches in one city, over the newest 24 months."""

    periods: list[str]
    totals: list[int]  # one per period, duplicates already removed
    keywords: list[dict[str, Any]]  # per counted search, busiest first

    @property
    def prior_12m(self) -> int:
        return sum(self.totals[:12])

    @property
    def last_12m(self) -> int:
        return sum(self.totals[12:])

    @property
    def yoy(self) -> float | None:
        return self.last_12m / self.prior_12m - 1.0 if self.prior_12m else None


def utc_today() -> date:
    return datetime.now(UTC).date()


def month_window(today: date, months: int = REQUEST_MONTHS) -> tuple[YearMonth, YearMonth]:
    """(start, end) as (year, month): `months` whole months ending last month."""
    end_index = today.year * 12 + (today.month - 1) - 1  # last complete month
    start_index = end_index - (months - 1)
    return (start_index // 12, start_index % 12 + 1), (end_index // 12, end_index % 12 + 1)


def _periods_ending(period: str, months: int = HISTORY_MONTHS) -> list[str]:
    year, month = (int(part) for part in period.split("-"))
    end = year * 12 + month - 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(end - months + 1, end + 1)]


def build_groups(series: dict[str, dict[str, int]]) -> dict[str, SearchGroup]:
    """Turn {search: {period: count}} into one SearchGroup per trade.

    Google reports the same figures for phrases it treats as one search: "house painter"
    and "house painting" match in every month. Two phrases whose 24 months are identical
    are counted once, so the same people are never added up twice.
    """
    newest = Counter(max(months) for months in series.values() if months)
    if not newest:
        return {}
    periods = _periods_ending(newest.most_common(1)[0][0])

    groups: dict[str, SearchGroup] = {}
    for slug, phrases in SEARCH_GROUPS.items():
        counted: dict[tuple[int, ...], str] = {}
        rows: list[tuple[str, tuple[int, ...]]] = []
        for phrase in phrases:
            months = series.get(phrase, {})
            if any(period not in months for period in periods):
                continue  # incomplete history: leave out, never fill in
            values = tuple(months[period] for period in periods)
            if any(values) and values in counted:
                continue
            counted[values] = phrase
            rows.append((phrase, values))
        if not rows:
            continue
        keywords: list[dict[str, Any]] = [
            {"keyword": phrase, "monthly_searches": round(sum(values[12:]) / 12)}
            for phrase, values in rows
        ]
        keywords.sort(key=lambda k: k["monthly_searches"], reverse=True)
        groups[slug] = SearchGroup(
            periods=periods,
            totals=[sum(month) for month in zip(*(values for _, values in rows), strict=True)],
            keywords=keywords,
        )
    return groups


def city_groups(geo_target_id: str, today: date) -> dict[str, SearchGroup]:
    phrases = list(dict.fromkeys(p for group in SEARCH_GROUPS.values() for p in group))
    start, end = month_window(today)
    return build_groups(fetch_monthly_series(phrases, geo_target_id, start, end))
