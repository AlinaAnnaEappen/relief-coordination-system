"""UI tests for hub_dashboard.html, allocation_results.html, and hub_transfers.html."""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from jinja2 import Environment, FileSystemLoader

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from deps import make_session_payload, serializer
from main import app

_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def _make_jinja_env() -> Environment:
    return Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)), autoescape=True)


def _mock_conn(fetchone_seq=None, fetchall_seq=None):
    cur = MagicMock()
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False
    cur.fetchone.side_effect = list(fetchone_seq or [])
    cur.fetchall.side_effect = list(fetchall_seq or [])
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


class TestHubDashboardUI(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.env = _make_jinja_env()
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
        self.client = TestClient(app)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _auth_cookie(self, user):
        return serializer.dumps(make_session_payload(user))

    def test_hub_dashboard_renders_with_no_hub_via_route(self):
        conn, _ = _mock_conn(
            fetchone_seq=[{"disaster_id": 1}],
            fetchall_seq=[
                [],  # all_hubs
                [],  # stock_items
                [],  # all_items
                [],  # hub_requirements
                [],  # incoming_donations
                [],  # planned_allocations
                [],  # recent_movements
            ],
        )
        cookie = self._auth_cookie(self.admin_user)
        with patch("deps._resolve_user_from_db", return_value=self.admin_user), patch(
            "routers.stock_router.get_conn", return_value=conn
        ):
            resp = self.client.get("/stock", cookies={"session_user": cookie})

        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("No Active Hub Available", html)
        self.assertIn('href="/hubs"', html)
        self.assertNotIn("hub-location-meta", html)
        self.assertNotIn("Expiring in 2 days", html)

    def test_hub_dashboard_skips_map_without_coords_and_handles_missing_expiring_batches(self):
        tpl = self.env.get_template("hub_dashboard.html")
        html = tpl.render(
            hub={
                "hub_id": 5,
                "name": "Ernakulam Depot",
                "district": "Ernakulam",
                "address": "Civil Station",
                "latitude": None,
                "longitude": None,
            },
            all_hubs=[],
            stock_items=[],
            all_items=[],
            incoming_donations=[],
            planned_allocations=[],
            recent_movements=[],
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            effective_hub_id=5,
        )
        self.assertIn("Ernakulam Depot", html)
        self.assertNotIn("hub-location-meta", html)
        self.assertNotIn("GPS:", html)
        self.assertNotIn("Expiring in 2 days", html)

    def test_hub_dashboard_shows_expiring_batches_when_present(self):
        tpl = self.env.get_template("hub_dashboard.html")
        html = tpl.render(
            hub={
                "hub_id": 5,
                "name": "Ernakulam Depot",
                "district": "Ernakulam",
                "address": "Civil Station",
                "latitude": 9.9816,
                "longitude": 76.2999,
            },
            all_hubs=[],
            stock_items=[],
            all_items=[],
            incoming_donations=[],
            planned_allocations=[],
            recent_movements=[],
            expiring_batches=[
                {
                    "batch_id": 12,
                    "item_name": "Milk Powder",
                    "item_code": "MILK-01",
                    "qty_remaining": 15,
                    "unit": "pack",
                    "expiry_date": date(2026, 12, 20),
                }
            ],
            user=self.admin_user,
            current_user=self.admin_user,
            is_admin=True,
            effective_hub_id=5,
        )
        self.assertIn("Expiring in 2 days", html)
        self.assertIn("Milk Powder", html)
        self.assertIn("#12", html)
        self.assertIn("2026-12-20", html)
        self.assertIn("hub-location-meta", html)


class TestAllocationResultsUI(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.env = _make_jinja_env()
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
        self.client = TestClient(app)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _auth_cookie(self, user):
        return serializer.dumps(make_session_payload(user))

    def _sample_row(self):
        return {
            "allocation_id": 101,
            "run_id": 7,
            "camp_id": 4,
            "camp_name": "Aluva Relief Camp",
            "camp_district": "Ernakulam",
            "hub_id": 2,
            "hub_name": "Kochi Central Hub",
            "hub_district": "Ernakulam",
            "item_id": 9,
            "item_code": "RICE-10",
            "item_name": "Rice",
            "unit": "kg",
            "qty": 50,
            "status": "planned",
            "created_at": datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc),
        }

    def test_allocation_results_shows_rows_and_pagination_when_run_is_none(self):
        conn, _ = _mock_conn(
            fetchone_seq=[{"disaster_id": 1}, {"total_count": 75}],
            fetchall_seq=[[self._sample_row()]],
        )
        cookie = self._auth_cookie(self.admin_user)
        with patch("deps._resolve_user_from_db", return_value=self.admin_user), patch(
            "routers.allocation_router.get_conn", return_value=conn
        ):
            resp = self.client.get(
                "/allocation?camp_id=4&page=1&per_page=50",
                cookies={"session_user": cookie},
            )

        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("#101", html)
        self.assertIn("Aluva Relief Camp", html)
        self.assertIn("Kochi Central Hub", html)
        self.assertIn("Rice", html)
        self.assertIn("50 kg", html)
        # Run details hidden because run is None
        self.assertNotIn("Allocation Run ID:", html)
        self.assertNotIn("No Allocation Run Executed Yet", html)
        # Pagination summary and Next link keeping filter + per_page
        self.assertIn("75 total allocations", html)
        self.assertIn("50/page", html)
        self.assertIn("page=2&amp;per_page=50&amp;camp_id=4", html)

    def test_allocation_results_clamps_per_page_and_handles_empty_rows(self):
        tpl = self.env.get_template("allocation_results.html")
        html = tpl.render(
            run=None,
            allocations=[],
            camps_summary=[],
            shortages=[],
            user=self.admin_user,
            current_user=self.admin_user,
            total_count=0,
            total_pages=1,
            page=1,
            per_page=100,
        )
        self.assertIn("No Allocation Run Executed Yet", html)
        self.assertIn("0 total allocations", html)
        self.assertIn("50/page", html)


class TestHubTransfersUI(unittest.TestCase):
    def setUp(self):
        self.env = _make_jinja_env()
        self.tpl = self.env.get_template("hub_transfers.html")

    def _transfer_row(self, transfer_id=10, status="approved", allowed_actions=None):
        return {
            "transfer_id": transfer_id,
            "from_hub_id": 1,
            "from_hub_name": "Kochi Hub",
            "to_hub_id": 2,
            "to_hub_name": "Thrissur Hub",
            "item_id": 5,
            "item_code": "WTR-01",
            "item_name": "Drinking Water",
            "unit": "L",
            "qty": 200,
            "status": status,
            "reason": "Rebalance surplus",
            "suggested_at": datetime(2026, 12, 19, 8, 30, tzinfo=timezone.utc),
            "allowed_actions": allowed_actions if allowed_actions is not None else [],
        }

    def test_renders_button_only_for_allowed_actions_ignoring_role(self):
        # Intentionally pass user_role='admin' while allowed_actions=['dispatch']
        # to prove buttons are driven strictly by allowed_actions, never role.
        html = self.tpl.render(
            user_role="admin",
            user_hub_id=None,
            user={"role": "admin", "hub_id": None},
            current_user={"role": "admin", "hub_id": None},
            total_count=1,
            total_pages=1,
            page=1,
            per_page=20,
            status="approved",
            transfers=[self._transfer_row(transfer_id=42, status="approved", allowed_actions=["dispatch"])],
        )
        self.assertIn('data-action="dispatch"', html)
        self.assertIn('data-transfer-id="42"', html)
        self.assertNotIn('data-action="approve"', html)
        self.assertNotIn('data-action="confirm"', html)
        self.assertNotIn('data-action="cancel"', html)
        self.assertIn('href="/transfers?per_page=20"', html)

    def test_renders_no_action_buttons_when_allowed_actions_empty(self):
        html = self.tpl.render(
            user_role="admin",
            user_hub_id=None,
            user={"role": "admin", "hub_id": None},
            current_user={"role": "admin", "hub_id": None},
            total_count=1,
            total_pages=1,
            page=1,
            per_page=50,
            status=None,
            transfers=[self._transfer_row(transfer_id=7, status="completed", allowed_actions=[])],
        )
        self.assertIn("Transfer #7", html)
        self.assertIn("Kochi Hub", html)
        self.assertIn("Thrissur Hub", html)
        self.assertNotIn('data-action="approve"', html)
        self.assertNotIn('data-action="dispatch"', html)
        self.assertNotIn('data-action="confirm"', html)
        self.assertNotIn('data-action="cancel"', html)

    def test_empty_state_and_pagination_preserve_status_and_per_page(self):
        html = self.tpl.render(
            user_role="hub_coordinator",
            user_hub_id=2,
            total_count=30,
            total_pages=3,
            page=2,
            per_page=10,
            status="dispatched",
            transfers=[],
        )
        self.assertIn("No transfers found", html)
        self.assertIn("Page", html)
        self.assertIn("30 total transfers", html)
        self.assertIn('href="/transfers?page=1&amp;per_page=10&amp;status=dispatched"', html)
        self.assertIn('href="/transfers?page=3&amp;per_page=10&amp;status=dispatched"', html)

    def test_template_does_not_gate_actions_on_role(self):
        src = (_TEMPLATES_DIR / "hub_transfers.html").read_text(encoding="utf-8")
        self.assertNotIn("user_role", src)
        self.assertNotIn(".role", src)


if __name__ == "__main__":
    unittest.main()
