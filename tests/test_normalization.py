"""
test_normalization.py (Owner: Member A)
========================================
Integration tests verifying Phase 2 Task 1 database normalization:
- item_groups table and items.group_code FK (group_kind removed from items)
- districts table and camps/hubs/users district_id FKs (6,377 camps preserved)
- camp_daily_updates table and unique (camp_id, update_date) constraint
- stock_movements split donation_id / allocation_id FKs and CHECK constraint
"""

import os
import sys
import unittest
import psycopg2

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn
from fastapi.testclient import TestClient
from main import app
from deps import serializer, make_session_payload
import config


def _db_available() -> bool:
    try:
        conn = get_conn()
        conn.close()
        return True
    except Exception:
        return False


@unittest.skipUnless(_db_available(), "PostgreSQL database not reachable")
class TestPhase2Normalization(unittest.TestCase):

    def test_item_groups_normalized(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*), count(*) FILTER (WHERE kind = 'core'), count(*) FILTER (WHERE kind = 'extended') FROM item_groups;")
                total, core, ext = cur.fetchone()
                self.assertEqual(total, 14)
                self.assertEqual(core, 6)
                self.assertEqual(ext, 8)

                # group_kind column must no longer exist on items
                cur.execute(
                    "SELECT count(*) FROM information_schema.columns WHERE table_name = 'items' AND column_name = 'group_kind';"
                )
                self.assertEqual(cur.fetchone()[0], 0)
        finally:
            conn.close()

    def test_districts_normalized_and_6377_camps_preserved(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM districts;")
                self.assertGreaterEqual(cur.fetchone()[0], 14)

                cur.execute("SELECT count(*) FROM camps;")
                self.assertEqual(cur.fetchone()[0], 6377)

                # Redundant text district columns must be removed; users must not hold camp_id/hub_id
                for tbl in ("camps", "offices", "users"):
                    cur.execute(
                        "SELECT count(*) FROM information_schema.columns WHERE table_name = %s AND column_name = 'district';",
                        (tbl,),
                    )
                    self.assertEqual(cur.fetchone()[0], 0, f"{tbl}.district should be normalized to district_id")

                cur.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'users';"
                )
                user_cols = {r[0] for r in cur.fetchall()}
                self.assertNotIn("camp_id", user_cols)
                self.assertNotIn("hub_id", user_cols)

                # Multi-disaster, permanent offices, and temporary assignment tables must exist
                for tbl in (
                    "disasters",
                    "disaster_camps",
                    "offices",
                    "disaster_hubs",
                    "camp_hub_assignments",
                    "camp_officer_assignments",
                    "hub_coordinator_assignments",
                    "hub_transfers",
                    "stock_batches",
                    "otp_tokens",
                ):
                    cur.execute("SELECT to_regclass(%s);", (f"public.{tbl}",))
                    self.assertIsNotNone(cur.fetchone()[0], f"Table {tbl} must exist after migration 003")
        finally:
            conn.close()

    def test_camp_daily_updates_exists_and_upserts(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO camp_daily_updates (disaster_id, camp_id, update_date, occupancy, damage_level, access_difficulty)
                    VALUES (1, 1, '2026-12-07', 20, 2, 2)
                    ON CONFLICT (disaster_id, camp_id, update_date) DO UPDATE SET occupancy = EXCLUDED.occupancy;
                    """
                )
                cur.execute(
                    "SELECT occupancy FROM camp_daily_updates WHERE disaster_id = 1 AND camp_id = 1 AND update_date = '2026-12-07';"
                )
                self.assertEqual(cur.fetchone()[0], 20)
                conn.rollback()
        finally:
            conn.close()

    def test_authentic_kerala_camp_capacities_preserved(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT camp_id, capacity, lsg FROM camps WHERE camp_id IN (1, 2) ORDER BY camp_id;")
                rows = cur.fetchall()
                self.assertEqual(rows[0][1], 30)   # Gov HWLPS Kaithottukonam real capacity
                self.assertEqual(rows[1][1], 50)   # Gov UPS Kunnathukal real capacity
                self.assertEqual(rows[0][2], "Kunnathukal")
        finally:
            conn.close()

    def test_stock_movements_split_fks_and_check_constraint(self):
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                # ref_id must be gone; donation_id, allocation_id, and transfer_id must exist
                cur.execute(
                    """
                    SELECT column_name FROM information_schema.columns
                    WHERE table_name = 'stock_movements';
                    """
                )
                cols = {r[0] for r in cur.fetchall()}
                self.assertNotIn("ref_id", cols)
                self.assertIn("donation_id", cols)
                self.assertIn("allocation_id", cols)
                self.assertIn("transfer_id", cols)

                # Attempting donation_received with NULL donation_id must fail CHECK constraint
                with self.assertRaises(psycopg2.IntegrityError):
                    cur.execute(
                        """
                        INSERT INTO stock_movements (hub_id, item_id, change_qty, reason, donation_id, allocation_id, transfer_id)
                        VALUES (1, 1, 10, 'donation_received', NULL, NULL, NULL);
                        """
                    )
                conn.rollback()
        finally:
            conn.close()

    def test_normalized_endpoints_return_200(self):
        orig = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        try:
            client = TestClient(app)
            token = serializer.dumps(make_session_payload({
                "user_id": 1,
                "username": "admin1",
                "role": "admin",
            }))
            client.cookies.set("session_user", token)

            r_items = client.get("/items?format=json")
            self.assertEqual(r_items.status_code, 200)
            self.assertEqual(len(r_items.json()), 196)

            r_camps = client.get("/camps?format=json")
            self.assertEqual(r_camps.status_code, 200)
            self.assertEqual(len(r_camps.json()), 6377)

            r_hubs = client.get("/hubs?format=json")
            self.assertEqual(r_hubs.status_code, 200)
            self.assertEqual(len(r_hubs.json()), 3)

            r_stock = client.get("/stock?format=json")
            self.assertEqual(r_stock.status_code, 200)
        finally:
            config.DEV_BYPASS_LOGIN = orig


if __name__ == "__main__":
    unittest.main()

