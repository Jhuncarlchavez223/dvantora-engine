"""Evidence -> a 0-100 sub-score per signal.

Implements `04-signals-and-scoring.md` §4. Every curve outputs 0-100 where higher is
more attractive to the buyer — which inverts the plain-language sense of Competition
(a high sub-score means competition is weak).

These are v1.0 starting priors, reasoned from Dvantora's economics rather than fitted
to data. `method_version` is stamped on every row so a recalibration can never
silently change the meaning of a past result.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from engine.collectors.base import SOURCE_PROBLEMS
from engine.config import settings
from engine.enums import NO_COUNT_FOR_TRADE, NOT_CONNECTED, SignalBand, SignalKey

# --- 04 §4.1 demand ---------------------------------------------------------
DEMAND_FLOOR = 100.0
DEMAND_CEILING = 50_000.0
DEMAND_CONFIDENCE = 0.90

# --- 04 §4.2 competition ----------------------------------------------------
AGGREGATOR_WEIGHT = 0.50
PAID_SLOT_WEIGHT = 0.30
CONCENTRATION_WEIGHT = 0.20
PAID_SLOT_CAP = 4
COMPETITION_CONFIDENCE = 0.75

# --- 04 §4.3 advertising ----------------------------------------------------
ADVERTISER_CEILING = 60.0
ADVERTISING_PEAK = 0.55
MOMENTUM_CAP = 15.0
GROWING_AT = 0.05
ADVERTISING_CONFIDENCE = 0.70
# Live source (method 1.1): Google Ads competition_index = share of ad slots
# filled. One measurement where the full design wants three (count, growth,
# fill), so confidence is lower. Approved 2026-09-23.
ADVERTISING_SLOT_FILL_CONFIDENCE = 0.60

# --- 04 §4.4 density --------------------------------------------------------
DENSITY_CONFIDENCE = 0.80
# Live source (method 1.6): ABS official counts, by state. A full count rather than a
# sample, but of the whole state, not the city, so confidence is lower (07 §5.0).
DENSITY_STATE_COUNT_CONFIDENCE = 0.60
DENSITY_STATE_HEADLINES = {
    SignalBand.HIGH: "More businesses than usual across {area}, for its population",
    SignalBand.MODERATE: "About the usual number of businesses across {area}, for its population",
    SignalBand.LOW: "Fewer businesses than usual across {area}, for its population",
}
DENSITY_HEADLINES = {
    SignalBand.HIGH: "More businesses than usual for a place this size",
    SignalBand.MODERATE: "About the usual number of businesses for a place this size",
    SignalBand.LOW: "Fewer businesses than usual for a place this size",
}

# --- 04 §4.5 customer value -------------------------------------------------
VALUE_MIDPOINT = 50.0
VALUE_SLOPE = 35.0
VALUE_CONFIDENCE_CAP = 0.45  # 07 §6.5 — structurally lower ceiling

# --- 04 §4.6 trends ---------------------------------------------------------
TREND_SLOPE_GAIN = 200.0
TREND_GROWING_AT = 0.03
TREND_CONFIDENCE = 0.70
# Live source (method 1.3): change compared with other trades in the same city. Both
# sides are rounded counts, so confidence is lower and small gaps are ignored.
TREND_RELATIVE_CONFIDENCE = 0.50
TREND_RELATIVE_GROWING_AT = 0.10
# How a stored geography level reads to a person (Australia: admin1 = state).
GRANULARITY_WORDS: dict[str, str] = {
    "suburb": "suburb",
    "city": "city",
    "admin1": "state",
    "country": "country",
}
GRANULARITY_PENALTY: dict[str, float] = {
    "city": 1.00,
    "suburb": 1.00,
    "admin1": 0.80,
    "country": 0.60,
}


MISSING_FIGURE = "the source left out a figure this score needs"


@dataclass(frozen=True)
class Normalised:
    signal: SignalKey
    score: float | None
    band: SignalBand
    confidence: float
    inputs: dict[str, Any]
    headline: str
    notes: str | None = None
    # One plain sentence stating the measurement, for the written analysis (06 §3).
    detail: str | None = None
    method_version: str = settings.method_version


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _log_scale(value: float, floor: float, ceiling: float) -> float:
    if value <= floor:
        return 0.0
    return _clamp(100.0 * math.log(value / floor) / math.log(ceiling / floor))


def _band(score: float, high: float = 66.0, low: float = 34.0) -> SignalBand:
    if score >= high:
        return SignalBand.HIGH
    if score >= low:
        return SignalBand.MODERATE
    return SignalBand.LOW


def _merge(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for p in payloads:
        merged.update(p)
    return merged


def about(value: float) -> str:
    """A count to two significant figures, since Google's counts are no finer: "11,000"."""
    if value < 10:
        return f"{value:.0f}"
    size = 10 ** (math.floor(math.log10(value)) - 1)
    return f"{round(value / size) * size:,}"


