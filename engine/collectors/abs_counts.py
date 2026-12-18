"""Official business counts for the Business density signal (04 §4.4, 07 §5.0).

The ABS counts every business registered for GST, by the state of its main address and by
industry class. Dvantora compares the trade's count per person in the market's state with
the same trade across Australia. It's a whole-state figure, so a city is scored on its
state: Darwin on the Northern Territory.

The figures come from a file in this repository, built by `engine.tools.abs_counts`, so
collecting them makes no network call and costs nothing. Totals only, no business names, so
nothing here expires.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from functools import cache
from typing import Any

from engine.collectors.base import Collector, CollectorResult, MarketRef
from engine.enums import NO_COUNT_FOR_TRADE, EvidenceStatus, SignalKey

DATA_FILE = pathlib.Path(__file__).resolve().parent / "data" / "abs_business_counts.json"
ENDPOINT = "abs_business_counts.json"
STATE_NAMES: dict[str, str] = {
    "NSW": "New South Wales",
    "VIC": "Victoria",
    "QLD": "Queensland",
    "SA": "South Australia",
    "WA": "Western Australia",
    "TAS": "Tasmania",
    "NT": "the Northern Territory",
    "ACT": "the Australian Capital Territory",
}


@cache
def load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return data


def state_of(market: MarketRef) -> str | None:
    """The market's state code. Locations are named "au-<state>-<place>"."""
    if market.admin1:
        return market.admin1.upper()
    parts = market.location_slug.split("-")
    return parts[1].upper() if len(parts) > 2 and parts[0] == "au" else None


class AbsBusinessCountsCollector(Collector):
    signal = SignalKey.DENSITY
    name = "abs.business_counts"
    vendor = "abs"

    def collect(self, market: MarketRef) -> list[CollectorResult]:
        data = load()
        state = state_of(market)
        counts = data["counts"].get(market.service_slug)
        request_hash = hashlib.sha256(
            f"{self.name}|{data['counts_date']}|{market.service_slug}|{state}".encode()
        ).hexdigest()[:32]

        if counts is None or state is None or state not in counts:
            return [
                CollectorResult(
                    signal=self.signal,
                    status=EvidenceStatus.ABSENT,
                    vendor=self.vendor,
                    endpoint=ENDPOINT,
                    request_hash=request_hash,
                    payload={"reason": NO_COUNT_FOR_TRADE, "state": state},
                    source_url=data["source_url"],
                    error="the official counts have no figure for this trade and place",
                )
            ]

        populations: dict[str, int] = data["populations"]
        typical = sum(counts.values()) / sum(populations.values()) * 10_000.0
        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.OK,
                vendor=self.vendor,
                endpoint=ENDPOINT,
                request_hash=request_hash,
                payload={
                    "kind": "aggregates",
                    "measure": "official_count",
                    "business_count": counts[state],
                    "population": populations[state],
                    "typical_per_10k": round(typical, 4),
                    "area": STATE_NAMES.get(state, state),
                    "area_level": "admin1",
                    "counts_date": data["counts_date"],
                    "anzsic_class": data["anzsic_classes"][market.service_slug],
                    "source": data["source"],
                    "source_url": data["source_url"],
                    "licence": data["licence"],
                },
                source_url=data["source_url"],
            )
        ]
