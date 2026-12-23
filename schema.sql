-- schema.sql  (Owner: A)
-- WARNING: Running this file DELETES and re-creates everything.
-- NEVER run schema.sql on a database that already has data; use migrations/run_migration.py instead.
CREATE EXTENSION IF NOT EXISTS postgis;

DROP TABLE IF EXISTS schema_migrations, stock_movements, stock_batches, allocations,
  allocation_runs, priority_scores, priority_runs, donation_items, donations,
  hub_transfers, camp_hub_blocks, unlisted_item_requests, otp_tokens,
  camp_hub_assignments, camp_officer_assignments, hub_coordinator_assignments,
  stock, request_items, requests, camp_daily_updates, disaster_camps,
  disaster_hubs, offices, disasters, items, item_groups,
  users, hubs, camps, districts CASCADE;

CREATE TABLE districts (
  district_id SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE
);

CREATE TABLE item_groups (
  group_code TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('core', 'extended'))
);

CREATE TABLE disasters (
  disaster_id   SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  disaster_type TEXT NOT NULL DEFAULT 'flood',
  status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
  started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  ended_at      TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_disasters_single_active
  ON disasters ((TRUE))
  WHERE status = 'active';

-- Permanent master shelter catalog (6,377 identified Kerala shelters)
CREATE TABLE camps (
  camp_id            SERIAL PRIMARY KEY,
  name               TEXT NOT NULL,
  district_id        INT NOT NULL REFERENCES districts(district_id),
  lsg                TEXT,
  village            TEXT,
  camp_type          TEXT,
  disabled_friendly  BOOLEAN,
  address            TEXT,
  latitude           NUMERIC(9,6) NOT NULL,
  longitude          NUMERIC(9,6) NOT NULL,
  capacity           INT CHECK (capacity >= 0),
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Per-disaster shelter activations and operational snapshots (intentional denormalization of daily snapshot)
CREATE TABLE disaster_camps (
  disaster_id        INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id            INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  status             TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  occupancy          INT NOT NULL DEFAULT 0 CHECK (occupancy >= 0),
  children_count     INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count      INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count     INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count     INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level            INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty       INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  opening_checklist_json  JSONB,
  damage_assessment_json  JSONB,
  damage_override         BOOLEAN NOT NULL DEFAULT FALSE,
  last_supply_at          TIMESTAMPTZ,
  inactive_flagged   BOOLEAN NOT NULL DEFAULT FALSE,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (disaster_id, camp_id)
);

-- Permanent government offices eligible to be activated as hubs
CREATE TABLE offices (
  office_id    SERIAL PRIMARY KEY,
  name         TEXT NOT NULL,
  office_type  TEXT NOT NULL DEFAULT 'Government Office',
  district_id  INT NOT NULL REFERENCES districts(district_id),
  address      TEXT,
  latitude     NUMERIC(9,6) NOT NULL,
  longitude    NUMERIC(9,6) NOT NULL,
  active       BOOLEAN NOT NULL DEFAULT TRUE,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Per-disaster hub activations
CREATE TABLE disaster_hubs (
  hub_id       SERIAL PRIMARY KEY,
  disaster_id  INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  office_id    INT NOT NULL REFERENCES offices(office_id),
  status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
  activated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  closed_at    TIMESTAMPTZ,
  UNIQUE (disaster_id, office_id)
);

-- Users hold identity and role only; camp/hub assignments are temporary per disaster
CREATE TABLE users (
  user_id        SERIAL PRIMARY KEY,
  username       TEXT NOT NULL UNIQUE,
  full_name      TEXT NOT NULL,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('admin','camp_officer','hub_coordinator','donor')),
  district_id    INT REFERENCES districts(district_id),
  active         BOOLEAN NOT NULL DEFAULT TRUE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE camp_hub_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id       INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_active_camp_hub
  ON camp_hub_assignments(disaster_id, camp_id)
  WHERE assigned_to IS NULL;

CREATE TABLE camp_officer_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  camp_id       INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_active_officer_assignment
  ON camp_officer_assignments(disaster_id, user_id)
  WHERE assigned_to IS NULL;

CREATE TABLE hub_coordinator_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_active_hub_coord_assignment
  ON hub_coordinator_assignments(disaster_id, user_id)
  WHERE assigned_to IS NULL;

CREATE TABLE camp_daily_updates (
  update_id          SERIAL PRIMARY KEY,
  disaster_id        INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id            INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  update_date        DATE NOT NULL DEFAULT CURRENT_DATE,
  occupancy          INT NOT NULL CHECK (occupancy >= 0),
  children_count     INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count      INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count     INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count     INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level       INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty  INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  updated_by         INT REFERENCES users(user_id),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (disaster_id, camp_id, update_date)
);

CREATE TABLE items (
  item_id            SERIAL PRIMARY KEY,
  item_code          TEXT NOT NULL UNIQUE,
  name               TEXT NOT NULL,
  group_code         TEXT NOT NULL REFERENCES item_groups(group_code),
  unit               TEXT NOT NULL,
  item_type          TEXT NOT NULL CHECK (item_type IN ('Consumable','Durable','Infrastructure','Service')),
  perishable         TEXT NOT NULL DEFAULT 'No' CHECK (perishable IN ('No','Yes','Semi')),
  requires_approval  TEXT NOT NULL DEFAULT 'No' CHECK (requires_approval IN ('No','Yes')),
  emergency_eligible BOOLEAN NOT NULL DEFAULT FALSE,
  notes              TEXT,
  active             BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE requests (
  request_id                  SERIAL PRIMARY KEY,
  disaster_id                 INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id                     INT NOT NULL REFERENCES camps(camp_id),
  submitted_by                INT NOT NULL REFERENCES users(user_id),
  status                      TEXT NOT NULL DEFAULT 'pending'
                              CHECK (status IN ('pending','partially_allocated','fulfilled','cancelled')),
  escalated                   BOOLEAN NOT NULL DEFAULT FALSE,
  emergency_override_approved BOOLEAN NOT NULL DEFAULT FALSE,
  is_draft                    BOOLEAN NOT NULL DEFAULT FALSE,
  auto_generated              BOOLEAN NOT NULL DEFAULT FALSE,
  draft_date                  DATE,
  inactive_flagged            BOOLEAN NOT NULL DEFAULT FALSE,
  is_anomaly                  BOOLEAN NOT NULL DEFAULT FALSE,
  anomaly_reason              TEXT,
  comment                     TEXT,
  created_at                  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE request_items (
  request_item_id  SERIAL PRIMARY KEY,
  request_id       INT NOT NULL REFERENCES requests(request_id) ON DELETE CASCADE,
  item_id          INT NOT NULL REFERENCES items(item_id),
  qty_requested    INT NOT NULL CHECK (qty_requested > 0),
  -- Intentional denormalization: updated atomically with allocations/direct receipts inside one transaction.
  qty_allocated    INT NOT NULL DEFAULT 0 CHECK (qty_allocated >= 0),
  approval_status  TEXT NOT NULL DEFAULT 'approved'
                   CHECK (approval_status IN ('approved', 'pending_approval', 'rejected')),
  UNIQUE (request_id, item_id)
);

CREATE TABLE unlisted_item_requests (
  unlisted_id  SERIAL PRIMARY KEY,
  disaster_id  INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id      INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  requested_by INT NOT NULL REFERENCES users(user_id),
  item_name    TEXT NOT NULL,
  unit         TEXT NOT NULL,
  qty          INT NOT NULL CHECK (qty > 0),
  reason       TEXT,
  status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
  reviewed_by  INT REFERENCES users(user_id),
  reviewed_at  TIMESTAMPTZ,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE otp_tokens (
  otp_id       SERIAL PRIMARY KEY,
  user_id      INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  purpose      TEXT NOT NULL CHECK (purpose IN ('invite', 'donor_register', 'login')),
  target_email TEXT,
  otp_hash     TEXT NOT NULL,
  expires_at   TIMESTAMPTZ NOT NULL,
  attempts     INT NOT NULL DEFAULT 0,
  consumed_at  TIMESTAMPTZ,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE camp_hub_blocks (
  block_id    SERIAL PRIMARY KEY,
  disaster_id INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id     INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  hub_id      INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  reason      TEXT,
  blocked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  cleared_at  TIMESTAMPTZ
);

CREATE UNIQUE INDEX uq_active_camp_hub_block
  ON camp_hub_blocks(disaster_id, camp_id, hub_id)
  WHERE cleared_at IS NULL;

CREATE TABLE hub_transfers (
  transfer_id   SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  from_hub_id   INT NOT NULL REFERENCES disaster_hubs(hub_id),
  to_hub_id     INT NOT NULL REFERENCES disaster_hubs(hub_id),
  item_id       INT NOT NULL REFERENCES items(item_id),
  qty           INT NOT NULL CHECK (qty > 0),
  status        TEXT NOT NULL DEFAULT 'suggested'
                CHECK (status IN ('suggested', 'approved', 'dispatched', 'completed', 'cancelled')),
  reason        TEXT,
  suggested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  approved_by   INT REFERENCES users(user_id),
  approved_at   TIMESTAMPTZ,
  dispatched_by INT REFERENCES users(user_id),
  dispatched_at TIMESTAMPTZ,
  completed_by  INT REFERENCES users(user_id),
  completed_at  TIMESTAMPTZ,
  CHECK (from_hub_id <> to_hub_id)
);

CREATE TABLE stock (
  hub_id         INT NOT NULL REFERENCES disaster_hubs(hub_id),
  item_id        INT NOT NULL REFERENCES items(item_id),
  -- Intentional denormalization: materialized balance locked via FOR UPDATE and updated
  -- atomically with stock_movements inside one transaction.
  qty_available  INT NOT NULL DEFAULT 0 CHECK (qty_available >= 0),
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (hub_id, item_id)
);

CREATE TABLE donations (
  donation_id       SERIAL PRIMARY KEY,
  disaster_id       INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  donor_id          INT NOT NULL REFERENCES users(user_id),
  destination_type  TEXT NOT NULL DEFAULT 'hub' CHECK (destination_type IN ('camp', 'hub')),
  status            TEXT NOT NULL DEFAULT 'pledged'
                    CHECK (status IN ('pledged', 'offered', 'hub_assigned', 'received', 'expired', 'rejected', 'cancelled')),
  assigned_hub_id   INT REFERENCES disaster_hubs(hub_id),
  assigned_camp_id  INT REFERENCES camps(camp_id),
  expires_at        TIMESTAMPTZ,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  received_at       TIMESTAMPTZ,
  received_by       INT REFERENCES users(user_id),
  CONSTRAINT chk_donations_destination CHECK (
    (destination_type = 'hub'  AND assigned_camp_id IS NULL) OR
    (destination_type = 'camp' AND assigned_camp_id IS NOT NULL AND assigned_hub_id IS NULL)
  )
);

CREATE TABLE donation_items (
  donation_item_id  SERIAL PRIMARY KEY,
  donation_id       INT NOT NULL REFERENCES donations(donation_id) ON DELETE CASCADE,
  item_id           INT NOT NULL REFERENCES items(item_id),
  request_item_id   INT REFERENCES request_items(request_item_id),
  qty               INT NOT NULL CHECK (qty > 0),
  expiry_date       DATE
);

CREATE TABLE stock_batches (
  batch_id      SERIAL PRIMARY KEY,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  item_id       INT NOT NULL REFERENCES items(item_id),
  donation_id   INT REFERENCES donations(donation_id),
  qty_remaining INT NOT NULL CHECK (qty_remaining >= 0),
  expiry_date   DATE,
  received_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE hub_transfer_batches (
  transfer_batch_id SERIAL PRIMARY KEY,
  transfer_id       INT NOT NULL REFERENCES hub_transfers(transfer_id),
  batch_id          INT NOT NULL REFERENCES stock_batches(batch_id),
  donation_id       INT REFERENCES donations(donation_id),
  expiry_date       DATE,
  qty               INT NOT NULL CHECK (qty > 0),
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (transfer_id, batch_id)
);

CREATE TABLE priority_runs (
  run_id        SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  run_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  run_by        INT REFERENCES users(user_id),
  weights_json  JSONB NOT NULL
);

CREATE TABLE priority_scores (
  score_id   SERIAL PRIMARY KEY,
  run_id     INT NOT NULL REFERENCES priority_runs(run_id) ON DELETE CASCADE,
  camp_id    INT NOT NULL REFERENCES camps(camp_id),
  score      NUMERIC(6,2) NOT NULL,
  rank       INT NOT NULL,
  breakdown  JSONB NOT NULL
);

CREATE TABLE allocation_runs (
  run_id           SERIAL PRIMARY KEY,
  disaster_id      INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  priority_run_id  INT REFERENCES priority_runs(run_id),
  run_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  run_by           INT REFERENCES users(user_id),
  note             TEXT
);

CREATE TABLE allocations (
  allocation_id    SERIAL PRIMARY KEY,
  run_id           INT NOT NULL REFERENCES allocation_runs(run_id) ON DELETE CASCADE,
  camp_id          INT NOT NULL REFERENCES camps(camp_id),
  hub_id           INT NOT NULL REFERENCES disaster_hubs(hub_id),
  item_id          INT NOT NULL REFERENCES items(item_id),
  request_item_id  INT REFERENCES request_items(request_item_id),
  qty              INT NOT NULL CHECK (qty > 0),
  status           TEXT NOT NULL DEFAULT 'planned'
                   CHECK (status IN ('planned','dispatched','delivered','cancelled')),
  qr_token         TEXT,
  delivered_at     TIMESTAMPTZ,
  delivered_by     INT REFERENCES users(user_id),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE allocation_batches (
  allocation_batch_id SERIAL PRIMARY KEY,
  allocation_id       INT NOT NULL REFERENCES allocations(allocation_id) ON DELETE CASCADE,
  batch_id            INT NOT NULL REFERENCES stock_batches(batch_id),
  donation_id         INT REFERENCES donations(donation_id),
  expiry_date         DATE,
  qty                 INT NOT NULL CHECK (qty > 0),
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (allocation_id, batch_id)
);

CREATE TABLE stock_movements (
  movement_id    SERIAL PRIMARY KEY,
  hub_id         INT NOT NULL REFERENCES disaster_hubs(hub_id),
  item_id        INT NOT NULL REFERENCES items(item_id),
  change_qty     INT NOT NULL,
  reason         TEXT NOT NULL CHECK (reason IN (
    'donation_received','allocation','manual_adjustment',
    'transfer_reserve','transfer_in','transfer_cancel_refund','allocation_cancel_refund'
  )),
  donation_id    INT REFERENCES donations(donation_id),
  allocation_id  INT REFERENCES allocations(allocation_id),
  transfer_id    INT REFERENCES hub_transfers(transfer_id),
  created_by     INT REFERENCES users(user_id),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT chk_stock_movements_ref CHECK (
    (reason = 'donation_received'        AND donation_id IS NOT NULL AND allocation_id IS NULL     AND transfer_id IS NULL) OR
    (reason = 'allocation'               AND allocation_id IS NOT NULL AND donation_id IS NULL     AND transfer_id IS NULL) OR
    (reason = 'allocation_cancel_refund' AND allocation_id IS NOT NULL AND donation_id IS NULL     AND transfer_id IS NULL) OR
    (reason = 'transfer_reserve'         AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
    (reason = 'transfer_in'              AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
    (reason = 'transfer_cancel_refund'   AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
    (reason = 'manual_adjustment'        AND donation_id IS NULL       AND allocation_id IS NULL     AND transfer_id IS NULL)
  )
);

CREATE INDEX idx_camps_district          ON camps(district_id);
CREATE INDEX idx_offices_district        ON offices(district_id);
CREATE INDEX idx_disaster_camps_status   ON disaster_camps(disaster_id, status);
CREATE INDEX idx_camp_daily_updates_date ON camp_daily_updates(disaster_id, camp_id, update_date DESC);
CREATE INDEX idx_requests_camp           ON requests(disaster_id, camp_id, status);
CREATE INDEX idx_alloc_camp              ON allocations(camp_id);
CREATE INDEX idx_alloc_hub               ON allocations(hub_id);
CREATE INDEX idx_scores_run                      ON priority_scores(run_id, rank);
CREATE INDEX idx_stock_batches_fefo              ON stock_batches(hub_id, item_id, expiry_date ASC NULLS LAST);
CREATE INDEX idx_unlisted_requests_disaster_status ON unlisted_item_requests(disaster_id, status);
CREATE INDEX idx_donations_disaster_status       ON donations(disaster_id, status);
CREATE INDEX idx_allocations_run_camp            ON allocations(run_id, camp_id);
CREATE INDEX idx_hub_transfers_disaster_status   ON hub_transfers(disaster_id, status);
CREATE INDEX idx_hub_transfer_batches_transfer_id ON hub_transfer_batches(transfer_id);
CREATE INDEX idx_allocation_batches_allocation_id ON allocation_batches(allocation_id);
