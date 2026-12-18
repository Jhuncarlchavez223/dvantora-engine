"""A draft Google Search campaign for one market, built from its stored report.

It is a starting point for a campaign the person will set up and run themselves in
their client's own Google Ads account. Everything comes from the report, so drafting a
plan makes no new requests to Google. Nothing here changes a score.

Rules for what goes where:
- "Start with": the searches that name the place. They are the clearest sign of someone
  looking to hire locally, and usually cheaper. A specific job's search also goes in
  without the place name ("emergency plumber"), since the location setting keeps it local.
  The trade's bare main search ("plumber") doesn't: it's broad and usually dearest.
- "Add later": every other search that people actually make.
- "Leave out": searches Google counts at zero a month.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from engine.collectors.google_ads_taxonomy import PLACE_NAMES, PLACE_SEARCHES

PLAN_VERSION = "p1"

# Searches nobody hiring a tradesperson types. A starting list: the weekly search-terms
# report shows which others a campaign needs.
NEGATIVE_KEYWORDS: tuple[str, ...] = (
    "jobs",
    "job",
    "career",
    "apprentice",
    "apprenticeship",
    "salary",
    "wage",
    "course",
    "training",
    "tafe",
    "licence",
    "how to",
    "diy",
    "supplies",
    "wholesale",
)

# The starting price cap sits a little above what these searches usually cost, so the ads
# can show without paying for the dearest clicks.
MAX_CPC_MARGIN = 1.15
HEADLINE_LIMIT = 30  # characters, Google's limit for a responsive search ad headline


@dataclass(frozen=True)
class Keyword:
    text: str
    match: str  # "exact" or "phrase"
    monthly_searches: float | None
    average_cpc: float | None

    @property
    def written(self) -> str:
        """How it's typed into Google Ads: [exact] or "phrase"."""
        return f"[{self.text}]" if self.match == "exact" else f'"{self.text}"'


@dataclass(frozen=True)
class AdGroup:
    name: str
    why: str
    keywords: list[Keyword]


@dataclass(frozen=True)
class Headline:
    text: str
    check: str | None = None  # what must be true before it's used


@dataclass
class Plan:
    groups: list[AdGroup]
    later: list[Keyword]
    left_out: list[str]
    negatives: tuple[str, ...]
    max_cpc: float | None
    starter_share: float | None  # share of all counted searches the starting groups cover
    budget: dict[str, Any] | None
    daily_budget: int | None
    headlines: list[Headline]
    places: tuple[str, ...]
    version: str = PLAN_VERSION
    problems: list[str] = field(default_factory=list)


def _title(text: str) -> str:
    return " ".join(w if w.isupper() else w.capitalize() for w in text.split())


def _weighted_cpc(keywords: list[Keyword]) -> float | None:
    unique = {k.text: k for k in keywords}.values()  # exact and phrase are one search
    priced = [k for k in unique if k.average_cpc and k.monthly_searches]
    total = sum(k.monthly_searches or 0 for k in priced)
    if not priced or total <= 0:
        return None
    return sum((k.average_cpc or 0) * (k.monthly_searches or 0) for k in priced) / total


def _headlines(service_slug: str, places: tuple[str, ...]) -> list[Headline]:
    main = PLACE_SEARCHES[service_slug][0]
    ideas = [Headline(_title(main.format(place))) for place in places]
    if len(places) > 1:
        ideas.append(Headline(f"Servicing {' & '.join(_title(p) for p in places)}"))
    ideas += [
        Headline("Call for a Quote Today"),
        Headline("Local & Fast Call-Back", "only if they call back quickly"),
        Headline("Licensed & Insured", "only if true: ask to see the licence"),
        Headline("Upfront Quote Before We Start", "only if they quote before starting"),
        Headline("Same-Day Service Available", "only if they really do same-day jobs"),
    ]
    return [h for h in ideas if len(h.text) <= HEADLINE_LIMIT]


def build(report: dict[str, Any]) -> Plan:
    service = report["market"]["service"]["slug"]
    location = report["market"]["location"]["slug"]
    places = PLACE_NAMES.get(location, ())
    templates = PLACE_SEARCHES.get(service)
    searches = {s["keyword"]: s for s in report.get("searches") or []}

    def keyword(text: str, match: str) -> Keyword:
        s = searches.get(text, {})
        return Keyword(text, match, s.get("monthly_searches"), s.get("average_cpc"))

    problems = []
    if not searches:
        problems.append("This report has no search figures, so there is nothing to plan from.")
    if not templates or not places:
        problems.append("Dvantora has no list of local searches for this trade and place.")
    if problems:
        return Plan(
            [], [], [], NEGATIVE_KEYWORDS, None, None, None, None, [], places, problems=problems
        )

    assert templates is not None
    groups: list[AdGroup] = []
    used: set[str] = set()
    for i, template in enumerate(templates):
        stem = template.format("").strip()
        named = [keyword(template.format(p), "exact") for p in places]
        if i == 0:  # phrase match also catches "best plumber darwin" and similar
            general = [keyword(template.format(places[0]), "phrase")]
        else:  # the job without the place name; the location setting keeps it local
            general = [keyword(stem, "phrase")] if stem in searches else []
        chosen = [k for k in named + general if (k.monthly_searches or 0) > 0]
        if not chosen:
            continue
        used.update(k.text for k in chosen)
        name = f"{_title(stem)} in {_title(places[0])}" if i == 0 else _title(stem)
        why = (
            "The trade's main search with the place name: the most people ready to hire."
            if i == 0
            else "A specific job. Give it its own ads only if the business does this work."
        )
        groups.append(AdGroup(name, why, sorted(chosen, key=lambda k: -(k.monthly_searches or 0))))

    later = sorted(
        (
            keyword(text, "phrase")
            for text, s in searches.items()
            if text not in used and (s.get("monthly_searches") or 0) > 0
        ),
        key=lambda k: -(k.monthly_searches or 0),
    )
    left_out = sorted(t for t, s in searches.items() if not (s.get("monthly_searches") or 0))

    starters = [k for g in groups for k in g.keywords]
    total = sum(s.get("monthly_searches") or 0 for s in searches.values())
    covered = sum(searches[t].get("monthly_searches") or 0 for t in used)
    share = covered / total if total else None

    budget = report.get("budget")
    cpc = _weighted_cpc(starters) or (budget or {}).get("typical_cpc")
    option = (budget or {}).get("options", [None])[0] if budget else None
    spend = option.get("expected_spend") if option else None
    daily = round(spend / 30) if spend else None

    return Plan(
        groups=groups,
        later=later,
        left_out=left_out,
        negatives=NEGATIVE_KEYWORDS,
        max_cpc=math.ceil(cpc * MAX_CPC_MARGIN) if cpc else None,
        starter_share=share,
        budget=budget,
        daily_budget=daily,
        headlines=_headlines(service, places),
        places=places,
    )


@dataclass(frozen=True)
class Outlook:
    clicks: int
    calls: float
    jobs: float
    profit: float
    ad_spend: float
    fee: float

    @property
    def left_over(self) -> float:
        """What the business keeps after paying for the ads and for the person running them."""
        return self.profit - self.ad_spend - self.fee


def will_it_pay(
    clicks: int,
    ad_spend: float,
    calls_per_click: float,
    jobs_per_call: float,
    profit_per_job: float,
    fee: float,
) -> Outlook:
    """Clicks to calls to jobs to profit, for one month. Every rate comes from the business."""
    calls = clicks * calls_per_click
    jobs = calls * jobs_per_call
    return Outlook(clicks, calls, jobs, jobs * profit_per_job, ad_spend, fee)
