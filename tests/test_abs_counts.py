"""Business density from the ABS official counts (04 §4.4, 07 §5.0, method 1.6)."""

from __future__ import annotations

import pytest

from engine.collectors.abs_counts import STATE_NAMES, AbsBusinessCountsCollector, load, state_of
from engine.collectors.base import MarketRef
from engine.collectors.google_ads_taxonomy import SEARCH_GROUPS
from engine.enums import NO_COUNT_FOR_TRADE, EvidenceStatus, SignalKey
from engine.signals.normalise import normalise


def market(service: str, location: str = "au-nt-darwin", admin1: str | None = "NT") -> MarketRef:
    return MarketRef(
        market_id="m",
        market_key=f"{service}@{location}",
        service_slug=service,
        location_slug=location,
        display_name="test",
        population=159_284,  # the city alone: must not be used with a state count
        admin1=admin1,
    )


def test_the_data_file_covers_every_state_for_each_counted_trade():
    data = load()
    assert set(data["populations"]) == set(STATE_NAMES)
    for trade, counts in data["counts"].items():
        assert trade in SEARCH_GROUPS, f"{trade} isn't a Dvantora trade"
        assert set(counts) == set(STATE_NAMES)
        assert all(n > 0 for n in counts.values())
    assert 27_000_000 < sum(data["populations"].values()) < 29_000_000


def test_darwin_plumbing_is_scored_on_the_northern_territory():
    [result] = AbsBusinessCountsCollector().collect(market("plumbing"))
    assert result.status is EvidenceStatus.OK
    assert result.retention_days is None  # totals only, nothing to delete
    p = result.payload
    assert (p["business_count"], p["population"]) == (256, 264_556)
    assert p["area"] == "the Northern Territory"

    n = normalise(SignalKey.DENSITY, [p], population=159_284, market_granularity="city")
    assert n.inputs["population"] == 264_556  # the state's, not the city's
    assert n.score == pytest.approx(46.0, abs=0.1)
    assert n.confidence == 0.60
    assert "Northern Territory" in n.headline
    assert "not this city alone" in (n.notes or "")


def test_usual_level_is_the_whole_country():
    data = load()
    [result] = AbsBusinessCountsCollector().collect(market("electrical"))
    counts = data["counts"]["electrical"]
    expected = sum(counts.values()) / sum(data["populations"].values()) * 10_000
    assert result.payload["typical_per_10k"] == pytest.approx(expected, rel=1e-3)


@pytest.mark.parametrize("service", ["locksmith", "cleaning"])
def test_trades_without_an_official_group_are_not_measured(service):
    [result] = AbsBusinessCountsCollector().collect(market(service))
    assert result.status is EvidenceStatus.ABSENT
    assert result.payload["reason"] == NO_COUNT_FOR_TRADE
    n = normalise(SignalKey.DENSITY, [])
    assert n.score is None


def test_the_state_comes_from_the_location_name_when_not_given():
    assert state_of(market("plumbing", "au-qld-brisbane", admin1=None)) == "QLD"
    assert state_of(market("plumbing", "somewhere", admin1=None)) is None
    [result] = AbsBusinessCountsCollector().collect(market("plumbing", "somewhere", admin1=None))
    assert result.status is EvidenceStatus.ABSENT
