-- 005_hub_transfer_batches.sql (Owner: Member D)
-- Non-destructive Phase 2 migration:
--  - Adds hub_transfer_batches to track FEFO batch quantities allocated to hub transfers

CREATE TABLE IF NOT EXISTS hub_transfer_batches (
  transfer_batch_id SERIAL PRIMARY KEY,
  transfer_id       INT NOT NULL REFERENCES hub_transfers(transfer_id),
  batch_id          INT NOT NULL REFERENCES stock_batches(batch_id),
  donation_id       INT REFERENCES donations(donation_id),
  expiry_date       DATE,
  qty               INT NOT NULL CHECK (qty > 0),
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (transfer_id, batch_id)
);

CREATE INDEX IF NOT EXISTS idx_hub_transfer_batches_transfer_id
  ON hub_transfer_batches(transfer_id);
