-- 004_scale_and_camp_assessment.sql (Owner: Member B)
-- Non-destructive Phase 2 migration:
--  - Adds opening_checklist_json, damage_assessment_json, and damage_override to disaster_camps
--  - Adds composite indexes for state-scale filtering on queues, donations, allocations, and transfers

ALTER TABLE disaster_camps
  ADD COLUMN IF NOT EXISTS opening_checklist_json JSONB;

ALTER TABLE disaster_camps
  ADD COLUMN IF NOT EXISTS damage_assessment_json JSONB;

ALTER TABLE disaster_camps
  ADD COLUMN IF NOT EXISTS damage_override BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_unlisted_requests_disaster_status
  ON unlisted_item_requests(disaster_id, status);

CREATE INDEX IF NOT EXISTS idx_donations_disaster_status
  ON donations(disaster_id, status);

CREATE INDEX IF NOT EXISTS idx_allocations_run_camp
  ON allocations(run_id, camp_id);

CREATE INDEX IF NOT EXISTS idx_hub_transfers_disaster_status
  ON hub_transfers(disaster_id, status);
