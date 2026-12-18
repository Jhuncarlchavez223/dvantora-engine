"""Collector interface (01 §1.5). Every data source implements exactly this."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from engine.enums import EvidenceStatus, SignalKey

# Why a source failed, in words for the person reading the app. Each key is stored as the
# reason on the evidence row and the stage.
SOURCE_PROBLEMS: dict[str, str] = {
    "google_unavailable": "Google didn't answer. This is usually temporary, so try again "
    "in a few minutes.",
    "google_limit_reached": "Google's limit on requests was reached. Try again later.",
    "google_sign_in_failed": "Google refused Dvantora's sign-in, so the Google Ads "
    "connection needs to be renewed.",
    "google_error": "Google couldn't complete the request.",
    "source_error": "The data source failed in a way Dvantora didn't expect.",
}


class SourceUnavailable(Exception):
    """A source failed, as opposed to answering that it has no data."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason


@dataclass(frozen=True)
class MarketRef:
    market_id: str
    market_key: str
    service_slug: str
    location_slug: str
    display_name: str
    population: int | None = None
    # State or territory code, such as "NT".
    admin1: str | None = None


@dataclass(frozen=True)
class CollectorResult:
    """One evidence row.

    `retention_days` is not cosmetic: a non-null value becomes `evidence.expires_at`
    and the row is purged (02 §6). Per-business identity from map sources must set
    it to 30; aggregates leave it None.
    """

    # None for supporting context that is shown but never scored (02 §3.8).
    signal: SignalKey | None
    status: EvidenceStatus
    vendor: str
    endpoint: str
    request_hash: str
    payload: dict[str, Any] = field(default_factory=dict)
    source_url: str | None = None
    cost_cents: Decimal = Decimal("0")
    retention_days: int | None = None
    error: str | None = None


class Collector(Protocol):
    signal: SignalKey
    name: str

    def collect(self, market: MarketRef) -> list[CollectorResult]: ...
