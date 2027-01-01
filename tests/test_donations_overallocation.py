"""Mocked unit tests for POST /donations camp over-allocation guard."""

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from deps import make_session_payload, serializer
from main import app


class TestDonationsOverallocationGuard(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.donor_cookie = serializer.dumps(
            make_session_payload({"user_id": 4, "username": "donor1", "role": "donor"})
        )

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    @staticmethod
    def _mock_user_resolver(user_id: int):
        if user_id == 4:
            return {
                "user_id": 4,
                "username": "donor1",
                "full_name": "Donor One",
                "role": "donor",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": "Alappuzha",
            }
        return None

    @staticmethod
    def _make_conn():
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        return conn, cur

    @staticmethod
    def _executed_sql(cur) -> list[str]:
        return [c[0][0] for c in cur.execute.call_args_list]

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_camp_pledge_within_remaining_succeeds_and_checks_lock_order(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        # Sequence:
        # 1. _resolve_target_disaster_id -> {"disaster_id": 1}
        # 2. camps -> {"camp_id": 1, "name": "Camp A"}
        # 3. disaster_camps -> {"status": "open"}
        # 4. items fetchall -> [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}]
        # 5. pg_advisory_xact_lock -> no fetch
        # 6. request_items FOR UPDATE fetchall -> [{"request_item_id": 101, "item_id": 10, "qty_requested": 50, "qty_allocated": 10, "escalated": False, "created_at": "2026-12-01"}]
        # 7. active pledges fetchall -> [{"item_id": 10, "pledged_qty": 15}] (remaining = 50 - 10 - 15 = 25)
        # 8. INSERT donations fetchone
        # 9. INSERT donation_items fetchone
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"camp_id": 1, "name": "Camp A"},
            {"status": "open"},
            {"donation_id": 77, "disaster_id": 1, "donor_id": 4, "destination_type": "camp", "status": "pledged", "assigned_hub_id": None, "assigned_camp_id": 1, "expires_at": "2026-12-12T00:00:00Z", "created_at": "2026-12-11T00:00:00Z"},
            {"donation_item_id": 88, "donation_id": 77, "item_id": 10, "request_item_id": 101, "qty": 25, "expiry_date": None},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
            [{"request_item_id": 101, "item_id": 10, "qty_requested": 50, "qty_allocated": 10, "escalated": False, "created_at": "2026-12-01"}],
            [{"item_id": 10, "pledged_qty": 15}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": 10, "qty": 25}]},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        self.assertEqual(resp.json()["items"][0]["request_item_id"], 101)
        conn.commit.assert_called_once()

        sqls = self._executed_sql(cur)
        lock_indices = [
            i for i, s in enumerate(sqls)
            if "pg_advisory_xact_lock" in s or "FOR UPDATE" in s.upper()
        ]
        self.assertEqual(len(lock_indices), 2)
        self.assertIn("pg_advisory_xact_lock(hashtext('run_allocation'), %s)", sqls[lock_indices[0]])
        self.assertIn("FROM request_items ri", sqls[lock_indices[1]])
        self.assertIn("ORDER BY ri.request_item_id ASC", sqls[lock_indices[1]])
        self.assertIn("FOR UPDATE OF ri", sqls[lock_indices[1]])
        for s in sqls:
            if "FROM donation_items" in s or "FROM donations" in s:
                self.assertNotIn("FOR UPDATE", s.upper())
            if "FROM donation_items di" in s and "JOIN donations d" in s:
                self.assertIn("d.expires_at IS NULL OR d.expires_at > now()", s)
                self.assertNotIn("request_item_id IS NOT NULL", s)

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_camp_pledge_over_remaining_returns_409_and_inserts_nothing(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        # qty_requested=50, qty_allocated=10, active_pledged=15 -> remaining=25; pledge 26 -> 409
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"camp_id": 1, "name": "Camp A"},
            {"status": "open"},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
            [{"request_item_id": 101, "item_id": 10, "qty_requested": 50, "qty_allocated": 10, "escalated": False, "created_at": "2026-12-01"}],
            [{"item_id": 10, "pledged_qty": 15}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": 10, "qty": 26}]},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["detail"], "Pledge for 'Rice' (26) exceeds remaining camp need (25).")
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        for s in self._executed_sql(cur):
            self.assertNotIn("INSERT INTO donations", s)
            self.assertNotIn("INSERT INTO donation_items", s)

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_two_open_requests_add_up_and_expired_pledges_excluded(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        # Two open requests: (30 - 5) + (20 - 0) = 45; expired pledge excluded -> active_pledged = 0
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"camp_id": 1, "name": "Camp A"},
            {"status": "open"},
            {"donation_id": 91, "disaster_id": 1, "donor_id": 4, "destination_type": "camp", "status": "pledged", "assigned_hub_id": None, "assigned_camp_id": 1, "expires_at": "2026-12-12T00:00:00Z", "created_at": "2026-12-11T00:00:00Z"},
            {"donation_item_id": 92, "donation_id": 91, "item_id": 10, "request_item_id": 101, "qty": 45, "expiry_date": None},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
            [
                {"request_item_id": 101, "item_id": 10, "qty_requested": 30, "qty_allocated": 5, "escalated": False, "created_at": "2026-12-01"},
                {"request_item_id": 102, "item_id": 10, "qty_requested": 20, "qty_allocated": 0, "escalated": False, "created_at": "2026-12-02"},
            ],
            [],  # no active (non-expired) pledges
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": 10, "qty": 45}]},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        conn.commit.assert_called_once()

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_unlinked_active_pledge_reduces_remaining(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        # 30 requested, 0 allocated, 20 active unlinked pledge -> 10 remaining; pledging 15 -> 409
        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"camp_id": 1, "name": "Camp A"},
            {"status": "open"},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
            [{"request_item_id": 101, "item_id": 10, "qty_requested": 30, "qty_allocated": 0, "escalated": False, "created_at": "2026-12-01"}],
            [{"item_id": 10, "pledged_qty": 20}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": 10, "qty": 15}]},
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["detail"], "Pledge for 'Rice' (15) exceeds remaining camp need (10).")

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_explicit_request_item_id_outside_locked_set_returns_400(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"camp_id": 1, "name": "Camp A"},
            {"status": "open"},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
            [{"request_item_id": 101, "item_id": 10, "qty_requested": 30, "qty_allocated": 0, "escalated": False, "created_at": "2026-12-01"}],
            [],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "camp", "camp_id": 1, "items": [{"item_id": 10, "qty": 5, "request_item_id": 999}]},
        )
        self.assertEqual(resp.status_code, 400)
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()

    @patch("routers.donors_router.get_conn")
    @patch("deps._resolve_user_from_db", side_effect=_mock_user_resolver.__func__)
    def test_hub_pledge_is_not_locked_or_blocked(self, _mock_res, mock_get_conn):
        conn, cur = self._make_conn()
        mock_get_conn.return_value = conn

        cur.fetchone.side_effect = [
            {"disaster_id": 1},
            {"hub_id": 2, "disaster_id": 1, "status": "active"},
            {"donation_id": 55, "disaster_id": 1, "donor_id": 4, "destination_type": "hub", "status": "pledged", "assigned_hub_id": 2, "assigned_camp_id": None, "expires_at": "2026-12-12T00:00:00Z", "created_at": "2026-12-11T00:00:00Z"},
            {"donation_item_id": 56, "donation_id": 55, "item_id": 10, "request_item_id": None, "qty": 500, "expiry_date": None},
        ]
        cur.fetchall.side_effect = [
            [{"item_id": 10, "name": "Rice", "perishable": "No", "active": True}],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.donor_cookie)
        resp = client.post(
            "/donations",
            json={"destination_type": "hub", "hub_id": 2, "items": [{"item_id": 10, "qty": 500}]},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        for s in self._executed_sql(cur):
            self.assertNotIn("pg_advisory_xact_lock", s)
            self.assertNotIn("FOR UPDATE", s.upper())


if __name__ == "__main__":
    unittest.main()
