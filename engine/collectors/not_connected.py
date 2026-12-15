"""Stands in for a signal that has no live source yet (live mode).

It records an explicit absence, so the report says "not measured yet" instead of
showing example data or hiding the gap (00 §7).
"""

from __future__ import annotations

import hashlib

from engine.collectors.base import Collector, CollectorResult, MarketRef
from engine.enums import NOT_CONNECTED, EvidenceStatus, SignalKey


class NotConnectedCollector(Collector):
    vendor = "none"

    def __init__(self, signal: SignalKey) -> None:
        self.signal = signal
        self.name = f"not_connected.{signal.value}"

    def collect(self, market: MarketRef) -> list[CollectorResult]:
        key = f"{self.name}|{market.market_key}"
        return [
            CollectorResult(
                signal=self.signal,
                status=EvidenceStatus.ABSENT,
                vendor=self.vendor,
                endpoint="none",
                request_hash=hashlib.sha256(key.encode()).hexdigest()[:32],
                payload={"reason": NOT_CONNECTED},
                error="no live source is connected for this signal",
            )
        ]
