"""Which searches and places stand for each market in Google Ads (04 §4.1, k1).

Each trade has exactly ten searches, so no trade scores higher just for having a
longer list. They are phrases people use to HIRE someone. Product and do-it-yourself
searches (for example "drain cleaning" or "fence painting") are left out, because they
would inflate demand.

Changing any list changes every Demand and Trends score: bump KEYWORD_SET_VERSION and
the method version together. The version is stored with each piece of evidence.
"""

from __future__ import annotations

KEYWORD_SET_VERSION = "k1"

# The first phrase is the trade's main search, used for price and ad-slot fill.
SEARCH_GROUPS: dict[str, tuple[str, ...]] = {
    "plumbing": (
        "plumber",
        "plumber near me",
        "emergency plumber",
        "blocked drains",
        "hot water repair",
        "hot water system installation",
        "gas fitter",
        "leaking tap repair",
        "toilet repair",
        "burst pipe repair",
    ),
    "electrical": (
        "electrician",
        "electrician near me",
        "emergency electrician",
        "electrical contractor",
        "ceiling fan installation",
        "power point installation",
        "switchboard upgrade",
        "ev charger installation",
        "light installation",
        "smoke alarm installation",
    ),
    "roofing": (
        "roofer",
        "roofers near me",
        "roof repairs",
        "roof restoration",
        "roof replacement",
        "roof leak repair",
        "roofing contractors",
        "gutter replacement",
        "tile roof repairs",
        "roof repointing",
    ),
    "painting": (
        "house painter",
        "house painters near me",
        "interior painter",
        "exterior house painting",
        "interior house painting",
        "painting contractor",
        "commercial painter",
        "house painting cost",
        "local painters",
        "painting services",
    ),
    "landscaping": (
        "landscaper",
        "landscapers near me",
        "landscape gardener",
        "landscape design",
        "garden maintenance",
        "retaining wall builder",
        "garden design",
        "landscape construction",
        "paving contractor",
        "landscaping cost",
    ),
    "cleaning": (
        "house cleaning",
        "house cleaners near me",
        "cleaning services near me",
        "domestic cleaning",
        "bond cleaning",
        "end of lease cleaning",
        "home cleaning services",
        "deep cleaning house",
        "spring cleaning service",
        "maid service",
    ),
    "pest-control": (
        "pest control",
        "pest control near me",
        "termite treatment",
        "termite inspection",
        "possum removal",
        "wasp nest removal",
        "cockroach pest control",
        "rodent pest control",
        "building and pest inspection",
        "end of lease pest control",
    ),
    "locksmith": (
        "locksmith",
        "locksmith near me",
        "emergency locksmith",
        "car locksmith",
        "24 hour locksmith",
        "lock replacement",
        "change locks",
        "lock repair",
        "locked out of house",
        "mobile locksmith",
    ),
    "air-conditioning": (
        "air conditioning repair",
        "air conditioning repair near me",
        "air conditioning installation",
        "air conditioning installation near me",
        "air conditioning service",
        "ducted air conditioning",
        "ducted air conditioning installation",
        "split system installation",
        "emergency air conditioning repair",
        "air conditioner replacement",
    ),
    "carpentry": (
        "carpenter",
        "carpenters near me",
        "deck builder",
        "pergola builder",
        "door installation",
        "deck repair",
        "timber decking installation",
        "door repair",
        "skirting board installation",
        "stair builder",
    ),
}

SERVICE_KEYWORDS: dict[str, str] = {slug: group[0] for slug, group in SEARCH_GROUPS.items()}

# Google's metro-wide "City" targets, checked against GeoTargetConstantService on
# 2026-12-15. Each city also has a smaller inner-city target with the same name.
GEO_TARGETS: dict[str, str] = {
    "au-qld-brisbane": "1000339",
    "au-nsw-sydney": "1000286",
    "au-vic-melbourne": "1000567",
    "au-wa-perth": "1000676",
    "au-sa-adelaide": "1000422",
}
