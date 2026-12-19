"""UI tests for templates/admin_priority.html and /priority/latest access control."""

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import deps
from deps import make_session_payload, serializer
from main import app
from routers import priority_router


class _FakePriorityUICursor:
    """Minimal mocked DB cursor for priority UI tests without touching Postgres."""

    def __init__(self, rows=None, run_row=None, districts=None, total_override=None):
        self.rows = list(rows or [])
        self.run_row = run_row
        self.districts = list(districts or ["Alappuzha", "Ernakulam", "Wayanad"])
        self.total_override = total_override
        self._mode = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        q = str(sql)
        if "FROM districts" in q:
            self._mode = "districts"
        elif "FROM priority_runs" in q:
            self._mode = "run"
        elif "SELECT COUNT(*)" in q:
            self._mode = "count"
        elif "FROM priority_scores" in q:
            self._mode = "scores"
        else:
            self._mode = "other"

    def fetchone(self):
        if self._mode == "run":
            return self.run_row
        if self._mode == "count":
            cnt = self.total_override if self.total_override is not None else len(self.rows)
            return (cnt,)
        return None

    def fetchall(self):
        if self._mode == "districts":
            return [(d,) for d in self.districts]
        if self._mode == "scores":
            return self.rows
        return []


class _FakePriorityUIConn:
    def __init__(self, cursor_obj):
        self._cursor = cursor_obj

    def cursor(self):
        return self._cursor

    def close(self):
        pass


