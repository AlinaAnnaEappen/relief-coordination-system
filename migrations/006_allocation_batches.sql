-- 006_allocation_batches.sql (Owner: Member D)
-- Non-destructive Phase 2 migration:
--  - Adds allocation_batches to track FEFO batch quantities consumed per allocation row

CREATE TABLE IF NOT EXISTS allocation_batches (
  allocation_batch_id SERIAL PRIMARY KEY,
  allocation_id       INT NOT NULL REFERENCES allocations(allocation_id) ON DELETE CASCADE,
  batch_id            INT NOT NULL REFERENCES stock_batches(batch_id),
  donation_id         INT REFERENCES donations(donation_id),
  expiry_date         DATE,
  qty                 INT NOT NULL CHECK (qty > 0),
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (allocation_id, batch_id)
);

CREATE INDEX IF NOT EXISTS idx_allocation_batches_allocation_id
  ON allocation_batches(allocation_id);
