"""The draft ad plan built from a stored report (engine/adplan.py)."""

from __future__ import annotations

import html

import pytest

from engine import adplan
from tests.test_live_mode import _run, live  # noqa: F401  (pytest fixture)

# Google is replaced by the live-mode test doubles, so no test here makes a real request.
pytestmark = pytest.mark.usefixtures("live")


def _report(client, run_id: str) -> dict:
    return client.get(f"/api/v1/runs/{run_id}/report").json()


def test_place_name_searches_come_first_and_the_bare_trade_waits(client):
    plan = adplan.build(_report(client, _run(client)))
    first = plan.groups[0]
    assert first.name == "Plumber in Brisbane"
    assert [k.written for k in first.keywords] == ["[plumber brisbane]", '"plumber brisbane"']
    assert [g.name for g in plan.groups[1:]] == ["Emergency Plumber", "Blocked Drains"]
    assert '"emergency plumber"' in [k.written for k in plan.groups[1].keywords]
    later = [k.text for k in plan.later]
    assert "plumber" in later and "plumber near me" in later
    started = {k.text for g in plan.groups for k in g.keywords}
    assert not started & set(later)  # nothing is in two places
    assert 0 < (plan.starter_share or 0) < 1


def test_price_cap_and_budget_come_from_the_report(client):
    report = _report(client, _run(client))
    plan = adplan.build(report)
    option = report["budget"]["options"][0]
    assert plan.daily_budget == round(option["expected_spend"] / 30)
    keywords = {k.text: k for g in plan.groups for k in g.keywords}.values()
    priced = [k for k in keywords if k.average_cpc and k.monthly_searches]
    average = sum(k.average_cpc * k.monthly_searches for k in priced) / sum(
        k.monthly_searches for k in priced
    )
    assert average < plan.max_cpc <= average * 1.15 + 1


def test_headlines_fit_and_claims_carry_a_check():
    plan = adplan.build(
        {
            "market": {
                "service": {"slug": "air-conditioning"},
                "location": {"slug": "au-nt-darwin"},
            },
            "searches": [{"keyword": "air conditioning repairs darwin", "monthly_searches": 20}],
        }
    )
    assert all(len(h.text) <= adplan.HEADLINE_LIMIT for h in plan.headlines)
    assert "Air Conditioning Repairs Darwin" not in [h.text for h in plan.headlines]  # 31 long
    licensed = next(h for h in plan.headlines if h.text == "Licensed & Insured")
    assert licensed.check and "only if true" in licensed.check


def test_a_report_without_searches_gives_no_plan():
    plan = adplan.build(
        {"market": {"service": {"slug": "plumbing"}, "location": {"slug": "au-nt-darwin"}}}
    )
    assert plan.groups == [] and plan.problems


def test_will_it_pay_follows_clicks_to_calls_to_jobs():
    outlook = adplan.will_it_pay(11, 455, 1 / 4, 0.5, 250, 0)
    assert outlook.jobs == pytest.approx(1.375)
    assert outlook.left_over == pytest.approx(-111.25)
    assert adplan.will_it_pay(21, 455, 1 / 4, 0.5, 250, 100).left_over == pytest.approx(
        21 / 4 / 2 * 250 - 455 - 100
    )


def test_ad_plan_page_and_will_it_pay(client):
    run_id = _run(client)
    assert f"/app/runs/{run_id}/ad-plan" in client.get(f"/app/runs/{run_id}/report").text

    page = html.unescape(client.get(f"/app/runs/{run_id}/ad-plan").text)
    assert "Draft ad plan" in page and "[plumber brisbane]" in page
    assert "Not real data" not in page
    assert "Left for the business" not in page  # nothing asked yet

    answered = client.get(
        f"/app/runs/{run_id}/ad-plan", params={"profit": "$250", "calls": "4", "jobs": "50"}
    ).text
    assert "Left for the business" in answered

    bad = client.get(f"/app/runs/{run_id}/ad-plan", params={"profit": "lots", "calls": "4"}).text
    assert "Fill in the first three boxes" in bad
    assert client.get("/app/runs/not-a-run/ad-plan").status_code == 404
