"""
test_demo_scenario.py (Owner: Member C)
=======================================
Verification tests for ``seed/demo_scenario.py --reset`` running safely inside
rolled-back transactions (or against the scratch DB when run explicitly).

Covers:
  - Repeat reset produces identical operational content (excluding timestamps/auto-IDs)
  - Permanent tables ``camps`` (6,377) and ``items`` (196) remain completely unchanged
  - ``stock``, ``stock_batches``, and ``stock_movements`` stay strictly matched
  - Exact officer1 -> 1490, officer2 -> 1586 single active assignment per officer
  - Missing ``hub2`` prints notice and completes cleanly without error; present ``hub2`` assigns Hub #2
  - Non-empty reset duration under 3 seconds
"""

import contextlib
import io
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn
from seed import demo_scenario


class _RolledBackDemoConnProxy:
    """Single-transaction proxy so test resets leave zero permanent changes."""

    def __init__(self, real_conn):
        self._conn = real_conn

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _snapshot_demo_content(cur):
    """Capture normalized content snapshot excluding timestamps and generated IDs."""
    cur.execute("SELECT COUNT(*) FROM camps;")
    camps_count = int(cur.fetchone()[0])

    cur.execute("SELECT COUNT(*) FROM items;")
    items_count = int(cur.fetchone()[0])

    cur.execute(
        """
        SELECT disaster_id, name, disaster_type, status
        FROM disasters
        ORDER BY disaster_id ASC;
        """
    )
    disasters = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT hub_id, disaster_id, office_id, status
        FROM disaster_hubs
        WHERE disaster_id = 1
        ORDER BY hub_id ASC;
        """
    )
    hubs = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT dc.camp_id, dc.status, dc.occupancy, dc.children_count, dc.elderly_count,
               dc.pregnant_count, dc.disabled_count, dc.damage_level, dc.access_difficulty,
               dc.damage_override,
               dc.opening_checklist_json,
               dc.damage_assessment_json
        FROM disaster_camps dc
        WHERE dc.disaster_id = 1
        ORDER BY dc.camp_id ASC;
        """
    )
    camps = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT cha.camp_id, cha.hub_id
        FROM camp_hub_assignments cha
        WHERE cha.disaster_id = 1 AND cha.assigned_to IS NULL
        ORDER BY cha.camp_id ASC;
        """
    )
    camp_hubs = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT u.username, coa.camp_id
        FROM camp_officer_assignments coa
        JOIN users u ON coa.user_id = u.user_id
        WHERE coa.disaster_id = 1 AND coa.assigned_to IS NULL
        ORDER BY u.username ASC;
        """
    )
    officer_assignments = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT u.username, hca.hub_id
        FROM hub_coordinator_assignments hca
        JOIN users u ON hca.user_id = u.user_id
        WHERE hca.disaster_id = 1 AND hca.assigned_to IS NULL
        ORDER BY u.username ASC;
        """
    )
    hub_assignments = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT camp_id, update_date, occupancy, children_count, elderly_count,
               pregnant_count, disabled_count, damage_level, access_difficulty
        FROM camp_daily_updates
        WHERE disaster_id = 1
        ORDER BY camp_id ASC, update_date ASC;
        """
    )
    daily_updates = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT s.hub_id, i.item_code, s.qty_available
        FROM stock s
        JOIN items i ON s.item_id = i.item_id
        WHERE s.hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1)
        ORDER BY s.hub_id ASC, i.item_code ASC;
        """
    )
    stock = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT sb.hub_id, i.item_code, sb.qty_remaining, sb.expiry_date
        FROM stock_batches sb
        JOIN items i ON sb.item_id = i.item_id
        WHERE sb.hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1)
        ORDER BY sb.hub_id ASC, i.item_code ASC, sb.expiry_date ASC NULLS LAST, sb.qty_remaining ASC;
        """
    )
    batches = [tuple(r) for r in cur.fetchall()]

    cur.execute(
        """
        SELECT sm.hub_id, i.item_code, sm.change_qty, sm.reason
        FROM stock_movements sm
        JOIN items i ON sm.item_id = i.item_id
        WHERE sm.hub_id IN (SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1)
        ORDER BY sm.hub_id ASC, i.item_code ASC, sm.reason ASC, sm.change_qty ASC;
        """
    )
    movements = [tuple(r) for r in cur.fetchall()]

    return {
        "camps_count": camps_count,
        "items_count": items_count,
        "disasters": disasters,
        "hubs": hubs,
        "camps": camps,
        "camp_hubs": camp_hubs,
        "officer_assignments": officer_assignments,
        "hub_assignments": hub_assignments,
        "daily_updates": daily_updates,
        "stock": stock,
        "batches": batches,
        "movements": movements,
    }


