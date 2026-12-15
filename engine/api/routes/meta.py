"""Health, taxonomy and market resolution (05 §2, §5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from engine.collectors.base import SOURCE_PROBLEMS
from engine.collectors.google_ads_taxonomy import GEO_TARGETS, SEARCH_GROUPS
from engine.config import settings
from engine.db import connection
from engine.markets import resolver
from engine.pipeline import source_check

router = APIRouter()


class ResolveRequest(BaseModel):
    service: str = Field(min_length=1)
    location: str = Field(min_length=1)


@router.get("/health")
def health() -> dict[str, str]:
    with connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@router.get("/services")
def list_services() -> dict[str, Any]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT slug, display_name, anzsic_code FROM services WHERE is_active ORDER BY slug"
        ).fetchall()
    return {"items": rows}


@router.get("/markets/supported")
def supported_markets() -> dict[str, Any]:
    """Services and places with a live data source. Any pair of them can be researched."""
    with connection() as conn:
        services = conn.execute(
            "SELECT slug, display_name FROM services WHERE is_active AND slug = ANY(%s) "
            "ORDER BY display_name",
            (list(SEARCH_GROUPS),),
        ).fetchall()
        locations = conn.execute(
            "SELECT slug, display_name FROM locations WHERE slug = ANY(%s) ORDER BY display_name",
            (list(GEO_TARGETS),),
        ).fetchall()
    return {"services": services, "locations": locations}


@router.get("/sources/status")
def source_status() -> dict[str, Any]:
    """The latest daily check of each live source (05 §8.3). Empty before the first one."""
    if settings.collector_mode == "fixture":
        return {"items": []}
    with connection() as conn:
        last = source_check.latest(conn)
    if last is None:
        return {"items": []}
    return {
        "items": [
            {
                "source": last["source"],
                "ok": last["ok"],
                "reason": last["reason"],
                "message": SOURCE_PROBLEMS.get(last["reason"] or ""),
                "checked_at": last["checked_at"].isoformat(),
                "age_hours": round(float(last["age_hours"]), 2),
            }
        ]
    }


@router.post("/markets/resolve")
def resolve_market(body: ResolveRequest) -> dict[str, Any]:
    with connection() as conn:
        res = resolver.resolve(conn, body.service, body.location)
        conn.commit()
    return {
        "resolved": True,
        "market": {
            "market_key": res.market_key,
            "service": res.service,
            "location": res.location,
            "resolution": {"method": res.method.value, "confidence": res.confidence},
        },
    }
