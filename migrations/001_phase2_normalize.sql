-- 001_phase2_normalize.sql (Owner: Member A)
-- Non-destructive Phase 2 normalization migration.
-- Safe to run on a populated database: preserves all 6,377 seeded camps and existing operational rows.

-- 1. Item Groups (3NF: group_kind moves from items to item_groups)
CREATE TABLE IF NOT EXISTS item_groups (
  group_code TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('core', 'extended'))
);

INSERT INTO item_groups (group_code, name, kind) VALUES
  ('FW', 'Food & Water', 'core'),
  ('CB', 'Clothing & Bedding', 'core'),
  ('SH', 'Sanitation & Hygiene', 'core'),
  ('MF', 'Medical / First Aid', 'core'),
  ('KU', 'Kitchen & Utensils', 'core'),
  ('SU', 'Shelter & Utility', 'core'),
  ('SG', 'Special Groups', 'extended'),
  ('CA', 'Communication & Administration', 'extended'),
  ('SS', 'Safety & Security', 'extended'),
  ('WI', 'Waste & WASH Infrastructure', 'extended'),
  ('PR', 'Psychosocial & Recreation', 'extended'),
  ('LV', 'Livestock & Pets', 'extended'),
  ('RC', 'Recovery & Cleaning', 'extended'),
  ('TL', 'Transport & Logistics', 'extended')
ON CONFLICT (group_code) DO UPDATE SET
  name = EXCLUDED.name,
  kind = EXCLUDED.kind;

DO $$
DECLARE
  c RECORD;
BEGIN
  -- Add FK from items.group_code -> item_groups(group_code) if missing
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_items_group_code'
  ) THEN
    ALTER TABLE items
      ADD CONSTRAINT fk_items_group_code
      FOREIGN KEY (group_code) REFERENCES item_groups(group_code);
  END IF;

  -- Drop redundant CHECK constraints on group_kind or group_code if any
  FOR c IN
    SELECT conname
    FROM pg_constraint
    WHERE conrelid = 'items'::regclass
      AND contype = 'c'
      AND (pg_get_constraintdef(oid) LIKE '%group_kind%' OR pg_get_constraintdef(oid) LIKE '%group_code%')
  LOOP
    EXECUTE format('ALTER TABLE items DROP CONSTRAINT %I;', c.conname);
  END LOOP;
END $$;

ALTER TABLE items DROP COLUMN IF EXISTS group_kind;


-- 2. Districts table (3NF: camps, hubs, users reference districts)
CREATE TABLE IF NOT EXISTS districts (
  district_id SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE
);

INSERT INTO districts (name) VALUES
  ('Alappuzha'),
  ('Ernakulam'),
  ('Idukki'),
  ('Kannur'),
  ('Kasaragod'),
  ('Kollam'),
  ('Kottayam'),
  ('Kozhikode'),
  ('Malappuram'),
  ('Palakkad'),
  ('Pathanamthitta'),
  ('Thiruvananthapuram'),
  ('Thrissur'),
  ('Wayanad')
ON CONFLICT (name) DO NOTHING;

ALTER TABLE camps ADD COLUMN IF NOT EXISTS district_id INT REFERENCES districts(district_id);
ALTER TABLE hubs  ADD COLUMN IF NOT EXISTS district_id INT REFERENCES districts(district_id);
ALTER TABLE users ADD COLUMN IF NOT EXISTS district_id INT REFERENCES districts(district_id);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'camps' AND column_name = 'district') THEN
    INSERT INTO districts (name)
    SELECT DISTINCT TRIM(district) FROM camps WHERE district IS NOT NULL AND TRIM(district) <> ''
    ON CONFLICT (name) DO NOTHING;

    UPDATE camps c
    SET district_id = d.district_id
    FROM districts d
    WHERE c.district_id IS NULL AND TRIM(c.district) = d.name;

    ALTER TABLE camps ALTER COLUMN district_id SET NOT NULL;
    ALTER TABLE camps DROP COLUMN district;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'hubs' AND column_name = 'district') THEN
    INSERT INTO districts (name)
    SELECT DISTINCT TRIM(district) FROM hubs WHERE district IS NOT NULL AND TRIM(district) <> ''
    ON CONFLICT (name) DO NOTHING;

    UPDATE hubs h
    SET district_id = d.district_id
    FROM districts d
    WHERE h.district_id IS NULL AND TRIM(h.district) = d.name;

    ALTER TABLE hubs ALTER COLUMN district_id SET NOT NULL;
    ALTER TABLE hubs DROP COLUMN district;
  END IF;

  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'district') THEN
    INSERT INTO districts (name)
    SELECT DISTINCT TRIM(district) FROM users WHERE district IS NOT NULL AND TRIM(district) <> ''
    ON CONFLICT (name) DO NOTHING;

    UPDATE users u
    SET district_id = d.district_id
    FROM districts d
    WHERE u.district_id IS NULL AND u.district IS NOT NULL AND TRIM(u.district) = d.name;

    ALTER TABLE users DROP COLUMN district;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_camps_district ON camps(district_id);