class TestDemoScenarioReset(unittest.TestCase):

    def test_repeat_reset_identical_catalog_intact_ledger_balanced_and_fast(self):
        conn = get_conn()
        try:
            proxy = _RolledBackDemoConnProxy(conn)
            with patch.object(demo_scenario, "_assert_demo_target", return_value="relief_demo"):
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM camps;")
                    orig_camps = int(cur.fetchone()[0])
                    cur.execute("SELECT COUNT(*) FROM items;")
                    orig_items = int(cur.fetchone()[0])
                    cur.execute("SELECT name FROM offices ORDER BY office_id ASC;")
                    orig_offices = [r[0] for r in cur.fetchall()]

                buf1 = io.StringIO()
                with contextlib.redirect_stdout(buf1):
                    s1 = demo_scenario.reset_demo_scenario(conn=proxy)
                with conn.cursor() as cur:
                    snap1 = _snapshot_demo_content(cur)

                # Dirty transient operational state before running second reset
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE disaster_camps SET occupancy = 999, damage_override = TRUE "
                        "WHERE disaster_id = 1 AND camp_id = 1490;"
                    )
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status) "
                        "VALUES (1, 1490, (SELECT user_id FROM users WHERE username = 'officer1'), 'pending');"
                    )

                buf2 = io.StringIO()
                with contextlib.redirect_stdout(buf2):
                    s2 = demo_scenario.reset_demo_scenario(conn=proxy)
                with conn.cursor() as cur:
                    snap2 = _snapshot_demo_content(cur)

                    # Confirm stock == SUM(stock_batches) == SUM(stock_movements) across every pair
                    cur.execute(
                        """
                        WITH b AS (
                            SELECT hub_id, item_id, COALESCE(SUM(qty_remaining), 0) AS b_sum
                            FROM stock_batches
                            GROUP BY hub_id, item_id
                        ),
                        m AS (
                            SELECT hub_id, item_id, COALESCE(SUM(change_qty), 0) AS m_sum
                            FROM stock_movements
                            GROUP BY hub_id, item_id
                        )
                        SELECT s.hub_id, s.item_id, s.qty_available,
                               COALESCE(b.b_sum, 0), COALESCE(m.m_sum, 0)
                        FROM stock s
                        LEFT JOIN b ON b.hub_id = s.hub_id AND b.item_id = s.item_id
                        LEFT JOIN m ON m.hub_id = s.hub_id AND m.item_id = s.item_id
                        WHERE s.qty_available <> COALESCE(b.b_sum, 0)
                           OR s.qty_available <> COALESCE(m.m_sum, 0);
                        """
                    )
                    ledger_mismatches = cur.fetchall()

                    # Confirm 48h expiring perishable batch exists on MF02 at Hub 1
                    cur.execute(
                        """
                        SELECT COUNT(*)
                        FROM stock_batches sb
                        JOIN items i ON sb.item_id = i.item_id
                        WHERE sb.hub_id = 1
                          AND i.item_code = 'MF02'
                          AND sb.qty_remaining > 0
                          AND sb.expiry_date IS NOT NULL
                          AND sb.expiry_date >= CURRENT_DATE
                          AND sb.expiry_date <= CURRENT_DATE + 2;
                        """
                    )
                    exp48_cnt = int(cur.fetchone()[0])

                    # Confirm offices were NOT renamed
                    cur.execute("SELECT name FROM offices ORDER BY office_id ASC;")
                    after_offices = [r[0] for r in cur.fetchall()]

                self.assertEqual(snap1, snap2)
                self.assertEqual(snap1["camps_count"], orig_camps)
                self.assertEqual(snap1["items_count"], orig_items)
                self.assertEqual(after_offices, orig_offices)
                self.assertEqual(len(snap1["camps"]), 8)
                self.assertEqual([h[0] for h in snap1["hubs"]], [1, 2, 3])
                self.assertEqual(len(snap1["daily_updates"]), 24)
                self.assertEqual(snap1["officer_assignments"], [("officer1", 1490), ("officer2", 1586)])
                self.assertEqual(ledger_mismatches, [])
                self.assertGreaterEqual(exp48_cnt, 1)
                self.assertLess(s1["elapsed_ms"], 3000.0)
                self.assertLess(s2["elapsed_ms"], 3000.0)
        finally:
            conn.rollback()
            conn.close()

    def test_missing_hub2_handled_and_present_hub2_assigned(self):
        conn = get_conn()
        try:
            proxy = _RolledBackDemoConnProxy(conn)
            with patch.object(demo_scenario, "_assert_demo_target", return_value="relief_demo"):
                with conn.cursor() as cur:
                    cur.execute("SELECT user_id FROM users WHERE username = 'hub2';")
                    had_hub2 = cur.fetchone() is not None
                    if had_hub2:
                        cur.execute("DELETE FROM hub_coordinator_assignments WHERE user_id = (SELECT user_id FROM users WHERE username = 'hub2');")
                        cur.execute("DELETE FROM users WHERE username = 'hub2';")

                # Case 1: hub2 absent -> notice printed, reset succeeds, hub2_assigned=False
                out_missing = io.StringIO()
                with contextlib.redirect_stdout(out_missing):
                    res_missing = demo_scenario.reset_demo_scenario(conn=proxy)
                self.assertFalse(res_missing["hub2_assigned"])
                self.assertIn("hub2", out_missing.getvalue().lower())

                # Case 2: hub2 present -> assigned to Hub #2 cleanly
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO users (username, full_name, password_hash, role, district_id, active)
                        VALUES ('hub2', 'Kottayam Hub Coordinator', 'x', 'hub_coordinator',
                                (SELECT district_id FROM districts WHERE LOWER(name) = 'kottayam' LIMIT 1), TRUE)
                        ON CONFLICT (username) DO UPDATE SET role = 'hub_coordinator', active = TRUE;
                        """
                    )
                out_present = io.StringIO()
                with contextlib.redirect_stdout(out_present):
                    res_present = demo_scenario.reset_demo_scenario(conn=proxy)
                self.assertTrue(res_present["hub2_assigned"])
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT hca.hub_id
                        FROM hub_coordinator_assignments hca
                        JOIN users u ON hca.user_id = u.user_id
                        WHERE hca.disaster_id = 1 AND u.username = 'hub2' AND hca.assigned_to IS NULL;
                        """
                    )
                    rows = cur.fetchall()
                self.assertEqual(rows, [(2,)])
        finally:
            conn.rollback()
            conn.close()


