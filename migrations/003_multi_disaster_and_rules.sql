-- 003_multi_disaster_and_rules.sql (Owner: Member A)
-- Non-destructive Phase 2 foundation migration:
--  - Adds disasters & per-disaster operational camps (disaster_camps) while keeping 6,377 master camps
--  - Adds permanent government offices (offices) & per-disaster hub activations (disaster_hubs)
--  - Adds temporary per-disaster assignment history tables & drops permanent users.camp_id / users.hub_id
--  - Adds donations camp/hub targeting, expiry, perishables & stock_batches
--  - Adds hub_transfers, camp_hub_blocks, unlisted_item_requests, otp_tokens, and stock_movements audit links

-- 1. Disasters master table
CREATE TABLE IF NOT EXISTS disasters (
  disaster_id   SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  disaster_type TEXT NOT NULL DEFAULT 'flood',
  status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'closed')),
  started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  ended_at      TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_disasters_single_active
  ON disasters ((TRUE))
  WHERE status = 'active';

INSERT INTO disasters (disaster_id, name, disaster_type, status)
VALUES (1, 'Kerala Flood Relief 2026', 'flood', 'active')
ON CONFLICT (disaster_id) DO NOTHING;

SELECT setval(
  pg_get_serial_sequence('disasters', 'disaster_id'),
  COALESCE((SELECT MAX(disaster_id) FROM disasters), 1)
);


-- 2. Operational shelters per disaster (disaster_camps)
CREATE TABLE IF NOT EXISTS disaster_camps (
  disaster_id       INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id           INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  status            TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  occupancy         INT NOT NULL DEFAULT 0 CHECK (occupancy >= 0),
  children_count    INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count     INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count    INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count    INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level      INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  last_supply_at    TIMESTAMPTZ,
  inactive_flagged  BOOLEAN NOT NULL DEFAULT FALSE,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (disaster_id, camp_id)
);

CREATE INDEX IF NOT EXISTS idx_disaster_camps_status
  ON disaster_camps(disaster_id, status);

DO $$
BEGIN
  -- Migrate existing active operational rows from legacy camps columns (if still present)
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'camps' AND column_name = 'occupancy') THEN
    INSERT INTO disaster_camps (
      disaster_id, camp_id, status, occupancy, children_count, elderly_count,
      pregnant_count, disabled_count, damage_level, access_difficulty,
      last_supply_at, created_at, updated_at
    )
    SELECT DISTINCT
      1,
      c.camp_id,
      CASE WHEN c.status = 'closed' THEN 'closed' ELSE 'open' END,
      COALESCE(c.occupancy, 0),
      COALESCE(c.children_count, 0),
      COALESCE(c.elderly_count, 0),
      COALESCE(c.pregnant_count, 0),
      COALESCE(c.disabled_count, 0),
      COALESCE(c.damage_level, 1),
      COALESCE(c.access_difficulty, 1),
      c.last_supply_at,
      COALESCE(c.created_at, now()),
      COALESCE(c.updated_at, now())
    FROM camps c
    WHERE c.camp_id <= 6
       OR c.occupancy > 0
       OR c.camp_id IN (SELECT camp_id FROM requests)
       OR c.camp_id IN (SELECT camp_id FROM allocations)
       OR c.camp_id IN (SELECT camp_id FROM camp_daily_updates)
    ON CONFLICT (disaster_id, camp_id) DO NOTHING;

    ALTER TABLE camps
      DROP COLUMN IF EXISTS occupancy,
      DROP COLUMN IF EXISTS children_count,
      DROP COLUMN IF EXISTS elderly_count,
      DROP COLUMN IF EXISTS pregnant_count,
      DROP COLUMN IF EXISTS disabled_count,
      DROP COLUMN IF EXISTS damage_level,
      DROP COLUMN IF EXISTS access_difficulty,
      DROP COLUMN IF EXISTS status,
      DROP COLUMN IF EXISTS last_supply_at;
  END IF;
END $$;


