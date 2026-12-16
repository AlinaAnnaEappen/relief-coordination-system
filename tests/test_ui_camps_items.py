"""
test_ui_camps_items.py (Owner: Member A - Day 6)
================================================
UI template, wiring, engine single-source-of-truth, and role-visibility tests
for camp_list.html, camp_form.html, camp_update.html, and items.html.
"""

from decimal import Decimal
import json
import os
import re
import sys
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from deps import make_session_payload, serializer
from engines.assessment_engine import (
    PART_A_QUESTIONS,
    PART_B_QUESTIONS,
    PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY,
    PROPOSAL_TOTAL_TO_DAMAGE_LEVEL,
    TIER_THRESHOLDS,
)
from main import app


class TestCampsAndItemsUI(unittest.TestCase):
    """Mocked UI rendering and role-boundary tests (no database writes)."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users = {
            1: {
                "user_id": 1,
                "username": "admin1",
                "full_name": "State Admin",
                "role": "admin",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": None,
            },
            2: {
                "user_id": 2,
                "username": "officer1",
                "full_name": "Camp Officer",
                "role": "camp_officer",
                "disaster_id": 1,
                "camp_id": 1,
                "hub_id": None,
                "district": "Alappuzha",
            },
        }
        self.admin_cookie = serializer.dumps(make_session_payload(self.users[1]))
        self.officer_cookie = serializer.dumps(make_session_payload(self.users[2]))

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        return mock_conn, mock_cur

    def _sample_camp_row(self, damage_override=False, inactive_flagged=False):
        return {
            "camp_id": 1,
            "name": "St. Mary HSS Camp",
            "district_id": 4,
            "district": "Alappuzha",
            "lsg": "Ambalapuzha",
            "village": "Ambalapuzha",
            "camp_type": "School",
            "disabled_friendly": True,
            "address": "Near Boat Jetty",
            "latitude": Decimal("9.498100"),
            "longitude": Decimal("76.338800"),
            "capacity": 400,
            "occupancy": 120,
            "children_count": 20,
            "elderly_count": 15,
            "pregnant_count": 2,
            "disabled_count": 4,
            "damage_level": 2,
            "access_difficulty": 1,
            "damage_override": damage_override,
            "inactive_flagged": inactive_flagged,
            "opening_checklist_json": {"water_available": True, "power_working": False},
            "damage_assessment_json": {
                "answers": {"q1": 1, "q2": 0, "q3": 0, "q4": 0, "q5": 0, "q6": 1, "q7": 0, "q8": 0},
                "scores": {"part_a": 1, "part_b": 1, "total": 2, "tier": "Minor"},
            },
            "status": "active",
            "disaster_status": "open",
            "assigned_hub_id": 3,
            "last_supply_at": None,
            "created_at": "2026-12-10 10:00:00",
            "updated_at": "2026-12-15 08:00:00",
        }

    def test_camp_list_renders_tabs_filters_and_pagination_keys(self):
        mock_conn, mock_cur = self._mock_conn()
        mock_cur.fetchone.side_effect = [{"total_count": 55}, {"total_count": 55}]
        mock_cur.fetchall.side_effect = [
            [self._sample_camp_row()],
            [self._sample_camp_row()],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            html_resp = client.get("/camps?status=open&page=1&per_page=50")
            self.assertEqual(html_resp.status_code, 200)
            html = html_resp.text
            self.assertIn("Open in Disaster", html)
            self.assertIn("Closed / Standby", html)
            self.assertIn("All Shelters", html)
            self.assertIn('name="district"', html)
            self.assertIn('name="q"', html)
            self.assertIn("Page <strong>1</strong> of <strong>2</strong>", html)
            self.assertIn("55 total", html)
            self.assertIn("50 per page", html)
            self.assertIn("St. Mary HSS Camp", html)
            self.assertIn("Hub #3", html)

            json_resp = client.get("/camps?format=json&status=open&page=1&per_page=50")
            self.assertEqual(json_resp.status_code, 200)
            body = json_resp.json()
            for key in ("total_count", "total_pages", "page", "per_page"):
                self.assertIn(key, body)
            self.assertEqual(body["total_count"], 55)
            self.assertEqual(body["total_pages"], 2)
            self.assertEqual(body["page"], 1)
            self.assertEqual(body["per_page"], 50)

    def test_camp_form_new_and_detail_pages_render_with_district_field(self):
        mock_conn, mock_cur = self._mock_conn()
        mock_cur.fetchone.return_value = self._sample_camp_row()

        client = TestClient(app)
        client.cookies.set("session_user", self.admin_cookie)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            new_resp = client.get("/camps/new")
            self.assertEqual(new_resp.status_code, 200)
            self.assertIn('<form action="/camps" method="post"', new_resp.text)
            self.assertIn('name="district"', new_resp.text)
            self.assertNotIn('name="district_id"', new_resp.text)

            detail_resp = client.get("/camps/1")
            self.assertEqual(detail_resp.status_code, 200)
            self.assertIn("St. Mary HSS Camp", detail_resp.text)
            self.assertIn("Operational Snapshot", detail_resp.text)

    def test_camp_update_renders_engine_questions_and_thresholds_as_single_source_of_truth(self):
        mock_conn, mock_cur = self._mock_conn()
        camp_row = self._sample_camp_row(inactive_flagged=True)
        # fetchone calls: camp row, assigned hub row; fetchall calls: active hubs, active blocks
        mock_cur.fetchone.side_effect = [
            camp_row,
            {"hub_id": 3, "hub_name": "Alappuzha Civil Station", "hub_district": "Alappuzha"},
            camp_row,
            {"hub_id": 3, "hub_name": "Alappuzha Civil Station", "hub_district": "Alappuzha"},
        ]
        mock_cur.fetchall.side_effect = [
            [{"hub_id": 3, "hub_name": "Alappuzha Civil Station", "hub_district": "Alappuzha"}],
            [{"block_id": 9, "hub_id": 3, "reason": "Bridge flooded", "blocked_at": "2026-12-15", "hub_name": "Alappuzha Civil Station"}],
            [{"hub_id": 3, "hub_name": "Alappuzha Civil Station", "hub_district": "Alappuzha"}],
            [],
        ]

        client = TestClient(app)
        client.cookies.set("session_user", self.officer_cookie)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            resp = client.get("/camps/1/update")
            self.assertEqual(resp.status_code, 200)
            html = resp.text

            # 2 tabs + header pills + road-block toggle + no notes field
            self.assertIn("Daily Headcount &amp; Needs", html)
            self.assertIn("Opening Checklist &amp; 8-Q Assessment", html)
            self.assertIn("Inactive &ge; 2 Days Flagged", html)
            self.assertIn("Flag Hub Route Unreachable", html)
            self.assertIn("Clear Road Block", html)
            self.assertNotIn('name="notes"', html)

            # Exact engine questions rendered, and q3 has only 0 and 2 (never 1)
            for q_dict in (PART_A_QUESTIONS, PART_B_QUESTIONS):
                for q_info in q_dict.values():
                    self.assertIn(q_info["prompt"], html)
            self.assertIn('name="q3" value="0"', html)
            self.assertIn('name="q3" value="2"', html)
            self.assertNotIn('name="q3" value="1"', html)

            # Embedded JS config comes directly from assessment_engine constants
            match = re.search(
                r'<script type="application/json" id="assessment-engine-config">\s*(.*?)\s*</script>',
                html,
                re.DOTALL,
            )
            self.assertIsNotNone(match)
            cfg = json.loads(match.group(1))
            self.assertEqual(cfg["tier_thresholds"], [list(x) for x in TIER_THRESHOLDS])
            self.assertEqual(cfg["damage_level_map"], [list(x) for x in PROPOSAL_TOTAL_TO_DAMAGE_LEVEL])
            self.assertEqual(cfg["access_difficulty_map"], [list(x) for x in PROPOSAL_PART_B_TO_ACCESS_DIFFICULTY])

            # Patching TIER_THRESHOLDS proves single source of truth without hardcoding
            custom_thresholds = ((4, "Minor"), (10, "Moderate"), (16, "Severe"))
            with patch("routers.camps_router.TIER_THRESHOLDS", custom_thresholds):
                resp2 = client.get("/camps/1/update")
                self.assertEqual(resp2.status_code, 200)
                match2 = re.search(
                    r'<script type="application/json" id="assessment-engine-config">\s*(.*?)\s*</script>',
                    resp2.text,
                    re.DOTALL,
                )
                cfg2 = json.loads(match2.group(1))
                self.assertEqual(cfg2["tier_thresholds"], [list(x) for x in custom_thresholds])

            # Invalid HTML form POST re-renders camp_update.html (422) cleanly with engine config
            mock_cur.fetchone.side_effect = [camp_row]
            bad_resp = client.post(
                "/camps/1/update",
                data={"occupancy": "-5"},
                headers={"Accept": "text/html"},
            )
            self.assertEqual(bad_resp.status_code, 422)
            self.assertIn("Occupancy cannot be negative", bad_resp.text)
            self.assertIn('id="assessment-engine-config"', bad_resp.text)

    def test_camp_update_hides_admin_only_fields_from_officer_and_server_ignores_override(self):
        mock_conn, mock_cur = self._mock_conn()
        camp_row = self._sample_camp_row(damage_override=False)

        client = TestClient(app)
        with (
            patch("routers.camps_router.get_conn", return_value=mock_conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Officer view: read-only badges only, NO admin override or manual tier selects
            mock_cur.fetchone.side_effect = [camp_row, None]
            mock_cur.fetchall.side_effect = [[], []]
            client.cookies.set("session_user", self.officer_cookie)
            off_resp = client.get("/camps/1/update")
            self.assertEqual(off_resp.status_code, 200)
            self.assertIn("Damage Level", off_resp.text)
            self.assertIn("Auto (8-Q Engine)", off_resp.text)
            self.assertNotIn('name="damage_override"', off_resp.text)
            self.assertNotIn('id="damage_level"', off_resp.text)
            self.assertNotIn('id="access_difficulty"', off_resp.text)
            self.assertNotIn("Override Tier &amp; Admin Details", off_resp.text)

            # Server still refuses/ignores damage_override from officer even on crafted POST
            mock_cur.fetchone.side_effect = [
                camp_row,
                {**camp_row, "damage_override": False, "damage_level": 1},
                {**camp_row, "damage_override": False, "damage_level": 1},
            ]
            craft_resp = client.post(
                "/camps/1/setup",
                json={
                    "occupancy": 120,
                    "damage_override": True,
                    "damage_level": 5,
                    "q1": 0, "q2": 0, "q3": 0, "q4": 0,
                    "q5": 0, "q6": 0, "q7": 0, "q8": 0,
                },
            )
            self.assertEqual(craft_resp.status_code, 200)
            self.assertFalse(craft_resp.json()["damage_override"])
            self.assertEqual(craft_resp.json()["damage_level"], 1)

            # Admin view: sees damage_override and manual damage_level/access_difficulty inputs
            mock_cur.fetchone.side_effect = [camp_row, None]
            mock_cur.fetchall.side_effect = [[], []]
            client.cookies.set("session_user", self.admin_cookie)
            adm_resp = client.get("/camps/1/update")
            self.assertEqual(adm_resp.status_code, 200)
            self.assertIn('name="damage_override"', adm_resp.text)
            self.assertIn('id="damage_level"', adm_resp.text)
            self.assertIn('id="access_difficulty"', adm_resp.text)

    def test_items_page_renders_real_types_and_admin_only_controls(self):
        sample_db_items = [
            {
                "item_id": 1,
                "item_code": "FW01",
                "name": "Drinking water",
                "group_code": "FW",
                "group_kind": "core",
                "group_name": "Food & Water",
                "unit": "litre",
                "item_type": "Consumable",
                "perishable": "No",
                "requires_approval": "No",
                "emergency_eligible": True,
                "notes": "",
            },
            {
                "item_id": 2,
                "item_code": "SU01",
                "name": "Tarpaulin sheet",
                "group_code": "SU",
                "group_kind": "core",
                "group_name": "Shelter & Utility",
                "unit": "piece",
                "item_type": "Durable",
                "perishable": "No",
                "requires_approval": "Yes",
                "emergency_eligible": False,
                "notes": "Heavy duty",
            },
        ]

        client = TestClient(app)
        with (
            patch("routers.items_router.get_items", return_value=sample_db_items),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            # Public request stays 200 and hides admin Add/Edit controls
            pub_resp = client.get("/items")
            self.assertEqual(pub_resp.status_code, 200)
            self.assertIn("Consumable", pub_resp.text)
            self.assertIn("Durable", pub_resp.text)
            self.assertIn("Infrastructure", pub_resp.text)
            self.assertIn("Service", pub_resp.text)
            self.assertNotIn("Reusable", pub_resp.text)
            self.assertNotIn("open-add-item-modal", pub_resp.text)
            self.assertNotIn('class="edit-item-btn', pub_resp.text)

            # Admin sees Add Catalog Item and Edit buttons when item_id exists
            client.cookies.set("session_user", self.admin_cookie)
            adm_resp = client.get("/items")
            self.assertEqual(adm_resp.status_code, 200)
            self.assertIn("open-add-item-modal", adm_resp.text)
            self.assertIn('class="edit-item-btn', adm_resp.text)

        # CSV fallback rows without item_id should not show Edit buttons even for admin
        csv_row_no_id = [{k: v for k, v in sample_db_items[0].items() if k != "item_id"}]
        with (
            patch("routers.items_router.get_items", return_value=csv_row_no_id),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users.get(uid)),
        ):
            client.cookies.set("session_user", self.admin_cookie)
            csv_resp = client.get("/items")
            self.assertEqual(csv_resp.status_code, 200)
            self.assertIn("open-add-item-modal", csv_resp.text)
            self.assertNotIn('class="edit-item-btn', csv_resp.text)

    def test_load_camp_hub_context_rolls_back_savepoint_logs_warning_and_continues(self):
        from routers.camps_router import _load_camp_hub_context

        mock_cur = MagicMock()
        executed_sql = []

        def _exec(sql, params=None):
            executed_sql.append(sql)
            if "FROM disaster_hubs dh" in sql:
                raise RuntimeError("simulated disaster_hubs failure")

        mock_cur.execute.side_effect = _exec
        mock_cur.fetchone.return_value = {
            "hub_id": 3,
            "hub_name": "Alappuzha Civil Station",
            "hub_district": "Alappuzha",
        }
        mock_cur.fetchall.return_value = [
            {
                "block_id": 12,
                "hub_id": 4,
                "reason": "Bridge flooded",
                "blocked_at": "2026-12-16",
                "hub_name": "Kottayam Hub",
            }
        ]

        with self.assertLogs("routers.camps_router", level="WARNING") as cm:
            ctx = _load_camp_hub_context(mock_cur, disaster_id=2, camp_id=1)

        # Second lookup fell back to safe default while first and third still populated
        self.assertEqual(ctx["active_hubs"], [])
        self.assertEqual(ctx["assigned_hub"]["hub_id"], 3)
        self.assertEqual(len(ctx["active_blocks"]), 1)
        self.assertEqual(ctx["blocked_hub_ids"], [4])

        # Savepoint lifecycle executed including rollback on failure
        self.assertTrue(any("SAVEPOINT sp_camp_active_hubs" in s for s in executed_sql))
        self.assertTrue(any("ROLLBACK TO SAVEPOINT sp_camp_active_hubs" in s for s in executed_sql))
        self.assertTrue(any("FROM camp_hub_blocks chb" in s for s in executed_sql))

        # Warning log includes camp_id and disaster_id and the failure
        log_text = "\n".join(cm.output)
        self.assertIn("camp_id=1", log_text)
        self.assertIn("disaster_id=2", log_text)
        self.assertIn("simulated disaster_hubs failure", log_text)


if __name__ == "__main__":
    unittest.main()
