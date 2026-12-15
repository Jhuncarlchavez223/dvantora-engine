"""Which jobs people look for within a trade (04 §9). Context only: never scored.

Google Ads sees what people type, not which jobs a business is called out for. Many
people only ever search "plumber", whatever is broken. So this is a guide to which jobs
people name, never a count of call-outs.

Every job has exactly five searches, so a job never ranks higher for having a longer
list. A smaller city has too few of these searches to rank, so the same searches across
all of Australia are always shown beside the local ones.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from engine.collectors.base import CollectorResult, MarketRef
from engine.collectors.google_ads import fetch_monthly_series
from engine.collectors.google_ads_groups import ENDPOINT, count_searches, month_window, utc_today
from engine.collectors.google_ads_taxonomy import AUSTRALIA, GEO_TARGETS
from engine.enums import EvidenceStatus

NAME = "google_ads.job_mix"
JOB_SET_VERSION = "j1"
# Below this, local counts are mostly Google's smallest number and can't rank jobs.
MIN_LOCAL_SEARCHES = 500

JOBS: dict[str, dict[str, tuple[str, ...]]] = {
    "plumbing": {
        "Blocked drains and toilets": (
            "blocked drain", "blocked toilet", "blocked sink", "blocked shower drain",
            "drain unblocking",
        ),
        "Hot water": (
            "no hot water", "hot water repair", "hot water system repair",
            "hot water system replacement", "hot water system installation",
        ),
        "Leaks and burst pipes": (
            "burst pipe", "leaking pipe", "water leak detection", "water leak repair",
            "burst pipe repair",
        ),
        "Taps and toilet repairs": (
            "leaking tap", "leaking toilet", "toilet repair", "tap replacement",
            "running toilet",
        ),
        "Gas fitting": (
            "gas fitter", "gas leak", "gas plumber", "gas leak repair", "gas cooktop installation",
        ),
    },
    "electrical": {
        "Fans and lights": (
            "ceiling fan installation", "light installation", "downlight installation",
            "ceiling fan repair", "outdoor light installation",
        ),
        "Power points and wiring": (
            "power point installation", "power point not working", "house rewiring",
            "power point replacement", "electrical wiring repair",
        ),
        "Switchboards and safety switches": (
            "switchboard upgrade", "switchboard replacement", "safety switch installation",
            "safety switch keeps tripping", "fuse box upgrade",
        ),
        "Car chargers": (
            "ev charger installation", "home ev charger installation",
            "ev charger installation cost", "tesla charger installation",
            "electric car charger installation",
        ),
        "Faults and emergencies": (
            "emergency electrician", "electrical fault finding", "electrical repairs",
            "circuit breaker keeps tripping", "24 hour electrician",
        ),
        "Smoke alarms": (
            "smoke alarm installation", "smoke alarm replacement", "smoke alarm electrician",
            "smoke alarm testing", "smoke alarm service",
        ),
    },
    "roofing": {
        "Leaks": (
            "roof leak repair", "leaking roof", "roof leak detection", "roof leak",
            "emergency roof repair",
        ),
        "General repairs": (
            "roof repairs", "tile roof repairs", "metal roof repairs", "roof tile replacement",
            "roof repointing",
        ),
        "Restoration and painting": (
            "roof restoration", "roof painting", "roof cleaning", "roof restoration cost",
            "roof sealing",
        ),
        "New roofs": (
            "roof replacement", "reroofing", "colorbond roof replacement",
            "roof replacement cost", "asbestos roof removal",
        ),
        "Gutters": (
            "gutter replacement", "gutter repair", "gutter cleaning", "leaking gutter",
            "gutter guard installation",
        ),
    },
    "painting": {
        "Inside the home": (
            "interior painter", "interior house painting", "ceiling painting",
            "room painting cost", "interior painting cost",
        ),
        "Outside the home": (
            "exterior house painting", "exterior painter", "fence painter",
            "weatherboard house painting", "exterior painting cost",
        ),
        "Businesses and strata": (
            "commercial painter", "office painting", "strata painters", "industrial painters",
            "commercial painting services",
        ),
        "Cabinets and wallpaper": (
            "kitchen cabinet painting", "wallpaper removal", "wallpaper installation",
            "kitchen respray", "door painting service",
        ),
    },
    "landscaping": {
        "Garden care": (
            "garden maintenance", "gardener", "garden clean up", "hedge trimming service",
            "lawn mowing service",
        ),
        "Design": (
            "landscape design", "garden design", "landscape designer", "landscape architect",
            "landscape design cost",
        ),
        "Lawns and turf": (
            "turf laying", "lawn installation", "artificial grass installation",
            "turf installation", "turf laying cost",
        ),
        "Paving": (
            "paving contractor", "driveway paving", "pool paving", "paving cost", "patio paving",
        ),
        "Retaining walls": (
            "retaining wall builder", "retaining wall cost", "retaining wall contractor",
            "retaining wall repair", "retaining wall installation",
        ),
        "Irrigation": (
            "irrigation installation", "sprinkler system installation", "irrigation repairs",
            "sprinkler repair", "irrigation contractor",
        ),
    },
    "cleaning": {
        "Regular home cleaning": (
            "house cleaning", "domestic cleaning", "home cleaning services",
            "weekly house cleaning", "maid service",
        ),
        "End of lease": (
            "end of lease cleaning", "bond cleaning", "vacate cleaning", "bond back cleaning",
            "end of lease cleaning cost",
        ),
        "Deep cleans": (
            "deep cleaning house", "spring cleaning service", "hoarder cleaning",
            "after builders cleaning", "mould cleaning service",
        ),
        "Carpets": (
            "carpet cleaning", "carpet steam cleaning", "rug cleaning", "upholstery cleaning",
            "carpet cleaning cost",
        ),
        "Windows and outside": (
            "window cleaning", "window cleaners near me", "pressure cleaning",
            "house washing", "driveway cleaning",
        ),
    },
    "pest-control": {
        "Termites": (
            "termite treatment", "termite inspection", "termite barrier", "white ant treatment",
            "termite control",
        ),
        "Cockroaches and ants": (
            "cockroach pest control", "ant pest control", "cockroach treatment",
            "cockroach exterminator", "ant exterminator",
        ),
        "Rats and mice": (
            "rodent pest control", "rat exterminator", "mice exterminator", "rat removal",
            "mouse pest control",
        ),
        "Wasps and bees": (
            "wasp nest removal", "bee removal", "wasp removal", "bee nest removal",
            "wasp exterminator",
        ),
        "Spiders and bed bugs": (
            "spider pest control", "spider spray service", "bed bug treatment",
            "bed bug exterminator", "flea treatment house",
        ),
        "Possums and birds": (
            "possum removal", "possum catcher", "bird control", "pigeon removal",
            "bird proofing solar panels",
        ),
    },
    "locksmith": {
        "Locked out": (
            "locked out of house", "house lockout", "emergency locksmith",
            "24 hour locksmith", "lockout service",
        ),
        "Car keys": (
            "car locksmith", "car key replacement", "lost car keys", "car key cutting",
            "locked keys in car",
        ),
        "Changing locks": (
            "change locks", "lock replacement", "rekey locks", "lock change cost",
            "door lock replacement",
        ),
        "Lock repairs": (
            "lock repair", "door lock repair", "sliding door lock repair", "broken key in lock",
            "window lock repair",
        ),
        "Smart locks and safes": (
            "smart lock installation", "safe locksmith", "digital lock installation",
            "deadlock installation", "security door lock replacement",
        ),
    },
    "air-conditioning": {
        "Repairs": (
            "air conditioning repair", "air conditioner not cooling",
            "air conditioner leaking water", "emergency air conditioning repair", "aircon repair",
        ),
        "Cleaning and servicing": (
            "air conditioning cleaning", "split system cleaning", "air conditioning service",
            "aircon cleaning", "air conditioner maintenance",
        ),
        "Split systems": (
            "split system installation", "split system installation cost",
            "split system replacement", "multi split installation", "air conditioning installation",
        ),
        "Ducted systems": (
            "ducted air conditioning installation", "ducted air conditioning cost",
            "ducted air conditioning repair", "ducted air conditioning service",
            "ducted air conditioning replacement",
        ),
        "Regassing": (
            "air conditioner regas", "split system regas", "air conditioning regas cost",
            "aircon regas", "air conditioner gas refill",
        ),
    },
    "carpentry": {
        "Decks": (
            "deck builder", "deck repair", "timber decking installation", "decking cost",
            "deck restoration",
        ),
        "Pergolas and patios": (
            "pergola builder", "patio builders", "pergola cost", "pergola installation",
            "carport builders",
        ),
        "Doors": (
            "door installation", "door repair", "door replacement", "door hanging",
            "sliding door repair",
        ),
        "Stairs and handrails": (
            "stair builder", "staircase renovation", "stair repair", "balustrade installation",
            "handrail installation",
        ),
        "Indoor fit-outs": (
            "skirting board installation", "built in wardrobe installation", "custom shelving",
            "custom cabinet maker", "architrave installation",
        ),
    },
}


def count_jobs(service_slug: str, series: dict[str, dict[str, int]]) -> dict[str, int]:
    """{job: searches a month}. A search Google counts as one is never added up twice."""
    jobs = JOBS[service_slug]
    phrases = [phrase for group in jobs.values() for phrase in group]
    counted = count_searches(series, phrases)
    return {
        job: sum(counted.get(phrase, 0) for phrase in group) for job, group in jobs.items()
    }


def collect_job_mix(
    market: MarketRef, today: Callable[[], date] = utc_today
) -> CollectorResult | None:
    """One evidence row, or None when there is nothing reliable to show."""
    geo_target_ids = GEO_TARGETS.get(market.location_slug)
    jobs = JOBS.get(market.service_slug)
    if geo_target_ids is None or jobs is None:
        return None

    phrases = [phrase for group in jobs.values() for phrase in group]
    start, end = month_window(today())
    national = count_jobs(
        market.service_slug, fetch_monthly_series(phrases, AUSTRALIA, start, end)
    )
    total = sum(national.values())
    if not total:
        return None
    local = count_jobs(
        market.service_slug, fetch_monthly_series(phrases, geo_target_ids, start, end)
    )
    ranked_by = "local" if sum(local.values()) >= MIN_LOCAL_SEARCHES else "australia"
    order = local if ranked_by == "local" else national

    key = "|".join(["google_ads", "jobs", JOB_SET_VERSION, market.market_key, f"{end}"])
    return CollectorResult(
        signal=None,
        status=EvidenceStatus.OK,
        vendor="google_ads",
        endpoint=ENDPOINT,
        request_hash=hashlib.sha256(key.encode()).hexdigest()[:32],
        payload={
            "kind": "job_mix",
            "job_set_version": JOB_SET_VERSION,
            "ranked_by": ranked_by,
            "jobs": [
                {
                    "job": job,
                    "local_searches": local[job],
                    "national_searches": national[job],
                    "national_share": round(national[job] / total, 3),
                    "examples": list(jobs[job][:2]),
                }
                for job in sorted(jobs, key=lambda j: (order[j], national[j]), reverse=True)
            ],
        },
        cost_cents=Decimal("0"),
    )
