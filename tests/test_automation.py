"""
test_automation.py (Owner: Member B)
====================================

Unit tests for engines/norms_engine.py (pure 6 AM daily draft item calculation).
"""

import datetime
import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from engines.norms_engine import compute_daily_draft_items
from deps import make_session_payload, serializer
from routers import automation_router
from routers.automation_router import (
    DAILY_DRAFT_JOB_ID,
    run_daily_draft_job,
    shutdown_scheduler,
    start_scheduler,
)


def _sample_catalog():
    """Minimal catalog sample covering published, placeholder, officer_requested, durable, service, infrastructure."""
    return [
        {
            "item_id": 150,
            "item_code": "SS09",
            "name": "Emergency exits",
            "item_type": "Infrastructure",
            "requires_approval": "No",
        },
        {
            "item_id": 180,
            "item_code": "TL01",
            "name": "Vehicles",
            "item_type": "Service",
            "requires_approval": "Yes",
        },
        {
            "item_id": 34,
            "item_code": "CB11",
            "name": "Blanket",
            "item_type": "Durable",
            "requires_approval": "No",
        },
        {
            "item_id": 2,
            "item_code": "FW02",
            "name": "Rice",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 8,
            "item_code": "FW08",
            "name": "Tea / coffee powder",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 45,
            "item_code": "SH01",
            "name": "Bathing soap",
            "unit": "piece",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 19,
            "item_code": "FW19",
            "name": "Infant formula",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
        {
            "item_id": 1,
            "item_code": "FW01",
            "name": "Drinking water (bottled or tanker)",
            "item_type": "Consumable",
            "requires_approval": "No",
        },
    ]


class TestNormsEngine(unittest.TestCase):
    """Pure tests for compute_daily_draft_items in engines/norms_engine.py."""

    def test_zero_occupancy_returns_empty_list(self):
        """Occupancy 0 returns empty drafted items list cleanly."""
        res = compute_daily_draft_items({"occupancy": 0}, _sample_catalog())
        self.assertEqual(res["items"], [])
        self.assertEqual(res["skipped"], [])

    def test_durable_service_and_infrastructure_items_excluded(self):
        """Durable, Service, and Infrastructure items are never drafted and appear in skipped list."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("CB11", drafted_codes)
        self.assertNotIn("TL01", drafted_codes)
        self.assertNotIn("SS09", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["CB11"]["item_type"], "Durable")
        self.assertEqual(skipped_by_code["TL01"]["item_type"], "Service")
        self.assertEqual(skipped_by_code["SS09"]["item_type"], "Infrastructure")

    def test_team_assumption_item_is_skipped(self):
        """TEAM_ASSUMPTION consumables (including unit='piece' soap SH01) are excluded from 6 AM drafts."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("FW02", drafted_codes)
        self.assertNotIn("SH01", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["FW02"]["norm_status"], "TEAM_ASSUMPTION")
        self.assertIn("TEAM_ASSUMPTION", skipped_by_code["FW02"]["reason"])
        self.assertEqual(skipped_by_code["SH01"]["norm_status"], "TEAM_ASSUMPTION")

    def test_officer_requested_item_is_skipped(self):
        """officer_requested consumables are never auto-drafted and appear in skipped with reason."""
        res = compute_daily_draft_items({"occupancy": 100}, _sample_catalog())
        drafted_codes = {item["item_code"] for item in res["items"]}
        self.assertNotIn("FW08", drafted_codes)
        self.assertNotIn("FW19", drafted_codes)

        skipped_by_code = {row["item_code"]: row for row in res["skipped"]}
        self.assertEqual(skipped_by_code["FW08"]["norm_status"], "officer_requested")
        self.assertIn("officer_requested", skipped_by_code["FW08"]["reason"])
        self.assertEqual(skipped_by_code["FW19"]["norm_status"], "officer_requested")

    def test_derived_soap_rate_with_unit_match_is_drafted(self):
        """When a Consumable has status DERIVED with matching weight unit (g), ceil(occ * 8.33) drafts."""
        from engines import norms_engine

        derived_soap_entry = {
            "item_code": "SH_GRAM_TEST",
            "item_name": "Bathing soap (g)",
            "item_group": "SH",
            "unit": "g",
            "item_type": "Consumable",
            "norm_range": "250 g/person/month",
            "planning_value_per_person_per_day": 8.33,
            "norm_status": "DERIVED",
            "source": "Sphere 2018 250 g/person/month / 30 = 8.33 g/day (secondary source, verify)",
            "consumable": "Y",
            "notes": "Test derived soap entry when unit is g.",
        }
        catalog = [
            {
                "item_id": 999,
                "item_code": "SH_GRAM_TEST",
                "name": "Bathing soap (g)",
                "unit": "g",
                "item_type": "Consumable",
                "requires_approval": "No",
            }
        ]
        with patch.dict(norms_engine.SPHERE_NORMS, {"SH_GRAM_TEST": derived_soap_entry}):
            res = compute_daily_draft_items({"occupancy": 10}, catalog)
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["items"][0]["item_code"], "SH_GRAM_TEST")
        self.assertEqual(res["items"][0]["qty"], 84)  # ceil(10 * 8.33) = ceil(83.3) = 84
        self.assertIn("DERIVED", res["items"][0]["rate_source"])

    def test_published_kerala_std_item_gets_exact_ceil_qty(self):
        """FW01 (PUBLISHED_KERALA_STD at 3.0 L/person/day) uses integer-safe ceil(occupancy * 3.0)."""
        res = compute_daily_draft_items({"occupancy": 101}, _sample_catalog())
        self.assertEqual(len(res["items"]), 1)
        fw01 = res["items"][0]
        self.assertEqual(fw01["item_id"], 1)
        self.assertEqual(fw01["item_code"], "FW01")
        self.assertEqual(fw01["qty"], 303)  # ceil(101 * 3.0) = 303
        self.assertIn("PUBLISHED_KERALA_STD", fw01["rate_source"])

    def test_same_input_run_twice_gives_identical_deterministic_output(self):
        """Same camp_snapshot and differently ordered catalog yield identical output sorted by item_id."""
        catalog_forward = _sample_catalog()
        catalog_reversed = list(reversed(catalog_forward))

        res_a = compute_daily_draft_items({"occupancy": 75}, catalog_forward)
        res_b = compute_daily_draft_items({"occupancy": 75}, catalog_reversed)
        self.assertEqual(res_a, res_b)

        skipped_ids = [row["item_id"] for row in res_a["skipped"]]
        self.assertEqual(skipped_ids, sorted(skipped_ids))