def _percent(change: float) -> str:
    """A change in plain words: "fell 19%", "rose 4%", "barely changed"."""
    whole = round(abs(change) * 100)
    if whole == 0:
        return "barely changed"
    return f"{'rose' if change > 0 else 'fell'} {whole}%"


def _missing(p: dict[str, Any], *figures: str) -> bool:
    """True when the evidence lacks a figure its score depends on.

    A missing figure must never be filled with a guess: a guess scores like a measurement.
    """
    return any(p.get(figure) is None for figure in figures)


def unavailable(signal: SignalKey, reason: str) -> Normalised:
    """05 §6.1 rule 1: a missing signal is present with score None, never omitted."""
    name = signal.value.replace("_", " ").capitalize()
    if reason == NO_COUNT_FOR_TRADE:
        return Normalised(
            signal=signal,
            score=None,
            band=SignalBand.UNKNOWN,
            confidence=0.0,
            inputs={},
            headline=f"{name} not measured for this trade",
            notes="Not measured: the official business counts have no group for this trade. "
            "It is left out of the score.",
        )
    if reason == NOT_CONNECTED:
        return Normalised(
            signal=signal,
            score=None,
            band=SignalBand.UNKNOWN,
            confidence=0.0,
            inputs={},
            headline=f"{name} not measured yet",
            notes="Not measured yet: Dvantora has no live source for this signal. "
            "It is left out of the score.",
        )
    problem = SOURCE_PROBLEMS.get(reason)
    return Normalised(
        signal=signal,
        score=None,
        band=SignalBand.UNKNOWN,
        confidence=0.0,
        inputs={},
        headline=f"{name} unavailable",
        notes=f"Source unavailable during this run. {problem} It is left out of the score."
        if problem
        else f"Source unavailable during this run ({reason}); excluded from the score.",
    )


def _demand(p: dict[str, Any]) -> Normalised:
    if _missing(p, "monthly_searches"):
        return unavailable(SignalKey.DEMAND, MISSING_FIGURE)
    searches = float(p["monthly_searches"])
    score = _log_scale(searches, DEMAND_FLOOR, DEMAND_CEILING)
    inputs: dict[str, Any] = {
        "monthly_searches": searches,
        "seasonality_index": p.get("seasonality_index"),
    }
    detail = notes = None
    if p.get("measure") == "search_group":
        counted = int(p["searches_counted"])
        inputs.update(
            searches_counted=counted, keyword_set_version=p.get("keyword_set_version")
        )
        detail = (
            f"People make about {about(searches)} searches a month for this service here, "
            f"across {counted} common ways of looking to hire someone."
        )
        notes = (
            "Monthly average over the latest 12 months. Google rounds these counts, and "
            "searches it treats as the same are counted once."
        )
    return Normalised(
        signal=SignalKey.DEMAND,
        score=round(score, 2),
        band=_band(score),
        confidence=DEMAND_CONFIDENCE,
        inputs=inputs,
        headline=(
            "Recurring service demand"
            if score >= 66
            else "Moderate service demand"
            if score >= 34
            else "Low service demand"
        ),
        notes=notes,
        detail=detail,
    )


