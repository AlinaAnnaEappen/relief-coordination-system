"""Mocked UI and RBAC tests for multi-disaster switcher/close UI and camp hub-block toggle."""

import os
import sys
import unittest
from datetime import datetime, timezone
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


class _BaseMultiDisasterUITest(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.env = _make_jinja_env()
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
        self.officer_user = {
            "user_id": 3,
            "username": "officer1",
            "full_name": "Camp Officer",
            "role": "camp_officer",
            "disaster_id": 1,
            "camp_id": 10,
            "hub_id": None,
            "district": "Ernakulam",
        }
        self.coord_user = {
            "user_id": 2,
            "username": "hubcoord1",
            "full_name": "Hub Coordinator",
            "role": "hub_coordinator",
            "disaster_id": 1,
            "camp_id": None,
            "hub_id": 1,
            "district": "Ernakulam",
        }

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _cookie_for(self, user):
        return {"session_user": serializer.dumps(make_session_payload(user))}


class TestAdminDisastersUI(_BaseMultiDisasterUITest):
    def test_template_renders_active_banner_confirm_and_disabled_activate_hint(self):
        now = datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc)
        active = {
            "disaster_id": 1,
            "name": "Kerala Floods 2026",
            "disaster_type": "flood",
            "status": "active",
            "started_at": now,
            "ended_at": None,
        }
        closed = {
            "disaster_id": 2,
            "name": "Wayanad Landslide 2027",
            "disaster_type": "landslide",
            "status": "closed",
            "started_at": now,
            "ended_at": now,
        }
        tmpl = self.env.get_template("admin_disasters.html")
        html = tmpl.render(
            request=None,
            user=self.admin_user,
            current_user=self.admin_user,
            tab="disasters",
            active_disaster=active,
            disasters=[active, closed],
            page=1,
            per_page=50,
            total_count=2,
            total_pages=1,
        )
        self.assertIn("Active: #1 Kerala Floods 2026", html)
        self.assertIn('data-action="close"', html)
        self.assertIn('data-disaster-id="1"', html)
        self.assertIn('data-disaster-name="Kerala Floods 2026"', html)
        self.assertIn("Close ${label}?", html)
        self.assertIn("Records of this disaster are kept as history", html)
        self.assertIn("only one disaster can be active at a time", html)
        self.assertIn('data-action="activate"', html)
        self.assertIn("Close the active disaster first", html)
        self.assertIn('aria-disabled="true"', html)
        self.assertIn("extractErrorMessage", html)

    def test_template_null_safe_when_no_active_disaster_and_non_admin(self):
        closed = {
            "disaster_id": 2,
            "name": "Standby Event",
            "disaster_type": None,
            "status": "closed",
            "started_at": None,
            "ended_at": None,
        }
        tmpl = self.env.get_template("admin_disasters.html")
        html_empty = tmpl.render(
            request=None,
            user=None,
            current_user=None,
            tab="disasters",
            active_disaster=None,
            disasters=None,
            page=1,
            per_page=50,
            total_count=0,
            total_pages=1,
        )
        self.assertIn("No Active Disaster", html_empty)
        self.assertIn("No disasters found.", html_empty)
        self.assertNotIn('<form id="create-disaster-form"', html_empty)
        self.assertNotIn('data-action="close"', html_empty)
        self.assertNotIn('data-action="activate"', html_empty)

        html_standby = tmpl.render(
            request=None,
            user=self.admin_user,
            current_user=self.admin_user,
            tab="disasters",
            active_disaster=None,
            disasters=[closed],
            page=1,
            per_page=50,
            total_count=1,
            total_pages=1,
        )
        self.assertIn("No Active Disaster", html_standby)
        self.assertNotIn("Close the active disaster first", html_standby)
        self.assertIn('data-action="activate"', html_standby)

    def test_get_admin_disasters_html_and_rbac(self):
        now = datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc)
        active = {
            "disaster_id": 1,
            "name": "Kerala Floods 2026",
            "disaster_type": "flood",
            "status": "active",
            "started_at": now,
            "ended_at": None,
        }
        conn, _ = _mock_conn(
            fetchone_seq=[{"total": 1}, active],
            fetchall_seq=[[active], [], [], [], [], [], [], []],
        )
        with (
            patch("deps._resolve_user_from_db", return_value=self.admin_user),
            patch("routers.auth_router.get_conn", return_value=conn),
        ):
            resp = self.client.get(
                "/admin/disasters",
                cookies=self._cookie_for(self.admin_user),
                headers={"Accept": "text/html"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Active: #1 Kerala Floods 2026", resp.text)
        self.assertIn("Close Disaster", resp.text)

        with patch("deps._resolve_user_from_db", return_value=self.officer_user):
            resp_403 = self.client.get(
                "/admin/disasters",
                cookies=self._cookie_for(self.officer_user),
                headers={"Accept": "text/html"},
            )
        self.assertEqual(resp_403.status_code, 403)

    def test_mocked_close_and_activate_conflict_responses(self):
        closed_row = {
            "disaster_id": 1,
            "name": "Kerala Floods 2026",
            "disaster_type": "flood",
            "status": "closed",
            "started_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
            "ended_at": datetime(2026, 8, 10, tzinfo=timezone.utc),
        }
        conn_close, _ = _mock_conn(fetchone_seq=[closed_row])
        with (
            patch("deps._resolve_user_from_db", return_value=self.admin_user),
            patch("routers.auth_router.get_conn", return_value=conn_close),
        ):
            r_close = self.client.post(
                "/admin/disasters/1/close",
                cookies=self._cookie_for(self.admin_user),
            )
        self.assertEqual(r_close.status_code, 200)
        self.assertEqual(r_close.json()["status"], "closed")

        target_row = {
            "disaster_id": 2,
            "name": "Wayanad 2027",
            "disaster_type": "landslide",
            "status": "closed",
            "started_at": datetime(2027, 1, 1, tzinfo=timezone.utc),
            "ended_at": datetime(2027, 1, 2, tzinfo=timezone.utc),
        }
        other_active = {"disaster_id": 1, "name": "Kerala Floods 2026"}
        conn_conflict, _ = _mock_conn(fetchone_seq=[target_row, other_active])
        with (
            patch("deps._resolve_user_from_db", return_value=self.admin_user),
            patch("routers.auth_router.get_conn", return_value=conn_conflict),
        ):
            r_conflict = self.client.post(
                "/admin/disasters/2/activate",
                cookies=self._cookie_for(self.admin_user),
            )
        self.assertEqual(r_conflict.status_code, 409)
        self.assertIn("Close it first", r_conflict.json()["detail"])


class TestCampHubBlockUI(_BaseMultiDisasterUITest):
    def _base_camp_context(self):
        from routers.camps_router import _assessment_template_context

        camp = {
            "camp_id": 10,
            "name": "Govt HSS Aluva",
            "district": "Ernakulam",
            "status": "active",
            "capacity": 250,
            "occupancy": 100,
            "children_count": 20,
            "elderly_count": 10,
            "pregnant_count": 2,
            "disabled_count": 1,
            "damage_level": 2,
            "access_difficulty": 2,
            "damage_override": False,
            "inactive_flagged": False,
            "opening_checklist_json": {},
            "damage_assessment_json": {},
            "address": "Aluva",
            "latitude": 10.1076,
            "longitude": 76.3516,
        }
        return {
            "request": None,
            "camp": camp,
            "errors": [],
            "districts": ["Ernakulam"],
            "assigned_hub": {"hub_id": 5, "hub_name": "Kochi Central Hub"},
            "active_hubs": [{"hub_id": 5, "hub_name": "Kochi Central Hub", "hub_district": "Ernakulam"}],
            "active_blocks": [{"hub_id": 5, "hub_name": "Kochi Central Hub", "reason": "Bridge submerged"}],
            **_assessment_template_context(),
        }

    def test_hub_block_ui_visible_for_officer_and_admin_hidden_for_other_roles(self):
        tmpl = self.env.get_template("camp_update.html")
        ctx = self._base_camp_context()

        html_officer = tmpl.render(**ctx, user=self.officer_user)
        self.assertIn("Hub Route Reachability Guard", html_officer)
        self.assertIn('id="block-hub-form"', html_officer)
        self.assertIn("Bridge submerged", html_officer)
        self.assertIn("Clear Road Block", html_officer)

        html_admin = tmpl.render(**ctx, user=self.admin_user)
        self.assertIn('id="block-hub-form"', html_admin)

        html_coord = tmpl.render(**ctx, user=self.coord_user)
        self.assertNotIn("Hub Route Reachability Guard", html_coord)
        self.assertNotIn('id="block-hub-form"', html_coord)

    def test_hub_block_ui_null_safe_when_blocks_and_hubs_empty(self):
        tmpl = self.env.get_template("camp_update.html")
        ctx = self._base_camp_context()
        ctx["active_blocks"] = None
        ctx["active_hubs"] = None
        ctx["assigned_hub"] = None
        html = tmpl.render(**ctx, user=self.officer_user)
        self.assertIn("Hub Route Reachability Guard", html)
        self.assertIn("No active disaster hubs are currently registered to block or unblock.", html)

    def test_mocked_block_and_unblock_hub_endpoints_for_officer_and_admin(self):
        camp_row = {"camp_id": 10, "status": "open"}
        hub_row = {"hub_id": 5, "status": "active"}
        blk_row = {
            "block_id": 99,
            "disaster_id": 1,
            "camp_id": 10,
            "hub_id": 5,
            "reason": "Flooded road",
            "blocked_at": datetime(2026, 8, 1, tzinfo=timezone.utc),
            "cleared_at": None,
        }
        conn_blk, _ = _mock_conn(fetchone_seq=[camp_row, hub_row, blk_row])
        with (
            patch("deps._resolve_user_from_db", return_value=self.officer_user),
            patch("routers.camps_router.get_conn", return_value=conn_blk),
            patch("routers.camps_router._resolve_disaster_id", return_value=1),
        ):
            r_ok = self.client.post(
                "/camps/10/block-hub",
                json={"hub_id": 5, "reason": "Flooded road"},
                cookies=self._cookie_for(self.officer_user),
            )
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(r_ok.json()["blocked"])

        with patch("deps._resolve_user_from_db", return_value=self.officer_user):
            r_other = self.client.post(
                "/camps/11/block-hub",
                json={"hub_id": 5},
                cookies=self._cookie_for(self.officer_user),
            )
        self.assertEqual(r_other.status_code, 403)

        unblk_row = {**blk_row, "cleared_at": datetime(2026, 8, 2, tzinfo=timezone.utc)}
        conn_unblk, _ = _mock_conn(fetchone_seq=[camp_row, hub_row, unblk_row])
        with (
            patch("deps._resolve_user_from_db", return_value=self.admin_user),
            patch("routers.camps_router.get_conn", return_value=conn_unblk),
            patch("routers.camps_router._resolve_disaster_id", return_value=1),
        ):
            r_unblk = self.client.post(
                "/camps/10/unblock-hub",
                json={"hub_id": 5},
                cookies=self._cookie_for(self.admin_user),
            )
        self.assertEqual(r_unblk.status_code, 200)
        self.assertFalse(r_unblk.json()["blocked"])


if __name__ == "__main__":
    unittest.main()