class _FakeJobState:
    """In-memory stateful fake PostgreSQL store for testing run_daily_draft_job."""

    def __init__(self, camps, catalog, *, has_admin=True):
        self.disaster_id = 1
        self.has_admin = has_admin
        self.camps = [dict(c) for c in camps]
        self.catalog = [dict(i) for i in catalog]
        self.requests = []
        self.request_items = []
        self._next_req_id = 100
        self._next_ri_id = 1000
        self.fail_on_camp_id = None
        self.connections = []


class _StatefulCursor:
    def __init__(self, state: _FakeJobState, conn):
        self._state = state
        self._conn = conn
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self._rows = []
        norm_sql = " ".join(sql.split())

        if "FROM disasters" in norm_sql:
            self._rows = [{"disaster_id": self._state.disaster_id}]
        elif "FROM users WHERE role = 'admin'" in norm_sql:
            self._rows = [{"user_id": 1}] if self._state.has_admin else []
        elif "FROM items WHERE active = TRUE" in norm_sql:
            self._rows = [dict(i) for i in self._state.catalog]
        elif "FROM disaster_camps dc" in norm_sql:
            self._rows = [dict(c) for c in self._state.camps if c.get("status", "open") == "open"]
        elif norm_sql.startswith("UPDATE disaster_camps SET inactive_flagged = TRUE"):
            disaster_id, camp_id = int(params[0]), int(params[1])
            for c in self._state.camps:
                if c["disaster_id"] == disaster_id and c["camp_id"] == camp_id:
                    c["inactive_flagged"] = True
        elif "AND draft_date = %s" in norm_sql and "FROM requests" in norm_sql:
            disaster_id, camp_id, ddate = int(params[0]), int(params[1]), params[2]
            self._rows = [
                dict(r) for r in self._state.requests
                if r["disaster_id"] == disaster_id
                and r["camp_id"] == camp_id
                and r["draft_date"] == ddate
                and r["status"] != "cancelled"
            ]
        elif "AND draft_date < %s" in norm_sql and "FROM requests" in norm_sql:
            disaster_id, camp_id, ddate = int(params[0]), int(params[1]), params[2]
            matches = [
                dict(r) for r in self._state.requests
                if r["disaster_id"] == disaster_id
                and r["camp_id"] == camp_id
                and r["is_draft"] is True
                and r["status"] in ("pending", "partially_allocated")
                and r["draft_date"] is not None
                and r["draft_date"] < ddate
            ]
            matches.sort(key=lambda x: (x["draft_date"], x["request_id"]), reverse=True)
            self._rows = matches[:1]
        elif norm_sql.startswith("UPDATE requests SET auto_generated = TRUE"):
            inact, req_id = bool(params[0]), int(params[1])
            for r in self._state.requests:
                if r["request_id"] == req_id:
                    r["auto_generated"] = True
                    r["inactive_flagged"] = inact
        elif norm_sql.startswith("INSERT INTO requests"):
            disaster_id, camp_id, sub_by, ddate, inact, comment = params
            if self._state.fail_on_camp_id == camp_id:
                raise RuntimeError(f"Simulated DB failure for camp {camp_id}")
            self._state._next_req_id += 1
            rid = self._state._next_req_id
            row = {
                "request_id": rid,
                "disaster_id": disaster_id,
                "camp_id": camp_id,
                "submitted_by": sub_by,
                "status": "pending",
                "is_draft": True,
                "auto_generated": True,
                "draft_date": ddate,
                "inactive_flagged": inact,
                "comment": comment,
            }
            self._conn.pending_reqs.append(row)
            self._rows = [{"request_id": rid}]
        elif norm_sql.startswith("INSERT INTO request_items"):
            req_id, item_id, qty = int(params[0]), int(params[1]), int(params[2])
            self._state._next_ri_id += 1
            self._conn.pending_items.append({
                "request_item_id": self._state._next_ri_id,
                "request_id": req_id,
                "item_id": item_id,
                "qty_requested": qty,
            })

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _StatefulConn:
    def __init__(self, state: _FakeJobState):
        self._state = state
        self.pending_reqs = []
        self.pending_items = []
        self.committed = False
        self.rolled_back = False
        self.closed = False
        state.connections.append(self)

    def cursor(self, cursor_factory=None):
        return _StatefulCursor(self._state, self)

    def commit(self):
        self._state.requests.extend(self.pending_reqs)
        self._state.request_items.extend(self.pending_items)
        self.pending_reqs.clear()
        self.pending_items.clear()
        self.committed = True

    def rollback(self):
        self.pending_reqs.clear()
        self.pending_items.clear()
        self.rolled_back = True

    def close(self):
        self.closed = True