CREATE INDEX IF NOT EXISTS idx_hubs_district  ON hubs(district_id);


-- 3. Historical Daily Camp Updates (camps row retains latest snapshot)
CREATE TABLE IF NOT EXISTS camp_daily_updates (
  update_id         SERIAL PRIMARY KEY,
  camp_id           INT NOT NULL REFERENCES camps(camp_id) ON DELETE CASCADE,
  update_date       DATE NOT NULL DEFAULT CURRENT_DATE,
  occupancy         INT NOT NULL CHECK (occupancy >= 0),
  children_count    INT NOT NULL DEFAULT 0 CHECK (children_count >= 0),
  elderly_count     INT NOT NULL DEFAULT 0 CHECK (elderly_count >= 0),
  pregnant_count    INT NOT NULL DEFAULT 0 CHECK (pregnant_count >= 0),
  disabled_count    INT NOT NULL DEFAULT 0 CHECK (disabled_count >= 0),
  damage_level      INT NOT NULL DEFAULT 1 CHECK (damage_level BETWEEN 1 AND 5),
  access_difficulty INT NOT NULL DEFAULT 1 CHECK (access_difficulty BETWEEN 1 AND 5),
  updated_by        INT REFERENCES users(user_id),
  updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (camp_id, update_date)
);

CREATE INDEX IF NOT EXISTS idx_camp_daily_updates_date
  ON camp_daily_updates(camp_id, update_date DESC);

-- Seed initial historical snapshot from populated camps (non-destructive)
INSERT INTO camp_daily_updates (
  camp_id, update_date, occupancy, children_count, elderly_count,
  pregnant_count, disabled_count, damage_level, access_difficulty, updated_at
)
SELECT
  camp_id,
  COALESCE(updated_at::date, CURRENT_DATE),
  occupancy,
  children_count,
  elderly_count,
  pregnant_count,
  disabled_count,
  damage_level,
  access_difficulty,
  updated_at
FROM camps
WHERE occupancy > 0 OR damage_level > 1 OR access_difficulty > 1
ON CONFLICT (camp_id, update_date) DO NOTHING;


-- 4. stock_movements: replace generic ref_id with explicit nullable FKs
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS donation_id   INT REFERENCES donations(donation_id);
ALTER TABLE stock_movements ADD COLUMN IF NOT EXISTS allocation_id INT REFERENCES allocations(allocation_id);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name = 'stock_movements' AND column_name = 'ref_id') THEN
    -- Backfill donation_id for donation_received
    UPDATE stock_movements sm
    SET donation_id = d.donation_id
    FROM donations d
    WHERE sm.reason = 'donation_received'
      AND sm.donation_id IS NULL
      AND sm.ref_id = d.donation_id;

    -- Backfill allocation_id if ref_id already holds allocation_id
    UPDATE stock_movements sm
    SET allocation_id = a.allocation_id
    FROM allocations a
    WHERE sm.reason = 'allocation'
      AND sm.allocation_id IS NULL
      AND sm.ref_id = a.allocation_id;

    -- Fallback if Phase 1 ref_id stored allocation_runs.run_id
    UPDATE stock_movements sm
    SET allocation_id = sub.alloc_id
    FROM (
      SELECT sm2.movement_id, MIN(a.allocation_id) AS alloc_id
      FROM stock_movements sm2
      JOIN allocations a
        ON a.run_id = sm2.ref_id
       AND a.hub_id = sm2.hub_id
       AND a.item_id = sm2.item_id
      WHERE sm2.reason = 'allocation'
        AND sm2.allocation_id IS NULL
      GROUP BY sm2.movement_id
    ) sub
    WHERE sm.movement_id = sub.movement_id;

    ALTER TABLE stock_movements DROP COLUMN ref_id;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'chk_stock_movements_ref') THEN
    ALTER TABLE stock_movements
      ADD CONSTRAINT chk_stock_movements_ref CHECK (
        (reason = 'donation_received' AND donation_id IS NOT NULL AND allocation_id IS NULL) OR
        (reason = 'allocation' AND allocation_id IS NOT NULL AND donation_id IS NULL) OR
        (reason = 'manual_adjustment' AND donation_id IS NULL AND allocation_id IS NULL)
      );
  END IF;
END $$;
