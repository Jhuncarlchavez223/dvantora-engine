"""Deterministic, no-model analysis writer.

Two jobs at once (ADR-0004): it proves the provider abstraction before a cent is
spent, and it is the fallback the architecture already requires when a model
returns schema-invalid output. It makes no network calls.

Every sentence is assembled from values passed in — it cannot invent a number,
which is the property 00 §7 requires of any generated text.
"""

from __future__ import annotations

from engine.ai.provider import AnalysisRequest, AnalysisResult
from engine.enums import ReportGenerator

PROMPT_VERSION = "template-0.3"

# 04 §6 — a capped verdict must say why, in plain language.
GATE_EXPLANATIONS: dict[str, str] = {
    "G1_demand_floor_watch": "Search demand is too low to recommend pursuing this market.",
    "G1_demand_floor_pass": "Search demand is far below the level that makes a market addressable.",
    "G2_low_confidence": (
        "There is not enough evidence yet for a Pursue verdict, so Watch is the highest this "
        "market can reach."
    ),
    "G3_no_monetisation_evidence": (
        "Neither advertising activity nor customer value could be established, so there "
        "is no evidence this market monetises."
    ),
    "G5_no_competition_evidence": (
        "Competition was not measured, so there is no evidence yet that winning customers "
        "here is affordable. Watch is the highest verdict this market can reach."
    ),
    "G4_declining_trend": (
        "Interest in this market is declining, so Watch is the highest verdict it can reach."
    ),
}


SIGNAL_NAMES: dict[str, str] = {
    "demand": "Demand",
    "competition": "Competition",
    "advertising": "Advertising activity",
    "density": "Business density",
    "customer_value": "Customer value",
    "trends": "Trends",
}


class TemplateProvider:
    name = "template"

    def analyse(self, request: AnalysisRequest) -> AnalysisResult:
        ranked = sorted(
            (s for s in request.signals if s.get("score") is not None),
            key=lambda s: s["score"],
            reverse=True,
        )

        reasons = [
            {
                "n": i + 1,
                "title": s["headline"],
                "body": s.get("detail")
                or (
                    f"{s['signal'].replace('_', ' ').capitalize()} scored "
                    f"{s['score']:.0f} of 100 ({s['band']}), with confidence "
                    f"{s['confidence']:.2f}."
                ),
            }
            for i, s in enumerate(ranked[:4])
        ]

        summary = (
            f"{request.market_display_name} scores {request.opportunity_score:.0f} of 100, based "
            f"on {len(ranked)} of {len(request.signals)} signals. "
            f"The strongest signal is {ranked[0]['signal'].replace('_', ' ')} "
            f"({ranked[0]['score']:.0f}); the weakest is "
            f"{ranked[-1]['signal'].replace('_', ' ')} ({ranked[-1]['score']:.0f})."
            if ranked
            else f"{request.market_display_name} could not be scored from the available evidence."
        )

        action = {
            "pursue": "Worth pursuing on the evidence collected.",
            "watch": "Worth watching; the evidence is not yet decisive.",
            "pass": "Not attractive on the evidence collected.",
        }.get(request.verdict, "No recommendation available.")

        caveats = [
            "This summary is assembled from the measurements by fixed rules, not written by AI.",
            "The score weights are Dvantora's starting estimates. They have not yet been tested "
            "against real business results.",
        ]
        caveats += [
            f"{SIGNAL_NAMES.get(s, s)} was not measured and is left out of the score."
            for s in request.missing_signals
        ]
        caveats += [
            GATE_EXPLANATIONS.get(g, f"Verdict capped by {g}.") for g in request.gates_applied
        ]

        return AnalysisResult(
            summary=summary,
            reasons=reasons,
            recommended_action=action,
            caveats=caveats,
            generator=ReportGenerator.TEMPLATE,
            provider=None,
            model=None,
            prompt_version=PROMPT_VERSION,
        )