class TestDailyAutomationJobAndRouter(unittest.TestCase):
    """Tests for routers/automation_router.py (6 AM job, inactivity, carry-forward, scheduler, run-now)."""

    def setUp(self):
        self.orig_bypass = config.DEV_BYPASS_LOGIN
        self.now_ist = datetime.datetime(2026, 12, 14, 6, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        self.app = FastAPI()
        self.app.include_router(automation_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.orig_bypass
        shutdown_scheduler()

    def test_job_twice_same_date_creates_zero_duplicates(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 1, "status": "open", "occupancy": 100,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                "last_update_date": datetime.date(2026, 12, 14),
            }],
            catalog=_sample_catalog(),
        )
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res1 = run_daily_draft_job(now=self.now_ist)
            res2 = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res1["drafts_created"], 1)
        self.assertEqual(res1["errors"], [])
        self.assertEqual(res2["drafts_created"], 0)
        self.assertEqual(res2["skipped_existing"], 1)
        self.assertEqual(len(state.requests), 1)
        self.assertTrue(state.requests[0]["is_draft"])
        self.assertTrue(state.requests[0]["auto_generated"])

    def test_zero_occupancy_camp_gets_no_draft(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 2, "status": "open", "occupancy": 0,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                "last_update_date": datetime.date(2026, 12, 14),
            }],
            catalog=_sample_catalog(),
        )
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["drafts_created"], 0)
        self.assertEqual(res["skipped_no_items"], 1)
        self.assertEqual(len(state.requests), 0)

    def test_camp_with_no_eligible_items_gets_no_draft_and_is_counted(self):
        ineligible_only = [i for i in _sample_catalog() if i["item_code"] != "FW01"]
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 3, "status": "open", "occupancy": 80,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                "last_update_date": datetime.date(2026, 12, 14),
            }],
            catalog=ineligible_only,
        )
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["drafts_created"], 0)
        self.assertEqual(res["skipped_no_items"], 1)
        self.assertEqual(len(state.requests), 0)

    def test_inactive_camp_ge_threshold_days_is_flagged(self):
        state = _FakeJobState(
            camps=[
                {
                    "disaster_id": 1, "camp_id": 4, "status": "open", "occupancy": 50,
                    "inactive_flagged": False, "created_date": datetime.date(2026, 12, 10),
                    "last_update_date": datetime.date(2026, 12, 11),  # 3 days ago (>= 2)
                },
                {
                    "disaster_id": 1, "camp_id": 5, "status": "open", "occupancy": 0,
                    "inactive_flagged": False, "created_date": datetime.date(2026, 12, 12),  # 0 updates, created 2 days ago
                    "last_update_date": None,
                },
            ],
            catalog=_sample_catalog(),
        )
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["flagged_inactive"], 2)
        self.assertTrue(state.camps[0]["inactive_flagged"])
        self.assertTrue(state.camps[1]["inactive_flagged"])

    def test_carry_forward_yesterday_unconfirmed_draft_keeps_single_live_draft(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 6, "status": "open", "occupancy": 120,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 12),
                "last_update_date": datetime.date(2026, 12, 13),
            }],
            catalog=_sample_catalog(),
        )
        state.requests.append({
            "request_id": 55, "disaster_id": 1, "camp_id": 6, "submitted_by": 1,
            "status": "pending", "is_draft": True, "auto_generated": False,
            "draft_date": datetime.date(2026, 12, 13), "inactive_flagged": False,
        })
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["carried_forward"], 1)
        self.assertEqual(res["drafts_created"], 0)
        self.assertEqual(len(state.requests), 1)
        self.assertTrue(state.requests[0]["auto_generated"])

    def test_failure_mid_camp_rolls_back_and_continues(self):
        state = _FakeJobState(
            camps=[
                {
                    "disaster_id": 1, "camp_id": 10, "status": "open", "occupancy": 100,
                    "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                    "last_update_date": datetime.date(2026, 12, 14),
                },
                {
                    "disaster_id": 1, "camp_id": 11, "status": "open", "occupancy": 100,
                    "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                    "last_update_date": datetime.date(2026, 12, 14),
                },
            ],
            catalog=_sample_catalog(),
        )
        state.fail_on_camp_id = 10

        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["drafts_created"], 1)
        self.assertEqual(len(res["errors"]), 1)
        self.assertEqual(res["errors"][0]["camp_id"], 10)
        self.assertTrue(state.connections[1].rolled_back)  # Camp 10 transaction rolled back cleanly
        self.assertEqual(len(state.requests), 1)
        self.assertEqual(state.requests[0]["camp_id"], 11)

    def test_start_scheduler_twice_registers_exactly_one_job(self):
        sched1 = start_scheduler()
        sched2 = start_scheduler()
        self.assertIs(sched1, sched2)
        jobs = sched1.get_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].id, DAILY_DRAFT_JOB_ID)

    def test_run_now_rbac_401_403_and_admin_200(self):
        config.DEV_BYPASS_LOGIN = False
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 1, "status": "open", "occupancy": 50,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                "last_update_date": datetime.date(2026, 12, 14),
            }],
            catalog=_sample_catalog(),
        )
        users_by_id = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
        }
        client = TestClient(self.app)

        with patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)):
            # 1. No session -> 401
            self.assertEqual(client.post("/automation/run-now").status_code, 401)

            # 2. Camp officer -> 403
            off_cookie = serializer.dumps(make_session_payload(users_by_id[2]))
            client.cookies.set("session_user", off_cookie)
            self.assertEqual(client.post("/automation/run-now").status_code, 403)

            # 3. Admin -> 200 JSON summary
            adm_cookie = serializer.dumps(make_session_payload(users_by_id[1]))
            client.cookies.set("session_user", adm_cookie)
            with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
                resp = client.post("/automation/run-now")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["drafts_created"], 1)

    def test_carry_forward_with_2day_inactivity_flags_camp_and_draft_and_rerun_has_no_duplicates(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 21, "status": "open", "occupancy": 120,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 10),
                "last_update_date": datetime.date(2026, 12, 11),  # 3 days before 2026-12-14
            }],
            catalog=_sample_catalog(),
        )
        state.requests.append({
            "request_id": 88, "disaster_id": 1, "camp_id": 21, "submitted_by": 1,
            "status": "pending", "is_draft": True, "auto_generated": False,
            "draft_date": datetime.date(2026, 12, 13), "inactive_flagged": False,
        })
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res1 = run_daily_draft_job(now=self.now_ist)
            res2 = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res1["flagged_inactive"], 1)
        self.assertEqual(res1["carried_forward"], 1)
        self.assertEqual(res1["drafts_created"], 0)
        self.assertEqual(res2["flagged_inactive"], 0)
        self.assertEqual(res2["drafts_created"], 0)
        self.assertTrue(state.camps[0]["inactive_flagged"])
        self.assertEqual(len(state.requests), 1)
        self.assertTrue(state.requests[0]["inactive_flagged"])
        self.assertTrue(state.requests[0]["auto_generated"])

    def test_camp_closed_between_two_runs_is_skipped_on_second_run(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 22, "status": "open", "occupancy": 100,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 14),
                "last_update_date": datetime.date(2026, 12, 14),
            }],
            catalog=_sample_catalog(),
        )
        day2_ist = self.now_ist + datetime.timedelta(days=1)
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res1 = run_daily_draft_job(now=self.now_ist)
            self.assertEqual(res1["drafts_created"], 1)
            self.assertEqual(len(state.requests), 1)

            # Camp is closed before Day 2 run (and open draft cancelled as part of close)
            state.camps[0]["status"] = "closed"
            state.requests[0]["status"] = "cancelled"

            res2 = run_daily_draft_job(now=day2_ist)

        self.assertEqual(res2["drafts_created"], 0)
        self.assertEqual(res2["carried_forward"], 0)
        self.assertEqual(res2["flagged_inactive"], 0)
        self.assertEqual(len(state.requests), 1)

    def test_zero_occupancy_stale_camp_with_prior_draft_carries_forward_and_flags_inactive(self):
        state = _FakeJobState(
            camps=[{
                "disaster_id": 1, "camp_id": 23, "status": "open", "occupancy": 0,
                "inactive_flagged": False, "created_date": datetime.date(2026, 12, 10),
                "last_update_date": datetime.date(2026, 12, 11),  # >= 2 days inactive
            }],
            catalog=_sample_catalog(),
        )
        state.requests.append({
            "request_id": 99, "disaster_id": 1, "camp_id": 23, "submitted_by": 1,
            "status": "pending", "is_draft": True, "auto_generated": False,
            "draft_date": datetime.date(2026, 12, 13), "inactive_flagged": False,
        })
        with patch("routers.automation_router.get_conn", side_effect=lambda: _StatefulConn(state)):
            res = run_daily_draft_job(now=self.now_ist)

        self.assertEqual(res["flagged_inactive"], 1)
        self.assertEqual(res["carried_forward"], 1)
        self.assertEqual(res["drafts_created"], 0)
        self.assertTrue(state.camps[0]["inactive_flagged"])
        self.assertEqual(len(state.requests), 1)
        self.assertTrue(state.requests[0]["inactive_flagged"])


if __name__ == "__main__":
    unittest.main()