def _competition(p: dict[str, Any]) -> Normalised:
    """Higher score = easier to enter (04 §4.2)."""
    if _missing(p, "aggregator_share", "paid_slots", "distinct_domains"):
        return unavailable(SignalKey.COMPETITION, MISSING_FIGURE)
    aggregator_share = float(p["aggregator_share"])
    paid_slots = float(p["paid_slots"])
    distinct_domains = float(p["distinct_domains"])
    concentration = _clamp(1.0 - distinct_domains / 10.0, 0.0, 1.0)

    difficulty = (
        AGGREGATOR_WEIGHT * aggregator_share
        + PAID_SLOT_WEIGHT * min(paid_slots, PAID_SLOT_CAP) / PAID_SLOT_CAP
        + CONCENTRATION_WEIGHT * concentration
    )
    score = _clamp(100.0 - 100.0 * difficulty)
    return Normalised(
        signal=SignalKey.COMPETITION,
        score=round(score, 2),
        band=_band(score),
        confidence=COMPETITION_CONFIDENCE,
        inputs={
            "distinct_domains": distinct_domains,
            "aggregator_share": aggregator_share,
            "paid_slots": paid_slots,
            "domain_concentration": round(concentration, 3),
        },
        headline=(
            "Auction depth below demand level" if score >= 50 else "Crowded, directory-dominated"
        ),
    )


def _advertising_slot_fill(p: dict[str, Any]) -> Normalised:
    """Inverted U over ad-slot fill (04 §4.3, methods 1.1 and 1.4).

    Uses Google Ads competition_index (0-100): the share of available ad slots
    filled. Same curve and peak as the advertiser-count path. There is no growth
    data, so no momentum bonus or penalty is applied.
    """
    ci = p.get("competition_index")
    if ci is None:
        return unavailable(SignalKey.ADVERTISING, "no competition index from Google Ads")

    position = _clamp(float(ci) / 100.0, 0.0, 1.0)
    distance = (position - ADVERTISING_PEAK) / ADVERTISING_PEAK
    score = _clamp(100.0 * (1.0 - distance**2))

    notes = (
        "Measured as the share of available ad slots filled (Google Ads competition "
        "index). Advertiser count and growth are not measured."
    )
    if position > ADVERTISING_PEAK:
        headline = "Ad slots crowded"
        notes += " Ad space is crowded; entry cost is likely elevated."
    elif position == 0:
        headline = "No ads competing"
        notes += " No ads shown — the market may not monetise."
    elif score >= 66:
        headline = "Healthy ad competition"
    else:
        headline = "Few ads competing"

    return Normalised(
        signal=SignalKey.ADVERTISING,
        score=round(score, 2),
        band=_band(score),
        confidence=ADVERTISING_SLOT_FILL_CONFIDENCE,
        inputs={"competition_index": int(ci), "ad_slot_fill": round(position, 3)},
        headline=headline,
        notes=notes,
        detail=f"Advertisers fill about {int(ci)}% of the ad spots on this trade's main searches.",
    )


def _advertising(p: dict[str, Any]) -> Normalised:
    """Inverted U (04 §4.3): zero advertisers is not a free win."""
    # Live Google Ads evidence carries competition_index, not an advertiser count.
    if "competition_index" in p and "advertiser_count" not in p:
        return _advertising_slot_fill(p)
    if _missing(p, "advertiser_count"):
        return unavailable(SignalKey.ADVERTISING, MISSING_FIGURE)
    count = float(p["advertiser_count"])
    growth = float(p.get("advertiser_growth_90d", 0.0))

    position = math.log(count + 1.0) / math.log(ADVERTISER_CEILING + 1.0)
    distance = (position - ADVERTISING_PEAK) / ADVERTISING_PEAK
    base = _clamp(100.0 * (1.0 - distance**2))
    momentum = max(-MOMENTUM_CAP, min(MOMENTUM_CAP, growth * 100.0))
    score = _clamp(base + momentum)

    if growth > GROWING_AT:
        band = SignalBand.GROWING
    elif growth < -GROWING_AT:
        band = SignalBand.DECLINING
    else:
        band = _band(score)

    notes = None
    if position > ADVERTISING_PEAK:
        notes = "Advertiser field is crowded; entry cost is likely elevated."
    elif count <= 1:
        notes = "Almost no advertisers — the market may not monetise."

    return Normalised(
        signal=SignalKey.ADVERTISING,
        score=round(score, 2),
        band=band,
        confidence=ADVERTISING_CONFIDENCE,
        inputs={
            "advertiser_count": count,
            "advertiser_growth_90d": growth,
            "log_position": round(position, 3),
        },
        headline=("Advertiser count rising" if growth > GROWING_AT else "Advertiser count steady"),
        notes=notes,
    )