class TestPriorityUI(unittest.TestCase):
    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        config.DEV_BYPASS_LOGIN = False
        self.users_by_id = {
            1: {
                "user_id": 1,
                "username": "admin1",
                "full_name": "Control Admin",
                "role": "admin",
                "disaster_id": 1,
                "camp_id": None,
                "hub_id": None,
                "district": "Ernakulam",
            },
            2: {
                "user_id": 2,
                "username": "officer1",
                "full_name": "Camp Officer",
                "role": "camp_officer",
                "disaster_id": 1,
                "camp_id": 10,
                "hub_id": None,
                "district": "Ernakulam",
            },
        }
        self.run_weights = {
            "people": 0.20,
            "vulnerable": 0.25,
            "damage": 0.20,
            "access": 0.15,
            "time": 0.10,
            "escalation": 0.10,
        }
        self.run_row = (
            7,
            datetime(2026, 12, 18, 9, 30, tzinfo=timezone.utc),
            self.run_weights,
            "Control Admin",
            "admin1",
        )
        self.sample_rows = [
            (
                1,
                84.50,
                {
                    "people": 0.8,
                    "vulnerable": 0.9,
                    "damage": 1.0,
                    "access": 0.7,
                    "time": 0.5,
                    "escalation": 1.0,
                },
                101,
                "Relief Camp Alpha",
                "Ernakulam",
                180,
                True,
                True,
                json.dumps({"scores": {"tier": "Severe"}, "computed_levels": {"damage_level": 3}}),
            ),
            (
                2,
                52.10,
                {
                    "people": 0.4,
                    "vulnerable": 0.5,
                    "damage": 0.25,
                    "access": 0.5,
                    "time": 0.3,
                    "escalation": 0.0,
                },
                102,
                "Relief Camp Beta",
                "Alappuzha",
                65,
                False,
                False,
                json.dumps({"scores": {"tier": "Minor"}, "computed_levels": {"damage_level": 2}}),
            ),
        ]

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass

    def _auth_client(self, user_id):
        client = TestClient(app)
        token = serializer.dumps(make_session_payload(self.users_by_id[user_id]))
        client.cookies.set("session_user", token)
        return client

    def test_admin_gets_priority_html_with_badges_filters_and_pagination(self):
        cur = _FakePriorityUICursor(
            rows=self.sample_rows,
            run_row=self.run_row,
            total_override=35,
        )
        conn = _FakePriorityUIConn(cur)
        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users_by_id.get(uid)),
        ):
            client = self._auth_client(1)
            resp = client.get(
                "/priority/latest?district=Ernakulam&page=2&per_page=10",
                headers={"Accept": "text/html"},
            )

        self.assertEqual(resp.status_code, 200)
        html = resp.text
        # Extends base.html & matches platform layout
        self.assertIn("Kerala Relief Coordination System", html)
        self.assertIn("Camp Priority Ranking (SAW Engine)", html)
        # Checklist: TEAM_ASSUMPTION badge, disclosure text, time_cap
        self.assertIn("TEAM_ASSUMPTION", html)
        self.assertIn(priority_router.PRIORITY_WEIGHTS_DISCLOSURE, html)
        self.assertIn("72h", html)
        # Checklist: total_count in summary
        self.assertIn("35 Ranked Camps", html)
        self.assertIn("35 total ranked camps", html)
        # Checklist: district select preserves per_page
        self.assertIn('<select id="f-district" name="district"', html)
        self.assertIn('<input type="hidden" name="per_page" value="10">', html)
        self.assertIn('<option value="Ernakulam" selected>', html)
        # Checklist: Prev/Next keep district and per_page
        self.assertIn("/priority/latest?page=1&amp;per_page=10&amp;district=Ernakulam", html)
        self.assertIn("/priority/latest?page=3&amp;per_page=10&amp;district=Ernakulam", html)
        # Checklist: per-row damage_override and assessment_tier badges
        self.assertIn("Damage Override", html)
        self.assertIn("Tier: Severe", html)
        self.assertIn("Tier: Minor", html)
        # Checklist: admin Run priority button wired with fetch + Accept: application/json
        self.assertIn("Run priority", html)
        self.assertIn('/priority/run', html)
        self.assertIn('"Accept": "application/json"', html)

    def test_non_admin_gets_403_on_priority_page_and_run(self):
        cur = _FakePriorityUICursor(rows=self.sample_rows, run_row=self.run_row)
        conn = _FakePriorityUIConn(cur)
        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users_by_id.get(uid)),
        ):
            client = self._auth_client(2)
            resp_get = client.get("/priority/latest", headers={"Accept": "text/html"})
            resp_post = client.post("/priority/run", headers={"Accept": "application/json"})

        self.assertEqual(resp_get.status_code, 403)
        self.assertEqual(resp_post.status_code, 403)

    def test_accept_application_json_returns_json(self):
        cur = _FakePriorityUICursor(rows=self.sample_rows, run_row=self.run_row)
        conn = _FakePriorityUIConn(cur)
        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users_by_id.get(uid)),
        ):
            client = self._auth_client(1)
            resp = client.get("/priority/latest", headers={"Accept": "application/json"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["has_run"])
        self.assertEqual(body["total_count"], 2)
        self.assertEqual(body["weights"]["status"], "TEAM_ASSUMPTION")
        self.assertEqual(body["scores"][0]["assessment_tier"], "Severe")
        self.assertTrue(body["scores"][0]["damage_override"])

    def test_empty_message_shown_when_has_run_true_and_scores_empty(self):
        cur = _FakePriorityUICursor(rows=[], run_row=self.run_row, total_override=0)
        conn = _FakePriorityUIConn(cur)
        with (
            patch.object(priority_router, "get_conn", return_value=conn),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: self.users_by_id.get(uid)),
        ):
            client = self._auth_client(1)
            resp = client.get(
                "/priority/latest?district=Wayanad",
                headers={"Accept": "text/html"},
            )

        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("No ranked camps match the current page or district filter.", html)
        self.assertIn("TEAM_ASSUMPTION", html)

    def test_template_handles_null_fields_safely(self):
        tpl = priority_router.templates.get_template("admin_priority.html")
        rendered = tpl.render(
            request=None,
            user=self.users_by_id[1],
            run={"run_id": None, "run_at": None, "weights": None, "run_by": None},
            scores=[
                {
                    "rank": None,
                    "score": None,
                    "breakdown": None,
                    "camp_id": 5,
                    "name": None,
                    "district": None,
                    "occupancy": None,
                    "has_escalation": False,
                    "damage_override": False,
                    "assessment_tier": None,
                }
            ],
            ranking=[],
            items=[],
            configured_weights=None,
            time_cap=None,
            weights={"status": "TEAM_ASSUMPTION", "disclosure": None, "time_cap_hours": None},
            total=1,
            total_count=1,
            total_pages=None,
            page=None,
            per_page=None,
            district=None,
            districts=None,
            has_run=True,
            empty_message=None,
        )
        self.assertIn("Unnamed Camp", rendered)
        self.assertIn("Tier: Unassessed", rendered)
        self.assertIn("TEAM_ASSUMPTION", rendered)
