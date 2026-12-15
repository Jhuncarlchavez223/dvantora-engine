"""Runtime configuration. Everything is an environment variable (01 §9)."""

from __future__ import annotations

import pathlib

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DVANTORA_", env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str = "postgresql://postgres@localhost:5432/dvantora"
    # Daily copies of the database. Point this at another drive to survive a disk failure.
    backup_dir: pathlib.Path = pathlib.Path(__file__).resolve().parent.parent / "backups"
    # Google Ads OAuth/API configuration is loaded from the local .env file.
    google_ads_client_id: str = Field(default="", validation_alias="GOOGLE_ADS_CLIENT_ID")
    google_places_api_key: str = Field(default="", validation_alias="GOOGLE_PLACES_API_KEY")
    google_ads_client_secret: str = Field(default="", validation_alias="GOOGLE_ADS_CLIENT_SECRET")
    google_ads_refresh_token: str = Field(default="", validation_alias="GOOGLE_ADS_REFRESH_TOKEN")
    google_ads_customer_id: str = Field(default="", validation_alias="GOOGLE_ADS_CUSTOMER_ID")

    # ADR-0005
    freshness_window_hours: int = 168

    # 07-data-sources.md §8
    run_budget_cents: int = 75

    # "live" uses only real sources and reports the rest as not measured yet.
    # "fixture" is local example data and "hybrid" mixes the two; both are for development.
    collector_mode: str = "fixture"

    # ADR-0004. Only "template" exists.
    ai_provider: str = "template"

    # 02 §3.5 / 05 §5.2 — a market resolves only if the COMBINED (service, location)
    # confidence clears this bar and beats the runner-up by the margin.
    resolution_min_confidence: float = 0.75
    resolution_ambiguity_margin: float = 0.15
    # Below this, the input is not in the taxonomy at all: 422 rather than a
    # 409 shortlist. It only selects which documented error is returned.
    resolution_unknown_floor: float = 0.60

    # 02 §3.6
    run_lease_seconds: int = 900
    # A run that keeps killing its worker stops being retried after this many attempts.
    run_max_attempts: int = 3

    # 04-signals-and-scoring.md v1.0 starting priors; recalibrate after ~30 real runs.
    weights_version: str = "1.0"
    method_version: str = "1.5"
    min_coverage_to_score: float = 0.5

    dev_account_email: str = "founder@dvantora.local"


settings = Settings()
