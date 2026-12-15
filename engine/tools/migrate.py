"""Bring the database up to date: python -m engine.tools.migrate. Safe to re-run."""

from __future__ import annotations

from engine import db

if __name__ == "__main__":
    with db.connection() as conn:
        db.apply_schema(conn)
    db.close_pool()
    print("database is up to date")