-- 3. Permanent Government Offices (offices) & Per-Disaster Hubs (disaster_hubs)
CREATE TABLE IF NOT EXISTS offices (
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

CREATE INDEX IF NOT EXISTS idx_offices_district ON offices(district_id);

DO $$
BEGIN
  IF to_regclass('public.hubs') IS NOT NULL AND to_regclass('public.disaster_hubs') IS NULL THEN
    -- Copy legacy hubs into permanent offices preserving hub_id as office_id
    INSERT INTO offices (office_id, name, office_type, district_id, address, latitude, longitude, active, created_at)
    SELECT hub_id, name, 'Government Supply Depot', district_id, address, latitude, longitude, COALESCE(active, TRUE), created_at
    FROM hubs
    ON CONFLICT (office_id) DO NOTHING;

    PERFORM setval(
      pg_get_serial_sequence('offices', 'office_id'),
      COALESCE((SELECT MAX(office_id) FROM offices), 1)
    );

    -- Rename hubs -> disaster_hubs keeping hub_id 1..N intact for stock/allocations FKs
    ALTER TABLE hubs RENAME TO disaster_hubs;

    IF to_regclass('public.hubs_hub_id_seq') IS NOT NULL THEN
      ALTER SEQUENCE hubs_hub_id_seq RENAME TO disaster_hubs_hub_id_seq;
    END IF;
  END IF;
END $$;

ALTER TABLE disaster_hubs ADD COLUMN IF NOT EXISTS disaster_id  INT REFERENCES disasters(disaster_id) DEFAULT 1;
ALTER TABLE disaster_hubs ADD COLUMN IF NOT EXISTS office_id    INT REFERENCES offices(office_id);
ALTER TABLE disaster_hubs ADD COLUMN IF NOT EXISTS status       TEXT DEFAULT 'active';
ALTER TABLE disaster_hubs ADD COLUMN IF NOT EXISTS activated_at TIMESTAMPTZ DEFAULT now();
ALTER TABLE disaster_hubs ADD COLUMN IF NOT EXISTS closed_at    TIMESTAMPTZ;

DO $$
BEGIN
  -- Backfill disaster_id / office_id / status from legacy columns if present
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'disaster_hubs' AND column_name = 'active') THEN
    UPDATE disaster_hubs
    SET disaster_id  = COALESCE(disaster_id, 1),
        office_id    = COALESCE(office_id, hub_id),
        status       = CASE WHEN active THEN 'active' ELSE 'closed' END,
        activated_at = COALESCE(activated_at, created_at, now());
  ELSE
    UPDATE disaster_hubs
    SET disaster_id  = COALESCE(disaster_id, 1),
        office_id    = COALESCE(office_id, hub_id),
        status       = COALESCE(status, 'active'),
        activated_at = COALESCE(activated_at, now());
  END IF;

  ALTER TABLE disaster_hubs ALTER COLUMN disaster_id SET NOT NULL;
  ALTER TABLE disaster_hubs ALTER COLUMN office_id SET NOT NULL;
  ALTER TABLE disaster_hubs ALTER COLUMN status SET NOT NULL;
  ALTER TABLE disaster_hubs ALTER COLUMN activated_at SET NOT NULL;

  ALTER TABLE disaster_hubs
    DROP COLUMN IF EXISTS name,
    DROP COLUMN IF EXISTS district_id,
    DROP COLUMN IF EXISTS address,
    DROP COLUMN IF EXISTS latitude,
    DROP COLUMN IF EXISTS longitude,
    DROP COLUMN IF EXISTS active,
    DROP COLUMN IF EXISTS created_at;

  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_disaster_hubs_status') THEN
    ALTER TABLE disaster_hubs
      ADD CONSTRAINT chk_disaster_hubs_status CHECK (status IN ('active', 'closed'));
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_disaster_hubs_office') THEN
    ALTER TABLE disaster_hubs
      ADD CONSTRAINT uq_disaster_hubs_office UNIQUE (disaster_id, office_id);
  END IF;
END $$;


-- 4. Temporary Per-Disaster Assignments (removing users.camp_id & users.hub_id)
CREATE TABLE IF NOT EXISTS camp_hub_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id       INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_camp_hub
  ON camp_hub_assignments(disaster_id, camp_id)
  WHERE assigned_to IS NULL;

CREATE TABLE IF NOT EXISTS camp_officer_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  camp_id       INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_officer_assignment
  ON camp_officer_assignments(disaster_id, user_id)
  WHERE assigned_to IS NULL;

CREATE TABLE IF NOT EXISTS hub_coordinator_assignments (
  assignment_id SERIAL PRIMARY KEY,
  disaster_id   INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  assigned_from TIMESTAMPTZ NOT NULL DEFAULT now(),
  assigned_to   TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_hub_coord_assignment
  ON hub_coordinator_assignments(disaster_id, user_id)
  WHERE assigned_to IS NULL;

DO $$
BEGIN
  -- Migrate temporary officer and hub coordinator assignments before dropping columns on users
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'camp_id') THEN
    INSERT INTO disaster_camps (disaster_id, camp_id, status)
    SELECT 1, camp_id, 'open'
    FROM users
    WHERE camp_id IS NOT NULL
    ON CONFLICT (disaster_id, camp_id) DO NOTHING;

    INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id)
    SELECT 1, user_id, camp_id
    FROM users
    WHERE camp_id IS NOT NULL AND role = 'camp_officer'
    ON CONFLICT DO NOTHING;

    ALTER TABLE users DROP COLUMN camp_id;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'hub_id') THEN
    INSERT INTO hub_coordinator_assignments (disaster_id, user_id, hub_id)
    SELECT 1, user_id, hub_id
    FROM users
    WHERE hub_id IS NOT NULL AND role = 'hub_coordinator'
    ON CONFLICT DO NOTHING;

    ALTER TABLE users DROP COLUMN hub_id;
  END IF;