def _density(p: dict[str, Any], population: int | None) -> Normalised:
    """Saturating, against what is usual for the trade (04 §4.4, methods 1.5 and 1.6).

    A source that counts a wider area than the market (ABS counts are by state) sends that
    area's population with its count, so the two always describe the same place.
    """
    if _missing(p, "business_count", "typical_per_10k"):
        return unavailable(SignalKey.DENSITY, MISSING_FIGURE)
    count = float(p["business_count"])
    typical = float(p["typical_per_10k"])
    population = p.get("population") or population
    if not population or typical <= 0:
        return unavailable(SignalKey.DENSITY, MISSING_FIGURE)

    per_10k = count / population * 10_000.0
    score = 100.0 * per_10k / (per_10k + typical)
    band = _band(score)
    inputs: dict[str, Any] = {
        "business_count": count,
        "population": population,
        "businesses_per_10k": round(per_10k, 3),
        "typical_per_10k": round(typical, 3),
    }
    if p.get("measure") == "official_count":
        area = p.get("area", "the state")
        year = str(p.get("counts_date", ""))[:4]
        return Normalised(
            signal=SignalKey.DENSITY,
            score=round(score, 2),
            band=band,
            confidence=DENSITY_STATE_COUNT_CONFIDENCE,
            inputs={**inputs, "area": area, "counts_date": p.get("counts_date")},
            headline=DENSITY_STATE_HEADLINES[band].format(area=area),
            detail=f"{count:,.0f} businesses across {area} in June {year}: "
            f"{per_10k:.1f} per 10,000 people, against {typical:.1f} across Australia.",
            notes=f"Counted across all of {area}, not this city alone. Official counts "
            "from the Australian Bureau of Statistics of businesses registered for GST, "
            "sole traders included.",
        )
    return Normalised(
        signal=SignalKey.DENSITY,
        score=round(score, 2),
        band=band,
        confidence=DENSITY_CONFIDENCE,
        inputs={**inputs, "rating_mean": p.get("rating_mean")},
        headline=DENSITY_HEADLINES[band],
        notes="Counts listed businesses, which is a sample and not every business in the area.",
    )


def _customer_value(p: dict[str, Any]) -> Normalised:
    """Bounded log ratio (04 §4.5). Lowest confidence ceiling in the system."""
    cpc = float(p.get("cpc", 0) or 0)
    basket = float(p.get("cpc_basket_median", 0) or 0)

    if cpc <= 0 or basket <= 0:
        return unavailable(SignalKey.CUSTOMER_VALUE, "no usable CPC reference")

    ratio = cpc / basket
    score = _clamp(VALUE_MIDPOINT + VALUE_SLOPE * math.log2(ratio))
    return Normalised(
        signal=SignalKey.CUSTOMER_VALUE,
        score=round(score, 2),
        band=_band(score),
        confidence=VALUE_CONFIDENCE_CAP,
        inputs={
            "cpc": cpc,
            "cpc_basket_median": basket,
            "cpc_ratio": round(ratio, 3),
            "published_price_low": p.get("published_price_low"),
            "published_price_high": p.get("published_price_high"),
        },
        headline=(
            "High average job values"
            if score >= 66
            else "Moderate job values"
            if score >= 34
            else "Lower job values"
        ),
        detail=(
            f"Advertisers pay about ${cpc:,.0f} a click here, against ${basket:,.0f} for a "
            "typical local trade. That suggests what a customer is worth, as an estimate."
        ),
        notes=(
            "Estimated from advertiser bidding behaviour and published pricing, "
            "not a measured figure."
            if p.get("published_price_low") is not None
            else "Estimated from what advertisers pay per click, not a measured figure."
        ),
    )


