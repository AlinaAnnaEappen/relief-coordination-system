"""
test_allocation_batches.py (Owner: Member D)
==========================================
Mocked unit tests for FEFO allocation_batches attribution, effective_qty capping
by batched total (preventing loose stock allocation), and idempotency/schema parity
for migrations/006_allocation_batches.sql and schema.sql.
"""

import io
import os
import re
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from engines.allocation_engine import run_allocation
from seed.backfill_legacy_batches import backfill_legacy_batches, main as backfill_main


class TestAllocationBatches(unittest.TestCase):
    """Mocked tests verifying run_allocation records allocation_batches in FEFO order."""

    @staticmethod
    def _build_mock_conn(fetchone_seq, fetchall_seq):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.side_effect = list(fetchone_seq)
        cur.fetchall.side_effect = list(fetchall_seq)
        return conn, cur

    def test_run_allocation_writes_allocation_batches_summing_to_effective_qty(self):
        exp1 = date(2026, 12, 25)
        exp2 = date(2026, 12, 30)
        conn, cur = self._build_mock_conn(
            fetchone_seq=[
                {"disaster_id": 1},
                {"qty_available": 30},
                {"run_id": 88},
                {"allocation_id": 901},
                {"allocation_id": 902},
            ],
            fetchall_seq=[
                [{"camp_id": 1, "rank": 1, "score": 90.0}],
                [{"camp_id": 1, "item_id": 5, "still_needed": 30, "has_emergency": False, "has_override": False}],
                [{"hub_id": 1, "item_id": 5, "qty_usable": 30}],
                [{"camp_id": 1, "hub_id": 1}],
                [],
                [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
                [
                    {"batch_id": 11, "donation_id": 7, "expiry_date": exp1, "qty_remaining": 12},
                    {"batch_id": 12, "donation_id": 8, "expiry_date": exp2, "qty_remaining": 25},
                ],
                [
                    {"request_id": 50, "request_item_id": 500, "qty_requested": 18, "qty_allocated": 0},
                    {"request_id": 51, "request_item_id": 501, "qty_requested": 12, "qty_allocated": 0},
                ],
                [{"qty_requested": 18, "qty_allocated": 18, "approval_status": "approved"}],
                [{"qty_requested": 12, "qty_allocated": 12, "approval_status": "approved"}],
            ],
        )

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations_count"], 1)
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 30}])

        sql_calls = [(c.args[0], c.args[1] if len(c.args) > 1 else ()) for c in cur.execute.call_args_list]
        stock_updates = [params[0] for sql, params in sql_calls if "UPDATE stock\n" in sql or "UPDATE stock " in sql]
        batch_updates = [params for sql, params in sql_calls if "UPDATE stock_batches SET qty_remaining" in sql]
        alloc_inserts = [params for sql, params in sql_calls if "INSERT INTO allocations" in sql]
        alloc_batch_inserts = [params for sql, params in sql_calls if "INSERT INTO allocation_batches" in sql]

        effective_qty = 30
        self.assertEqual(stock_updates, [effective_qty])
        self.assertEqual(len(alloc_inserts), 2)
        self.assertEqual(
            alloc_batch_inserts,
            [
                (901, 11, 7, exp1, 12),
                (901, 12, 8, exp2, 6),
                (902, 12, 8, exp2, 12),
            ],
        )

        total_alloc_batch_qty = sum(row[4] for row in alloc_batch_inserts)
        total_batch_deduction = sum(params[0] for params in batch_updates)
        self.assertEqual(total_alloc_batch_qty, total_batch_deduction)
        self.assertEqual(total_batch_deduction, effective_qty)
        self.assertEqual(sum(r[4] for r in alloc_batch_inserts if r[0] == 901), 18)
        self.assertEqual(sum(r[4] for r in alloc_batch_inserts if r[0] == 902), 12)

        # Verify allocations INSERT precedes its corresponding allocation_batches INSERT
        exec_sqls = [sql for sql, _ in sql_calls]
        first_alloc_idx = next(i for i, s in enumerate(exec_sqls) if "INSERT INTO allocations" in s)
        first_ab_idx = next(i for i, s in enumerate(exec_sqls) if "INSERT INTO allocation_batches" in s)
        self.assertLess(first_alloc_idx, first_ab_idx)

    def test_run_allocation_cursor_hands_off_between_allocations_at_batch_boundary(self):
        exp1 = date(2026, 12, 24)
        exp2 = date(2026, 12, 29)
        conn, cur = self._build_mock_conn(
            fetchone_seq=[
                {"disaster_id": 1},
                {"qty_available": 70},
                {"run_id": 95},
                {"allocation_id": 1001},
                {"allocation_id": 1002},
                {"allocation_id": 1003},
            ],
            fetchall_seq=[
                [{"camp_id": 1, "rank": 1, "score": 90.0}],
                [{"camp_id": 1, "item_id": 5, "still_needed": 80, "has_emergency": False, "has_override": False}],
                [{"hub_id": 1, "item_id": 5, "qty_usable": 70}],
                [{"camp_id": 1, "hub_id": 1}],
                [],
                [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
                [
                    {"batch_id": 101, "qty_remaining": 30, "donation_id": 1, "expiry_date": exp1},
                    {"batch_id": 102, "qty_remaining": 50, "donation_id": 2, "expiry_date": exp2},
                ],
                [
                    {"request_id": 71, "request_item_id": 710, "qty_requested": 20, "qty_allocated": 0},
                    {"request_id": 72, "request_item_id": 720, "qty_requested": 10, "qty_allocated": 0},
                    {"request_id": 73, "request_item_id": 730, "qty_requested": 50, "qty_allocated": 0},
                ],
                [{"qty_requested": 20, "qty_allocated": 20, "approval_status": "approved"}],
                [{"qty_requested": 10, "qty_allocated": 10, "approval_status": "approved"}],
                [{"qty_requested": 50, "qty_allocated": 40, "approval_status": "approved"}],
            ],
        )

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        effective_qty = 70
        self.assertEqual(summary["allocations_count"], 1)
        self.assertEqual(
            summary["allocations"],
            [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": effective_qty}],
        )

        sql_calls = [(c.args[0], c.args[1] if len(c.args) > 1 else ()) for c in cur.execute.call_args_list]
        batch_updates = [params for sql, params in sql_calls if "UPDATE stock_batches SET qty_remaining" in sql]
        alloc_batch_inserts = [params for sql, params in sql_calls if "INSERT INTO allocation_batches" in sql]

        self.assertEqual(
            alloc_batch_inserts,
            [
                (1001, 101, 1, exp1, 20),
                (1002, 101, 1, exp1, 10),
                (1003, 102, 2, exp2, 40),
            ],
        )
        self.assertEqual(sum(r[4] for r in alloc_batch_inserts if r[0] == 1001), 20)
        self.assertEqual(sum(r[4] for r in alloc_batch_inserts if r[0] == 1002), 10)
        self.assertEqual(sum(r[4] for r in alloc_batch_inserts if r[0] == 1003), 40)

        deducted_by_batch = {}
        for take_qty, batch_id in batch_updates:
            deducted_by_batch[batch_id] = deducted_by_batch.get(batch_id, 0) + take_qty
        self.assertEqual(deducted_by_batch, {101: 30, 102: 40})
        self.assertEqual(sum(deducted_by_batch.values()), effective_qty)

    def test_run_allocation_caps_effective_qty_by_batched_total_no_loose_stock(self):
        conn, cur = self._build_mock_conn(
            fetchone_seq=[
                {"disaster_id": 1},
                {"qty_available": 50},
                {"run_id": 89},
                {"allocation_id": 910},
            ],
            fetchall_seq=[
                [{"camp_id": 1, "rank": 1, "score": 90.0}],
                [{"camp_id": 1, "item_id": 5, "still_needed": 50, "has_emergency": False, "has_override": False}],
                [{"hub_id": 1, "item_id": 5, "qty_usable": 50}],
                [{"camp_id": 1, "hub_id": 1}],
                [],
                [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
                [{"batch_id": 21, "donation_id": 9, "expiry_date": None, "qty_remaining": 14}],
                [{"request_id": 60, "request_item_id": 600, "qty_requested": 50, "qty_allocated": 0}],
                [{"qty_requested": 50, "qty_allocated": 14, "approval_status": "approved"}],
            ],
        )

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations_count"], 1)
        self.assertEqual(summary["allocations"], [{"camp_id": 1, "hub_id": 1, "item_id": 5, "qty": 14}])

        sql_calls = [(c.args[0], c.args[1] if len(c.args) > 1 else ()) for c in cur.execute.call_args_list]
        stock_updates = [params[0] for sql, params in sql_calls if "UPDATE stock\n" in sql]
        alloc_batch_inserts = [params for sql, params in sql_calls if "INSERT INTO allocation_batches" in sql]
        self.assertEqual(stock_updates, [14])
        self.assertEqual(alloc_batch_inserts, [(910, 21, 9, None, 14)])

    def test_run_allocation_zero_batched_stock_skips_loose_stock_completely(self):
        conn, cur = self._build_mock_conn(
            fetchone_seq=[
                {"disaster_id": 1},
                {"qty_available": 20},
                {"run_id": 90},
            ],
            fetchall_seq=[
                [{"camp_id": 1, "rank": 1, "score": 90.0}],
                [{"camp_id": 1, "item_id": 5, "still_needed": 20, "has_emergency": False, "has_override": False}],
                [{"hub_id": 1, "item_id": 5, "qty_usable": 20}],
                [{"camp_id": 1, "hub_id": 1}],
                [],
                [{"camp_id": 1, "hub_id": 1, "metres": 100.0}],
                [],
                [{"request_id": 70, "request_item_id": 700, "qty_requested": 20, "qty_allocated": 0}],
            ],
        )

        summary = run_allocation(conn, priority_run_id=10, user_id=1, disaster_id=1)
        conn.commit.assert_called_once()
        self.assertEqual(summary["allocations_count"], 0)
        self.assertEqual(summary["allocations"], [])
        executed_sql = "\n".join(c.args[0] for c in cur.execute.call_args_list)
        self.assertNotIn("UPDATE stock", executed_sql)
        self.assertNotIn("INSERT INTO allocations", executed_sql)
        self.assertNotIn("INSERT INTO allocation_batches", executed_sql)

    def test_migration_006_idempotent_and_mirrored_in_schema_sql(self):
        root = Path(PROJECT_ROOT)
        mig_sql = (root / "migrations" / "006_allocation_batches.sql").read_text(encoding="utf-8")
        schema_sql = (root / "schema.sql").read_text(encoding="utf-8")

        self.assertIn("CREATE TABLE IF NOT EXISTS allocation_batches", mig_sql)
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_allocation_batches_allocation_id", mig_sql)
        self.assertIn("UNIQUE (allocation_id, batch_id)", mig_sql)
        self.assertIn("REFERENCES allocations(allocation_id) ON DELETE CASCADE", mig_sql)

        mig_body = re.search(
            r"CREATE TABLE IF NOT EXISTS allocation_batches\s*\((.*?)\);",
            mig_sql,
            flags=re.DOTALL,
        )
        schema_body = re.search(
            r"CREATE TABLE allocation_batches\s*\((.*?)\);",
            schema_sql,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(mig_body)
        self.assertIsNotNone(schema_body)
        self.assertEqual(
            re.sub(r"\s+", " ", mig_body.group(1)).strip(),
            re.sub(r"\s+", " ", schema_body.group(1)).strip(),
        )
        self.assertIn("CREATE INDEX idx_allocation_batches_allocation_id ON allocation_batches(allocation_id);", schema_sql)

    def test_backfill_legacy_batches_sql_is_idempotent(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur

        # First run: 2 unbatched stock rows + 2 positive movement gaps; second run: 0 rows
        cur.fetchone.side_effect = [
            (222, 0, 0),
            (222, 2, 2),
            (222, 2, 2),
            (222, 2, 2),
        ]
        cur.fetchall.side_effect = [
            [(1, 10, 50), (2, 11, 25)],
            [(1, 10, 50, 0, 50), (2, 11, 25, 0, 25)],
            [],
            [],
            [],
            [],
        ]

        first = backfill_legacy_batches(conn)
        self.assertEqual(first["before_counts"], {"stock": 222, "stock_batches": 0, "stock_movements": 0})
        self.assertEqual(first["after_counts"], {"stock": 222, "stock_batches": 2, "stock_movements": 2})
        self.assertEqual(first["batches_inserted"], 2)
        self.assertEqual(first["movements_inserted"], 2)
        self.assertEqual(first["negative_gaps"], [])
        self.assertEqual(first["remaining_divergence"], [])

        first_call_count = len(cur.execute.call_args_list)
        first_sqls = "\n".join(c.args[0] for c in cur.execute.call_args_list)
        self.assertIn("NOT EXISTS", first_sqls)
        self.assertIn("stock_batches", first_sqls)
        self.assertIn("VALUES (%s, %s, NULL, %s, NULL, now())", first_sqls)
        self.assertIn("'manual_adjustment', NULL, NULL, NULL, NULL, now()", first_sqls)

        second = backfill_legacy_batches(conn)
        self.assertEqual(second["before_counts"], second["after_counts"])
        self.assertEqual(second["batches_inserted"], 0)
        self.assertEqual(second["movements_inserted"], 0)
        self.assertEqual(second["negative_gaps"], [])
        self.assertEqual(second["remaining_divergence"], [])

        second_sqls = [c.args[0] for c in cur.execute.call_args_list[first_call_count:]]
        self.assertFalse(any("INSERT INTO stock_batches" in s for s in second_sqls))
        self.assertFalse(any("INSERT INTO stock_movements" in s for s in second_sqls))
        self.assertEqual(conn.commit.call_count, 2)

    def test_backfill_legacy_batches_reports_negative_gap_without_insert(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur

        cur.fetchone.side_effect = [
            (2, 2, 1),
            (2, 2, 1),
        ]
        cur.fetchall.side_effect = [
            [],
            [(1, 10, 20, 35, -15), (2, 11, 40, 10, 30)],
            [(1, 10, 20, 50)],
        ]

        summary = backfill_legacy_batches(conn)
        conn.commit.assert_called_once()
        self.assertEqual(summary["batches_inserted"], 0)
        self.assertEqual(summary["movements_inserted"], 1)
        self.assertEqual(
            summary["negative_gaps"],
            [{"hub_id": 1, "item_id": 10, "qty_available": 20, "movement_sum": 35, "gap": -15}],
        )
        self.assertEqual(
            summary["remaining_divergence"],
            [{"hub_id": 1, "item_id": 10, "qty_available": 20, "batch_sum": 50}],
        )

        movement_inserts = [
            c.args[1]
            for c in cur.execute.call_args_list
            if "INSERT INTO stock_movements" in c.args[0]
        ]
        self.assertEqual(movement_inserts, [(2, 11, 30)])

    def test_backfill_legacy_batches_dry_run_rolls_back_never_commits(self):
        def _make_conn():
            conn = MagicMock()
            cur = MagicMock()
            conn.cursor.return_value.__enter__.return_value = cur
            cur.fetchone.side_effect = [
                (222, 0, 0),
                (222, 2, 2),
            ]
            cur.fetchall.side_effect = [
                [(1, 10, 50), (2, 11, 25)],
                [(1, 10, 50, 0, 50), (2, 11, 25, 0, 25)],
                [],
            ]
            return conn

        normal_conn = _make_conn()
        with redirect_stdout(io.StringIO()):
            normal_summary = backfill_legacy_batches(normal_conn, dry_run=False)
        normal_conn.commit.assert_called_once()
        normal_conn.rollback.assert_not_called()

        dry_conn = _make_conn()
        dry_stdout = io.StringIO()
        with redirect_stdout(dry_stdout):
            dry_summary = backfill_legacy_batches(dry_conn, dry_run=True)
        dry_conn.rollback.assert_called_once()
        dry_conn.commit.assert_not_called()
        self.assertEqual(dry_summary, normal_summary)
        dry_output = dry_stdout.getvalue()
        self.assertIn("Before counts:", dry_output)
        self.assertIn("After counts:", dry_output)
        self.assertIn("negative_gaps:", dry_output)
        self.assertIn("remaining_divergence:", dry_output)
        self.assertIn("DRY RUN: rolled back", dry_output)

        cli_conn = _make_conn()
        cli_stdout = io.StringIO()
        with patch("seed.backfill_legacy_batches.get_conn", return_value=cli_conn), redirect_stdout(cli_stdout):
            backfill_main(["--dry-run"])
        cli_conn.rollback.assert_called_once()
        cli_conn.commit.assert_not_called()
        cli_conn.close.assert_called_once()
        self.assertIn("DRY RUN: rolled back", cli_stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