END $$;

-- Assign every currently open camp without an active hub assignment to its nearest active hub in disaster 1
INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id)
SELECT
  dc.disaster_id,
  dc.camp_id,
  (
    SELECT dh.hub_id
    FROM disaster_hubs dh
    JOIN offices o ON dh.office_id = o.office_id
    WHERE dh.disaster_id = dc.disaster_id AND dh.status = 'active'
    ORDER BY (
      (c.latitude - o.latitude) * (c.latitude - o.latitude) +
      (c.longitude - o.longitude) * (c.longitude - o.longitude)
    ) ASC, dh.hub_id ASC
    LIMIT 1
  )
FROM disaster_camps dc
JOIN camps c ON dc.camp_id = c.camp_id
WHERE dc.status = 'open'
  AND EXISTS (SELECT 1 FROM disaster_hubs dh WHERE dh.disaster_id = dc.disaster_id AND dh.status = 'active')
  AND NOT EXISTS (
    SELECT 1 FROM camp_hub_assignments cha
    WHERE cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id AND cha.assigned_to IS NULL
  );


-- 5. Disaster linking & workflow columns on camp_daily_updates, requests, request_items, priority_runs, allocation_runs
ALTER TABLE camp_daily_updates ADD COLUMN IF NOT EXISTS disaster_id INT NOT NULL DEFAULT 1 REFERENCES disasters(disaster_id);

DO $$
DECLARE
  uc RECORD;
BEGIN
  -- Replace old (camp_id, update_date) unique constraint with (disaster_id, camp_id, update_date)
  FOR uc IN
    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'camp_daily_updates'::regclass
      AND contype = 'u'
      AND conname <> 'uq_camp_daily_updates_disaster_date'
  LOOP
    EXECUTE format('ALTER TABLE camp_daily_updates DROP CONSTRAINT %I;', uc.conname);
  END LOOP;

  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_camp_daily_updates_disaster_date') THEN
    ALTER TABLE camp_daily_updates
      ADD CONSTRAINT uq_camp_daily_updates_disaster_date UNIQUE (disaster_id, camp_id, update_date);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_camp_daily_updates_disaster_date
  ON camp_daily_updates(disaster_id, camp_id, update_date DESC);

ALTER TABLE requests ADD COLUMN IF NOT EXISTS disaster_id INT NOT NULL DEFAULT 1 REFERENCES disasters(disaster_id);
ALTER TABLE requests ADD COLUMN IF NOT EXISTS emergency_override_approved BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS is_draft BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS auto_generated BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS draft_date DATE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS inactive_flagged BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS is_anomaly BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE requests ADD COLUMN IF NOT EXISTS anomaly_reason TEXT;

CREATE INDEX IF NOT EXISTS idx_requests_disaster_camp
  ON requests(disaster_id, camp_id, status);

ALTER TABLE request_items ADD COLUMN IF NOT EXISTS approval_status TEXT NOT NULL DEFAULT 'approved';
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_request_items_approval_status') THEN
    ALTER TABLE request_items
      ADD CONSTRAINT chk_request_items_approval_status
      CHECK (approval_status IN ('approved', 'pending_approval', 'rejected'));
  END IF;
END $$;

ALTER TABLE priority_runs   ADD COLUMN IF NOT EXISTS disaster_id INT NOT NULL DEFAULT 1 REFERENCES disasters(disaster_id);
ALTER TABLE allocation_runs ADD COLUMN IF NOT EXISTS disaster_id INT NOT NULL DEFAULT 1 REFERENCES disasters(disaster_id);


