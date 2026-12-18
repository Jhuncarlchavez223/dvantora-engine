"""App pages served as HTML from the engine process (ADR-0007).

This is a thin view layer. Every route either renders a template or calls the
same shared engine functions the JSON API uses. No business logic belongs here
(docs/08-frontend-integration.md §1.1):

- starting a run goes through engine.pipeline.start.start_run, exactly like
  POST /api/v1/runs;
- reading a run or a report goes through the API's own get_run / get_report,
  so the app can never show a run differently from the API.

The only extra work done here is presentation: turning stored values into
labels a person can read (for example, vendor "fixture" -> "Example data").
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from engine import adplan
from engine.api.deps import current_account
from engine.api.routes.meta import source_status, supported_markets
from engine.api.routes.runs import compare_markets as api_compare_markets
from engine.api.routes.runs import get_report as api_get_report
from engine.api.routes.runs import get_run as api_get_run
from engine.api.routes.runs import list_runs as api_list_runs
from engine.collectors.base import SOURCE_PROBLEMS
from engine.config import settings
from engine.db import connection
from engine.errors import ApiError
from engine.pipeline.start import start_run
from engine.signals.normalise import about
from engine.tools.backup import newest_backup_age_hours

# Folder holding templates/ and static/, resolved relative to this file so it
# works no matter which directory the server is started from.
APP_DIR = Path(__file__).resolve().parent

templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.filters["about"] = about

router = APIRouter()

# Plain-English names for the pipeline's stages and statuses. Presentation
# only: the stages themselves are defined by the engine (02 §4).
STAGE_LABELS: dict[str, str] = {
    "resolve": "Market identified",
    "collect_demand": "Demand",
    "collect_competition": "Competition",
    "collect_advertising": "Advertising activity",
    "collect_density": "Business density",
    "collect_value": "Customer value",
    "collect_trends": "Trends",
    "score": "Scoring",
    "analyze": "Written analysis",
    "finalize": "Report",
}

SIGNAL_LABELS: dict[str, str] = {
    "demand": "Demand",
    "competition": "Competition",
    "advertising": "Advertising activity",
    "density": "Business density",
    "customer_value": "Customer value",
    "trends": "Trends",
}

VERDICT_LABELS: dict[str, str] = {"pursue": "Pursue", "watch": "Watch", "pass": "Pass"}

# Where each signal's evidence came from. "fixture" is local example data and
# must always be labelled as such (00 §7). An unknown vendor is shown by name
# rather than assumed to be live.
VENDOR_LABELS: dict[str, str] = {
    "fixture": "Example data",
    "google_ads": "Google Ads",
    "abs": "Australian Bureau of Statistics",
}

# Statuses for which a report exists (02 §5).
REPORT_STATUSES = {"complete", "partial"}

STATUS_LABELS: dict[str, str] = {
    "queued": "Queued",
    "collecting": "Collecting evidence",
    "scoring": "Scoring",
    "analyzing": "Writing analysis",
    "complete": "Complete",
    "partial": "Complete — some signals unavailable",
    "failed": "Failed",
    "cancelled": "Cancelled",
}

# What went wrong and what it means, for a run with no report.
FAILURE_MESSAGES: dict[str, str] = {
    **SOURCE_PROBLEMS,
    "insufficient_evidence": "There wasn't enough evidence to score this market honestly, "
    "so Dvantora didn't make up a score.",
    "worker_error": "Something went wrong inside Dvantora. The worker's log has the details.",
    "too_many_attempts": "Dvantora stopped partway through every attempt, so it gave up. "
    "The worker's log has the details.",
}


def _age(hours: float) -> str:
    """"just now", "5 minutes ago", "3 hours ago" or "2 days ago"."""
    for size, unit in ((24.0, "day"), (1.0, "hour"), (1 / 60, "minute")):
        count = int(hours / size)
        if count >= 1:
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


# Dvantora isn't opened every day, so a gap of a few days is normal.
BACKUP_OVERDUE_HOURS = 72.0


def _backup_status() -> dict[str, Any] | None:
    if settings.env != "local" or settings.collector_mode == "fixture":
        return None
    hours = newest_backup_age_hours()
    return {
        "ok": hours is not None and hours < BACKUP_OVERDUE_HOURS,
        "age": None if hours is None else _age(hours),
    }


def _render_home(
    request: Request,
    *,
    service: str = "",
    location: str = "",
    error: str | None = None,
    candidates: list[dict[str, Any]] | None = None,
    status_code: int = 200,
) -> Response:
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "service": service,
            "location": location,
            "error": error,
            "candidates": candidates or [],
            "supported": supported_markets(),
            "backup": _backup_status(),
            "sources": [{**s, "age": _age(s["age_hours"])} for s in source_status()["items"]],
        },
        status_code=status_code,
    )


@router.get("/", include_in_schema=False)
def root() -> Response:
    return RedirectResponse("/app")


@router.get("/app", response_class=HTMLResponse)
def home(request: Request) -> Response:
    """The new-analysis form."""
    return _render_home(request)


@router.post("/app/runs", response_class=HTMLResponse)
def create_run_from_form(
    request: Request,
    service: Annotated[str, Form()] = "",
    location: Annotated[str, Form()] = "",
    market_key: Annotated[str, Form()] = "",
) -> Response:
    """Start (or reuse) a run, then send the browser to its page.

    Uses the same shared start_run as the API. It never guesses a market: an
    ambiguous or low-confidence input re-renders the form with a shortlist
    (02 §3.5, 05 §5.2).
    """
    try:
        with connection() as conn:
            account = current_account(conn)
            started = start_run(
                conn,
                account,
                service=service.strip() or None,
                location=location.strip() or None,
                market_key=market_key.strip() or None,
            )
    except ApiError as exc:
        candidates = exc.details.get("candidates", []) if exc.code == "market_ambiguous" else []
        return _render_home(
            request,
            service=service,
            location=location,
            error=exc.message,
            candidates=candidates,
            status_code=exc.status_code,
        )

    # 303 tells the browser to follow up with a GET, so refreshing the next page
    # never re-submits the form.
    target = f"/app/runs/{started.run_id}"
    if started.reused:
        target += "?reused=1"
    return RedirectResponse(target, status_code=303)


@router.get("/app/runs/{run_id}", response_class=HTMLResponse)
def run_page(request: Request, run_id: str, reused: bool = False) -> Response:
    """Status of one run and its ten stages."""
    try:
        uuid.UUID(run_id)
    except ValueError:
        return _render_error(request, "That run doesn't exist.", 404)

    try:
        run = api_get_run(run_id)
    except ApiError as exc:
        return _render_error(request, exc.message, exc.status_code)

    return templates.TemplateResponse(
        request,
        "run.html",
        {
            "run": run,
            "reused": reused,
            "stage_labels": STAGE_LABELS,
            "status_labels": STATUS_LABELS,
            "has_report": run["status"] in REPORT_STATUSES,
            "failure": FAILURE_MESSAGES.get(run["error_code"] or ""),
        },
    )


def _month_name(period: str | None) -> str | None:
    """"2026-11" as "November 2026"."""
    return date.fromisoformat(f"{period}-01").strftime("%B %Y") if period else None


def _data_mode(vendors: set[str]) -> str:
    """"example", "mixed" or "live", from the vendors a run actually used."""
    if not vendors or vendors == {"fixture"}:
        return "example"
    if "fixture" in vendors:
        return "mixed"
    return "live"


DATA_MODE_LABELS: dict[str, str] = {
    "example": "Example data",
    "mixed": "Mixed (live + example)",
    "live": "Live",
}


CHART_WIDTH, CHART_HEIGHT = 640, 150


def _trend_chart(report: dict[str, Any]) -> dict[str, Any] | None:
    """Line chart coordinates for the monthly searches stored in the report."""
    trend = report.get("trend") or {}
    series = trend.get("series") or []
    by_signal = {s["signal"]: s for s in report.get("signals", [])}
    # Only live search counts have a real unit to put on the axis.
    if len(series) < 2 or "market_yoy" not in by_signal.get("trends", {}).get("inputs", {}):
        return None
    top = max(point["value"] for point in series)
    if top <= 0:
        return None
    step = CHART_WIDTH / (len(series) - 1)
    points = [
        f"{i * step:.1f},{CHART_HEIGHT - point['value'] / top * (CHART_HEIGHT - 10):.1f}"
        for i, point in enumerate(series)
    ]
    return {
        "width": CHART_WIDTH,
        "height": CHART_HEIGHT,
        "points": " ".join(points),
        "top": top,
        "first": series[0]["period"],
        "last": series[-1]["period"],
    }


def _report_view(report: dict[str, Any]) -> dict[str, Any]:
    """Add human-readable labels to a stored report. Presentation only."""
    vendors_by_signal: dict[str, list[str]] = {}
    for source in report.get("provenance", {}).get("sources", []):
        vendors_by_signal.setdefault(source["signal"], []).append(source["vendor"])

    signals = []
    used_vendors: set[str] = set()
    for s in report.get("signals", []):
        vendors = sorted(vendors_by_signal.get(s["signal"], []))
        if s["score"] is not None:
            used_vendors.update(vendors)
        signals.append(
            {
                **s,
                "label": SIGNAL_LABELS.get(s["signal"], s["signal"]),
                "source_labels": [VENDOR_LABELS.get(v, v) for v in vendors],
                "is_example": "fixture" in vendors,
            }
        )

    # Is this report built from live data, example data, or a mix? This drives
    # the banner, so nobody mistakes an example-data score for a real one.
    data_mode = _data_mode(used_vendors)

    density_vendors = sorted(vendors_by_signal.get("density", []))
    return {
        "signals": signals,
        "data_mode": data_mode,
        "available_count": sum(1 for s in signals if s["score"] is not None),
        "chart": _trend_chart(report),
        "collected": _age(report["data_age_hours"]),
        "data_month": _month_name(report.get("data_month")),
        "density_source_labels": [VENDOR_LABELS.get(v, v) for v in density_vendors],
        "verdict_label": VERDICT_LABELS.get(report["score"]["verdict"], report["score"]["verdict"]),
    }


@router.get("/app/runs/{run_id}/report", response_class=HTMLResponse)
def report_page(request: Request, run_id: str) -> Response:
    """The finished report. Sends the browser back to the run page until ready."""
    try:
        uuid.UUID(run_id)
    except ValueError:
        return _render_error(request, "That run doesn't exist.", 404)

    try:
        report = api_get_report(run_id)
    except ApiError as exc:
        if exc.code == "report_not_ready":
            return RedirectResponse(f"/app/runs/{run_id}", status_code=303)
        return _render_error(request, exc.message, exc.status_code)

    return templates.TemplateResponse(
        request,
        "report.html",
        {"report": report, "view": _report_view(report)},
    )


def _number(value: str, low: float, high: float) -> float | None:
    """A number typed into the ad plan's form, or None if it's blank or out of range."""
    try:
        number = float(value.replace(",", "").replace("$", "").strip())
    except ValueError:
        return None
    return number if low <= number <= high else None


@router.get("/app/runs/{run_id}/ad-plan", response_class=HTMLResponse)
def ad_plan_page(
    request: Request,
    run_id: str,
    profit: str = "",
    calls: str = "",
    jobs: str = "",
    fee: str = "",
) -> Response:
    """A draft Search campaign from a finished report, with a will-it-pay check."""
    try:
        uuid.UUID(run_id)
    except ValueError:
        return _render_error(request, "That run doesn't exist.", 404)
    try:
        report = api_get_report(run_id)
    except ApiError as exc:
        if exc.code == "report_not_ready":
            return RedirectResponse(f"/app/runs/{run_id}", status_code=303)
        return _render_error(request, exc.message, exc.status_code)

    plan = adplan.build(report)
    entered = {"profit": profit, "calls": calls, "jobs": jobs, "fee": fee}
    numbers = {
        "profit": _number(profit, 1, 1_000_000),
        "calls": _number(calls, 1, 1_000),  # one call in every N clicks
        "jobs": _number(jobs, 1, 100),  # per cent of calls that become paid jobs
        "fee": _number(fee, 0, 1_000_000) if fee.strip() else 0.0,
    }
    option = (plan.budget or {}).get("options", [None])[0] if plan.budget else None
    outlooks = []
    if option and None not in numbers.values():
        for clicks in sorted({option["clicks_low"], option["clicks_high"]}):
            outlooks.append(
                adplan.will_it_pay(
                    clicks,
                    option["expected_spend"],
                    1 / (numbers["calls"] or 1),
                    (numbers["jobs"] or 0) / 100,
                    numbers["profit"] or 0,
                    numbers["fee"] or 0,
                )
            )
    asked = any(v.strip() for v in entered.values())
    return templates.TemplateResponse(
        request,
        "ad_plan.html",
        {
            "report": report,
            "view": _report_view(report),
            "plan": plan,
            "option": option,
            "entered": entered,
            "outlooks": outlooks,
            "form_problem": asked and not outlooks and option is not None,
        },
    )


def _render_error(request: Request, message: str, status_code: int) -> Response:
    return templates.TemplateResponse(
        request, "error.html", {"message": message}, status_code=status_code
    )


@router.get("/app/compare", response_class=HTMLResponse)
def compare_page(request: Request, service: str = "", location: str = "") -> Response:
    """Live reports side by side, best score first."""
    result = api_compare_markets(service=service or None, location=location or None)
    rows = []
    for item in result["items"]:
        signals = item["signals"]
        demand = signals.get("demand", {}).get("inputs", {})
        value = signals.get("customer_value", {}).get("inputs", {})
        trend = signals.get("trends", {}).get("inputs", {})
        rows.append(
            {
                **item,
                "verdict_label": VERDICT_LABELS.get(item["verdict"], item["verdict"]),
                "monthly_searches": demand.get("monthly_searches"),
                "cpc": value.get("cpc"),
                "relative_trend": trend.get("yoy_slope"),
                "measured": sum(1 for s in signals.values() if s["score"] is not None),
            }
        )
    return templates.TemplateResponse(
        request,
        "compare.html",
        {
            "rows": rows,
            "service": service,
            "location": location,
            "supported": supported_markets(),
        },
    )


@router.get("/app/markets", response_class=HTMLResponse)
def markets_page(request: Request) -> Response:
    """Past runs, newest first, each labelled with where its data came from."""
    listing = api_list_runs(limit=50)
    runs = []
    for item in listing["items"]:
        finished = item["status"] in REPORT_STATUSES
        mode = _data_mode(set(item["data_sources"])) if finished else None
        runs.append(
            {
                **item,
                "status_label": STATUS_LABELS.get(item["status"], item["status"]),
                "verdict_label": VERDICT_LABELS.get(item["verdict"] or "", ""),
                # Only label data for finished runs; others have no report yet.
                "data_label": DATA_MODE_LABELS[mode] if mode else "",
                "is_example": mode in ("example", "mixed"),
                "href": (
                    f"/app/runs/{item['run_id']}/report"
                    if finished
                    else f"/app/runs/{item['run_id']}"
                ),
            }
        )
    return templates.TemplateResponse(request, "markets.html", {"runs": runs})
