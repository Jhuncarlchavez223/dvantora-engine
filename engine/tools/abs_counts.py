"""Rebuild the official business counts used for Business density (04 §4.4, 07 §5.0).

    python -m engine.tools.abs_counts PATH_TO_8165DC02.xlsx

Reads one ABS spreadsheet and the ABS population figures for the same date, and writes
`engine/collectors/data/abs_business_counts.json`. Run it once a year, when the ABS
publishes a new release (usually in December), then commit the new file.

Needs `openpyxl`, which the engine itself doesn't: `pip install openpyxl` first.
Totals only: the spreadsheet holds no business names.
"""

from __future__ import annotations

import csv
import importlib
import json
import pathlib
import sys
import urllib.request
from typing import Any

OUT = pathlib.Path(__file__).resolve().parents[1] / "collectors" / "data"
OUT = OUT / "abs_business_counts.json"

COUNTS_URL = (
    "https://www.abs.gov.au/statistics/economy/business-indicators/"
    "counts-australian-businesses-including-entries-and-exits/jul2021-jun2025/8165DC02.xlsx"
)
COUNTS_DATE = "2025-06-30"
POPULATION_URL = (
    "https://data.api.abs.gov.au/rest/data/ABS,ABS_ANNUAL_ERP_ASGS2021/all"
    "?startPeriod=2025&endPeriod=2025&detail=dataonly"
)

# Dvantora trade: ANZSIC class. Locksmiths have no class of their own, and class 7311 is
# mostly commercial and industrial cleaning, so neither is counted.
TRADES: dict[str, int] = {
    "plumbing": 3231,
    "electrical": 3232,
    "air-conditioning": 3233,
    "roofing": 3223,
    "carpentry": 3242,
    "painting": 3244,
    "landscaping": 3291,
    "pest-control": 7312,
}
STATES: dict[str, str] = {
    "New South Wales": "NSW",
    "Victoria": "VIC",
    "Queensland": "QLD",
    "South Australia": "SA",
    "Western Australia": "WA",
    "Tasmania": "TAS",
    "Northern Territory": "NT",
    "Australian Capital Territory": "ACT",
}
STATE_CODES = dict(
    zip("12345678", ("NSW", "VIC", "QLD", "SA", "WA", "TAS", "NT", "ACT"), strict=True)
)
END_OF_YEAR_HEADING = "Operating at end of financial year"


def read_counts(path: pathlib.Path) -> dict[str, dict[str, int]]:
    openpyxl: Any = importlib.import_module("openpyxl")
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True)["Table 1"]
    rows = list(sheet.iter_rows(values_only=True))
    if "June 2025" not in str(rows[3][0]):
        raise SystemExit(f"Expected the June 2025 table, found: {rows[3][0]}")
    start = next(i for i, h in enumerate(rows[4]) if h == END_OF_YEAR_HEADING)
    total = start + 5  # non-employing, 1-4, 5-19, 20-199, 200+, then Total
    if rows[5][total] != "Total":
        raise SystemExit("The spreadsheet's columns have moved: check the end-of-year Total.")

    counts: dict[str, dict[str, int]] = {trade: {} for trade in TRADES}
    by_class = {anzsic: trade for trade, anzsic in TRADES.items()}
    for row in rows:
        state = STATES.get(str(row[0]).strip()) if row[0] else None
        trade = by_class.get(row[1]) if isinstance(row[1], int) else None
        if state and trade:
            counts[trade][state] = int(row[total])
    for trade, by_state in counts.items():
        if set(by_state) != set(STATES.values()):
            raise SystemExit(f"{trade}: missing states {set(STATES.values()) - set(by_state)}")
    return counts


def read_populations() -> dict[str, int]:
    request = urllib.request.Request(
        POPULATION_URL,
        headers={"Accept": "application/vnd.sdmx.data+csv", "User-Agent": "dvantora-engine"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        text = response.read().decode()
    populations = {
        STATE_CODES[row["ASGS_2021"]]: int(float(row["OBS_VALUE"]))
        for row in csv.DictReader(text.splitlines())
        if row.get("ASGS_2021") in STATE_CODES and row.get("TIME_PERIOD") == "2025"
    }
    if set(populations) != set(STATE_CODES.values()):
        raise SystemExit(f"Population missing for {set(STATE_CODES.values()) - set(populations)}")
    return populations


def main(argv: list[str]) -> None:
    if len(argv) != 1:
        raise SystemExit(__doc__)
    counts = read_counts(pathlib.Path(argv[0]))
    data = {
        "source": "Australian Bureau of Statistics, Counts of Australian Businesses, including "
        "Entries and Exits, June 2021 to June 2025 (cat. 8165.0), data cube 2, table 1",
        "source_url": COUNTS_URL,
        "counts_date": COUNTS_DATE,
        "counts_measure": END_OF_YEAR_HEADING + ", all employment sizes",
        "population_source": "Australian Bureau of Statistics, estimated resident population "
        "by state, 30 June 2025",
        "population_url": POPULATION_URL,
        "licence": "CC BY 4.0",
        "anzsic_classes": TRADES,
        "populations": read_populations(),
        "counts": counts,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