-- 6. Reachability blocks, Hub-to-Hub Transfers, Unlisted Queue & OTP Tokens
CREATE TABLE IF NOT EXISTS camp_hub_blocks (
  block_id    SERIAL PRIMARY KEY,
  disaster_id INT NOT NULL REFERENCES disasters(disaster_id) ON DELETE CASCADE,
  camp_id     INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  hub_id      INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  reason      TEXT,
  blocked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  cleared_at  TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_camp_hub_block
  ON camp_hub_blocks(disaster_id, camp_id, hub_id)
  WHERE cleared_at IS NULL;

CREATE TABLE IF NOT EXISTS hub_transfers (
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

CREATE TABLE IF NOT EXISTS unlisted_item_requests (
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

CREATE TABLE IF NOT EXISTS otp_tokens (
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


-- 7. Donations (Camp or Hub + Pledge Expiry + Perishables), Stock Batches, QR Allocations & Stock Movements
ALTER TABLE donations ADD COLUMN IF NOT EXISTS disaster_id      INT NOT NULL DEFAULT 1 REFERENCES disasters(disaster_id);
ALTER TABLE donations ADD COLUMN IF NOT EXISTS destination_type TEXT NOT NULL DEFAULT 'hub';
ALTER TABLE donations ADD COLUMN IF NOT EXISTS assigned_camp_id INT REFERENCES camps(camp_id);
ALTER TABLE donations ADD COLUMN IF NOT EXISTS expires_at       TIMESTAMPTZ;
ALTER TABLE donations ADD COLUMN IF NOT EXISTS received_by      INT REFERENCES users(user_id);

DO $$
DECLARE
  dc RECORD;
BEGIN
  FOR dc IN
    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'donations'::regclass
      AND contype = 'c'
      AND (pg_get_constraintdef(oid) LIKE '%status%' OR pg_get_constraintdef(oid) LIKE '%destination_type%')
  LOOP
    EXECUTE format('ALTER TABLE donations DROP CONSTRAINT %I;', dc.conname);
  END LOOP;

  ALTER TABLE donations
    ADD CONSTRAINT chk_donations_status
    CHECK (status IN ('pledged', 'offered', 'hub_assigned', 'received', 'expired', 'rejected', 'cancelled'));

  ALTER TABLE donations
    ADD CONSTRAINT chk_donations_destination
    CHECK (
      (destination_type = 'hub'  AND (assigned_camp_id IS NULL)) OR
      (destination_type = 'camp' AND assigned_camp_id IS NOT NULL AND assigned_hub_id IS NULL)
    );
END $$;

ALTER TABLE donation_items ADD COLUMN IF NOT EXISTS request_item_id INT REFERENCES request_items(request_item_id);
ALTER TABLE donation_items ADD COLUMN IF NOT EXISTS expiry_date     DATE;

CREATE TABLE IF NOT EXISTS stock_batches (
  batch_id      SERIAL PRIMARY KEY,
  hub_id        INT NOT NULL REFERENCES disaster_hubs(hub_id) ON DELETE CASCADE,
  item_id       INT NOT NULL REFERENCES items(item_id),
  donation_id   INT REFERENCES donations(donation_id),
  qty_remaining INT NOT NULL CHECK (qty_remaining >= 0),
  expiry_date   DATE,
  received_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_stock_batches_fefo
  ON stock_batches(hub_id, item_id, expiry_date ASC NULLS LAST);

ALTER TABLE allocations ADD COLUMN IF NOT EXISTS qr_token     TEXT;
ALTER TABLE allocations ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;
ALTER TABLE allocations ADD COLUMN IF NOT EXISTS delivered_by INT REFERENCES users(user_id);

ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS transfer_id INT REFERENCES hub_transfers(transfer_id);

DO $$
DECLARE
  sc RECORD;
BEGIN
  FOR sc IN
    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'stock_movements'::regclass
      AND contype = 'c'
      AND (
        conname = 'chk_stock_movements_ref'
        OR pg_get_constraintdef(oid) LIKE '%reason%'
        OR pg_get_constraintdef(oid) LIKE '%donation_id%'
      )
  LOOP
    EXECUTE format('ALTER TABLE stock_movements DROP CONSTRAINT %I;', sc.conname);
  END LOOP;

  ALTER TABLE stock_movements
    ADD CONSTRAINT chk_stock_movements_reason
    CHECK (reason IN (
      'donation_received',
      'allocation',
      'manual_adjustment',
      'transfer_reserve',
      'transfer_in',
      'transfer_cancel_refund',
      'allocation_cancel_refund'
    ));

  ALTER TABLE stock_movements
    ADD CONSTRAINT chk_stock_movements_ref CHECK (
      (reason = 'donation_received'        AND donation_id IS NOT NULL AND allocation_id IS NULL     AND transfer_id IS NULL) OR
      (reason = 'allocation'               AND allocation_id IS NOT NULL AND donation_id IS NULL     AND transfer_id IS NULL) OR
      (reason = 'allocation_cancel_refund' AND allocation_id IS NOT NULL AND donation_id IS NULL     AND transfer_id IS NULL) OR
      (reason = 'transfer_reserve'         AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
      (reason = 'transfer_in'              AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
      (reason = 'transfer_cancel_refund'   AND transfer_id IS NOT NULL   AND donation_id IS NULL     AND allocation_id IS NULL) OR
      (reason = 'manual_adjustment'        AND donation_id IS NULL       AND allocation_id IS NULL     AND transfer_id IS NULL)
    );
END $$;