def _trends(p: dict[str, Any], market_granularity: str | None) -> Normalised:
    relative = p.get("measure") == "relative_yoy"
    if relative and p.get("yoy_slope") is None:
        return unavailable(SignalKey.TRENDS, "no search trend from Google Ads")
    if _missing(p, "yoy_slope"):
        return unavailable(SignalKey.TRENDS, MISSING_FIGURE)
    slope = float(p["yoy_slope"])
    score = _clamp(VALUE_MIDPOINT + slope * TREND_SLOPE_GAIN)

    growing_at = TREND_RELATIVE_GROWING_AT if relative else TREND_GROWING_AT
    if slope > growing_at:
        band = SignalBand.GROWING
    elif slope < -growing_at:
        band = SignalBand.DECLINING
    else:
        band = SignalBand.MODERATE

    measured_at = str(p.get("granularity", "unknown"))
    penalty = GRANULARITY_PENALTY.get(measured_at, 0.6)
    base_confidence = TREND_RELATIVE_CONFIDENCE if relative else TREND_CONFIDENCE
    confidence = round(base_confidence * penalty, 3)

    # Plain words for people; the stored code (e.g. "admin1") is kept in inputs.
    measured_words = GRANULARITY_WORDS.get(measured_at, measured_at)
    notes = f"Trend measured at {measured_words} level."
    if market_granularity and measured_at != market_granularity:
        market_words = GRANULARITY_WORDS.get(market_granularity, market_granularity)
        notes = (
            f"Trend measured at {measured_words} level, coarser than the market "
            f"({market_words}); confidence reduced."
        )

    inputs: dict[str, Any] = {"yoy_slope": slope, "granularity": measured_at}
    if relative:
        market_yoy = float(p["market_yoy"])
        benchmark_yoy = float(p["benchmark_yoy"])
        trades = int(p["benchmark_trades"])
        inputs.update(
            market_yoy=market_yoy, benchmark_yoy=benchmark_yoy, benchmark_trades=trades
        )
        detail = (
            f"Searches {_percent(market_yoy)} in a year. The middle result for {trades} other "
            f"local trades in the same city {_percent(benchmark_yoy)}."
        )
        notes += (
            " Scored against other trades in the same city, because Google's counts move "
            "for every trade at once. Google rounds these counts."
        )
        headline = {
            SignalBand.GROWING: "Holding up better than other trades",
            SignalBand.DECLINING: "Falling behind other trades",
        }.get(band, "Moving in line with other trades")
        return Normalised(
            signal=SignalKey.TRENDS,
            score=round(score, 2),
            band=band,
            confidence=confidence,
            inputs=inputs,
            headline=headline,
            notes=notes,
            detail=detail,
        )

    if band is SignalBand.GROWING:
        headline = "Interest trending up"
    elif band is SignalBand.DECLINING:
        headline = "Interest declining"
    else:
        headline = "Interest broadly flat"

    return Normalised(
        signal=SignalKey.TRENDS,
        score=round(score, 2),
        band=band,
        confidence=confidence,
        inputs=inputs,
        headline=headline,
        notes=notes,
    )


def normalise(
    signal: SignalKey,
    payloads: list[dict[str, Any]],
    population: int | None = None,
    market_granularity: str | None = None,
) -> Normalised:
    if not payloads:
        return unavailable(signal, "no evidence")
    p = _merge(payloads)
    if signal is SignalKey.DEMAND:
        return _demand(p)
    if signal is SignalKey.COMPETITION:
        return _competition(p)
    if signal is SignalKey.ADVERTISING:
        return _advertising(p)
    if signal is SignalKey.DENSITY:
        return _density(p, population)
    if signal is SignalKey.CUSTOMER_VALUE:
        return _customer_value(p)
    return _trends(p, market_granularity)
