-- schema.sql  (Owner: A)
-- WARNING: Running this file DELETES and re-creates everything.
-- NEVER run schema.sql on a database that already has data; use migrations/run_migration.py instead.
CREATE EXTENSION IF NOT EXISTS postgis;

DROP TABLE IF EXISTS schema_migrations, stock_movements, allocations, allocation_runs,
  priority_scores, priority_runs, donation_items, donations, stock,
  request_items, requests, camp_daily_updates, items, item_groups,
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
  -- Intentional denormalization: latest snapshot kept here for fast SAW priority scans;
  -- full history is stored in camp_daily_updates and updated in the same transaction.
  occupancy          INT NOT NULL DEFAULT 0 CHECK (occupancy >= 0),
  children_count     INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count      INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count     INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count     INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level       INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty  INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
  -- Intentional denormalization: updated in the same transaction as allocation dispatch.
  last_supply_at     TIMESTAMPTZ,
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE camp_daily_updates (
  update_id          SERIAL PRIMARY KEY,
  camp_id            INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  update_date        DATE NOT NULL DEFAULT CURRENT_DATE,
  occupancy          INT NOT NULL CHECK (occupancy >= 0),
  children_count     INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count      INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count     INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count     INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level       INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty  INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  updated_by         INT,
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (camp_id, update_date)
);

CREATE TABLE hubs (
  hub_id       SERIAL PRIMARY KEY,
  name         TEXT NOT NULL,
  district_id  INT NOT NULL REFERENCES districts(district_id),
  address      TEXT,
  latitude     NUMERIC(9,6) NOT NULL,
  longitude    NUMERIC(9,6) NOT NULL,
  active       BOOLEAN NOT NULL DEFAULT TRUE,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
  user_id        SERIAL PRIMARY KEY,
  username       TEXT NOT NULL UNIQUE,
  full_name      TEXT NOT NULL,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('admin','camp_officer','hub_coordinator','donor')),
  camp_id        INT REFERENCES camps(camp_id),
  hub_id         INT REFERENCES hubs(hub_id),
  district_id    INT REFERENCES districts(district_id), -- used for donors (their district)
  active         BOOLEAN NOT NULL DEFAULT TRUE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE camp_daily_updates
  ADD CONSTRAINT fk_camp_daily_updates_user
  FOREIGN KEY (updated_by) REFERENCES users(user_id);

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
  request_id    SERIAL PRIMARY KEY,
  camp_id       INT NOT NULL REFERENCES camps(camp_id),
  submitted_by  INT NOT NULL REFERENCES users(user_id),
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','partially_allocated','fulfilled','cancelled')),
  escalated     BOOLEAN NOT NULL DEFAULT FALSE,
  comment       TEXT,                  -- plain text, NOT scored
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE request_items (
  request_item_id  SERIAL PRIMARY KEY,
  request_id       INT NOT NULL REFERENCES requests(request_id) ON DELETE CASCADE,
  item_id          INT NOT NULL REFERENCES items(item_id),
  qty_requested    INT NOT NULL CHECK (qty_requested > 0),
  -- Intentional denormalization: updated atomically with allocations inside one transaction.
  qty_allocated    INT NOT NULL DEFAULT 0 CHECK (qty_allocated >= 0),
  UNIQUE (request_id, item_id)
);

CREATE TABLE stock (
  hub_id         INT NOT NULL REFERENCES hubs(hub_id),
  item_id        INT NOT NULL REFERENCES items(item_id),
  -- Intentional denormalization: materialized balance locked via FOR UPDATE and updated
  -- atomically with stock_movements inside one transaction.
  qty_available  INT NOT NULL DEFAULT 0 CHECK (qty_available >= 0),
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (hub_id, item_id)
);

CREATE TABLE donations (
  donation_id      SERIAL PRIMARY KEY,
  donor_id         INT NOT NULL REFERENCES users(user_id),
  status           TEXT NOT NULL DEFAULT 'offered'
                   CHECK (status IN ('offered','hub_assigned','received','rejected')),
  assigned_hub_id  INT REFERENCES hubs(hub_id),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  received_at      TIMESTAMPTZ
);

CREATE TABLE donation_items (
  donation_item_id  SERIAL PRIMARY KEY,
  donation_id       INT NOT NULL REFERENCES donations(donation_id) ON DELETE CASCADE,
  item_id           INT NOT NULL REFERENCES items(item_id),
  qty               INT NOT NULL CHECK (qty > 0)
);

CREATE TABLE priority_runs (
  run_id        SERIAL PRIMARY KEY,
  run_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  run_by        INT REFERENCES users(user_id),
  weights_json  JSONB NOT NULL          -- the exact weights used (so results can be explained later)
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
  priority_run_id  INT REFERENCES priority_runs(run_id),
  run_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  run_by           INT REFERENCES users(user_id),
  note             TEXT
);

CREATE TABLE allocations (
  allocation_id    SERIAL PRIMARY KEY,
  run_id           INT NOT NULL REFERENCES allocation_runs(run_id) ON DELETE CASCADE,
  -- Intentional denormalization: camp_id & item_id allow non-request dispatches
  -- (request_item_id IS NULL) and fast camp consignment queries via idx_alloc_camp.
  camp_id          INT NOT NULL REFERENCES camps(camp_id),
  hub_id           INT NOT NULL REFERENCES hubs(hub_id),
  item_id          INT NOT NULL REFERENCES items(item_id),
  request_item_id  INT REFERENCES request_items(request_item_id),
  qty              INT NOT NULL CHECK (qty > 0),
  status           TEXT NOT NULL DEFAULT 'planned'
                   CHECK (status IN ('planned','dispatched','delivered','cancelled')),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE stock_movements (
  movement_id    SERIAL PRIMARY KEY,
  hub_id         INT NOT NULL REFERENCES hubs(hub_id),
  item_id        INT NOT NULL REFERENCES items(item_id),
  change_qty     INT NOT NULL,            -- + adds stock, - removes stock
  reason         TEXT NOT NULL CHECK (reason IN ('donation_received','allocation','manual_adjustment')),
  donation_id    INT REFERENCES donations(donation_id),
  allocation_id  INT REFERENCES allocations(allocation_id),
  created_by     INT REFERENCES users(user_id),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (
    (reason = 'donation_received' AND donation_id IS NOT NULL AND allocation_id IS NULL) OR
    (reason = 'allocation' AND allocation_id IS NOT NULL AND donation_id IS NULL) OR
    (reason = 'manual_adjustment' AND donation_id IS NULL AND allocation_id IS NULL)
  )
);

CREATE INDEX idx_camps_district          ON camps(district_id);
CREATE INDEX idx_hubs_district           ON hubs(district_id);
CREATE INDEX idx_camp_daily_updates_date ON camp_daily_updates(camp_id, update_date DESC);
CREATE INDEX idx_requests_camp           ON requests(camp_id, status);
CREATE INDEX idx_alloc_camp              ON allocations(camp_id);
CREATE INDEX idx_alloc_hub               ON allocations(hub_id);
CREATE INDEX idx_scores_run              ON priority_scores(run_id, rank);
