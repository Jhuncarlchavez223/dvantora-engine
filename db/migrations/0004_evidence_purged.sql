-- 0004_evidence_purged.sql — implements 02-data-model.md §6
-- How many of a run's evidence rows were deleted because their source's terms require it,
-- so the API can still say so once they are gone. Safe to re-run.

ALTER TABLE research_runs ADD COLUMN IF NOT EXISTS evidence_purged int NOT NULL DEFAULT 0;
