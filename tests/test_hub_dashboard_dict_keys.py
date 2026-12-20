"""Regression tests for dict-key lookups colliding with dict methods in hub_dashboard.html."""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from deps import make_session_payload, serializer
from main import app


def _mock_conn(fetchone_seq=None, fetchall_seq=None):
    cur = MagicMock()
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False
    cur.fetchone.side_effect = list(fetchone_seq or [])
    cur.fetchall.side_effect = list(fetchall_seq or [])
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


def _sample_hub_context():
    now = datetime(2026, 12, 20, 10, 30, tzinfo=timezone.utc)
    hub = {
        "hub_id": 5,
        "disaster_id": 1,
        "office_id": 10,
        "status": "active",
        "active": True,
        "name": "Ernakulam Central Depot",
        "office_type": "district_depot",
        "district": "Ernakulam",
        "address": "Civil Station, Kakkanad",
        "latitude": 9.9816,
        "longitude": 76.2999,
    }
    all_hubs = [
        {"hub_id": 5, "name": "Ernakulam Central Depot", "district": "Ernakulam", "status": "active"},
    ]
    stock_items = [
        {
            "hub_id": 5,
            "item_id": 1,
            "qty_available": 120,
            "updated_at": now,
            "item_code": "RICE-01",
            "item_name": "Fortified Rice",
            "unit": "kg",
            "category_code": "FOOD",
            "group_kind": "core",
            "emergency_eligible": True,
            "perishable": False,
        }
    ]
    all_items = [
        {"item_id": 1, "item_code": "RICE-01", "name": "Fortified Rice", "unit": "kg"},
    ]
    hub_requirements = []
    incoming_donations = [
        {
            "donation_id": 42,
            "donor_id": 9,
            "status": "hub_assigned",
            "created_at": now,
            "expires_at": None,
            "donor_name": "Kerala Relief Trust",
            "donor_district": "Ernakulam",
            "items": [
                {
                    "item_name": "ORS Oral Rehydration Pack",
                    "item_code": "MED-ORS",
                    "unit": "box",
                    "qty": 35,
                    "expiry_date": "2027-06-30",
                },
                {
                    "item_name": "Clean Drinking Water",
                    "item_code": "WTR-20L",
                    "unit": "jar",
                    "qty": 50,
                    "expiry_date": None,
                },
            ],
        },
        {
            "donation_id": 43,
            "donor_id": 11,
            "status": "pledged",
            "created_at": now,
            "expires_at": None,
            "donor_name": "Empty Line Donor",
            "donor_district": "Kottayam",
            "items": None,
        },
    ]
    planned_allocations = []
    recent_movements = []
    expiring_batches = [
        {
            "batch_id": 7,
            "item_code": "MILK-01",
            "item_name": "UHT Milk",
            "qty_remaining": 20,
            "expiry_date": date(2026, 12, 21),
        }
    ]
    return (
        [{"disaster_id": 1}, hub],
        [
            all_hubs,
            stock_items,
            all_items,
            hub_requirements,
            incoming_donations,
            planned_allocations,
            recent_movements,
            expiring_batches,
        ],
    )


class TestHubDashboardDictKeys(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.client = TestClient(app)
        self.admin_user = {
            "user_id": 1,
            "username": "admin1",
            "full_name": "Control Admin",
            "role": "admin",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": None,
            "district": "Ernakulam",
        }
        self.hub_coord_user = {
            "user_id": 2,
            "username": "hubcoord1",
            "full_name": "Hub Coordinator",
            "role": "hub_coordinator",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": 5,
            "district": "Ernakulam",
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _auth_cookie(self, user):
        return serializer.dumps(make_session_payload(user))

    def _get_stock_as(self, user, url="/stock"):
        fetchone_seq, fetchall_seq = _sample_hub_context()
        conn, _ = _mock_conn(fetchone_seq=fetchone_seq, fetchall_seq=fetchall_seq)
        cookie = self._auth_cookie(user)
        with patch("deps._resolve_user_from_db", return_value=user), patch(
            "routers.stock_router.get_conn", return_value=conn
        ):
            return self.client.get(url, cookies={"session_user": cookie})

    def test_stock_renders_incoming_donation_items_as_hub_coordinator(self):
        resp = self._get_stock_as(self.hub_coord_user)
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("ORS Oral Rehydration Pack", html)
        self.assertIn("MED-ORS", html)
        self.assertIn("Clean Drinking Water", html)
        self.assertIn("WTR-20L", html)
        self.assertIn("Kerala Relief Trust", html)
        self.assertIn("2027-06-30", html)

    def test_stock_renders_incoming_donation_items_as_admin(self):
        resp = self._get_stock_as(self.admin_user, url="/stock?hub_id=5")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("ORS Oral Rehydration Pack", html)
        self.assertIn("MED-ORS", html)
        self.assertIn("Clean Drinking Water", html)
        self.assertIn("WTR-20L", html)
        self.assertIn("Kerala Relief Trust", html)
        self.assertIn("2027-06-30", html)


if __name__ == "__main__":
    unittest.main()
