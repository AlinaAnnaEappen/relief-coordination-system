"""
test_ledger_audit.py (Owner: Member D)
======================================
Delta audit tests verifying stock.qty_available deltas against stock_movements
SUM(change_qty) and stock_batches.qty_remaining deltas inside a rolled-back
transaction using isolated CONC-prefixed fixtures.

Note: Seeded DB rows do not start with matching historical movements (222 stock
rows, 0 initial movements), so every test snapshots before/after deltas via
movement_id > snapshot_max_id rather than checking total lifetime balance.
"""

import os
import sys
import unittest
import uuid
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient

from database import get_conn
from deps import get_current_user
from engines.allocation_engine import run_allocation
from engines.transfer_engine import (
    approve_transfer,
    cancel_transfer,
    confirm_transfer,
    dispatch_transfer,
)
from main import app

ALLOWED_STOCK_MOVEMENT_REASONS = frozenset(
    {
        "donation_received",
        "allocation",
        "manual_adjustment",
        "transfer_reserve",
        "transfer_in",
        "transfer_cancel_refund",
        "allocation_cancel_refund",
    }
)


def _db_available() -> bool:
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT 1
                    FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_name = 'stock_movements';
                    """
                )
                return cur.fetchone() is not None
        finally:
            conn.close()
    except Exception:
        return False


class _SavepointTestConn:
    """
    Wraps a psycopg2 connection so engine/router calls to commit()/rollback()/close()
    operate on a savepoint inside one uncommitted transaction that rolls back cleanly.
    """

    def __init__(self, real_conn) -> None:
        self._conn = real_conn
        self._set_savepoint()

    def _set_savepoint(self) -> None:
        with self._conn.cursor() as cur:
            cur.execute("SAVEPOINT sp_ledger_audit;")

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self) -> None:
        self._set_savepoint()

    def rollback(self) -> None:
        with self._conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT sp_ledger_audit;")

    def close(self) -> None:
        pass


@unittest.skipUnless(_db_available(), "PostgreSQL not reachable or schema missing")
class TestLedgerDeltaAuditPostgres(unittest.TestCase):
    """Rolled-back delta audit for stock, stock_movements, and stock_batches."""

    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _setup_isolated_context(self, cur):
        """
        Look up seeded reference data (skipping cleanly if unseeded), then create
        isolated CONC-prefixed disaster, two hubs, and one open camp inside the
        active uncommitted transaction.
        """
        cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
        dist_row = cur.fetchone()
        if not dist_row:
            self.skipTest("No districts seeded; reference data required for ledger audit test")
        district_id = int(dist_row[0])

        cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
        item_row = cur.fetchone()
        if not item_row:
            self.skipTest("No active items seeded; reference data required for ledger audit test")
        item_id = int(item_row[0])

        cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
        user_row = cur.fetchone()
        if not user_row:
            self.skipTest("No users seeded; reference data required for ledger audit test")
        user_id = int(user_row[0])

        tag = f"CONC_AUDIT_{uuid.uuid4().hex[:8]}"
        cur.execute("UPDATE disasters SET status = 'closed' WHERE status = 'active';")
        cur.execute(
            "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
            (f"{tag}_disaster",),
        )
        disaster_id = int(cur.fetchone()[0])

        cur.execute(
            "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
            (f"{tag}_office_a", district_id),
        )
        office_a = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.698100, 76.538800, TRUE) RETURNING office_id;",
            (f"{tag}_office_b", district_id),
        )
        office_b = int(cur.fetchone()[0])

        cur.execute(
            "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
            (disaster_id, office_a),
        )
        hub_a = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
            (disaster_id, office_b),
        )
        hub_b = int(cur.fetchone()[0])

        cur.execute(
            "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.500000, 76.340000, 200) RETURNING camp_id;",
            (f"{tag}_camp_1", district_id),
        )
        camp_id = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
            (disaster_id, camp_id),
        )
        cur.execute(
            "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
            (disaster_id, camp_id, hub_a),
        )

        return {
            "tag": tag,
            "district_id": district_id,
            "item_id": item_id,
            "user_id": user_id,
            "disaster_id": disaster_id,
            "hub_a": hub_a,
            "hub_b": hub_b,
            "camp_id": camp_id,
        }

    @staticmethod
    def _snapshot_ledger(cur, hub_id: int, item_id: int) -> dict:
        cur.execute(
            "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
            (hub_id, item_id),
        )
        stock_row = cur.fetchone()
        stock_before = int(stock_row[0]) if stock_row else 0

        cur.execute(
            "SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s AND item_id = %s;",
            (hub_id, item_id),
        )
        batch_before = int(cur.fetchone()[0])

        cur.execute("SELECT COALESCE(MAX(movement_id), 0) FROM stock_movements;")
        max_movement_id = int(cur.fetchone()[0])

        return {
            "stock_before": stock_before,
            "batch_before": batch_before,
            "max_movement_id": max_movement_id,
        }

    def _measure_and_assert_ledger_delta(
        self,
        cur,
        hub_id: int,
        item_id: int,
        snap: dict,
        expected_reasons: list[str],
        path_name: str,
        check_batch_parity: bool = True,
    ) -> tuple[int, int]:
        cur.execute(
            "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
            (hub_id, item_id),
        )
        stock_row = cur.fetchone()
        stock_after = int(stock_row[0]) if stock_row else 0

        cur.execute(
            "SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s AND item_id = %s;",
            (hub_id, item_id),
        )
        batch_after = int(cur.fetchone()[0])

        cur.execute(
            """
            SELECT change_qty, reason
            FROM stock_movements
            WHERE hub_id = %s
              AND item_id = %s
              AND movement_id > %s
            ORDER BY movement_id ASC;
            """,
            (hub_id, item_id, snap["max_movement_id"]),
        )
        rows = cur.fetchall()
        movement_sum = sum(int(r[0]) for r in rows)
        reasons = [r[1] for r in rows]

        stock_delta = stock_after - snap["stock_before"]
        batch_delta = batch_after - snap["batch_before"]

        self.assertEqual(
            stock_delta,
            movement_sum,
            f"[{path_name}] stock delta ({stock_delta}) != SUM(change_qty) ({movement_sum})",
        )
        for reason in reasons:
            self.assertIn(
                reason,
                ALLOWED_STOCK_MOVEMENT_REASONS,
                f"[{path_name}] unexpected reason '{reason}' not in allowed CHECK set",
            )
        self.assertEqual(
            reasons,
            expected_reasons,
            f"[{path_name}] expected movement reasons {expected_reasons}, got {reasons}",
        )
        if check_batch_parity:
            self.assertEqual(
                stock_delta,
                batch_delta,
                f"[{path_name}] stock delta ({stock_delta}) != stock_batches delta ({batch_delta})",
            )
        return stock_delta, batch_delta

    def _run_with_rollback(self, callback):
        real_conn = get_conn()
        try:
            with real_conn.cursor() as cur:
                ctx = self._setup_isolated_context(cur)
            test_conn = _SavepointTestConn(real_conn)
            callback(real_conn, test_conn, ctx)
        finally:
            app.dependency_overrides.clear()
            real_conn.rollback()
            real_conn.close()

    def test_ledger_delta_receive_donation(self):
        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_hub_id)
                    VALUES (%s, %s, 'hub', 'pledged', %s)
                    RETURNING donation_id;
                    """,
                    (ctx["disaster_id"], ctx["user_id"], ctx["hub_a"]),
                )
                donation_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO donation_items (donation_id, item_id, qty, expiry_date) VALUES (%s, %s, 45, CURRENT_DATE + 15);",
                    (donation_id, ctx["item_id"]),
                )
                snap = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": ctx["user_id"],
                "username": "audit_admin",
                "role": "admin",
                "hub_id": None,
                "camp_id": None,
                "disaster_id": ctx["disaster_id"],
            }
            with patch("routers.stock_router.get_conn", return_value=test_conn):
                resp = self.client.post(
                    f"/hub/donations/{donation_id}/receive",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 200)

            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_a"], ctx["item_id"], snap, ["donation_received"], "receive_donation"
                )
                self.assertEqual(stock_delta, 45)
                self.assertEqual(batch_delta, 45)

        self._run_with_rollback(_body)

    def test_ledger_delta_approve_cancel_and_confirm_transfer(self):
        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 60);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 60, CURRENT_DATE + 20);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    """
                    INSERT INTO hub_transfers (disaster_id, from_hub_id, to_hub_id, item_id, qty, status, reason)
                    VALUES (%s, %s, %s, %s, 25, 'suggested', 'Audit cancel test')
                    RETURNING transfer_id;
                    """,
                    (ctx["disaster_id"], ctx["hub_a"], ctx["hub_b"], ctx["item_id"]),
                )
                cancel_tid = int(cur.fetchone()[0])
                snap_approve_cancel = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            approve_transfer(test_conn, cancel_tid, user_id=ctx["user_id"], actor_role="admin", disaster_id=ctx["disaster_id"])
            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_a"], ctx["item_id"], snap_approve_cancel, ["transfer_reserve"], "approve_transfer"
                )
                self.assertEqual(stock_delta, -25)
                self.assertEqual(batch_delta, -25)
                snap_after_approve = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            cancel_transfer(test_conn, cancel_tid, user_id=ctx["user_id"], actor_role="admin", disaster_id=ctx["disaster_id"])
            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_a"], ctx["item_id"], snap_after_approve, ["transfer_cancel_refund"], "cancel_transfer"
                )
                self.assertEqual(stock_delta, 25)
                self.assertEqual(batch_delta, 25)

                cur.execute(
                    """
                    INSERT INTO hub_transfers (disaster_id, from_hub_id, to_hub_id, item_id, qty, status, reason)
                    VALUES (%s, %s, %s, %s, 20, 'suggested', 'Audit confirm test')
                    RETURNING transfer_id;
                    """,
                    (ctx["disaster_id"], ctx["hub_a"], ctx["hub_b"], ctx["item_id"]),
                )
                confirm_tid = int(cur.fetchone()[0])
                snap_dest = self._snapshot_ledger(cur, ctx["hub_b"], ctx["item_id"])

            test_conn._set_savepoint()
            approve_transfer(test_conn, confirm_tid, user_id=ctx["user_id"], actor_role="admin", disaster_id=ctx["disaster_id"])
            dispatch_transfer(
                test_conn,
                confirm_tid,
                user_id=ctx["user_id"],
                actor_hub_id=ctx["hub_a"],
                actor_role="hub_coordinator",
                disaster_id=ctx["disaster_id"],
            )
            confirm_transfer(
                test_conn,
                confirm_tid,
                user_id=ctx["user_id"],
                actor_hub_id=ctx["hub_b"],
                actor_role="hub_coordinator",
                disaster_id=ctx["disaster_id"],
            )
            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_b"], ctx["item_id"], snap_dest, ["transfer_in"], "confirm_transfer"
                )
                self.assertEqual(stock_delta, 20)
                self.assertEqual(batch_delta, 20)

        self._run_with_rollback(_body)

    def test_ledger_delta_run_allocation(self):
        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 50);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 50, CURRENT_DATE + 30);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                for req_qty in (15, 10):
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                        (ctx["disaster_id"], ctx["camp_id"], ctx["user_id"]),
                    )
                    req_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, %s, 0, 'approved');",
                        (req_id, ctx["item_id"], req_qty),
                    )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (ctx["disaster_id"], ctx["user_id"]),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 80.00, 1, '{}'::jsonb);",
                    (p_run_id, ctx["camp_id"]),
                )
                snap = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            run_allocation(test_conn, priority_run_id=p_run_id, user_id=ctx["user_id"], disaster_id=ctx["disaster_id"])

            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_a"], ctx["item_id"], snap, ["allocation", "allocation"], "run_allocation"
                )
                self.assertEqual(stock_delta, -25)
                self.assertEqual(batch_delta, -25)

        self._run_with_rollback(_body)

    def test_ledger_delta_writeoff_expired_batch(self):
        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 12, CURRENT_DATE - 1) RETURNING batch_id;",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                expired_batch_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 18, CURRENT_DATE + 10);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                snap = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": ctx["user_id"],
                "username": "audit_admin",
                "role": "admin",
                "hub_id": None,
                "camp_id": None,
                "disaster_id": ctx["disaster_id"],
            }
            with patch("routers.stock_router.get_conn", return_value=test_conn):
                resp = self.client.post(f"/stock/batches/{expired_batch_id}/writeoff")
            self.assertEqual(resp.status_code, 200)

            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur, ctx["hub_a"], ctx["item_id"], snap, ["manual_adjustment"], "writeoff_expired_batch"
                )
                self.assertEqual(stock_delta, -12)
                self.assertEqual(batch_delta, -12)

        self._run_with_rollback(_body)

    def test_ledger_delta_adjust_stock_known_batch_divergence_finding(self):
        """
        adjust_stock writes balanced stock + stock_movements deltas, while
        leaving stock_batches unchanged (KNOWN FINDING: batch-less stock change).
        """

        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 40);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 40, CURRENT_DATE + 20);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                snap = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            test_conn._set_savepoint()
            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": ctx["user_id"],
                "username": "audit_admin",
                "role": "admin",
                "hub_id": None,
                "camp_id": None,
                "disaster_id": ctx["disaster_id"],
            }
            with patch("routers.stock_router.get_conn", return_value=test_conn):
                resp = self.client.post(
                    "/stock/adjust",
                    data={
                        "hub_id": ctx["hub_a"],
                        "item_id": ctx["item_id"],
                        "change_qty": 15,
                        "reason": "Audit physical recount",
                    },
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 200)

            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur,
                    ctx["hub_a"],
                    ctx["item_id"],
                    snap,
                    ["manual_adjustment"],
                    "adjust_stock",
                    check_batch_parity=False,
                )
                self.assertEqual(stock_delta, 15)
                self.assertEqual(
                    batch_delta,
                    0,
                    "KNOWN FINDING (adjust_stock): adjusts stock.qty_available without modifying stock_batches",
                )
                self.assertNotEqual(
                    stock_delta,
                    batch_delta,
                    "KNOWN FINDING (adjust_stock): batch-less stock change expected to diverge from stock_batches",
                )

        self._run_with_rollback(_body)

    def test_ledger_delta_close_camp_known_batch_divergence_finding(self):
        """
        close_camp writes balanced stock + stock_movements refund deltas when cancelling
        planned allocations, without restoring stock_batches (KNOWN FINDING: stock vs batches divergence).
        """

        def _body(real_conn, test_conn, ctx):
            with real_conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 50);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 50, CURRENT_DATE + 30);",
                    (ctx["hub_a"], ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (ctx["disaster_id"], ctx["camp_id"], ctx["user_id"]),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 20, 0, 'approved');",
                    (req_id, ctx["item_id"]),
                )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (ctx["disaster_id"], ctx["user_id"]),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 80.00, 1, '{}'::jsonb);",
                    (p_run_id, ctx["camp_id"]),
                )

            test_conn._set_savepoint()
            run_allocation(test_conn, priority_run_id=p_run_id, user_id=ctx["user_id"], disaster_id=ctx["disaster_id"])

            with real_conn.cursor() as cur:
                snap = self._snapshot_ledger(cur, ctx["hub_a"], ctx["item_id"])

            app.dependency_overrides[get_current_user] = lambda: {
                "user_id": ctx["user_id"],
                "username": "audit_admin",
                "role": "admin",
                "hub_id": None,
                "camp_id": None,
                "disaster_id": ctx["disaster_id"],
            }
            with patch("routers.camps_router.get_conn", return_value=test_conn):
                resp = self.client.post(
                    f"/camps/{ctx['camp_id']}/close",
                    headers={"Accept": "application/json"},
                )
            self.assertEqual(resp.status_code, 200)

            with real_conn.cursor() as cur:
                stock_delta, batch_delta = self._measure_and_assert_ledger_delta(
                    cur,
                    ctx["hub_a"],
                    ctx["item_id"],
                    snap,
                    ["allocation_cancel_refund"],
                    "close_camp",
                    check_batch_parity=False,
                )
                self.assertEqual(stock_delta, 20)
                self.assertEqual(
                    batch_delta,
                    0,
                    "KNOWN FINDING (close_camp): refunds stock.qty_available without restoring stock_batches.qty_remaining",
                )
                self.assertNotEqual(
                    stock_delta,
                    batch_delta,
                    "KNOWN FINDING (close_camp): stock-versus-batches divergence expected",
                )

        self._run_with_rollback(_body)


if __name__ == "__main__":
    unittest.main()