class TestDemoResetDatabaseGuard(unittest.TestCase):
    """Mocked unit tests for demo reset database target and CLI confirmation guards."""

    @staticmethod
    def _mock_conn_with_db(db_name: str):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        cur.fetchone.return_value = (db_name,)
        return conn, cur

    def test_assert_demo_target_rejects_non_demo_databases(self):
        for bad_db in ("relief_db", "postgres"):
            with self.subTest(database_name=bad_db):
                with self.assertRaises(SystemExit) as ctx:
                    demo_scenario._assert_demo_target(bad_db)
                self.assertIn("relief_demo", str(ctx.exception))

    def test_assert_demo_target_accepts_relief_demo(self):
        self.assertEqual(demo_scenario._assert_demo_target("relief_demo"), "relief_demo")

    def test_cli_reset_without_confirm_db_exits_before_any_delete(self):
        with patch("seed.demo_scenario.get_conn") as mock_get_conn:
            with self.assertRaises(SystemExit):
                demo_scenario.main(["--reset"])
        mock_get_conn.assert_not_called()

    def test_cli_confirm_db_mismatch_exits_before_any_delete(self):
        # Case 1: current_database() is relief_demo, --confirm-db has typo/wrong name
        conn1, cur1 = self._mock_conn_with_db("relief_demo")
        with patch("seed.demo_scenario.get_conn", return_value=conn1):
            with self.assertRaises(SystemExit):
                demo_scenario.main(["--reset", "--confirm-db", "relief_db"])

        executed_sqls1 = [c.args[0] for c in cur1.execute.call_args_list]
        self.assertEqual(executed_sqls1, ["SELECT current_database();"])
        self.assertFalse(any("DELETE" in s.upper() for s in executed_sqls1))
        conn1.commit.assert_not_called()
        conn1.rollback.assert_called_once()
        conn1.close.assert_called_once()

        # Case 2: current_database() is non-demo DB, --confirm-db matches it -> still blocked by _assert_demo_target
        conn2, cur2 = self._mock_conn_with_db("relief_db")
        with patch("seed.demo_scenario.get_conn", return_value=conn2):
            with self.assertRaises(SystemExit):
                demo_scenario.main(["--reset", "--confirm-db", "relief_db"])

        executed_sqls2 = [c.args[0] for c in cur2.execute.call_args_list]
        self.assertEqual(executed_sqls2, ["SELECT current_database();"])
        self.assertFalse(any("DELETE" in s.upper() for s in executed_sqls2))
        conn2.commit.assert_not_called()
        conn2.rollback.assert_called_once()
        conn2.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
