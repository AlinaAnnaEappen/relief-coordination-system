-- 002_authentic_kerala_camps.sql (Owner: Member C / Member A)
-- Non-destructive migration adding official Monsoon-Camp-Details metadata columns
-- and clearing the old synthetic Phase 1 camp_daily_updates backfill before syncing
-- authentic baseline camp data from seed/seed_camps.csv.

ALTER TABLE camps ADD COLUMN IF NOT EXISTS lsg               TEXT;
ALTER TABLE camps ADD COLUMN IF NOT EXISTS village           TEXT;
ALTER TABLE camps ADD COLUMN IF NOT EXISTS camp_type         TEXT;
ALTER TABLE camps ADD COLUMN IF NOT EXISTS disabled_friendly BOOLEAN;

-- Remove system-backfilled fake Phase 1 snapshots (updated_by IS NULL)
-- Real officer updates and demo runs will populate camp_daily_updates cleanly.
DELETE FROM camp_daily_updates WHERE updated_by IS NULL;
