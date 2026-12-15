"""Back up the local database, prove a backup works, or go back to one.

    python -m engine.tools.backup                  make today's backup, if there isn't one
    python -m engine.tools.backup check            restore the newest into a spare database
    python -m engine.tools.backup restore FILE --yes   replace the database with FILE

`start-dvantora.ps1` and the worker make one a day. Uses the PostgreSQL tools inside the
Docker container, so nothing else needs installing.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time
from datetime import date, datetime

from psycopg.conninfo import conninfo_to_dict

from engine.config import settings

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DAILY = "dvantora-????-??-??.dump"
KEEP = 30
SPARE_DATABASE = "dvantora_restore_check"
TABLES = ("research_runs", "evidence", "signals", "scores", "reports")


def _database() -> str:
    return str(conninfo_to_dict(settings.database_url)["dbname"])


def _postgres(*command: str, read: pathlib.Path | None = None) -> bytes:
    """Run a PostgreSQL tool in the container. Raises with its message if it fails."""
    with open(read or os.devnull, "rb") as source:
        done = subprocess.run(
            ["docker", "compose", "exec", "-T", "postgres", *command],
            cwd=ROOT,
            stdin=source,
            capture_output=True,
            timeout=600,
        )
    if done.returncode != 0:
        raise RuntimeError(f"{command[0]} failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def make_backup(path: pathlib.Path) -> pathlib.Path:
    """Write a backup. It only gets its final name once it has been read back."""
    path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = path.with_suffix(".partial")
    unfinished.write_bytes(_postgres("pg_dump", "-U", "postgres", "-Fc", _database()))
    _postgres("pg_restore", "--list", read=unfinished)
    unfinished.replace(path)
    return path


def backups() -> list[pathlib.Path]:
    """Daily backups, oldest first."""
    return sorted(settings.backup_dir.glob(DAILY))


def newest_backup_age_hours() -> float | None:
    found = backups()
    return (time.time() - found[-1].stat().st_mtime) / 3600.0 if found else None


def make_backup_if_due(today: date | None = None) -> pathlib.Path | None:
    """One backup a day, keeping the newest 30. None when today's exists already."""
    path = settings.backup_dir / f"dvantora-{today or date.today():%Y-%m-%d}.dump"
    if path.exists():
        return None
    make_backup(path)
    for old in backups()[:-KEEP]:
        old.unlink()
    return path


def _count_rows(database: str) -> dict[str, int]:
    query = " UNION ALL ".join(f"SELECT '{t}', count(*) FROM {t}" for t in TABLES)
    lines = _postgres("psql", "-U", "postgres", "-d", database, "-Atc", query).decode().split()
    return {name: int(count) for name, count in (line.split("|") for line in lines)}


def check(path: pathlib.Path) -> dict[str, int]:
    """Restore into a spare database and count what came back. The real one isn't touched."""
    _postgres("dropdb", "-U", "postgres", "--if-exists", SPARE_DATABASE)
    _postgres("createdb", "-U", "postgres", SPARE_DATABASE)
    try:
        _postgres(
            "pg_restore", "-U", "postgres", "-d", SPARE_DATABASE, "--exit-on-error", read=path
        )
        return _count_rows(SPARE_DATABASE)
    finally:
        _postgres("dropdb", "-U", "postgres", SPARE_DATABASE)


def restore(path: pathlib.Path) -> pathlib.Path:
    """Replace the database with a backup. Returns a backup of what it replaced."""
    check(path)  # never start replacing with a file that can't be restored
    before = make_backup(
        settings.backup_dir / f"before-restore-{datetime.now():%Y-%m-%d-%H%M%S}.dump"
    )
    _postgres(
        "pg_restore", "-U", "postgres", "-d", _database(),
        "--clean", "--if-exists", "--single-transaction", read=path,
    )  # fmt: skip
    return before


def main(arguments: list[str]) -> int:
    if not arguments:
        made = make_backup_if_due()
        print(f"Backed up to {made}" if made else "Today's backup already exists.")
        return 0
    if arguments == ["check"]:
        if not backups():
            print("There is no backup yet.")
            return 1
        newest = backups()[-1]
        print(f"{newest.name} restores correctly: {check(newest)}")
        return 0
    if len(arguments) == 3 and arguments[0] == "restore" and arguments[2] == "--yes":
        before = restore(pathlib.Path(arguments[1]))
        print(f"Restored. The database as it was is saved in {before}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
