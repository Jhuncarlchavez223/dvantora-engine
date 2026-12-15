-- 0002_context_evidence.sql — implements 02-data-model.md §3.8
-- Evidence that is shown in a report but supports no signal, such as the ad budget
-- forecast (04 §9), is stored with signal NULL. Safe to re-run.

ALTER TABLE evidence ALTER COLUMN signal DROP NOT NULL;
