"""Keeping what matters, deleting what must go, and backups (02 §6, 04 §4.1)."""

from __future__ import annotations

import json
import os
from datetime import date

import pytest

from engine import db
from engine.collectors.google_ads_groups import build_groups
from engine.config import settings
from engine.pipeline import maintenance, queue, worker
from engine.tools import backup

PLUMBING = {"service": "Plumbing", "location": "Brisbane, QLD"}


def _example_run(client) -> str:
    run_id = client.post("/api/v1/runs", json=PLUMBING).json()["run_id"]
    with db.connection() as conn:
        claimed = queue.claim_next(conn, "worker-test")
        conn.commit()
    assert claimed is not None
    assert worker.process(claimed) == "complete"
    return run_id


def _expire(run_id: str) -> None:
    """Move the 30-day limit into the past, in the evidence and in the report."""
    with db.connection() as conn:
        conn.execute(
            "UPDATE evidence SET expires_at = now() - interval '1 day' "
            "WHERE run_id=%s AND expires_at IS NOT NULL",
            (run_id,),
        )
        conn.execute(
            "UPDATE reports SET payload = jsonb_set(payload, '{businesses,expires_at}', "
            "to_jsonb((now() - interval '1 day')::text)) WHERE run_id=%s",
            (run_id,),
        )
        conn.commit()


def _purge() -> dict[str, int]:
    with db.connection() as conn:
        removed = maintenance.purge(conn)
        conn.commit()
    return removed


# --- monthly history ---------------------------------------------------------------------


def test_the_total_can_be_worked_out_again_from_the_stored_months():
    months = [f"{y}-{m:02d}" for y in (2025, 2026) for m in range(1, 13)]
    series = {
        "plumber": {p: 100 + i for i, p in enumerate(months)},
        "plumber near me": {p: 100 + i for i, p in enumerate(months)},  # same to Google
        "gas fitter": {p: 10 for p in months[6:]},  # history too short to count
        "blocked drains": {p: 40 for p in months},
    }
    group = build_groups(series, "au-qld-brisbane")["plumbing"]
    assert set(group.history) == set(series)  # left-out searches are kept too
    assert group.history["gas fitter"][:7] == [None] * 6 + [10]

    counted = [k["keyword"] for k in group.keywords]
    assert sorted(counted) == ["blocked drains", "plumber"]
    assert sum(sum(group.history[k][12:]) for k in counted) == group.last_12m


# --- deleting what must go ---------------------------------------------------------------


def test_purge_removes_business_names_everywhere_but_keeps_the_totals(client):
    run_id = _example_run(client)
    before = client.get(f"/api/v1/runs/{run_id}/report").json()
    names = [b["name"] for b in before["businesses"]["sample"]]
    assert names
    _expire(run_id)

    removed = _purge()
    assert (removed["evidence"], removed["reports"]) == (1, 1)

    with db.connection() as conn:
        stored = conn.execute(
            "SELECT (SELECT string_agg(payload::text, '') FROM evidence WHERE run_id=%(r)s) "
            "|| (SELECT payload::text FROM reports WHERE run_id=%(r)s) AS everything",
            {"r": run_id},
        ).fetchone()["everything"]
    assert not [n for n in names if json.dumps(n)[1:-1] in stored]

    after = client.get(f"/api/v1/runs/{run_id}/report").json()
    assert after["businesses"]["available"] is False
    assert after["businesses"]["sample"] is None
    assert after["businesses"]["aggregates"] == before["businesses"]["aggregates"]
    assert after["score"] == before["score"]
    assert client.get(f"/app/runs/{run_id}/report").status_code == 200
    assert client.get(f"/api/v1/runs/{run_id}/evidence").json()["purged_count"] == 1
    assert _purge()["evidence"] == 0  # nothing left to do


def test_expired_names_are_hidden_even_before_the_purge_runs(client):
    run_id = _example_run(client)
    _expire(run_id)
    assert client.get(f"/api/v1/runs/{run_id}/report").json()["businesses"]["sample"] is None
    evidence = client.get(f"/api/v1/runs/{run_id}/evidence").json()
    assert all(item["expires_at"] is None for item in evidence["items"])
    assert evidence["purged_count"] == 1


def test_purge_leaves_current_data_alone(client):
    run_id = _example_run(client)
    assert not any(_purge().values())
    assert client.get(f"/api/v1/runs/{run_id}/report").json()["businesses"]["sample"]


# --- backups -----------------------------------------------------------------------------


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_dir", tmp_path)
    return tmp_path


def test_one_backup_a_day_and_only_the_newest_kept(monkeypatch, folder):
    monkeypatch.setattr(backup, "_postgres", lambda *command, read=None: b"dump")
    monkeypatch.setattr(backup, "KEEP", 2)
    for day in (1, 2, 3):
        assert backup.make_backup_if_due(date(2026, 12, day)) is not None
    assert backup.make_backup_if_due(date(2026, 12, 3)) is None
    assert [p.name for p in backup.backups()] == [
        "dvantora-2026-12-02.dump",
        "dvantora-2026-12-03.dump",
    ]


def test_an_unreadable_backup_never_looks_finished(monkeypatch, folder):
    def postgres(*command, read=None):
        if command[0] == "pg_restore":
            raise RuntimeError("damaged")
        return b"half a file"

    monkeypatch.setattr(backup, "_postgres", postgres)
    with pytest.raises(RuntimeError):
        backup.make_backup_if_due(date(2026, 12, 1))
    assert backup.backups() == []
    assert backup.newest_backup_age_hours() is None


def test_home_page_warns_when_backups_stop(client, monkeypatch, folder):
    monkeypatch.setattr(settings, "collector_mode", "live")
    assert "There is no backup yet." in client.get("/app").text
    file = folder / "dvantora-2026-12-01.dump"
    file.write_bytes(b"dump")
    assert "Last backup: just now." in client.get("/app").text
    old = file.stat().st_mtime - 5 * 24 * 3600
    os.utime(file, (old, old))
    assert "The last backup was 5 days ago." in client.get("/app").text


def test_restore_needs_a_clear_yes(monkeypatch):
    monkeypatch.setattr(backup, "restore", lambda path: pytest.fail("restored"))
    assert backup.main(["restore", "some.dump"]) == 2
