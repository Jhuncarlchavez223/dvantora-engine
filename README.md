# dvantora-engine

Research engine and app for Dvantora. The specification in [`docs/`](docs/) is
authoritative: code follows the docs.

## Status

You choose a trade and a city, and Dvantora produces a scored, explained report from
**live Google Ads data**. It covers 10 trades in 6 Australian places (60 markets): Brisbane,
Sydney, Melbourne, Perth, Adelaide, and Darwin with Palmerston and the rural area.

| Signal | Source today |
|---|---|
| Demand, Customer value, Advertising activity, Trends | Google Ads API, live |
| Competition, Business density | None yet. Reported as "not measured yet" and left out of the score |

Reports also show an ad budget estimate and the jobs people look for. Neither affects the
score (`04` §9).

Not built yet: real logins (ADR-0002), hosting (ADR-0003) and AI-written analysis
(ADR-0004). The app runs on one computer, for one person. `engine/api/deps.py` refuses
to run anywhere else.

## Start it

Right-click `start-dvantora.ps1` and choose **Run with PowerShell**, then open
<http://localhost:8000/app>. It starts Docker, the database, the worker and the app.

First time only:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Then fill in the `GOOGLE_ADS_` settings in `.env`. Never commit that file.

The first page shows whether Google Ads is answering. The worker checks once a day, and
hourly after a failure.

## Refresh every market

```powershell
.\.venv\Scripts\python.exe -m engine.tools.research_all --run --refresh
```

This takes about 10 minutes and makes up to 500 Google Ads requests, out of 15,000
allowed a day. Leave out `--refresh` to research only markets without a recent report.

## Backups

Starting Dvantora makes one backup a day in `backups/` and keeps the newest 30. The first
page warns you if they stop. That folder is on the same drive as the database, so set
`DVANTORA_BACKUP_DIR` in `.env` to a folder on another drive to survive a disk failure.

```powershell
.\.venv\Scripts\python.exe -m engine.tools.backup check
```

This proves the newest backup works, using a spare database. To go back to a backup, close
Dvantora and run this with the file you want. It saves the current database first.

```powershell
.\.venv\Scripts\python.exe -m engine.tools.backup restore backups\dvantora-2026-12-15.dump --yes
```

## Checks

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy engine
```

Tests use their own database, `dvantora_test`, and never call Google.

## Where the data comes from

`DVANTORA_COLLECTOR_MODE` in `.env`:

| Mode | Meaning |
|---|---|
| `live` | Real sources only. Use this for anything a person will read |
| `hybrid` | Live where possible, labelled example data elsewhere. Development only |
| `fixture` | Local example data only. Used by the tests |

## Layout

```
db/migrations/      Hand-written forward-only SQL (02 §7)
db/seed.sql         The services and places Dvantora knows about
engine/api/         JSON API (05)
engine/app/         The web app (08)
engine/collectors/  One module per data source. Searches: google_ads_taxonomy.py
engine/markets/     Turns typed text into one exact market, or asks (02 §3.5)
engine/pipeline/    Queue, worker and run stages
engine/signals/     Scoring. Fixed rules, no AI (04)
engine/ai/          Report writing (06). Only the rule-based writer exists
engine/tools/       Maintenance commands
```

## Three things worth knowing before changing anything

1. **Bump `method_version` when a score would change.** Reports keep the version that
   produced them, and only matching versions are compared or reused.
2. **Scoring never calls a model.** It is deterministic and tested.
3. **A failed source must never fail a run.** The report names the gap instead.
