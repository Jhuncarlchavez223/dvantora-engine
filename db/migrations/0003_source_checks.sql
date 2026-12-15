-- 0003_source_checks.sql — implements 02-data-model.md §3.14
-- The result of each daily check that a live source still answers. Safe to re-run.

CREATE TABLE IF NOT EXISTS source_checks (
  id         bigserial PRIMARY KEY,
  source     text NOT NULL,
  ok         boolean NOT NULL,
  reason     text,
  checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS source_checks_latest_idx
  ON source_checks (source, checked_at DESC);
