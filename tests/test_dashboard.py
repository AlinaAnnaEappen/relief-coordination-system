"""
test_dashboard.py (Owner: Member C)
===================================
Unit, contract, scale, auth, and live read-only smoke tests for
``routers/dashboard_router.py`` and ``get_forecast_vs_actual`` in
``engines/forecast_engine.py``.
"""

import builtins
from contextlib import contextmanager
from datetime import date, datetime
import json
import math
import os
import re
import sys
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from database import get_conn
import deps
from deps import make_session_payload, serializer
from engines.forecast_engine import (
    FORECAST_CAMP_ITEM_CONTRACT_KEYS,
    HAS_QRF,
    SPHERE_NORMS,
    _reset_qrf_probe,
    clear_model_cache,
    get_blended_model,
    get_core_forecast_items,
    get_forecast_vs_actual,
    qrf_unavailable_reason,
    qrf_usable,
)
from routers import dashboard_router


def _bench_limit(strict_limit, tolerant_limit=None):
    """Return strict wall-clock limit when RUN_STRICT_BENCHMARKS=1, else a tolerant limit."""
    if os.environ.get("RUN_STRICT_BENCHMARKS") == "1":
        return strict_limit
    if tolerant_limit is not None:
        return tolerant_limit
    return strict_limit * 5.0


class _FakeDashCursor:
    """Fake psycopg2 cursor supporting SQL pattern dispatch and execute counting."""

    def __init__(self, handlers):
        self._handlers = handlers
        self._rows = []
        self.execute_calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.execute_calls.append((sql, params))
        for pattern, fn in self._handlers:
            if pattern in sql:
                res = fn(sql, params)
                self._rows = list(res) if res is not None else []
                return
        self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeDashConn:
    """Fake DB connection tracking rollback/close and cursor execute counts."""

    def __init__(self, handlers):
        self._handlers = handlers
        self.cursors = []
        self.rolled_back = False
        self.closed = False

    def cursor(self, cursor_factory=None):
        c = _FakeDashCursor(self._handlers)
        self.cursors.append(c)
        return c

    @property
    def total_executes(self) -> int:
        return sum(len(c.execute_calls) for c in self.cursors)

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def _sample_catalog_rows():
    return [
        (idx, e["item_code"], e["item_name"], e["item_group"], e["unit"])
        for idx, e in enumerate(get_core_forecast_items(), start=1)
    ]


class TestDashboardRouterAndGeoJSON(unittest.TestCase):

    def setUp(self):
        clear_model_cache()
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        clear_model_cache()

    def _make_empty_disaster_conn(self, *, with_disaster=True):
        handlers = []
        if with_disaster:
            handlers.append(
                (
                    "FROM disasters",
                    lambda _s, _p: [
                        {
                            "disaster_id": 2,
                            "name": "Empty Test Disaster",
                            "status": "active",
                            "started_at": datetime(2026, 12, 14, 6, 0, 0),
                        }
                    ],
                )
            )
        else:
            handlers.append(("FROM disasters", lambda _s, _p: []))
        return _FakeDashConn(handlers)

    def _make_populated_conn(self):
        handlers = [
            (
                "FROM disasters",
                lambda _s, _p: [
                    {
                        "disaster_id": 1,
                        "name": "Kerala Flood Relief 2026",
                        "status": "active",
                        "started_at": datetime(2026, 12, 1, 6, 0, 0),
                    }
                ],
            ),
            (
                "AS open_camps",
                lambda _s, _p: [
                    {
                        "open_camps": 2,
                        "total_occupancy": 350,
                        "inactive_camps": 1,
                        "camps_needing_supply": 1,
                    }
                ],
            ),
            ("AS active_hubs", lambda _s, _p: [{"active_hubs": 1}]),
            (
                "FROM requests",
                lambda _s, _p: [
                    {"status": "pending", "is_draft": False, "cnt": 3, "anomaly_cnt": 1},
                    {"status": "pending", "is_draft": True, "cnt": 2, "anomaly_cnt": 0},
                    {"status": "fulfilled", "is_draft": False, "cnt": 1, "anomaly_cnt": 1},
                    {"status": "cancelled", "is_draft": False, "cnt": 1, "anomaly_cnt": 0},
                ],
            ),
            (
                "FROM allocations a",
                lambda _s, _p: [
                    {"status": "planned", "cnt": 2},
                    {"status": "dispatched", "cnt": 1},
                    {"status": "delivered", "cnt": 4},
                ],
            ),
            ("FROM unlisted_item_requests", lambda _s, _p: [{"cnt": 3}]),
            (
                "FROM disaster_camps dc",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "name": "Open Camp A",
                        "district": "Alappuzha",
                        "latitude": 9.4981,
                        "longitude": 76.3388,
                        "occupancy": 200,
                        "damage_level": 4,
                        "status": "open",
                        "is_standby": False,
                    },
                    {
                        "camp_id": 11,
                        "name": "Missing Coords Camp",
                        "district": "Alappuzha",
                        "latitude": None,
                        "longitude": None,
                        "occupancy": 50,
                        "damage_level": 2,
                        "status": "open",
                        "is_standby": False,
                    },
                ],
            ),
            (
                "FROM camps c",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "name": "Open Camp A",
                        "district": "Alappuzha",
                        "latitude": 9.4981,
                        "longitude": 76.3388,
                        "occupancy": 200,
                        "damage_level": 4,
                        "status": "open",
                        "is_standby": False,
                    },
                    {
                        "camp_id": 12,
                        "name": "Standby Shelter B",
                        "district": "Alappuzha",
                        "latitude": 9.51,
                        "longitude": 76.35,
                        "occupancy": 0,
                        "damage_level": 1,
                        "status": "standby",
                        "is_standby": True,
                    },
                ],
            ),
            (
                "FROM disaster_hubs dh",
                lambda _s, _p: [
                    {
                        "hub_id": 1,
                        "name": "Active Hub 1",
                        "district": "Alappuzha",
                        "latitude": 9.49,
                        "longitude": 76.33,
                        "status": "active",
                        "is_standby": False,
                    }
                ],
            ),
            (
                "FROM offices o",
                lambda _s, _p: [
                    {
                        "hub_id": 1,
                        "name": "Active Hub 1",
                        "district": "Alappuzha",
                        "latitude": 9.49,
                        "longitude": 76.33,
                        "status": "active",
                        "is_standby": False,
                    },
                    {
                        "hub_id": 2,
                        "name": "Standby Office 2",
                        "district": "Ernakulam",
                        "latitude": 9.98,
                        "longitude": 76.28,
                        "status": "standby",
                        "is_standby": True,
                    },
                ],
            ),
        ]
        return _FakeDashConn(handlers)

    def _assert_contract_keys(self, body):
        for k in ("disaster", "kpis", "triage", "forecast_vs_actual", "map_geojson", "model"):
            self.assertIn(k, body)
        for k in ("open_camps", "total_occupancy", "active_hubs", "requests", "drafts_pending", "allocations"):
            self.assertIn(k, body["kpis"])
        for k in ("anomalies", "inactive_camps", "unlisted_requests"):
            self.assertIn(k, body["triage"])
        self.assertEqual(body["map_geojson"]["type"], "FeatureCollection")
        self.assertIsInstance(body["map_geojson"]["features"], list)

    def test_empty_disaster_and_no_disaster_return_zero_kpis(self):
        config.DEV_BYPASS_LOGIN = True
        empty_fva = {
            "disaster_id": 2,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 0.0, "forecast_median": 0.0, "forecast_high": 0.0, "actual_requested": 0, "n_open_camps": 0},
            "model": {"is_synthetic_trained": False, "training_rows": {"synthetic": 0, "real": 0}, "has_real_data": False},
        }

        with (
            patch.object(dashboard_router, "get_conn", side_effect=lambda: self._make_empty_disaster_conn(with_disaster=True)),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=empty_fva),
        ):
            r = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self._assert_contract_keys(body)
        self.assertEqual(body["disaster"]["disaster_id"], 2)
        self.assertEqual(body["kpis"]["open_camps"], 0)
        self.assertEqual(body["kpis"]["total_occupancy"], 0)
        self.assertEqual(body["kpis"]["active_hubs"], 0)
        self.assertEqual(body["kpis"]["requests"]["total"], 0)
        self.assertEqual(body["kpis"]["allocations"]["total"], 0)
        self.assertEqual(body["triage"], {"anomalies": 0, "inactive_camps": 0, "unlisted_requests": 0})
        self.assertEqual(body["map_geojson"]["features"], [])

        # No disaster row at all -> disaster=None, zero KPIs, HTTP 200
        with patch.object(dashboard_router, "get_conn", side_effect=lambda: self._make_empty_disaster_conn(with_disaster=False)):
            r_none = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r_none.status_code, 200)
        b_none = r_none.json()
        self._assert_contract_keys(b_none)
        self.assertIsNone(b_none["disaster"])
        self.assertEqual(b_none["kpis"]["open_camps"], 0)

    def test_populated_dashboard_kpis_triage_and_html_fallback(self):
        config.DEV_BYPASS_LOGIN = True
        fake_fva = {
            "disaster_id": 1,
            "target_date": "2026-12-14",
            "items": [{"item_id": 1, "item_code": "FW01", "name": "Water", "unit": "litre", "forecast_low": 400.0, "forecast_median": 500.0, "forecast_high": 600.0, "actual_requested": 450, "n_camps": 1, "camps_by_source": {"qrf": 0, "baseline_fallback": 1}}],
            "totals": {"forecast_low": 400.0, "forecast_median": 500.0, "forecast_high": 600.0, "actual_requested": 450, "n_open_camps": 1},
            "model": {"is_synthetic_trained": True, "training_rows": {"synthetic": 9800, "real": 0}, "has_real_data": False},
        }
        conns = []

        def _get_conn():
            c = self._make_populated_conn()
            conns.append(c)
            return c

        with (
            patch.object(dashboard_router, "get_conn", side_effect=_get_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fake_fva),
        ):
            client = TestClient(self.app)
            r_json = client.get("/dashboard?format=json")
            # Default HTML Accept when admin_dashboard.html does not exist -> 200 JSON fallback (never 500)
            r_html = client.get("/dashboard", headers={"Accept": "text/html"})

        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(r_html.status_code, 200)
        self.assertTrue(all(c.closed for c in conns))

        body = r_json.json()
        self._assert_contract_keys(body)
        self.assertEqual(body["kpis"]["open_camps"], 2)
        self.assertEqual(body["kpis"]["total_occupancy"], 350)
        self.assertEqual(body["kpis"]["camps_needing_supply"], 1)
        self.assertEqual(body["kpis"]["active_hubs"], 1)
        self.assertEqual(body["kpis"]["requests"]["total"], 7)
        self.assertEqual(body["kpis"]["requests"]["by_status"]["pending"], 5)
        self.assertEqual(body["kpis"]["drafts_pending"], 2)
        self.assertEqual(body["kpis"]["allocations"]["total"], 7)
        self.assertEqual(body["kpis"]["allocations"]["by_status"]["delivered"], 4)
        self.assertEqual(body["triage"], {"anomalies": 2, "inactive_camps": 1, "unlisted_requests": 3})
        self.assertEqual(body["model"]["training_rows"], {"synthetic": 9800, "real": 0})

    def test_geojson_open_only_vs_standby_and_skips_missing_coords(self):
        config.DEV_BYPASS_LOGIN = True
        fake_fva = {"disaster_id": 1, "target_date": "2026-12-14", "items": [], "totals": {"forecast_low": 0.0, "forecast_median": 0.0, "forecast_high": 0.0, "actual_requested": 0, "n_open_camps": 0}, "model": {"is_synthetic_trained": False, "training_rows": {"synthetic": 0, "real": 0}, "has_real_data": False}}

        with (
            patch.object(dashboard_router, "get_conn", side_effect=self._make_populated_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fake_fva),
        ):
            client = TestClient(self.app)
            r_default = client.get("/dashboard?format=json")
            r_standby = client.get("/dashboard?format=json&include_standby=true")

        self.assertEqual(r_default.status_code, 200)
        feats_default = r_default.json()["map_geojson"]["features"]
        # Only 1 open camp (missing-coords camp skipped) + 1 active hub = 2 features
        self.assertEqual(len(feats_default), 2)
        for f in feats_default:
            self.assertEqual(f["type"], "Feature")
            self.assertEqual(f["geometry"]["type"], "Point")
            coords = f["geometry"]["coordinates"]
            self.assertEqual(len(coords), 2)
            self.assertIsInstance(coords[0], float)
            self.assertIsInstance(coords[1], float)
            self.assertNotIn("standby", f["properties"])

        feats_sb = r_standby.json()["map_geojson"]["features"]
        self.assertEqual(len(feats_sb), 4)
        standby_feats = [f for f in feats_sb if f["properties"].get("standby") is True]
        self.assertEqual(len(standby_feats), 2)
        self.assertEqual({f["properties"]["kind"] for f in standby_feats}, {"camp", "hub"})

    def test_dashboard_auth_rbac(self):
        config.DEV_BYPASS_LOGIN = False
        users_by_id = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
            3: {"user_id": 3, "username": "hub1", "full_name": "Hub Coord", "role": "hub_coordinator", "disaster_id": 1, "camp_id": None, "hub_id": 1, "district": "Alappuzha"},
            4: {"user_id": 4, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }
        empty_fva = {"disaster_id": 2, "target_date": "2026-12-14", "items": [], "totals": {"forecast_low": 0.0, "forecast_median": 0.0, "forecast_high": 0.0, "actual_requested": 0, "n_open_camps": 0}, "model": {"is_synthetic_trained": False, "training_rows": {"synthetic": 0, "real": 0}, "has_real_data": False}}

        with (
            patch.object(dashboard_router, "get_conn", side_effect=lambda: self._make_empty_disaster_conn(with_disaster=True)),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=empty_fva),
            patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)),
        ):
            client = TestClient(self.app)
            self.assertEqual(client.get("/dashboard?format=json").status_code, 401)

            for uid in (2, 3, 4):
                tok = serializer.dumps(make_session_payload(users_by_id[uid]))
                client.cookies.set("session_user", tok)
                self.assertEqual(client.get("/dashboard?format=json").status_code, 403)

            adm_tok = serializer.dumps(make_session_payload(users_by_id[1]))
            client.cookies.set("session_user", adm_tok)
            self.assertEqual(client.get("/dashboard?format=json").status_code, 200)


class TestForecastVsActualEngine(unittest.TestCase):

    def setUp(self):
        clear_model_cache()

    def tearDown(self):
        clear_model_cache()

    def test_forecast_camp_item_contract_keys_preserved(self):
        expected = (
            "low",
            "median",
            "high",
            "source",
            "interval_available",
            "is_synthetic_trained",
            "camp_id",
            "disaster_id",
            "item_id",
            "item_code",
            "n_updates",
            "occupancy",
            "training_rows",
        )
        self.assertEqual(FORECAST_CAMP_ITEM_CONTRACT_KEYS, expected)
        self.assertEqual(len(FORECAST_CAMP_ITEM_CONTRACT_KEYS), 13)

    def test_get_forecast_vs_actual_empty_and_error_handling(self):
        # Empty disaster (0 open camps)
        conn_empty = _FakeDashConn([
            ("FROM items", lambda _s, _p: _sample_catalog_rows()),
            ("WITH latest_updates AS", lambda _s, _p: []),
            ("SUM(ri.qty_requested)", lambda _s, _p: []),
        ])
        res_empty = get_forecast_vs_actual(conn_empty, disaster_id=1, target_date="2026-12-14")
        self.assertNotIn("error", res_empty)
        self.assertEqual(res_empty["totals"]["n_open_camps"], 0)
        self.assertEqual(res_empty["totals"]["forecast_median"], 0.0)
        self.assertEqual(len(res_empty["items"]), len(_sample_catalog_rows()))
        self.assertLessEqual(conn_empty.total_executes, 5)

        # DB error -> clean dict with "error" string and zero totals, rollback called
        def _boom(_s, _p):
            raise RuntimeError("simulated SQL timeout")

        conn_err = _FakeDashConn([("FROM items", _boom)])
        res_err = get_forecast_vs_actual(conn_err, disaster_id=1, target_date="2026-12-14")
        self.assertTrue(conn_err.rolled_back)
        self.assertIn("error", res_err)
        self.assertIn("simulated SQL timeout", res_err["error"])
        self.assertEqual(res_err["totals"]["forecast_median"], 0.0)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_get_forecast_vs_actual_totals_cold_start_zero_occ_and_fixed_queries(self):
        bundle = get_blended_model(conn=None, disaster_id=1)
        items_catalog = [
            (1, "FW01", "Drinking water (bottled or tanker)", "FW", "litre"),
            (2, "FW02", "Rice", "FW", "kg"),
        ]
        # Camp 1: QRF eligible (n_updates=5, occ=200)
        # Camp 2: cold-start baseline (n_updates=2, occ=100)
        # Camp 3: zero occupancy (n_updates=4, occ=0)
        camps = [
            (1, 200, 30, 20, 5, 5, 3, 2, 5, date(2026, 12, 5), date(2026, 12, 1)),
            (2, 100, 10, 10, 0, 0, 2, 2, 2, date(2026, 12, 3), date(2026, 12, 1)),
            (3, 0, 0, 0, 0, 0, 1, 1, 4, date(2026, 12, 4), date(2026, 12, 1)),
        ]
        actuals = [(1, 750), (2, 120)]

        conn = _FakeDashConn([
            ("FROM items", lambda _s, _p: items_catalog),
            ("WITH latest_updates AS", lambda _s, _p: camps),
            ("SUM(ri.qty_requested)", lambda _s, _p: actuals),
        ])
        res = get_forecast_vs_actual(
            conn, disaster_id=1, target_date="2026-12-14", model_bundle=bundle
        )
        self.assertLessEqual(conn.total_executes, 5)
        self.assertEqual(res["totals"]["n_open_camps"], 3)
        self.assertEqual(res["totals"]["actual_requested"], 870)

        by_code = {it["item_code"]: it for it in res["items"]}
        self.assertEqual(by_code["FW01"]["actual_requested"], 750)
        self.assertEqual(by_code["FW02"]["actual_requested"], 120)
        for code in ("FW01", "FW02"):
            row = by_code[code]
            self.assertEqual(row["camps_by_source"], {"qrf": 2, "baseline_fallback": 1})
            self.assertLessEqual(row["forecast_low"], row["forecast_median"])
            self.assertLessEqual(row["forecast_median"], row["forecast_high"])
            # Cold-start Camp 2 baseline contribution must be included (>= 100 * planning_value)
            min_baseline = 100.0 * SPHERE_NORMS[code]["planning_value_per_person_per_day"]
            self.assertGreaterEqual(row["forecast_median"], min_baseline)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_get_forecast_vs_actual_1000_open_camps_scale(self):
        bundle = get_blended_model(conn=None, disaster_id=1)
        items_catalog = _sample_catalog_rows()
        camps_1000 = [
            (
                cid,
                80 + (cid % 350),
                15,
                10,
                2,
                3,
                1 + (cid % 5),
                1 + (cid % 4),
                0 if cid % 4 == 0 else 5,
                date(2026, 12, 6),
                date(2026, 12, 1),
            )
            for cid in range(1, 1001)
        ]
        conn = _FakeDashConn([
            ("FROM items", lambda _s, _p: items_catalog),
            ("WITH latest_updates AS", lambda _s, _p: camps_1000),
            ("SUM(ri.qty_requested)", lambda _s, _p: [(1, 250000)]),
        ])

        t0 = time.perf_counter()
        res = get_forecast_vs_actual(
            conn, disaster_id=1, target_date="2026-12-14", model_bundle=bundle
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"[BENCHMARK] 1000-camp forecast_vs_actual vectorized ({len(items_catalog)} items): {elapsed_ms:.2f} ms")

        self.assertLessEqual(conn.total_executes, 5)
        self.assertEqual(res["totals"]["n_open_camps"], 1000)
        self.assertEqual(len(res["items"]), len(items_catalog))
        for it in res["items"]:
            self.assertLessEqual(it["forecast_low"], it["forecast_median"])
            self.assertLessEqual(it["forecast_median"], it["forecast_high"])
        limit_ms = _bench_limit(1000.0, 5000.0)
        self.assertLess(elapsed_ms, limit_ms, f"1000-camp forecast_vs_actual took {elapsed_ms:.2f} ms (>= {limit_ms:.1f} ms)")


class TestDashboardLiveSmoke(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_live_read_only_smoke_on_relief_phase2(self):
        config.DEV_BYPASS_LOGIN = True
        client = TestClient(self.app)
        t0 = time.perf_counter()
        resp = client.get("/dashboard?format=json")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        for k in ("disaster", "kpis", "triage", "forecast_vs_actual", "map_geojson", "model"):
            self.assertIn(k, body)
        self.assertEqual(body["map_geojson"]["type"], "FeatureCollection")

        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM camps;")
                total_camps = int(cur.fetchone()[0])

                cur.execute(
                    """
                    SELECT disaster_id
                    FROM disasters
                    ORDER BY (status = 'active') DESC, disaster_id DESC
                    LIMIT 1;
                    """
                )
                d_row = cur.fetchone()
                active_did = int(d_row[0]) if d_row is not None else None

                if active_did is None:
                    expected_open_camps = 0
                    expected_active_hubs = 0
                else:
                    cur.execute(
                        """
                        SELECT COUNT(*)
                        FROM disaster_camps dc
                        JOIN camps c ON dc.camp_id = c.camp_id
                        WHERE dc.disaster_id = %s
                          AND dc.status = 'open'
                          AND c.latitude IS NOT NULL
                          AND c.longitude IS NOT NULL;
                        """,
                        (active_did,),
                    )
                    expected_open_camps = int(cur.fetchone()[0])

                    cur.execute(
                        """
                        SELECT COUNT(*)
                        FROM disaster_hubs dh
                        JOIN offices o ON dh.office_id = o.office_id
                        WHERE dh.disaster_id = %s
                          AND dh.status = 'active'
                          AND o.latitude IS NOT NULL
                          AND o.longitude IS NOT NULL;
                        """,
                        (active_did,),
                    )
                    expected_active_hubs = int(cur.fetchone()[0])
        finally:
            conn.close()

        expected_total = expected_open_camps + expected_active_hubs
        endpoint_did = body["disaster"]["disaster_id"] if body["disaster"] else None
        self.assertEqual(endpoint_did, active_did)

        features = body["map_geojson"]["features"]
        print(
            f"[LIVE_SMOKE] GET /dashboard?format=json "
            f"open_camps={expected_open_camps}, active_hubs={expected_active_hubs}, "
            f"features={len(features)}, total_camps={total_camps}, elapsed={elapsed_ms:.2f} ms"
        )

        self.assertEqual(len(features), expected_total)
        self.assertLessEqual(len(features), expected_total)

        camp_features = []
        hub_features = []
        for feat in features:
            props = feat["properties"]
            self.assertFalse(props.get("standby", False))
            coords = (feat.get("geometry") or {}).get("coordinates")
            self.assertIsNotNone(coords)
            self.assertEqual(len(coords), 2)
            self.assertIsNotNone(coords[0])
            self.assertIsNotNone(coords[1])
            self.assertTrue(math.isfinite(float(coords[0])))
            self.assertTrue(math.isfinite(float(coords[1])))

            kind = props.get("kind")
            if kind == "camp":
                self.assertEqual(props.get("status"), "open")
                camp_features.append(feat)
            elif kind == "hub":
                self.assertEqual(props.get("status"), "active")
                hub_features.append(feat)
            else:
                self.fail(f"Unexpected GeoJSON feature kind: {kind!r}")

        self.assertEqual(len(camp_features), expected_open_camps)
        self.assertEqual(len(hub_features), expected_active_hubs)
        if expected_open_camps < total_camps:
            self.assertLess(len(camp_features), total_camps)


@contextmanager
def _simulate_blocked_qrf_import(exc_factory):
    real_import = builtins.__import__

    def _blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        top = (name or "").split(".", 1)[0]
        if top in ("quantile_forest", "sklearn"):
            raise exc_factory(name)
        return real_import(name, globals, locals, fromlist, level)

    clear_model_cache()
    _reset_qrf_probe()
    try:
        with patch.object(builtins, "__import__", side_effect=_blocked_import):
            yield
    finally:
        _reset_qrf_probe()
        clear_model_cache()


class TestDashboardBlockedQRFGuard(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        _reset_qrf_probe()
        clear_model_cache()

    def _make_full_dashboard_conn(self):
        base = TestDashboardRouterAndGeoJSON()._make_populated_conn()
        extra_handlers = [
            (
                "FROM items",
                lambda _s, _p: [
                    {"item_id": 1, "item_code": "FW01", "name": "Water", "group_code": "FW", "unit": "litre"},
                    {"item_id": 2, "item_code": "FW02", "name": "Rice", "group_code": "FW", "unit": "kg"},
                ],
            ),
            (
                "WITH latest_updates AS",
                lambda _s, _p: [
                    {
                        "camp_id": 10,
                        "occupancy": 200,
                        "children_count": 20,
                        "elderly_count": 10,
                        "pregnant_count": 5,
                        "disabled_count": 5,
                        "damage_level": 4,
                        "access_difficulty": 2,
                        "n_updates": 6,
                        "update_date": date(2026, 12, 6),
                        "start_date": date(2026, 12, 1),
                    }
                ],
            ),
            ("SUM(ri.qty_requested)", lambda _s, _p: [{"item_id": 1, "actual_requested": 450}]),
        ]
        return _FakeDashConn(extra_handlers + base._handlers)

    def test_blocked_qrf_imports_fall_back_to_baseline_and_dashboard_returns_200(self):
        admin_user = {
            "user_id": 1,
            "username": "admin_guard",
            "role": "admin",
            "hub_id": None,
            "camp_id": None,
            "is_active": True,
        }
        expected_fw01 = 200.0 * SPHERE_NORMS["FW01"]["planning_value_per_person_per_day"]
        expected_fw02 = 200.0 * SPHERE_NORMS["FW02"]["planning_value_per_person_per_day"]
        expected_total = round(expected_fw01 + expected_fw02, 4)

        cases = [
            ("ImportError", lambda pkg: ImportError(f"DLL load failed importing {pkg}")),
            ("OSError", lambda pkg: OSError(1114, f"Blocked DLL load for {pkg}")),
        ]
        for label, exc_factory in cases:
            with self.subTest(blocked_with=label):
                with _simulate_blocked_qrf_import(exc_factory):
                    self.assertFalse(qrf_usable())
                    self.assertIsNotNone(qrf_unavailable_reason())

                    fva_res = get_forecast_vs_actual(
                        self._make_full_dashboard_conn(),
                        disaster_id=1,
                        target_date="2026-12-14",
                    )
                    self.assertNotIn("error", fva_res)
                    self.assertEqual(fva_res["totals"]["forecast_median"], expected_total)
                    self.assertFalse(fva_res["model"]["is_synthetic_trained"])
                    by_code = {it["item_code"]: it for it in fva_res["items"]}
                    self.assertEqual(by_code["FW01"]["camps_by_source"], {"qrf": 0, "baseline_fallback": 1})
                    self.assertEqual(by_code["FW01"]["forecast_median"], expected_fw01)

                    config.DEV_BYPASS_LOGIN = False
                    with (
                        patch.object(dashboard_router, "get_conn", side_effect=self._make_full_dashboard_conn),
                        patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: admin_user if uid == 1 else None),
                    ):
                        client = TestClient(self.app)
                        tok = serializer.dumps(make_session_payload(admin_user))
                        client.cookies.set("session_user", tok)
                        resp = client.get("/dashboard?format=json")
                    self.assertEqual(resp.status_code, 200)
                    body = resp.json()
                    self.assertNotIn("error", body["forecast_vs_actual"])
                    self.assertEqual(
                        body["forecast_vs_actual"]["totals"]["forecast_median"],
                        expected_total,
                    )
                    self.assertFalse(body["model"]["is_synthetic_trained"])


class _RolledBackConnProxy:
    """Delegate to a real psycopg2 connection without closing/committing until test cleanup."""

    def __init__(self, real_conn):
        self._real = real_conn

    def cursor(self, *args, **kwargs):
        return self._real.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return self._real.rollback()

    def close(self):
        return None


class TestDay7DashboardTemplateContracts(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_day7_keys_present_and_identical_in_json_and_html_and_links_valid(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT camp_id FROM disaster_camps WHERE disaster_id = 1 AND status = 'open' ORDER BY camp_id ASC LIMIT 1;"
                )
                camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "SELECT hub_id FROM disaster_hubs WHERE disaster_id = 1 AND status = 'active' ORDER BY hub_id ASC LIMIT 1;"
                )
                hub_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT c.camp_id, c.name, d.name
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    WHERE c.camp_id = %s;
                    """,
                    (camp_id,),
                )
                camp_info = cur.fetchone()
                camp_district = str(camp_info[2])

                # Insert a camp_hub_assignment if none exists for this camp inside rolled-back tx
                cur.execute(
                    "SELECT 1 FROM camp_hub_assignments WHERE disaster_id = 1 AND camp_id = %s AND assigned_to IS NULL;",
                    (camp_id,),
                )
                if cur.fetchone() is None:
                    cur.execute(
                        "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (1, %s, %s);",
                        (camp_id, hub_id),
                    )

                # Seed temporary anomaly & unlisted & inactive flag in rolled-back tx
                cur.execute("UPDATE disaster_camps SET inactive_flagged = TRUE WHERE disaster_id = 1 AND camp_id = %s;", (camp_id,))
                cur.execute("SELECT user_id FROM users ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, is_anomaly, anomaly_reason)
                    VALUES (1, %s, %s, 'pending', FALSE, TRUE, 'Day 7 contract test spike');
                    """,
                    (camp_id, uid),
                )
                cur.execute(
                    """
                    INSERT INTO unlisted_item_requests (disaster_id, camp_id, requested_by, item_name, unit, qty, reason, status)
                    VALUES (1, %s, %s, 'Tarpaulin XL', 'piece', 15, 'Flood roof leak', 'pending');
                    """,
                    (camp_id, uid),
                )

            proxy = _RolledBackConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                client = TestClient(self.app)
                r_json = client.get("/dashboard?format=json")
                self.assertEqual(r_json.status_code, 200)
                body = r_json.json()

                # Also verify HTML TemplateResponse context matches JSON when template exists
                with (
                    patch.object(dashboard_router.Path, "is_file", return_value=True),
                    patch.object(
                        dashboard_router.templates,
                        "TemplateResponse",
                        return_value=dashboard_router.JSONResponse(status_code=200, content={"ok": True}),
                    ) as spy_tpl,
                ):
                    r_html = client.get("/dashboard", headers={"Accept": "text/html"})
                self.assertEqual(r_html.status_code, 200)
                ctx = spy_tpl.call_args.kwargs["context"]

                for k in (
                    "disaster", "kpis", "triage", "triage_alerts",
                    "forecast_vs_actual", "map_geojson", "map_links_geojson",
                    "model", "district", "districts", "include_standby",
                ):
                    self.assertIn(k, body)
                    self.assertIn(k, ctx)

                self.assertIsNone(body["district"])
                self.assertFalse(body["include_standby"])
                self.assertGreaterEqual(len(body["districts"]), 14)

                # map_geojson remains strictly Point features; map_links_geojson holds LineStrings
                for feat in body["map_geojson"]["features"]:
                    self.assertEqual(feat["geometry"]["type"], "Point")
                self.assertEqual(body["map_links_geojson"]["type"], "FeatureCollection")
                self.assertGreaterEqual(len(body["map_links_geojson"]["features"]), 1)
                for lfeat in body["map_links_geojson"]["features"]:
                    self.assertEqual(lfeat["geometry"]["type"], "LineString")
                    coords = lfeat["geometry"]["coordinates"]
                    self.assertEqual(len(coords), 2)
                    self.assertEqual(len(coords[0]), 2)
                    self.assertEqual(len(coords[1]), 2)

                # triage_alerts populated with previews
                ta = body["triage_alerts"]
                self.assertGreaterEqual(ta["anomalies"]["count"], 1)
                self.assertGreaterEqual(len(ta["anomalies"]["items"]), 1)
                self.assertGreaterEqual(ta["inactive_camps"]["count"], 1)
                self.assertGreaterEqual(len(ta["inactive_camps"]["items"]), 1)
                self.assertGreaterEqual(ta["unlisted_requests"]["count"], 1)
                self.assertGreaterEqual(len(ta["unlisted_requests"]["items"]), 1)

                # Valid, empty-string, and unknown district filters on dashboard
                r_dist = client.get(f"/dashboard?format=json&district={camp_district}")
                self.assertEqual(r_dist.status_code, 200)
                b_dist = r_dist.json()
                self.assertEqual(b_dist["district"], camp_district)
                self.assertGreaterEqual(b_dist["kpis"]["open_camps"], 1)

                r_empty_str = client.get("/dashboard?format=json&district=")
                self.assertEqual(r_empty_str.status_code, 200)
                self.assertIsNone(r_empty_str.json()["district"])

                r_unk = client.get("/dashboard?format=json&district=Atlantis")
                self.assertEqual(r_unk.status_code, 200)
                b_unk = r_unk.json()
                self.assertEqual(b_unk["district"], "Atlantis")
                self.assertEqual(b_unk["kpis"]["open_camps"], 0)
                self.assertEqual(b_unk["triage"], {"anomalies": 0, "inactive_camps": 0, "unlisted_requests": 0})
                self.assertEqual(b_unk["map_geojson"], {"type": "FeatureCollection", "features": []})
                self.assertEqual(b_unk["map_links_geojson"], {"type": "FeatureCollection", "features": []})

                # include_standby toggle changes standby features cleanly
                r_sb = client.get("/dashboard?format=json&include_standby=true")
                self.assertEqual(r_sb.status_code, 200)
                self.assertTrue(r_sb.json()["include_standby"])
                self.assertGreater(len(r_sb.json()["map_geojson"]["features"]), len(body["map_geojson"]["features"]))
        finally:
            conn.rollback()
            conn.close()

    def test_day7_empty_disaster_and_missing_column_degrade_gracefully(self):
        config.DEV_BYPASS_LOGIN = True
        empty_conn = TestDashboardRouterAndGeoJSON()._make_empty_disaster_conn(with_disaster=False)
        with patch.object(dashboard_router, "get_conn", return_value=empty_conn):
            r = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r.status_code, 200)
        b = r.json()
        self.assertIsNone(b["disaster"])
        self.assertEqual(b["kpis"]["open_camps"], 0)
        self.assertEqual(b["map_geojson"], {"type": "FeatureCollection", "features": []})
        self.assertEqual(b["map_links_geojson"], {"type": "FeatureCollection", "features": []})
        self.assertEqual(
            b["triage_alerts"],
            {
                "anomalies": {"count": 0, "items": []},
                "inactive_camps": {"count": 0, "items": []},
                "unlisted_requests": {"count": 0, "items": []},
            },
        )

        # Missing column in preview SELECT degrades cleanly to empty items (no 500)
        base_handlers = list(TestDashboardRouterAndGeoJSON()._make_populated_conn()._handlers)

        def _missing_col(_s, _p):
            raise RuntimeError("column dc.inactive_flagged does not exist")

        err_conn = _FakeDashConn([("inactive_flagged = TRUE\n", _missing_col)] + base_handlers)
        with patch.object(dashboard_router, "get_conn", return_value=err_conn):
            r_deg = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r_deg.status_code, 200)
        self.assertEqual(r_deg.json()["triage_alerts"]["inactive_camps"]["items"], [])


class TestDay9MapGroundTruth(unittest.TestCase):
    """Day 9 GeoJSON map ground truth, popup contract, coordinate bounds, and rolled-back DB tests."""

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_map_ground_truth_open_standby_popups_links_district_coords_and_zero_capacity(self):
        import json
        from datetime import timezone

        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT dh.hub_id, o.name, o.district_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE dh.disaster_id = %s AND dh.status = 'active' ORDER BY dh.hub_id ASC LIMIT 1;",
                    (disaster_id,),
                )
                hub_row = cur.fetchone()
                self.assertIsNotNone(hub_row)
                hub1_id, hub1_name, hub1_dist_id = int(hub_row[0]), str(hub_row[1]), int(hub_row[2])

                cur.execute(
                    "SELECT district_id, name FROM districts WHERE district_id = %s;",
                    (hub1_dist_id,),
                )
                d1_row = cur.fetchone()
                d1_id, d1_name = int(d1_row[0]), str(d1_row[1])

                cur.execute(
                    "SELECT district_id, name FROM districts WHERE district_id <> %s ORDER BY district_id ASC LIMIT 1;",
                    (d1_id,),
                )
                d2_row = cur.fetchone()
                d2_id, d2_name = int(d2_row[0]), str(d2_row[1])

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                user_row = cur.fetchone()
                user_id = int(user_row[0]) if user_row else None

                # Insert temporary camps inside rolled-back transaction:
                # 1) Emergency camp with capacity=200, occupancy=120, hub assignment, valid coords in d1
                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Day9 Emergency Camp', %s, 9.981600, 76.299900, 200)
                    RETURNING camp_id;
                    """,
                    (d1_id,),
                )
                camp_em = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, access_difficulty)
                    VALUES (%s, %s, 'open', 120, 4, 2);
                    """,
                    (disaster_id, camp_em),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_em, hub1_id),
                )
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, escalated, is_draft)
                    VALUES (%s, %s, %s, 'pending', TRUE, FALSE);
                    """,
                    (disaster_id, camp_em, user_id),
                )

                # 2) Zero-capacity unassigned camp with valid coords in d2
                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Day9 ZeroCap Camp', %s, 10.527600, 76.214400, 0)
                    RETURNING camp_id;
                    """,
                    (d2_id,),
                )
                camp_zcap = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, access_difficulty)
                    VALUES (%s, %s, 'open', 45, 2, 1);
                    """,
                    (disaster_id, camp_zcap),
                )

                # 3) Out-of-range latitude camp (> 90) and out-of-range longitude camp (> 180)
                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Day9 BadLat Camp', %s, 95.500000, 76.300000, 100)
                    RETURNING camp_id;
                    """,
                    (d1_id,),
                )
                camp_bad_lat = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 10);",
                    (disaster_id, camp_bad_lat),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_bad_lat, hub1_id),
                )

                cur.execute(
                    """
                    INSERT INTO camps (name, district_id, latitude, longitude, capacity)
                    VALUES ('Day9 BadLng Camp', %s, 9.500000, 185.500000, 100)
                    RETURNING camp_id;
                    """,
                    (d1_id,),
                )
                camp_bad_lng = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 10);",
                    (disaster_id, camp_bad_lng),
                )

            proxy = _RolledBackConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                client = TestClient(self.app)

                # b) Before any priority run: saw_score must be None; capacity=0 works without error
                r_no_run = client.get("/dashboard?format=json")
                self.assertEqual(r_no_run.status_code, 200)
                b_no_run = r_no_run.json()
                pts_no_run = {
                    (f["properties"]["kind"], f["properties"]["id"]): f
                    for f in b_no_run["map_geojson"]["features"]
                }
                self.assertIn(("camp", camp_em), pts_no_run)
                self.assertIn(("camp", camp_zcap), pts_no_run)
                self.assertNotIn(("camp", camp_bad_lat), pts_no_run)
                self.assertNotIn(("camp", camp_bad_lng), pts_no_run)
                self.assertIsNone(pts_no_run[("camp", camp_em)]["properties"]["saw_score"])
                self.assertIsNone(pts_no_run[("camp", camp_zcap)]["properties"]["saw_score"])
                self.assertEqual(pts_no_run[("camp", camp_zcap)]["properties"]["capacity"], 0)

                # Insert ONE priority run with tz-aware now and known SAW scores
                with conn.cursor() as cur:
                    now_utc = datetime.now(timezone.utc)
                    cur.execute(
                        """
                        INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json)
                        VALUES (%s, %s, %s, %s)
                        RETURNING run_id;
                        """,
                        (disaster_id, now_utc, user_id, json.dumps({"people": 1.0})),
                    )
                    pr_id = int(cur.fetchone()[0])
                    cur.execute(
                        """
                        INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown)
                        VALUES
                            (%s, %s, 88.50, 1, '{}'::jsonb),
                            (%s, %s, 42.25, 2, '{}'::jsonb);
                        """,
                        (pr_id, camp_em, pr_id, camp_zcap),
                    )

                    # SQL ground truth counts
                    cur.execute(
                        """
                        SELECT c.camp_id
                        FROM disaster_camps dc
                        JOIN camps c ON dc.camp_id = c.camp_id
                        WHERE dc.disaster_id = %s AND dc.status = 'open'
                          AND c.latitude BETWEEN -90 AND 90
                          AND c.longitude BETWEEN -180 AND 180;
                        """,
                        (disaster_id,),
                    )
                    expected_open_camp_ids = {int(r[0]) for r in cur.fetchall()}

                    cur.execute(
                        """
                        SELECT dh.hub_id
                        FROM disaster_hubs dh
                        JOIN offices o ON dh.office_id = o.office_id
                        WHERE dh.disaster_id = %s AND dh.status = 'active'
                          AND o.latitude BETWEEN -90 AND 90
                          AND o.longitude BETWEEN -180 AND 180;
                        """,
                        (disaster_id,),
                    )
                    expected_active_hub_ids = {int(r[0]) for r in cur.fetchall()}

                    cur.execute(
                        """
                        SELECT cha.camp_id, cha.hub_id
                        FROM camp_hub_assignments cha
                        JOIN camps c ON cha.camp_id = c.camp_id
                        JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = cha.disaster_id
                        JOIN disaster_hubs dh ON cha.hub_id = dh.hub_id AND dh.disaster_id = cha.disaster_id
                        JOIN offices o ON dh.office_id = o.office_id
                        WHERE cha.disaster_id = %s
                          AND cha.assigned_to IS NULL
                          AND dc.status = 'open'
                          AND dh.status = 'active'
                          AND c.latitude BETWEEN -90 AND 90
                          AND c.longitude BETWEEN -180 AND 180
                          AND o.latitude BETWEEN -90 AND 90
                          AND o.longitude BETWEEN -180 AND 180;
                        """,
                        (disaster_id,),
                    )
                    expected_links = {(int(r[0]), int(r[1])) for r in cur.fetchall()}

                    cur.execute(
                        """
                        SELECT COUNT(*) FROM camps
                        WHERE latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180;
                        """
                    )
                    expected_all_camps = int(cur.fetchone()[0])

                    cur.execute(
                        """
                        SELECT COUNT(*) FROM offices
                        WHERE active = TRUE AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180;
                        """
                    )
                    expected_all_hubs = int(cur.fetchone()[0])

                # a) Open-only default vs SQL ground truth
                r_open = client.get("/dashboard?format=json")
                self.assertEqual(r_open.status_code, 200)
                b_open = r_open.json()
                open_features = b_open["map_geojson"]["features"]
                camp_feats = {f["properties"]["camp_id"]: f for f in open_features if f["properties"]["kind"] == "camp"}
                hub_feats = {f["properties"]["hub_id"]: f for f in open_features if f["properties"]["kind"] == "hub"}
                self.assertEqual(set(camp_feats.keys()), expected_open_camp_ids)
                self.assertEqual(set(hub_feats.keys()), expected_active_hub_ids)

                # b) Popup values exact match against DB ground truth
                em_props = camp_feats[camp_em]["properties"]
                self.assertEqual(em_props["name"], "Day9 Emergency Camp")
                self.assertEqual(em_props["district"], d1_name)
                self.assertEqual(em_props["occupancy"], 120)
                self.assertEqual(em_props["capacity"], 200)
                self.assertEqual(em_props["saw_score"], 88.5)
                self.assertEqual(em_props["assigned_hub_id"], hub1_id)
                self.assertEqual(em_props["assigned_hub_name"], hub1_name)
                self.assertIs(em_props["emergency"], True)

                zc_props = camp_feats[camp_zcap]["properties"]
                self.assertEqual(zc_props["name"], "Day9 ZeroCap Camp")
                self.assertEqual(zc_props["district"], d2_name)
                self.assertEqual(zc_props["occupancy"], 45)
                self.assertEqual(zc_props["capacity"], 0)
                self.assertEqual(zc_props["saw_score"], 42.25)
                self.assertIsNone(zc_props["assigned_hub_id"])
                self.assertIsNone(zc_props["assigned_hub_name"])
                self.assertIs(zc_props["emergency"], False)

                for hfeat in hub_feats.values():
                    self.assertIn("hub_id", hfeat["properties"])
                    self.assertIs(hfeat["properties"]["active"], True)

                # c) map_links_geojson LineString features match SQL and camp/hub point coords
                link_feats = b_open["map_links_geojson"]["features"]
                actual_links = {(lf["properties"]["camp_id"], lf["properties"]["hub_id"]) for lf in link_feats}
                self.assertEqual(actual_links, expected_links)
                for lf in link_feats:
                    self.assertEqual(lf["geometry"]["type"], "LineString")
                    coords = lf["geometry"]["coordinates"]
                    self.assertEqual(len(coords), 2)
                    cid_l = lf["properties"]["camp_id"]
                    hid_l = lf["properties"]["hub_id"]
                    self.assertEqual(coords[0], camp_feats[cid_l]["geometry"]["coordinates"])
                    self.assertEqual(coords[1], hub_feats[hid_l]["geometry"]["coordinates"])
                self.assertNotIn(camp_zcap, {c for c, _ in actual_links})
                self.assertNotIn(camp_bad_lat, {c for c, _ in actual_links})

                # f) All Point coordinates are finite [lng, lat] floats within valid WGS84 range
                for feat in open_features:
                    self.assertEqual(feat["geometry"]["type"], "Point")
                    pts = feat["geometry"]["coordinates"]
                    self.assertEqual(len(pts), 2)
                    lng, lat = pts
                    self.assertIsInstance(lng, (int, float))
                    self.assertIsInstance(lat, (int, float))
                    self.assertTrue(math.isfinite(lng) and -180.0 <= lng <= 180.0)
                    self.assertTrue(math.isfinite(lat) and -90.0 <= lat <= 90.0)

                # a) include_standby=true adds standby camps/hubs matching SQL
                r_sb = client.get("/dashboard?format=json&include_standby=true")
                self.assertEqual(r_sb.status_code, 200)
                sb_features = r_sb.json()["map_geojson"]["features"]
                self.assertEqual(len(sb_features), expected_all_camps + expected_all_hubs)

                # d) District filter shrinks features, links, KPIs, and triage; unknown district -> empty
                r_d2 = client.get(f"/dashboard?format=json&district={d2_name}")
                self.assertEqual(r_d2.status_code, 200)
                b_d2 = r_d2.json()
                self.assertEqual(b_d2["district"], d2_name)
                d2_pts = b_d2["map_geojson"]["features"]
                self.assertTrue(all(f["properties"]["district"] == d2_name for f in d2_pts))
                d2_camp_ids = {f["properties"]["camp_id"] for f in d2_pts if f["properties"]["kind"] == "camp"}
                self.assertIn(camp_zcap, d2_camp_ids)
                self.assertNotIn(camp_em, d2_camp_ids)
                self.assertEqual(b_d2["kpis"]["open_camps"], len(d2_camp_ids))
                self.assertTrue(all(lf["properties"]["district"] == d2_name for lf in b_d2["map_links_geojson"]["features"]))

                r_unk = client.get("/dashboard?format=json&district=UnknownDistrictXYZ")
                self.assertEqual(r_unk.status_code, 200)
                b_unk = r_unk.json()
                self.assertEqual(b_unk["map_geojson"]["features"], [])
                self.assertEqual(b_unk["map_links_geojson"]["features"], [])
                self.assertEqual(b_unk["kpis"]["open_camps"], 0)
                self.assertEqual(b_unk["kpis"]["active_hubs"], 0)
        finally:
            conn.rollback()
            conn.close()

    def test_malformed_and_null_coords_skipped_never_raise(self):
        config.DEV_BYPASS_LOGIN = True
        bad_cases = [
            (None, 76.3),
            (9.5, None),
            (float("nan"), 76.3),
            ("NaN", 76.3),
            (9.5, float("inf")),
            ("bad-lat", 76.3),
            (90.0001, 76.3),
            (-90.5, 76.3),
            (9.5, 180.0001),
            (9.5, -181.0),
        ]
        for lat, lon in bad_cases:
            self.assertIsNone(dashboard_router._safe_coord_pair(lon, lat))
        self.assertEqual(dashboard_router._safe_coord_pair("76.33", "9.50"), [76.33, 9.5])

        camp_rows = [
            {
                "camp_id": idx,
                "name": f"BadCoord {idx}",
                "district": "Alappuzha",
                "latitude": lat,
                "longitude": lon,
                "occupancy": 10,
                "damage_level": 1,
                "status": "open",
                "is_standby": False,
                "capacity": 50,
            }
            for idx, (lat, lon) in enumerate(bad_cases, start=100)
        ] + [
            {
                "camp_id": 200,
                "name": "ValidCoord",
                "district": "Alappuzha",
                "latitude": 9.4981,
                "longitude": 76.3388,
                "occupancy": 10,
                "damage_level": 1,
                "status": "open",
                "is_standby": False,
                "capacity": 50,
            }
        ]
        base_handlers = list(TestDashboardRouterAndGeoJSON()._make_populated_conn()._handlers)
        custom_handlers = [
            ("FROM disaster_camps dc", lambda _s, _p: camp_rows),
        ] + [h for h in base_handlers if h[0] != "FROM disaster_camps dc"]
        with patch.object(dashboard_router, "get_conn", return_value=_FakeDashConn(custom_handlers)):
            r = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r.status_code, 200)
        camp_ids = [
            f["properties"]["camp_id"]
            for f in r.json()["map_geojson"]["features"]
            if f["properties"]["kind"] == "camp"
        ]
        self.assertEqual(camp_ids, [200])

    def test_no_active_disaster_returns_200_empty_collections(self):
        config.DEV_BYPASS_LOGIN = True
        empty_conn = TestDashboardRouterAndGeoJSON()._make_empty_disaster_conn(with_disaster=False)
        with patch.object(dashboard_router, "get_conn", return_value=empty_conn):
            r = TestClient(self.app).get("/dashboard?format=json")
        self.assertEqual(r.status_code, 200)
        b = r.json()
        self.assertIsNone(b["disaster"])
        self.assertEqual(b["map_geojson"], {"type": "FeatureCollection", "features": []})
        self.assertEqual(b["map_links_geojson"], {"type": "FeatureCollection", "features": []})

    def test_no_active_disaster_html_renders_map_empty_banner(self):
        config.DEV_BYPASS_LOGIN = True
        empty_conn = TestDashboardRouterAndGeoJSON()._make_empty_disaster_conn(with_disaster=False)
        with patch.object(dashboard_router, "get_conn", return_value=empty_conn):
            r = TestClient(self.app).get("/dashboard", headers={"Accept": "text/html"})
        self.assertEqual(r.status_code, 200)
        self.assertIn('id="map-empty-banner"', r.text)
        self.assertIn("map-geojson-data", r.text)

    def test_severe_damage_camp_without_escalated_request_is_emergency(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                d_row = cur.fetchone()
                if not d_row:
                    self.skipTest("No disaster row in database")
                disaster_id = int(d_row[0])

                cur.execute("SELECT district_id FROM districts ORDER BY district_id ASC LIMIT 1;")
                dist_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('SevereDmg Camp', %s, 9.51, 76.35, 100) RETURNING camp_id;",
                    (dist_id,),
                )
                severe_cid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 50, 4);",
                    (disaster_id, severe_cid),
                )

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('ModerateDmg Camp', %s, 9.52, 76.36, 100) RETURNING camp_id;",
                    (dist_id,),
                )
                mod_cid = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 50, 3);",
                    (disaster_id, mod_cid),
                )

            proxy = _RolledBackDay10ConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                r = TestClient(self.app).get("/dashboard?format=json")
            self.assertEqual(r.status_code, 200)
            camps_by_id = {
                f["properties"]["camp_id"]: f["properties"]
                for f in r.json()["map_geojson"]["features"]
                if f["properties"]["kind"] == "camp"
            }
            self.assertIs(camps_by_id[severe_cid]["emergency"], True)
            self.assertIs(camps_by_id[mod_cid]["emergency"], False)
        finally:
            conn.rollback()
            conn.close()


class _RolledBackDay10ConnProxy:
    """Single-transaction proxy: commit/rollback/close are no-ops; outer test controls rollback."""

    def __init__(self, real_conn):
        self._real = real_conn

    def cursor(self, *args, **kwargs):
        return self._real.cursor(*args, **kwargs)

    def commit(self):
        return None

    def rollback(self):
        return None

    def close(self):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


def _perturb_state(conn, disaster_id: int) -> None:
    """
    Inside the active rolled-back transaction, perturb DB state to resemble
    teammates' non-clean databases:
      - 14 donations in mixed statuses
      - 3 baseline allocations totalling 90 units under a new allocation_run
      - Real hubs' stock & stock_batches reduced to <= 2 units each while
        preserving stock.qty_available == SUM(stock_batches.qty_remaining)
    """
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY (role = 'donor') DESC, user_id ASC LIMIT 1;")
        donor_row = cur.fetchone()
        donor_uid = int(donor_row[0])

        cur.execute("SELECT district_id FROM districts ORDER BY district_id ASC LIMIT 1;")
        dist_id = int(cur.fetchone()[0])

        cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id ASC LIMIT 1;")
        item_id = int(cur.fetchone()[0])

        cur.execute(
            "SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s AND status = 'active' ORDER BY hub_id ASC;",
            (disaster_id,),
        )
        real_hub_ids = [int(r[0]) for r in cur.fetchall()]
        if not real_hub_ids:
            cur.execute(
                "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES ('DAY10_HOSTILE_HUB_O', 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                (dist_id,),
            )
            off_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                (disaster_id, off_id),
            )
            real_hub_ids = [int(cur.fetchone()[0])]
        target_hub_id = real_hub_ids[0]

        cur.execute(
            "SELECT camp_id FROM disaster_camps WHERE disaster_id = %s AND status = 'open' ORDER BY camp_id ASC LIMIT 1;",
            (disaster_id,),
        )
        camp_row = cur.fetchone()
        if camp_row:
            target_camp_id = int(camp_row[0])
        else:
            cur.execute(
                "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('DAY10_HOSTILE_CAMP', %s, 9.5000, 76.3400, 100) RETURNING camp_id;",
                (dist_id,),
            )
            target_camp_id = int(cur.fetchone()[0])
            cur.execute(
                "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 50);",
                (disaster_id, target_camp_id),
            )

        # 1) Insert 14 donations in mixed statuses
        mixed_statuses = ("pledged", "offered", "hub_assigned", "received", "expired", "rejected", "cancelled")
        for idx in range(14):
            st = mixed_statuses[idx % len(mixed_statuses)]
            cur.execute(
                """
                INSERT INTO donations (
                    disaster_id, donor_id, destination_type, status,
                    assigned_hub_id, assigned_camp_id, expires_at
                )
                VALUES (%s, %s, 'hub', %s, %s, NULL, now() + interval '24 hours');
                """,
                (disaster_id, donor_uid, st, target_hub_id),
            )

        # 2) Insert 1 baseline allocation_run + 3 allocations totalling 90 units
        cur.execute(
            "INSERT INTO allocation_runs (disaster_id, run_by, note) VALUES (%s, %s, 'DAY10 hostile baseline') RETURNING run_id;",
            (disaster_id, donor_uid),
        )
        base_run_id = int(cur.fetchone()[0])
        for alloc_st, qty in (("planned", 25), ("dispatched", 35), ("delivered", 30)):
            cur.execute(
                """
                INSERT INTO allocations (run_id, camp_id, hub_id, item_id, qty, status)
                VALUES (%s, %s, %s, %s, %s, %s);
                """,
                (base_run_id, target_camp_id, target_hub_id, item_id, qty, alloc_st),
            )

        # 3) Reduce real hubs' stock & stock_batches to <= 2 units each while keeping stock == SUM(batches)
        cur.execute("UPDATE stock_batches SET qty_remaining = 0 WHERE hub_id = ANY(%s);", (real_hub_ids,))
        cur.execute("UPDATE stock SET qty_available = 2 WHERE hub_id = ANY(%s);", (real_hub_ids,))
        cur.execute(
            """
            INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
            SELECT hub_id, item_id, NULL, 2, NULL
            FROM stock
            WHERE hub_id = ANY(%s) AND qty_available > 0;
            """,
            (real_hub_ids,),
        )


def _make_legacy_batchless(conn, disaster_id: int) -> None:
    """
    Inside the active rolled-back transaction, remove active hubs' stock_batches
    while leaving stock.qty_available untouched, simulating Phase 1 legacy stock
    without batch rows (stock.qty_available > 0 and SUM(stock_batches) == 0).
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM stock_batches sb
            WHERE sb.hub_id IN (
                SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s
            )
              AND NOT EXISTS (
                  SELECT 1 FROM hub_transfer_batches htb WHERE htb.batch_id = sb.batch_id
              );
            """,
            (disaster_id,),
        )
        cur.execute(
            """
            UPDATE stock_batches
            SET qty_remaining = 0
            WHERE hub_id IN (
                SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s
            );
            """,
            (disaster_id,),
        )


def _cancel_open_requests_in_tx(conn, disaster_id: int) -> None:
    """Cancel pre-existing open requests inside the rolled-back transaction."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE requests
            SET status = 'cancelled'
            WHERE disaster_id = %s
              AND status IN ('pending', 'partially_allocated');
            """,
            (disaster_id,),
        )


class TestDay10LiveDashboardGroundTruth(unittest.TestCase):
    """Day 10a ground-truth check: dashboard JSON & HTML track DB 100% across live workflows."""

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.original_overrides = dict(deps.app.dependency_overrides) if hasattr(deps, "app") else None
        from main import app as main_app

        self._main_app = main_app
        self._orig_app_overrides = dict(main_app.dependency_overrides)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        self._main_app.dependency_overrides.clear()
        self._main_app.dependency_overrides.update(self._orig_app_overrides)

    @staticmethod
    def _extract_html_kpis(html: str):
        import re

        no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
        bad_tokens = {}
        for tok in ("None", "undefined", "NaN", "UndefinedError", "Traceback", "Internal Server Error"):
            found = re.findall(rf"\b{tok}\b", no_scripts)
            if found:
                bad_tokens[tok] = len(found)

        def _cap(pattern):
            m = re.search(pattern, no_scripts, re.DOTALL)
            return int(m.group(1)) if m else None

        return {
            "bad_tokens": bad_tokens,
            "open_camps": _cap(r">Open Camps</div>\s*<div[^>]*>(\d+)</div>"),
            "camps_needing_supply": _cap(r"Needing supply:\s*<span[^>]*>(\d+)</span>"),
            "total_occupancy": _cap(r">Total Evacuees</div>\s*<div[^>]*>(\d+)</div>"),
            "active_hubs": _cap(r"Active hubs:\s*<span[^>]*>(\d+)</span>"),
            "requests_total": _cap(r">Requests</div>\s*<div[^>]*>(\d+)</div>"),
            "requests_pending": _cap(r"Pending:\s*<span[^>]*>(\d+)</span>"),
            "drafts_pending": _cap(r"Drafts:\s*<span[^>]*>(\d+)</span>"),
            "requests_fulfilled": _cap(r"Fulfilled\s+(\d+)"),
            "allocations_total": _cap(r">Allocations</div>\s*<div[^>]*>(\d+)</div>"),
            "allocations_delivered": _cap(r"Delivered:\s*<span[^>]*>(\d+)</span>"),
            "allocations_dispatched": _cap(r"Dispatched:\s*<span[^>]*>(\d+)</span>"),
            "allocations_planned": _cap(r"Planned\s+(\d+)"),
        }

    @staticmethod
    def _sql_truth(cur, disaster_id: int, district_name: str = None, target_date_val=None):
        from datetime import date as _date

        tdate = target_date_val or _date.today()
        dist_join = ""
        dist_where = ""
        dist_params = ()
        if district_name:
            dist_join = " JOIN camps c ON c.camp_id = {alias}.camp_id JOIN districts d ON c.district_id = d.district_id "
            dist_where = " AND LOWER(d.name) = LOWER(%s)"
            dist_params = (district_name,)

        cur.execute(
            f"""
            SELECT COUNT(*),
                   COALESCE(SUM(dc.occupancy), 0),
                   COUNT(*) FILTER (WHERE dc.last_supply_at IS NULL)
            FROM disaster_camps dc
            {dist_join.format(alias='dc') if dist_join else ''}
            WHERE dc.disaster_id = %s AND dc.status = 'open' {dist_where};
            """,
            (disaster_id, *dist_params),
        )
        open_camps, total_occ, needing_supply = [int(x or 0) for x in cur.fetchone()]

        if district_name:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                WHERE dh.disaster_id = %s AND dh.status = 'active'
                  AND LOWER(d.name) = LOWER(%s);
                """,
                (disaster_id, district_name),
            )
        else:
            cur.execute(
                "SELECT COUNT(*) FROM disaster_hubs WHERE disaster_id = %s AND status = 'active';",
                (disaster_id,),
            )
        active_hubs = int(cur.fetchone()[0] or 0)

        cur.execute(
            f"""
            SELECT r.status, COUNT(*)
            FROM requests r
            {dist_join.format(alias='r') if dist_join else ''}
            WHERE r.disaster_id = %s {dist_where}
            GROUP BY r.status;
            """,
            (disaster_id, *dist_params),
        )
        req_by_status = {"pending": 0, "partially_allocated": 0, "fulfilled": 0, "cancelled": 0}
        for st, cnt in cur.fetchall():
            if st in req_by_status:
                req_by_status[st] = int(cnt or 0)
        req_total = sum(req_by_status.values())

        cur.execute(
            f"""
            SELECT a.status, COUNT(*)
            FROM allocations a
            JOIN allocation_runs ar ON a.run_id = ar.run_id
            {dist_join.format(alias='a') if dist_join else ''}
            WHERE ar.disaster_id = %s {dist_where}
            GROUP BY a.status;
            """,
            (disaster_id, *dist_params),
        )
        alloc_by_status = {"planned": 0, "dispatched": 0, "delivered": 0, "cancelled": 0}
        for st, cnt in cur.fetchall():
            if st in alloc_by_status:
                alloc_by_status[st] = int(cnt or 0)
        alloc_total = sum(alloc_by_status.values())

        cur.execute("SELECT COUNT(*) FROM donations WHERE disaster_id = %s;", (disaster_id,))
        donations_total = int(cur.fetchone()[0] or 0)

        cur.execute(
            "SELECT COUNT(*), COALESCE(SUM(qty_available), 0) FROM stock;"
        )
        stock_rows, stock_sum = [int(x or 0) for x in cur.fetchone()]

        cur.execute(
            "SELECT COUNT(*), COALESCE(SUM(qty_remaining), 0) FROM stock_batches;"
        )
        batch_rows, batch_sum = [int(x or 0) for x in cur.fetchone()]

        # Map ground truth (camps + hubs + links)
        camp_dist_sql = " AND LOWER(d.name) = LOWER(%s)" if district_name else ""
        cur.execute(
            f"""
            SELECT c.camp_id, c.name, d.name, dc.occupancy, c.capacity,
                   ps.score, a_ho.name,
                   (COALESCE(dc.damage_level, 1) >= 4
                    OR EXISTS (
                        SELECT 1 FROM requests r
                        WHERE r.camp_id = c.camp_id AND r.disaster_id = %s
                          AND r.is_draft = FALSE
                          AND r.status IN ('pending', 'partially_allocated')
                          AND (r.escalated = TRUE OR r.emergency_override_approved = TRUE)
                    )) AS emergency
            FROM disaster_camps dc
            JOIN camps c ON dc.camp_id = c.camp_id
            JOIN districts d ON c.district_id = d.district_id
            LEFT JOIN camp_hub_assignments cha
                ON cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id AND cha.assigned_to IS NULL
            LEFT JOIN disaster_hubs a_dh ON a_dh.hub_id = cha.hub_id AND a_dh.disaster_id = cha.disaster_id
            LEFT JOIN offices a_ho ON a_ho.office_id = a_dh.office_id
            LEFT JOIN priority_scores ps ON ps.camp_id = c.camp_id
                AND ps.run_id = (SELECT pr.run_id FROM priority_runs pr WHERE pr.disaster_id = %s ORDER BY pr.run_id DESC LIMIT 1)
            WHERE dc.disaster_id = %s AND dc.status = 'open'
              AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
              {camp_dist_sql}
            ORDER BY c.camp_id ASC;
            """,
            (disaster_id, disaster_id, disaster_id, *dist_params),
        )
        map_camps = {
            int(r[0]): {
                "camp_id": int(r[0]),
                "name": str(r[1]),
                "district": str(r[2]),
                "occupancy": int(r[3] or 0),
                "capacity": int(r[4]) if r[4] is not None else None,
                "saw_score": float(r[5]) if r[5] is not None else None,
                "assigned_hub_name": str(r[6]) if r[6] is not None else None,
                "emergency": bool(r[7]),
            }
            for r in cur.fetchall()
        }

        cur.execute(
            f"""
            SELECT ri.item_id, COALESCE(SUM(ri.qty_requested), 0)
            FROM requests r
            JOIN request_items ri ON r.request_id = ri.request_id
            WHERE r.disaster_id = %s
              AND r.created_at::date = %s
              AND r.status <> 'cancelled'
              AND r.is_draft = FALSE
              AND ri.approval_status <> 'rejected'
            GROUP BY ri.item_id;
            """,
            (disaster_id, tdate),
        )
        actual_by_item = {int(r[0]): int(r[1] or 0) for r in cur.fetchall()}

        return {
            "open_camps": open_camps,
            "total_occupancy": total_occ,
            "camps_needing_supply": needing_supply,
            "active_hubs": active_hubs,
            "requests": {"total": req_total, "by_status": req_by_status},
            "allocations": {"total": alloc_total, "by_status": alloc_by_status},
            "donations_total": donations_total,
            "stock": (stock_rows, stock_sum),
            "stock_batches": (batch_rows, batch_sum),
            "map_camps": map_camps,
            "actual_by_item": actual_by_item,
        }

    def _assert_dashboard_matches_sql(self, client, cur, disaster_id: int, stage: str):
        # Reload twice (JSON x2 + HTML x2) to prove no stale cache
        r_j1 = client.get("/dashboard?format=json")
        r_j2 = client.get("/dashboard?format=json")
        r_h1 = client.get("/dashboard", headers={"Accept": "text/html"})
        r_h2 = client.get("/dashboard", headers={"Accept": "text/html"})

        for resp in (r_j1, r_j2, r_h1, r_h2):
            self.assertEqual(resp.status_code, 200)

        b1 = r_j1.json()
        b2 = r_j2.json()
        self.assertEqual(b1["kpis"], b2["kpis"])
        self.assertEqual(b1["triage"], b2["triage"])
        self.assertEqual(b1["map_geojson"], b2["map_geojson"])

        sql = self._sql_truth(cur, disaster_id)
        h1 = self._extract_html_kpis(r_h1.text)
        h2 = self._extract_html_kpis(r_h2.text)
        self.assertEqual(h1["bad_tokens"], {})
        self.assertEqual(h2["bad_tokens"], {})
        self.assertEqual(h1, h2)

        k = b1["kpis"]
        checks = [
            ("open_camps", k["open_camps"], sql["open_camps"], h1["open_camps"]),
            ("total_occupancy", k["total_occupancy"], sql["total_occupancy"], h1["total_occupancy"]),
            ("camps_needing_supply", k["camps_needing_supply"], sql["camps_needing_supply"], h1["camps_needing_supply"]),
            ("active_hubs", k["active_hubs"], sql["active_hubs"], h1["active_hubs"]),
            ("requests.total", k["requests"]["total"], sql["requests"]["total"], h1["requests_total"]),
            ("requests.pending", k["requests"]["by_status"]["pending"], sql["requests"]["by_status"]["pending"], h1["requests_pending"]),
            ("requests.fulfilled", k["requests"]["by_status"]["fulfilled"], sql["requests"]["by_status"]["fulfilled"], h1["requests_fulfilled"]),
            ("allocations.total", k["allocations"]["total"], sql["allocations"]["total"], h1["allocations_total"]),
            ("allocations.planned", k["allocations"]["by_status"]["planned"], sql["allocations"]["by_status"]["planned"], h1["allocations_planned"]),
            ("allocations.dispatched", k["allocations"]["by_status"]["dispatched"], sql["allocations"]["by_status"]["dispatched"], h1["allocations_dispatched"]),
            ("allocations.delivered", k["allocations"]["by_status"]["delivered"], sql["allocations"]["by_status"]["delivered"], h1["allocations_delivered"]),
        ]
        for metric_name, dash_val, sql_val, html_val in checks:
            self.assertEqual(dash_val, sql_val, f"[{stage}] JSON {metric_name} mismatch")
            self.assertEqual(html_val, sql_val, f"[{stage}] HTML {metric_name} mismatch")
            print(f"[DAY10 CHECK] {stage}.{metric_name}: dashboard={dash_val} sql={sql_val} OK")

        return b1, sql

    def _run_day10_ground_truth_flow(
        self,
        state_label: str,
        *,
        perturb: bool = False,
        clear_requests: bool = False,
        legacy_batchless: bool = False,
    ):
        from routers import allocation_router, donors_router, priority_router
        from routers.allocation_router import create_allocation_qr_token

        config.DEV_BYPASS_LOGIN = False
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                d_row = cur.fetchone()
                if not d_row:
                    self.skipTest("No disaster row in database")
                disaster_id = int(d_row[0])

                if clear_requests:
                    _cancel_open_requests_in_tx(conn, disaster_id)
                if perturb:
                    _perturb_state(conn, disaster_id)
                if legacy_batchless:
                    _make_legacy_batchless(conn, disaster_id)

                cur.execute("SELECT user_id, username, role FROM users WHERE active = TRUE ORDER BY user_id ASC;")
                user_rows = cur.fetchall()
                by_role = {}
                for uid, uname, role in user_rows:
                    by_role.setdefault(str(role), []).append({"user_id": int(uid), "username": str(uname), "role": str(role)})
                if not by_role.get("admin") or not by_role.get("camp_officer") or not by_role.get("donor"):
                    self.skipTest("Missing required active admin/camp_officer/donor user rows")

                admin_user = {**by_role["admin"][0], "camp_id": None, "hub_id": None, "disaster_id": disaster_id}
                officer_base = dict(by_role["camp_officer"][0])
                donor_user = {**by_role["donor"][0], "camp_id": None, "hub_id": None, "disaster_id": disaster_id}

                cur.execute("SELECT district_id, name FROM districts ORDER BY district_id ASC LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No district row available")
                fx_dist_id, fx_dist_name = int(dist_row[0]), str(dist_row[1])

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(perishable, 'No') = 'No' ORDER BY item_id ASC LIMIT 1;"
                )
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active non-perishable item available")
                fx_item_id = int(item_row[0])

                # If clear_requests variant, verify dashboard cleanly renders 200 with 0 open requests before adding fixture
                if clear_requests:
                    proxy_pre = _RolledBackDay10ConnProxy(conn)
                    self._main_app.dependency_overrides[deps.get_current_user] = lambda: admin_user
                    with patch.object(dashboard_router, "get_conn", return_value=proxy_pre):
                        r_zero_req = TestClient(self._main_app).get("/dashboard?format=json")
                        self.assertEqual(r_zero_req.status_code, 200)
                        self.assertEqual(r_zero_req.json()["kpis"]["requests"]["by_status"]["pending"], 0)
                        self.assertEqual(r_zero_req.json()["shortages_summary"]["open_lines"], 0)

                # Create dedicated isolated DAY10_ hub, camp, stock, batches, and request
                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
                    (f"DAY10_{state_label}_OFFICE", fx_dist_id),
                )
                fx_office_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, fx_office_id),
                )
                fx_hub_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.500000, 76.340000, 200) RETURNING camp_id;",
                    (f"DAY10_{state_label}_CAMP", fx_dist_id),
                )
                fx_camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 120, 2);",
                    (disaster_id, fx_camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, fx_camp_id, fx_hub_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 100);",
                    (fx_hub_id, fx_item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 100, NULL);",
                    (fx_hub_id, fx_item_id),
                )
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft)
                    VALUES (%s, %s, %s, 'pending', FALSE)
                    RETURNING request_id;
                    """,
                    (disaster_id, fx_camp_id, admin_user["user_id"]),
                )
                fx_req_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                    VALUES (%s, %s, 25, 0, 'approved');
                    """,
                    (fx_req_id, fx_item_id),
                )

                officer_user = {**officer_base, "camp_id": fx_camp_id, "hub_id": None, "disaster_id": disaster_id}

                # Capture initial SQL baseline for delta checks
                cur.execute("SELECT COALESCE(MAX(run_id), 0) FROM allocation_runs;")
                before_max_alloc_run_id = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_available), 0) FROM stock;")
                before_stock_sum = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches;")
                before_batch_sum = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_available), 0) FROM stock WHERE hub_id = %s;", (fx_hub_id,))
                before_fx_stock_sum = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s;", (fx_hub_id,))
                before_fx_batch_sum = int(cur.fetchone()[0] or 0)
                cur.execute(
                    """
                    WITH batch_totals AS (
                        SELECT hub_id, item_id,
                               COALESCE(SUM(qty_remaining) FILTER (
                                   WHERE qty_remaining > 0 AND (expiry_date IS NULL OR expiry_date >= CURRENT_DATE)
                               ), 0) AS usable_batches,
                               COALESCE(SUM(qty_remaining) FILTER (
                                   WHERE qty_remaining > 0 AND expiry_date IS NOT NULL AND expiry_date < CURRENT_DATE
                               ), 0) AS expired_batches
                        FROM stock_batches
                        GROUP BY hub_id, item_id
                    )
                    SELECT DISTINCT s.hub_id
                    FROM stock s
                    LEFT JOIN batch_totals bt ON bt.hub_id = s.hub_id AND bt.item_id = s.item_id
                    WHERE s.qty_available > 0
                      AND GREATEST(0, s.qty_available - COALESCE(bt.expired_batches, 0)) > COALESCE(bt.usable_batches, 0)
                    ORDER BY s.hub_id ASC;
                    """
                )
                batchless_hub_ids = [int(r[0]) for r in cur.fetchall()]
                before_pair_batches = self._snapshot_hub_item_batches(cur)
                cur.execute("SELECT COUNT(*) FROM donations WHERE disaster_id = %s;", (disaster_id,))
                before_donations_total = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COUNT(*) FROM donations WHERE disaster_id = %s AND status = 'pledged';", (disaster_id,))
                before_pledged_count = int(cur.fetchone()[0] or 0)

            proxy = _RolledBackDay10ConnProxy(conn)
            active_user = {"current": admin_user}
            self._main_app.dependency_overrides[deps.get_current_user] = lambda: active_user["current"]

            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(priority_router, "get_conn", return_value=proxy),
                patch.object(allocation_router, "get_conn", return_value=proxy),
                patch.object(donors_router, "get_conn", return_value=proxy),
                conn.cursor() as cur,
            ):
                client = TestClient(self._main_app)

                # a) Baseline
                self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.baseline")

                # b) Priority run + Allocation run -> planned allocations
                r_prio = client.post("/priority/run", headers={"Accept": "application/json"})
                self.assertEqual(r_prio.status_code, 200, msg=r_prio.text)
                r_alloc = client.post("/allocation/run", headers={"Accept": "application/json"})
                self.assertEqual(r_alloc.status_code, 200, msg=r_alloc.text)
                self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.after_allocation_planned")

                # Pick the planned allocation created by this test for our dedicated DAY10_ camp
                cur.execute(
                    """
                    SELECT a.allocation_id, a.camp_id, a.qty, ar.disaster_id
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s
                      AND ar.run_id > %s
                      AND a.camp_id = %s
                      AND a.status = 'planned'
                    ORDER BY a.allocation_id ASC
                    LIMIT 1;
                    """,
                    (disaster_id, before_max_alloc_run_id, fx_camp_id),
                )
                alloc_row = cur.fetchone()
                if not alloc_row:
                    self.skipTest(f"[{state_label}] No planned allocation produced for fixture camp")
                alloc_id, alloc_camp_id, alloc_qty, alloc_did = [int(x) for x in alloc_row]
                self.assertEqual(alloc_qty, 25)

                # c) Dispatch fixture allocation (admin) -> dispatched
                r_disp = client.post(f"/allocation/{alloc_id}/dispatch", headers={"Accept": "application/json"})
                self.assertEqual(r_disp.status_code, 200, msg=r_disp.text)
                self.assertEqual(r_disp.json()["status"], "dispatched")
                b_disp, sql_disp = self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.after_dispatch")

                # d) QR PNG + QR token verify-qr as officer1 -> delivered, double scan -> 409
                r_qr = client.get(f"/allocation/{alloc_id}/qr.png")
                self.assertEqual(r_qr.status_code, 200)
                self.assertEqual(r_qr.headers.get("content-type"), "image/png")

                qr_token = create_allocation_qr_token(alloc_id, alloc_camp_id, alloc_did)
                active_user["current"] = officer_user
                r_verify = client.post("/allocation/verify-qr", json={"token": qr_token})
                self.assertEqual(r_verify.status_code, 200, msg=r_verify.text)
                self.assertEqual(r_verify.json()["status"], "delivered")

                active_user["current"] = admin_user
                _, sql_deliv = self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.after_qr_delivery")

                # Verify stock & batch DELTA matches ONLY allocations created by THIS run (run_id > before_max_alloc_run_id)
                cur.execute(
                    """
                    SELECT COALESCE(SUM(a.qty), 0)
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s AND ar.run_id > %s;
                    """,
                    (disaster_id, before_max_alloc_run_id),
                )
                new_alloc_qty = int(cur.fetchone()[0] or 0)
                self.assertGreaterEqual(sql_deliv["stock"][1], 0)
                self.assertGreaterEqual(sql_deliv["stock_batches"][1], 0)
                self.assertEqual(sql_deliv["stock"][1], before_stock_sum - new_alloc_qty)

                # Fixture hub always maintains stock == SUM(stock_batches), so check its batch delta unconditionally
                cur.execute(
                    """
                    SELECT COALESCE(SUM(a.qty), 0)
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s AND ar.run_id > %s AND a.hub_id = %s;
                    """,
                    (disaster_id, before_max_alloc_run_id, fx_hub_id),
                )
                fx_new_alloc_qty = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_available), 0) FROM stock WHERE hub_id = %s;", (fx_hub_id,))
                after_fx_stock_sum = int(cur.fetchone()[0] or 0)
                cur.execute("SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s;", (fx_hub_id,))
                after_fx_batch_sum = int(cur.fetchone()[0] or 0)
                self.assertEqual(after_fx_stock_sum, before_fx_stock_sum - fx_new_alloc_qty)
                self.assertEqual(after_fx_batch_sum, before_fx_batch_sum - fx_new_alloc_qty)
                self.assertEqual(after_fx_stock_sum - before_fx_stock_sum, after_fx_batch_sum - before_fx_batch_sum)
                pair_counts = self._assert_per_pair_stock_and_batches(
                    cur, disaster_id, before_max_alloc_run_id, before_pair_batches
                )

                if not batchless_hub_ids and before_stock_sum == before_batch_sum:
                    self.assertEqual(sql_deliv["stock_batches"][1], before_batch_sum - new_alloc_qty)
                    self.assertEqual(
                        sql_deliv["stock"][1] - before_stock_sum,
                        sql_deliv["stock_batches"][1] - before_batch_sum,
                    )
                else:
                    for bhid in batchless_hub_ids:
                        print(f"[DAY10E] batch assertion skipped: baseline has stock without batches for hub {bhid}")
                    if not batchless_hub_ids:
                        print(
                            f"[DAY10E] batch assertion skipped: baseline has stock without batches "
                            f"(stock_sum={before_stock_sum}, batch_sum={before_batch_sum})"
                        )
                print(
                    f"[DAY10 CHECK] {state_label}.stock_delta: "
                    f"delta_stock={sql_deliv['stock'][1] - before_stock_sum} "
                    f"delta_batches={sql_deliv['stock_batches'][1] - before_batch_sum} "
                    f"fx_delta_batches={after_fx_batch_sum - before_fx_batch_sum} "
                    f"pair_counts={pair_counts} "
                    f"expected={-new_alloc_qty} OK"
                )

                # Double scan -> 409 and dashboard unchanged
                active_user["current"] = officer_user
                r_dup = client.post("/allocation/verify-qr", json={"token": qr_token})
                self.assertEqual(r_dup.status_code, 409)
                active_user["current"] = admin_user
                self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.after_duplicate_qr_409")

                # e) Donor pledge -> POST /donations as donor1 targeting dedicated DAY10_ hub
                active_user["current"] = donor_user
                r_pledge = client.post(
                    "/donations",
                    json={"destination_type": "hub", "hub_id": fx_hub_id, "items": [{"item_id": fx_item_id, "qty": 5}]},
                )
                self.assertEqual(r_pledge.status_code, 201, msg=r_pledge.text)
                active_user["current"] = admin_user
                b_final, sql_final = self._assert_dashboard_matches_sql(client, cur, disaster_id, f"{state_label}.after_donor_pledge")
                self.assertEqual(sql_final["donations_total"], before_donations_total + 1)
                self.assertEqual(b_final["kpis"]["donations"]["total"], sql_final["donations_total"])
                self.assertEqual(b_final["kpis"]["donations"]["by_status"]["pledged"], before_pledged_count + 1)
                print(
                    f"[DAY10 CHECK] {state_label}.donations: "
                    f"dashboard={b_final['kpis']['donations']['total']} sql={sql_final['donations_total']} OK"
                )

                # f) forecast_vs_actual (default today target_date includes today's DAY10_ request): low <= median <= high + items & actual_requested vs SQL
                r_fva = client.get("/dashboard?format=json")
                self.assertEqual(r_fva.status_code, 200)
                fva = r_fva.json()["forecast_vs_actual"]
                eligible_codes = {e["item_code"] for e in get_core_forecast_items()}
                fva_codes = {it["item_code"] for it in fva["items"]}
                self.assertEqual(fva_codes, eligible_codes)
                for it in fva["items"]:
                    self.assertLessEqual(0.0, it["forecast_low"])
                    self.assertLessEqual(it["forecast_low"], it["forecast_median"])
                    self.assertLessEqual(it["forecast_median"], it["forecast_high"])
                    expected_actual = sql_final["actual_by_item"].get(it["item_id"], 0)
                    self.assertEqual(it["actual_requested"], expected_actual)
                print(
                    f"[DAY10 CHECK] {state_label}.forecast_vs_actual: "
                    f"dashboard={len(fva['items'])} forecastable_catalog={len(eligible_codes)} OK"
                )

                # g) Map properties vs SQL + dynamic district filter
                geo_camps = {
                    int(f["properties"]["camp_id"]): f["properties"]
                    for f in b_final["map_geojson"]["features"]
                    if f["properties"]["kind"] == "camp"
                }
                geo_hubs = [
                    f for f in b_final["map_geojson"]["features"] if f["properties"]["kind"] == "hub"
                ]
                self.assertEqual(set(geo_camps.keys()), set(sql_final["map_camps"].keys()))
                self.assertEqual(len(geo_hubs), sql_final["active_hubs"])
                for cid, exp in sql_final["map_camps"].items():
                    got = geo_camps[cid]
                    for fld in ("name", "district", "occupancy", "capacity", "saw_score", "assigned_hub_name", "emergency"):
                        self.assertEqual(got.get(fld), exp[fld], f"camp {cid}.{fld} mismatch")
                print(
                    f"[DAY10 CHECK] {state_label}.map_final: camps={len(geo_camps)}/{len(sql_final['map_camps'])}, "
                    f"hubs={len(geo_hubs)}/{sql_final['active_hubs']} OK"
                )

                r_dist = client.get(f"/dashboard?format=json&district={fx_dist_name}")
                self.assertEqual(r_dist.status_code, 200)
                b_dist = r_dist.json()
                sql_dist = self._sql_truth(cur, disaster_id, district_name=fx_dist_name)
                self.assertEqual(b_dist["kpis"]["open_camps"], sql_dist["open_camps"])
                self.assertEqual(b_dist["kpis"]["active_hubs"], sql_dist["active_hubs"])
                print(
                    f"[DAY10 CHECK] {state_label}.district_filter({fx_dist_name}): "
                    f"camps={b_dist['kpis']['open_camps']}/{sql_dist['open_camps']}, "
                    f"hubs={b_dist['kpis']['active_hubs']}/{sql_dist['active_hubs']} OK"
                )
            print(f"[DAY10D] state={state_label} test=TestDay10LiveDashboardGroundTruth OK")
            print(f"[DAY10E] state={state_label} test=TestDay10LiveDashboardGroundTruth OK")
        finally:
            conn.rollback()
            conn.close()

    @staticmethod
    def _snapshot_hub_item_batches(cur):
        cur.execute(
            """
            WITH batch_totals AS (
                SELECT hub_id, item_id,
                       COALESCE(SUM(qty_remaining) FILTER (
                           WHERE qty_remaining > 0 AND (expiry_date IS NULL OR expiry_date >= CURRENT_DATE)
                       ), 0) AS usable_batches,
                       COALESCE(SUM(qty_remaining) FILTER (
                           WHERE qty_remaining > 0 AND expiry_date IS NOT NULL AND expiry_date < CURRENT_DATE
                       ), 0) AS expired_batches,
                       COALESCE(SUM(qty_remaining), 0) AS all_batches
                FROM stock_batches
                GROUP BY hub_id, item_id
            )
            SELECT s.hub_id, s.item_id, s.qty_available,
                   COALESCE(bt.usable_batches, 0),
                   COALESCE(bt.expired_batches, 0),
                   COALESCE(bt.all_batches, 0)
            FROM stock s
            LEFT JOIN batch_totals bt ON bt.hub_id = s.hub_id AND bt.item_id = s.item_id;
            """
        )
        return {
            (int(r[0]), int(r[1])): {
                "stock": int(r[2] or 0),
                "usable_batches": int(r[3] or 0),
                "expired_batches": int(r[4] or 0),
                "all_batches": int(r[5] or 0),
            }
            for r in cur.fetchall()
        }

    def _assert_per_pair_stock_and_batches(self, cur, disaster_id: int, before_max_alloc_run_id: int, before_pairs: dict):
        after_pairs = self._snapshot_hub_item_batches(cur)
        cur.execute(
            """
            SELECT a.hub_id, a.item_id, COALESCE(SUM(a.qty), 0)
            FROM allocations a
            JOIN allocation_runs ar ON a.run_id = ar.run_id
            WHERE ar.disaster_id = %s AND ar.run_id > %s
            GROUP BY a.hub_id, a.item_id;
            """,
            (disaster_id, before_max_alloc_run_id),
        )
        alloc_by_pair = {(int(r[0]), int(r[1])): int(r[2] or 0) for r in cur.fetchall()}

        counts = {"fully_batched": 0, "no_batches": 0, "partly_batched": 0}
        for pair in sorted(set(before_pairs.keys()) | set(after_pairs.keys())):
            b = before_pairs.get(pair, {"stock": 0, "usable_batches": 0, "expired_batches": 0, "all_batches": 0})
            a = after_pairs.get(pair, {"stock": 0, "usable_batches": 0, "expired_batches": 0, "all_batches": 0})
            alloc_q = alloc_by_pair.get(pair, 0)

            self.assertGreaterEqual(a["stock"], 0, f"pair {pair} negative stock")
            self.assertEqual(a["stock"], b["stock"] - alloc_q, f"pair {pair} stock delta mismatch")
            self.assertGreaterEqual(a["all_batches"], 0, f"pair {pair} negative batches")
            self.assertEqual(a["expired_batches"], b["expired_batches"], f"pair {pair} expired batches mutated")

            usable_stock = max(0, b["stock"] - b["expired_batches"])
            if b["all_batches"] == 0:
                counts["no_batches"] += 1
                self.assertEqual(a["all_batches"], 0, f"no-batch pair {pair} batches changed")
            elif b["usable_batches"] >= usable_stock:
                counts["fully_batched"] += 1
                self.assertEqual(
                    a["all_batches"],
                    b["all_batches"] - alloc_q,
                    f"fully-batched pair {pair} batch delta mismatch",
                )
                self.assertEqual(
                    a["stock"] - b["stock"],
                    a["all_batches"] - b["all_batches"],
                    f"fully-batched pair {pair} stock vs batch delta mismatch",
                )
            else:
                counts["partly_batched"] += 1
                expected_usable_taken = min(alloc_q, b["usable_batches"])
                self.assertEqual(
                    a["usable_batches"],
                    b["usable_batches"] - expected_usable_taken,
                    f"partly-batched pair {pair} usable batch mismatch",
                )
                self.assertEqual(
                    a["all_batches"],
                    b["all_batches"] - expected_usable_taken,
                    f"partly-batched pair {pair} total batch mismatch",
                )
        return counts

    def test_day10_end_to_end_allocation_qr_delivery_pledge_and_map_ground_truth(self):
        self._run_day10_ground_truth_flow("seeded")

    def test_day10_hostile_state_with_baseline_donations_allocations_and_low_stock(self):
        self._run_day10_ground_truth_flow("hostile", perturb=True)

    def test_day10_legacy_batchless_stock_variant(self):
        self._run_day10_ground_truth_flow("legacy_batchless", legacy_batchless=True)

    def test_day10_legacy_batchless_hostile_variant(self):
        self._run_day10_ground_truth_flow("legacy_batchless_hostile", perturb=True, legacy_batchless=True)

    def test_day10_no_open_requests_variant(self):
        self._run_day10_ground_truth_flow("no_open_requests", clear_requests=True)

    def test_day10_fully_batched_no_batch_and_partly_batched_pairs_explicit(self):
        from routers import allocation_router, priority_router

        config.DEV_BYPASS_LOGIN = False
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                d_row = cur.fetchone()
                if not d_row:
                    self.skipTest("No disaster row in database")
                disaster_id = int(d_row[0])
                _cancel_open_requests_in_tx(conn, disaster_id)

                cur.execute("SELECT user_id, username, role FROM users WHERE active = TRUE AND role = 'admin' ORDER BY user_id ASC LIMIT 1;")
                adm = cur.fetchone()
                if not adm:
                    self.skipTest("Missing active admin user")
                admin_user = {"user_id": int(adm[0]), "username": str(adm[1]), "role": "admin", "camp_id": None, "hub_id": None, "disaster_id": disaster_id}

                cur.execute("SELECT district_id FROM districts ORDER BY district_id ASC LIMIT 1;")
                fx_dist_id = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT item_id FROM items WHERE active = TRUE AND COALESCE(perishable, 'No') = 'No' ORDER BY item_id ASC LIMIT 3;"
                )
                items = [int(r[0]) for r in cur.fetchall()]
                if len(items) < 3:
                    self.skipTest("Need at least 3 active non-perishable items")

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES ('DAY11_PAIRS_OFFICE', 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (fx_dist_id,),
                )
                off_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, off_id),
                )
                fx_hub_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES ('DAY11_PAIRS_CAMP', %s, 9.5000, 76.3400, 200) RETURNING camp_id;",
                    (fx_dist_id,),
                )
                fx_camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 120, 2);",
                    (disaster_id, fx_camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, fx_camp_id, fx_hub_id),
                )

                # Item 0: fully batched (30 stock, 30 batches, 12 requested)
                # Item 1: no batches (30 stock, 0 batches, 12 requested)
                # Item 2: partly batched (30 stock, 10 batches, 12 requested)
                for iid, batch_qty in ((items[0], 30), (items[1], 0), (items[2], 10)):
                    cur.execute("INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);", (fx_hub_id, iid))
                    if batch_qty > 0:
                        cur.execute(
                            "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, %s, NULL);",
                            (fx_hub_id, iid, batch_qty),
                        )

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, fx_camp_id, admin_user["user_id"]),
                )
                req_id = int(cur.fetchone()[0])
                for iid in items:
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 12, 0, 'approved');",
                        (req_id, iid),
                    )

                cur.execute("SELECT COALESCE(MAX(run_id), 0) FROM allocation_runs;")
                before_max_alloc_run_id = int(cur.fetchone()[0] or 0)
                before_pairs = self._snapshot_hub_item_batches(cur)

            proxy = _RolledBackDay10ConnProxy(conn)
            self._main_app.dependency_overrides[deps.get_current_user] = lambda: admin_user
            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(priority_router, "get_conn", return_value=proxy),
                patch.object(allocation_router, "get_conn", return_value=proxy),
                conn.cursor() as cur,
            ):
                client = TestClient(self._main_app)
                self.assertEqual(client.post("/priority/run", headers={"Accept": "application/json"}).status_code, 200)
                r_alloc = client.post("/allocation/run", headers={"Accept": "application/json"})
                self.assertEqual(r_alloc.status_code, 200, msg=r_alloc.text)
                alloc_body = r_alloc.json()
                self._assert_dashboard_matches_sql(client, cur, disaster_id, "explicit_pair_modes")
                pair_counts = self._assert_per_pair_stock_and_batches(cur, disaster_id, before_max_alloc_run_id, before_pairs)
                self.assertGreaterEqual(pair_counts["fully_batched"], 1)
                self.assertGreaterEqual(pair_counts["no_batches"], 1)
                self.assertGreaterEqual(pair_counts["partly_batched"], 1)
                after_pairs = self._snapshot_hub_item_batches(cur)

                # Item 0: fully batched (30 stock, 30 batches, 12 req) -> stock 18, batches 18
                self.assertEqual(after_pairs[(fx_hub_id, items[0])]["stock"], 18)
                self.assertEqual(after_pairs[(fx_hub_id, items[0])]["all_batches"], 18)
                # Item 1: no batches (30 stock, 0 batches, 12 req) -> allocates nothing; stock stays 30, batches 0
                self.assertEqual(after_pairs[(fx_hub_id, items[1])]["stock"], 30)
                self.assertEqual(after_pairs[(fx_hub_id, items[1])]["all_batches"], 0)
                # Item 2: partly batched (30 stock, 10 batches, 12 req) -> allocates only 10; stock 20, batches 0
                self.assertEqual(after_pairs[(fx_hub_id, items[2])]["stock"], 20)
                self.assertEqual(after_pairs[(fx_hub_id, items[2])]["all_batches"], 0)

                # Verify allocations & allocation_batches sums match stock/batch deltas (12 + 10 = 22)
                cur.execute(
                    """
                    SELECT a.allocation_id, a.item_id, a.qty, COALESCE(SUM(ab.qty), 0)
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    LEFT JOIN allocation_batches ab ON ab.allocation_id = a.allocation_id
                    WHERE ar.disaster_id = %s AND ar.run_id > %s
                    GROUP BY a.allocation_id, a.item_id, a.qty
                    ORDER BY a.item_id ASC;
                    """,
                    (disaster_id, before_max_alloc_run_id),
                )
                alloc_rows = cur.fetchall()
                self.assertEqual(len(alloc_rows), 2)
                self.assertEqual(sum(int(r[2]) for r in alloc_rows), 22)
                self.assertEqual(sum(int(r[3]) for r in alloc_rows), 22)
                for _, _, a_qty, ab_qty in alloc_rows:
                    self.assertEqual(int(a_qty), int(ab_qty))

                # Skipped units from loose/partly-batched persistence capping are NOT added to run_allocation shortages
                fx_shortages = [s for s in alloc_body["shortages"] if int(s["camp_id"]) == fx_camp_id]
                self.assertEqual(fx_shortages, [])
                print(
                    f"[DAY11 CHECK] explicit_pair_modes counts={pair_counts} "
                    f"alloc_sum={sum(int(r[2]) for r in alloc_rows)} "
                    f"ab_sum={sum(int(r[3]) for r in alloc_rows)} fx_shortages={fx_shortages} OK"
                )
        finally:
            conn.rollback()
            conn.close()


class TestDay10MultiCampLoadPerformance(unittest.TestCase):
    """Step 3: 1,000 open camps rolled-back dashboard HTML & JSON latency benchmark."""

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_1000_open_camps_dashboard_html_and_json_render_speed(self):
        import statistics

        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s AND status = 'active' ORDER BY hub_id ASC LIMIT 1;",
                    (disaster_id,),
                )
                hub_row = cur.fetchone()
                if not hub_row:
                    self.skipTest("No active hub available for 1000-camp link fixture")
                hub_id = int(hub_row[0])

                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE dc.camp_id IS NULL
                      AND c.latitude IS NOT NULL
                      AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC
                    LIMIT 1000;
                    """,
                    (disaster_id,),
                )
                candidate_ids = [int(r[0]) for r in cur.fetchall()]
                if len(candidate_ids) < 1000:
                    self.skipTest(f"Need 1000 unassigned camps with coords; found {len(candidate_ids)}")

                for idx, cid in enumerate(candidate_ids):
                    occ = 50 + (idx % 200)
                    dmg = 1 + (idx % 4)
                    cur.execute(
                        """
                        INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level)
                        VALUES (%s, %s, 'open', %s, %s);
                        """,
                        (disaster_id, cid, occ, dmg),
                    )
                    if idx < 200:
                        cur.execute(
                            """
                            INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id)
                            VALUES (%s, %s, %s);
                            """,
                            (disaster_id, cid, hub_id),
                        )

            proxy = _RolledBackDay10ConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                client = TestClient(self.app)

                # JSON: first + 5 warm
                t0 = time.perf_counter()
                r0 = client.get("/dashboard?format=json")
                json_first_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(r0.status_code, 200)
                self.assertGreaterEqual(r0.json()["kpis"]["open_camps"], 1000)

                json_warm = []
                for _ in range(5):
                    tw = time.perf_counter()
                    rw = client.get("/dashboard?format=json")
                    json_warm.append((time.perf_counter() - tw) * 1000.0)
                    self.assertEqual(rw.status_code, 200)
                json_warm_median = statistics.median(json_warm)

                # HTML: first + 5 warm
                t1 = time.perf_counter()
                h0 = client.get("/dashboard", headers={"Accept": "text/html"})
                html_first_ms = (time.perf_counter() - t1) * 1000.0
                self.assertEqual(h0.status_code, 200)

                html_warm = []
                for _ in range(5):
                    th = time.perf_counter()
                    hw = client.get("/dashboard", headers={"Accept": "text/html"})
                    html_warm.append((time.perf_counter() - th) * 1000.0)
                    self.assertEqual(hw.status_code, 200)
                html_warm_median = statistics.median(html_warm)

                print(
                    f"[BENCHMARK] 1000+ open camps /dashboard JSON: first={json_first_ms:.2f} ms, "
                    f"warm_median={json_warm_median:.2f} ms (warm={ [round(x, 2) for x in json_warm] })"
                )
                print(
                    f"[BENCHMARK] 1000+ open camps /dashboard HTML: first={html_first_ms:.2f} ms, "
                    f"warm_median={html_warm_median:.2f} ms (warm={ [round(x, 2) for x in html_warm] })"
                )

                limit_ms = _bench_limit(1000.0, 5000.0)
                self.assertLess(
                    json_warm_median,
                    limit_ms,
                    f"1000-camp JSON warm median {json_warm_median:.2f} ms (>= {limit_ms:.1f} ms)",
                )
                self.assertLess(
                    html_warm_median,
                    limit_ms,
                    f"1000-camp HTML warm median {html_warm_median:.2f} ms (>= {limit_ms:.1f} ms)",
                )
        finally:
            conn.rollback()
            conn.close()


class TestDay10cDashboardExtraKeys(unittest.TestCase):
    """Day 10c additive keys: kpis.donations, active_disaster, top_priorities, shortages_summary, hub_stock_summary."""

    def setUp(self):
        from main import app as main_app

        self.original_bypass = config.DEV_BYPASS_LOGIN
        self._main_app = main_app
        self._orig_app_overrides = dict(main_app.dependency_overrides)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass
        self._main_app.dependency_overrides.clear()
        self._main_app.dependency_overrides.update(self._orig_app_overrides)

    def _assert_new_key_types_and_existing_keys_intact(self, body_or_ctx):
        # All existing keys preserved
        for old_key in (
            "disaster",
            "kpis",
            "triage",
            "triage_alerts",
            "forecast_vs_actual",
            "map_geojson",
            "map_links_geojson",
            "model",
            "district",
            "districts",
            "include_standby",
        ):
            self.assertIn(old_key, body_or_ctx)
        for old_kpi in (
            "open_camps",
            "total_occupancy",
            "camps_needing_supply",
            "active_hubs",
            "requests",
            "drafts_pending",
            "allocations",
        ):
            self.assertIn(old_kpi, body_or_ctx["kpis"])

        # New additive keys & types
        self.assertIn("active_disaster", body_or_ctx)
        self.assertEqual(body_or_ctx["active_disaster"], body_or_ctx["disaster"])

        self.assertIn("donations", body_or_ctx["kpis"])
        don = body_or_ctx["kpis"]["donations"]
        self.assertIsInstance(don["total"], int)
        self.assertIsInstance(don["by_status"], dict)
        for st in dashboard_router._DONATION_STATUSES:
            self.assertIn(st, don["by_status"])
            self.assertIsInstance(don["by_status"][st], int)

        self.assertIn("top_priorities", body_or_ctx)
        self.assertIsInstance(body_or_ctx["top_priorities"], list)
        self.assertLessEqual(len(body_or_ctx["top_priorities"]), 20)

        self.assertIn("shortages_summary", body_or_ctx)
        ss = body_or_ctx["shortages_summary"]
        self.assertIsInstance(ss["open_lines"], int)
        self.assertIsInstance(ss["unmet_qty_total"], int)
        self.assertIsInstance(ss["by_item"], list)
        self.assertLessEqual(len(ss["by_item"]), 10)

        self.assertIn("hub_stock_summary", body_or_ctx)
        self.assertIsInstance(body_or_ctx["hub_stock_summary"], list)

    def test_empty_state_savepoint_degradation_and_json_html_context_parity(self):
        config.DEV_BYPASS_LOGIN = True
        empty_conn = TestDashboardRouterAndGeoJSON()._make_empty_disaster_conn(with_disaster=False)
        app = FastAPI()
        app.include_router(dashboard_router.router)
        with patch.object(dashboard_router, "get_conn", return_value=empty_conn):
            r_json = TestClient(app).get("/dashboard?format=json")
            with patch.object(
                dashboard_router.templates,
                "TemplateResponse",
                wraps=dashboard_router.templates.TemplateResponse,
            ) as spy_tpl:
                r_html = TestClient(app).get("/dashboard", headers={"Accept": "text/html"})

        self.assertEqual(r_json.status_code, 200)
        self.assertEqual(r_html.status_code, 200)
        b = r_json.json()
        ctx = spy_tpl.call_args.kwargs["context"]
        for container in (b, ctx):
            self._assert_new_key_types_and_existing_keys_intact(container)
            self.assertIsNone(container["active_disaster"])
            self.assertEqual(container["kpis"]["donations"]["total"], 0)
            self.assertEqual(container["top_priorities"], [])
            self.assertEqual(
                container["shortages_summary"],
                {"open_lines": 0, "unmet_qty_total": 0, "by_item": []},
            )
            self.assertEqual(container["hub_stock_summary"], [])

        # Simulate missing table/column in one optional SAVEPOINT query -> must still return 200
        def _boom_donations(_s, _p):
            raise RuntimeError("relation donations does not exist")

        base_handlers = list(TestDashboardRouterAndGeoJSON()._make_populated_conn()._handlers)
        err_conn = _FakeDashConn([("FROM donations", _boom_donations)] + base_handlers)
        with patch.object(dashboard_router, "get_conn", return_value=err_conn):
            r_deg = TestClient(app).get("/dashboard?format=json")
        self.assertEqual(r_deg.status_code, 200)
        self._assert_new_key_types_and_existing_keys_intact(r_deg.json())
        self.assertEqual(r_deg.json()["kpis"]["donations"]["total"], 0)
        print("[DAY10C CHECK] empty_and_savepoint_degradation: dashboard=200 sql=empty_ok OK")

    def _run_day10c_extra_keys_flow(
        self,
        state_label: str,
        *,
        perturb: bool = False,
        clear_requests: bool = False,
        legacy_batchless: bool = False,
    ):
        from routers import allocation_router, donors_router, priority_router

        config.DEV_BYPASS_LOGIN = False
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                d_row = cur.fetchone()
                if not d_row:
                    self.skipTest("No disaster row in database")
                disaster_id = int(d_row[0])

                if clear_requests:
                    _cancel_open_requests_in_tx(conn, disaster_id)
                if perturb:
                    _perturb_state(conn, disaster_id)
                if legacy_batchless:
                    _make_legacy_batchless(conn, disaster_id)

                cur.execute("SELECT user_id, username, role FROM users WHERE active = TRUE ORDER BY user_id ASC;")
                by_role = {}
                for uid, uname, role in cur.fetchall():
                    by_role.setdefault(str(role), []).append({"user_id": int(uid), "username": str(uname), "role": str(role)})
                if not by_role.get("admin") or not by_role.get("donor"):
                    self.skipTest("Missing required active admin/donor user rows")
                admin_user = {**by_role["admin"][0], "camp_id": None, "hub_id": None, "disaster_id": disaster_id}
                donor_user = {**by_role["donor"][0], "camp_id": None, "hub_id": None, "disaster_id": disaster_id}

                cur.execute("SELECT district_id, name FROM districts ORDER BY district_id ASC LIMIT 2;")
                dist_rows = cur.fetchall()
                if len(dist_rows) < 2:
                    self.skipTest("Need at least 2 districts in DB")
                d1_id, d1_name = int(dist_rows[0][0]), str(dist_rows[0][1])
                d2_id, d2_name = int(dist_rows[1][0]), str(dist_rows[1][1])

                cur.execute(
                    """
                    SELECT i.item_id, i.name, COALESCE(SUM(s.qty_available), 0) AS total_stock
                    FROM items i
                    LEFT JOIN stock s ON s.item_id = i.item_id
                    WHERE i.active = TRUE AND COALESCE(i.perishable, 'No') = 'No'
                    GROUP BY i.item_id, i.name
                    ORDER BY i.item_id ASC
                    LIMIT 1;
                    """
                )
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active non-perishable item available")
                short_item_id, _, short_item_stock = int(item_row[0]), str(item_row[1]), int(item_row[2] or 0)

                # Capture initial SQL baselines BEFORE mutating with fixtures
                cur.execute(
                    """
                    WITH latest_pr AS (
                        SELECT run_id FROM priority_runs WHERE disaster_id = %s ORDER BY run_id DESC LIMIT 1
                    )
                    SELECT ps.rank, ps.camp_id, c.name, d.name, ps.score, ps.run_id
                    FROM priority_scores ps
                    JOIN latest_pr lpr ON ps.run_id = lpr.run_id
                    JOIN camps c ON ps.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    ORDER BY ps.rank ASC, ps.score DESC, ps.camp_id ASC
                    LIMIT 20;
                    """,
                    (disaster_id,),
                )
                before_top_sql = [
                    {
                        "rank": int(r[0]),
                        "camp_id": int(r[1]),
                        "camp_name": str(r[2]),
                        "district": str(r[3]),
                        "score": float(r[4]),
                        "run_id": int(r[5]),
                    }
                    for r in cur.fetchall()
                ]
                cur.execute("SELECT status, COUNT(*) FROM donations WHERE disaster_id = %s GROUP BY status;", (disaster_id,))
                before_don_map = {s: 0 for s in dashboard_router._DONATION_STATUSES}
                before_don_total = 0
                for st, cnt in cur.fetchall():
                    before_don_total += int(cnt)
                    before_don_map[str(st)] = int(cnt)

                cur.execute(
                    """
                    SELECT COUNT(*), COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0)
                    FROM request_items ri
                    JOIN requests r ON ri.request_id = r.request_id
                    WHERE r.disaster_id = %s AND r.is_draft = FALSE AND r.status <> 'cancelled'
                      AND ri.approval_status <> 'rejected' AND (ri.qty_requested - ri.qty_allocated) > 0;
                    """,
                    (disaster_id,),
                )
                before_short_lines, before_unmet_qty = [int(x or 0) for x in cur.fetchone()]

            proxy = _RolledBackDay10ConnProxy(conn)
            active_user = {"current": admin_user}
            self._main_app.dependency_overrides[deps.get_current_user] = lambda: active_user["current"]

            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(priority_router, "get_conn", return_value=proxy),
                patch.object(allocation_router, "get_conn", return_value=proxy),
                patch.object(donors_router, "get_conn", return_value=proxy),
                conn.cursor() as cur,
            ):
                client = TestClient(self._main_app)

                # 0) Initial check: dashboard equals baseline SQL (never assumes 0 or empty)
                r_init_json = client.get("/dashboard?format=json")
                with patch.object(
                    dashboard_router.templates,
                    "TemplateResponse",
                    wraps=dashboard_router.templates.TemplateResponse,
                ) as spy_tpl:
                    r_init_html = client.get("/dashboard", headers={"Accept": "text/html"})
                self.assertEqual(r_init_json.status_code, 200)
                self.assertEqual(r_init_html.status_code, 200)
                b0 = r_init_json.json()
                ctx0 = spy_tpl.call_args.kwargs["context"]
                self._assert_new_key_types_and_existing_keys_intact(b0)
                self._assert_new_key_types_and_existing_keys_intact(ctx0)
                self.assertEqual(b0["top_priorities"], before_top_sql)
                self.assertEqual(b0["kpis"]["donations"]["total"], before_don_total)
                self.assertEqual(b0["kpis"]["donations"]["by_status"], before_don_map)
                self.assertEqual(b0["shortages_summary"]["open_lines"], before_short_lines)
                self.assertEqual(b0["shortages_summary"]["unmet_qty_total"], before_unmet_qty)
                self.assertEqual(b0["hub_stock_summary"], ctx0["hub_stock_summary"])
                if clear_requests:
                    self.assertEqual(b0["shortages_summary"], {"open_lines": 0, "unmet_qty_total": 0, "by_item": []})

                # 1) Create isolated DAY10C_ hubs (hub_a in d1, hub_b in d2), camp in d1, stock, batches, transfer, oversized request
                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.4981, 76.3388, TRUE) RETURNING office_id;",
                    (f"DAY10C_{state_label}_OFF_A", d1_id),
                )
                off_a_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, off_a_id),
                )
                hub_a_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.9816, 76.2999, TRUE) RETURNING office_id;",
                    (f"DAY10C_{state_label}_OFF_B", d2_id),
                )
                off_b_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, off_b_id),
                )
                hub_b_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.5000, 76.3400, 300) RETURNING camp_id;",
                    (f"DAY10C_{state_label}_CAMP", d1_id),
                )
                fx_camp_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 150, 3);",
                    (disaster_id, fx_camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, fx_camp_id, hub_a_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 10);",
                    (hub_a_id, short_item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 10, CURRENT_DATE + 1);",
                    (hub_a_id, short_item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 3, CURRENT_DATE - 1);",
                    (hub_a_id, short_item_id),
                )

                # Oversized request (> total stock across all hubs) guarantees shortage
                oversized_qty = short_item_stock + 2500
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft)
                    VALUES (%s, %s, %s, 'pending', FALSE)
                    RETURNING request_id;
                    """,
                    (disaster_id, fx_camp_id, admin_user["user_id"]),
                )
                extra_req_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                    VALUES (%s, %s, %s, 0, 'approved');
                    """,
                    (extra_req_id, short_item_id, oversized_qty),
                )

                r_prio = client.post("/priority/run", headers={"Accept": "application/json"})
                self.assertEqual(r_prio.status_code, 200, msg=r_prio.text)
                r_alloc = client.post("/allocation/run", headers={"Accept": "application/json"})
                self.assertEqual(r_alloc.status_code, 200, msg=r_alloc.text)

                # 2) Donor pledge via POST /donations targeting our dedicated DAY10C_ hub_a
                active_user["current"] = donor_user
                r_don = client.post(
                    "/donations",
                    json={"destination_type": "hub", "hub_id": hub_a_id, "items": [{"item_id": short_item_id, "qty": 5}]},
                )
                self.assertEqual(r_don.status_code, 201, msg=r_don.text)
                active_user["current"] = admin_user

                # 3) Active hub transfer hub_a -> hub_b
                cur.execute(
                    """
                    INSERT INTO hub_transfers (disaster_id, from_hub_id, to_hub_id, item_id, qty, status, reason)
                    VALUES (%s, %s, %s, %s, 10, 'approved', 'Day10c test transfer');
                    """,
                    (disaster_id, hub_a_id, hub_b_id, short_item_id),
                )

                # Fetch dashboard JSON + HTML context
                r_json = client.get("/dashboard?format=json")
                with patch.object(
                    dashboard_router.templates,
                    "TemplateResponse",
                    wraps=dashboard_router.templates.TemplateResponse,
                ) as spy_tpl2:
                    r_html = client.get("/dashboard", headers={"Accept": "text/html"})
                self.assertEqual(r_json.status_code, 200)
                self.assertEqual(r_html.status_code, 200)
                b = r_json.json()
                ctx = spy_tpl2.call_args.kwargs["context"]
                self._assert_new_key_types_and_existing_keys_intact(b)
                self._assert_new_key_types_and_existing_keys_intact(ctx)
                self.assertEqual(b["top_priorities"], ctx["top_priorities"])
                self.assertEqual(b["shortages_summary"], ctx["shortages_summary"])
                self.assertEqual(b["hub_stock_summary"], ctx["hub_stock_summary"])
                self.assertEqual(b["kpis"]["donations"], ctx["kpis"]["donations"])

                # SQL check: top_priorities
                cur.execute(
                    """
                    WITH latest_pr AS (
                        SELECT run_id FROM priority_runs WHERE disaster_id = %s ORDER BY run_id DESC LIMIT 1
                    )
                    SELECT ps.rank, ps.camp_id, c.name, d.name, ps.score, ps.run_id
                    FROM priority_scores ps
                    JOIN latest_pr lpr ON ps.run_id = lpr.run_id
                    JOIN camps c ON ps.camp_id = c.camp_id
                    JOIN districts d ON c.district_id = d.district_id
                    ORDER BY ps.rank ASC, ps.score DESC, ps.camp_id ASC
                    LIMIT 20;
                    """,
                    (disaster_id,),
                )
                sql_top = [
                    {
                        "rank": int(r[0]),
                        "camp_id": int(r[1]),
                        "camp_name": str(r[2]),
                        "district": str(r[3]),
                        "score": float(r[4]),
                        "run_id": int(r[5]),
                    }
                    for r in cur.fetchall()
                ]
                self.assertEqual(b["top_priorities"], sql_top)
                self.assertGreater(len(sql_top), 0)
                print(f"[DAY10C CHECK] {state_label}.top_priorities: dashboard={len(b['top_priorities'])} sql={len(sql_top)} OK")

                # SQL check: shortages_summary
                cur.execute(
                    """
                    SELECT COUNT(*), COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0)
                    FROM request_items ri
                    JOIN requests r ON ri.request_id = r.request_id
                    WHERE r.disaster_id = %s AND r.is_draft = FALSE AND r.status <> 'cancelled'
                      AND ri.approval_status <> 'rejected' AND (ri.qty_requested - ri.qty_allocated) > 0;
                    """,
                    (disaster_id,),
                )
                s_open, s_unmet = [int(x or 0) for x in cur.fetchone()]
                cur.execute(
                    """
                    SELECT ri.item_id, i.name, COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0) AS unmet_qty,
                           COUNT(DISTINCT r.camp_id) AS camps_affected
                    FROM request_items ri
                    JOIN requests r ON ri.request_id = r.request_id
                    JOIN items i ON ri.item_id = i.item_id
                    WHERE r.disaster_id = %s AND r.is_draft = FALSE AND r.status <> 'cancelled'
                      AND ri.approval_status <> 'rejected' AND (ri.qty_requested - ri.qty_allocated) > 0
                    GROUP BY ri.item_id, i.name
                    ORDER BY unmet_qty DESC, ri.item_id ASC
                    LIMIT 10;
                    """,
                    (disaster_id,),
                )
                sql_by_item = [
                    {
                        "item_id": int(r[0]),
                        "item_name": str(r[1]),
                        "unmet_qty": int(r[2]),
                        "camps_affected": int(r[3]),
                    }
                    for r in cur.fetchall()
                ]
                self.assertEqual(b["shortages_summary"]["open_lines"], s_open)
                self.assertEqual(b["shortages_summary"]["unmet_qty_total"], s_unmet)
                self.assertEqual(b["shortages_summary"]["by_item"], sql_by_item)
                self.assertGreater(s_unmet, 0)
                print(
                    f"[DAY10C CHECK] {state_label}.shortages_summary: dashboard=({b['shortages_summary']['open_lines']},{b['shortages_summary']['unmet_qty_total']}) "
                    f"sql=({s_open},{s_unmet}) OK"
                )

                # SQL check: kpis.donations (delta +1 pledged & matches SQL)
                cur.execute(
                    "SELECT status, COUNT(*) FROM donations WHERE disaster_id = %s GROUP BY status;",
                    (disaster_id,),
                )
                sql_don_map = {s: 0 for s in dashboard_router._DONATION_STATUSES}
                sql_don_total = 0
                for st, cnt in cur.fetchall():
                    sql_don_total += int(cnt)
                    sql_don_map[str(st)] = int(cnt)
                self.assertEqual(b["kpis"]["donations"]["total"], sql_don_total)
                self.assertEqual(b["kpis"]["donations"]["by_status"], sql_don_map)
                self.assertEqual(sql_don_total, before_don_total + 1)
                self.assertEqual(sql_don_map["pledged"], before_don_map["pledged"] + 1)
                print(
                    f"[DAY10C CHECK] {state_label}.kpis.donations: dashboard={b['kpis']['donations']['total']} "
                    f"sql={sql_don_total} (pledged_delta=+1) OK"
                )

                # SQL check: hub_stock_summary (all active hubs + expiring 48h + expired + transfers in/out)
                cur.execute(
                    """
                    SELECT
                        dh.hub_id,
                        o.name,
                        (SELECT COUNT(*) FROM stock s WHERE s.hub_id = dh.hub_id AND s.qty_available > 0),
                        (SELECT COALESCE(SUM(s.qty_available), 0) FROM stock s WHERE s.hub_id = dh.hub_id),
                        (SELECT COUNT(*) FROM stock_batches sb WHERE sb.hub_id = dh.hub_id AND sb.qty_remaining > 0 AND sb.expiry_date IS NOT NULL AND sb.expiry_date >= CURRENT_DATE AND sb.expiry_date <= CURRENT_DATE + 2),
                        (SELECT COUNT(*) FROM stock_batches sb WHERE sb.hub_id = dh.hub_id AND sb.qty_remaining > 0 AND sb.expiry_date IS NOT NULL AND sb.expiry_date < CURRENT_DATE),
                        (SELECT COUNT(*) FROM hub_transfers ht WHERE ht.disaster_id = %s AND ht.to_hub_id = dh.hub_id AND ht.status IN ('suggested', 'approved', 'dispatched')),
                        (SELECT COUNT(*) FROM hub_transfers ht WHERE ht.disaster_id = %s AND ht.from_hub_id = dh.hub_id AND ht.status IN ('suggested', 'approved', 'dispatched'))
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    WHERE dh.disaster_id = %s AND dh.status = 'active'
                    ORDER BY dh.hub_id ASC;
                    """,
                    (disaster_id, disaster_id, disaster_id),
                )
                sql_hubs = [
                    {
                        "hub_id": int(r[0]),
                        "hub_name": str(r[1]),
                        "stock_lines": int(r[2]),
                        "stock_units": int(r[3]),
                        "batches_expiring_48h": int(r[4]),
                        "batches_expired": int(r[5]),
                        "active_transfers_in": int(r[6]),
                        "active_transfers_out": int(r[7]),
                    }
                    for r in cur.fetchall()
                ]
                self.assertEqual(b["hub_stock_summary"], sql_hubs)
                hub_a_entry = [h for h in b["hub_stock_summary"] if h["hub_id"] == hub_a_id][0]
                hub_b_entry = [h for h in b["hub_stock_summary"] if h["hub_id"] == hub_b_id][0]
                self.assertGreaterEqual(hub_a_entry["batches_expiring_48h"], 1)
                self.assertGreaterEqual(hub_a_entry["batches_expired"], 1)
                self.assertEqual(hub_a_entry["active_transfers_out"], 1)
                self.assertEqual(hub_b_entry["active_transfers_in"], 1)
                print(
                    f"[DAY10C CHECK] {state_label}.hub_stock_summary: dashboard_hubs={len(b['hub_stock_summary'])} sql_hubs={len(sql_hubs)} "
                    f"(exp48h={hub_a_entry['batches_expiring_48h']}, expired={hub_a_entry['batches_expired']}, "
                    f"tx_out={hub_a_entry['active_transfers_out']}, tx_in={hub_b_entry['active_transfers_in']}) OK"
                )

                # Dynamic district filter checks vs SQL for d1 and d2
                for d_name in (d1_name, d2_name):
                    r_d = client.get(f"/dashboard?format=json&district={d_name}")
                    self.assertEqual(r_d.status_code, 200)
                    bd = r_d.json()
                    self.assertTrue(all(tp["district"].lower() == d_name.lower() for tp in bd["top_priorities"]))

                    cur.execute(
                        """
                        SELECT dh.hub_id
                        FROM disaster_hubs dh
                        JOIN offices o ON dh.office_id = o.office_id
                        JOIN districts d ON o.district_id = d.district_id
                        WHERE dh.disaster_id = %s AND dh.status = 'active' AND LOWER(d.name) = LOWER(%s)
                        ORDER BY dh.hub_id ASC;
                        """,
                        (disaster_id, d_name),
                    )
                    sql_d_hub_ids = [int(r[0]) for r in cur.fetchall()]
                    self.assertEqual([h["hub_id"] for h in bd["hub_stock_summary"]], sql_d_hub_ids)

                    cur.execute(
                        """
                        SELECT COUNT(*)
                        FROM donations dn
                        LEFT JOIN camps dn_c ON dn_c.camp_id = dn.assigned_camp_id
                        LEFT JOIN disaster_hubs dn_dh ON dn_dh.hub_id = dn.assigned_hub_id
                        LEFT JOIN offices dn_o ON dn_o.office_id = dn_dh.office_id
                        JOIN districts d ON d.district_id = COALESCE(dn_c.district_id, dn_o.district_id)
                        WHERE dn.disaster_id = %s AND LOWER(d.name) = LOWER(%s);
                        """,
                        (disaster_id, d_name),
                    )
                    sql_d_don = int(cur.fetchone()[0] or 0)
                    self.assertEqual(bd["kpis"]["donations"]["total"], sql_d_don)

                    cur.execute(
                        """
                        SELECT COALESCE(SUM(ri.qty_requested - ri.qty_allocated), 0)
                        FROM request_items ri
                        JOIN requests r ON ri.request_id = r.request_id
                        JOIN camps c ON r.camp_id = c.camp_id
                        JOIN districts d ON c.district_id = d.district_id
                        WHERE r.disaster_id = %s AND r.is_draft = FALSE AND r.status <> 'cancelled'
                          AND ri.approval_status <> 'rejected' AND (ri.qty_requested - ri.qty_allocated) > 0
                          AND LOWER(d.name) = LOWER(%s);
                        """,
                        (disaster_id, d_name),
                    )
                    sql_d_unmet = int(cur.fetchone()[0] or 0)
                    self.assertEqual(bd["shortages_summary"]["unmet_qty_total"], sql_d_unmet)

                print(f"[DAY10C CHECK] {state_label}.district_filter({d1_name},{d2_name}): matches_sql=True OK")
            print(f"[DAY10D] state={state_label} test=TestDay10cDashboardExtraKeys OK")
            print(f"[DAY10E] state={state_label} test=TestDay10cDashboardExtraKeys OK")
        finally:
            conn.rollback()
            conn.close()

    def test_extra_keys_ground_truth_priorities_shortages_donations_hubs_and_district(self):
        self._run_day10c_extra_keys_flow("seeded")

    def test_extra_keys_hostile_state_variant(self):
        self._run_day10c_extra_keys_flow("hostile", perturb=True)

    def test_extra_keys_legacy_batchless_stock_variant(self):
        self._run_day10c_extra_keys_flow("legacy_batchless", legacy_batchless=True)

    def test_extra_keys_legacy_batchless_hostile_variant(self):
        self._run_day10c_extra_keys_flow("legacy_batchless_hostile", perturb=True, legacy_batchless=True)

    def test_extra_keys_no_open_requests_variant(self):
        self._run_day10c_extra_keys_flow("no_open_requests", clear_requests=True)

    def test_1000_open_camps_with_extra_keys_performance_regression_check(self):
        import statistics

        config.DEV_BYPASS_LOGIN = True
        app = FastAPI()
        app.include_router(dashboard_router.router)
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE dc.camp_id IS NULL AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC
                    LIMIT 1000;
                    """,
                    (disaster_id,),
                )
                cids = [int(r[0]) for r in cur.fetchall()]
                if len(cids) < 1000:
                    self.skipTest(f"Need 1000 unassigned camps with coords; found {len(cids)}")
                for idx, cid in enumerate(cids):
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', %s, %s);",
                        (disaster_id, cid, 40 + (idx % 100), 1 + (idx % 4)),
                    )

            proxy = _RolledBackDay10ConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                client = TestClient(app)

                t0 = time.perf_counter()
                rj0 = client.get("/dashboard?format=json")
                json_first_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(rj0.status_code, 200)
                self._assert_new_key_types_and_existing_keys_intact(rj0.json())

                json_warm = []
                for _ in range(5):
                    tw = time.perf_counter()
                    self.assertEqual(client.get("/dashboard?format=json").status_code, 200)
                    json_warm.append((time.perf_counter() - tw) * 1000.0)
                json_warm_median = statistics.median(json_warm)

                t1 = time.perf_counter()
                rh0 = client.get("/dashboard", headers={"Accept": "text/html"})
                html_first_ms = (time.perf_counter() - t1) * 1000.0
                self.assertEqual(rh0.status_code, 200)

                html_warm = []
                for _ in range(5):
                    th = time.perf_counter()
                    self.assertEqual(client.get("/dashboard", headers={"Accept": "text/html"}).status_code, 200)
                    html_warm.append((time.perf_counter() - th) * 1000.0)
                html_warm_median = statistics.median(html_warm)

                print(
                    f"[BENCHMARK] 1000+ open camps (Day 10c extra keys) JSON: first={json_first_ms:.2f} ms, "
                    f"warm_median={json_warm_median:.2f} ms"
                )
                print(
                    f"[BENCHMARK] 1000+ open camps (Day 10c extra keys) HTML: first={html_first_ms:.2f} ms, "
                    f"warm_median={html_warm_median:.2f} ms"
                )
                limit_ms = _bench_limit(1000.0, 5000.0)
                self.assertLess(json_warm_median, limit_ms)
                self.assertLess(html_warm_median, limit_ms)
        finally:
            conn.rollback()
            conn.close()


class TestDay14AdminForecastRetrainEndpoint(unittest.TestCase):

    def setUp(self):
        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.original_has_qrf = forecast_engine.HAS_QRF if hasattr(self, "original_has_qrf") else None
        from engines import forecast_engine as _fe
        self.original_has_qrf = _fe.HAS_QRF
        _reset_qrf_probe()
        clear_model_cache()
        from main import app as main_app
        self.main_app = main_app
        self.main_app.dependency_overrides.clear()

    def tearDown(self):
        from engines import forecast_engine as _fe
        self.main_app.dependency_overrides.clear()
        config.DEV_BYPASS_LOGIN = self.original_bypass
        _fe.HAS_QRF = self.original_has_qrf
        _reset_qrf_probe()
        clear_model_cache()

    @staticmethod
    def _make_auth_client(app_obj, role: str, *, user_id: int = 1, username: str = "tester"):
        client = TestClient(app_obj)
        token = serializer.dumps(make_session_payload({"user_id": user_id, "username": username, "role": role}))
        client.cookies.set("session_user", token)
        return client

    @staticmethod
    def _make_retrain_conn(*, disaster_id=1, open_camps=6, qrf_eligible=2, real_rows=None, real_err=None):
        rows = list(real_rows or [])
        n_upd = qrf_eligible

        def _pilot(_sql, _params):
            if real_err is not None:
                raise real_err
            return rows

        conn = _FakeDashConn(
            [
                ("WITH daily_req AS", _pilot),
                ("n_updates_total", lambda _s, _p: [(n_upd,)]),
                ("AS qrf_eligible_camps", lambda _s, _p: [(open_camps, qrf_eligible)]),
                ("ORDER BY (status = 'active')", lambda _s, _p: [(disaster_id,)]),
            ]
        )
        return conn

    def test_auth_admin_200_non_admin_403_unauth_401_and_get_dashboard_unchanged(self):
        config.DEV_BYPASS_LOGIN = False
        # Unauthenticated -> 401
        r_unauth = TestClient(self.main_app).post("/admin/forecast/retrain")
        self.assertEqual(r_unauth.status_code, 401)

        for role in ("camp_officer", "hub_coordinator", "donor"):
            with patch.object(
                deps,
                "_resolve_user_from_db",
                return_value={
                    "user_id": 10,
                    "username": f"u_{role}",
                    "role": role,
                    "disaster_id": 1,
                    "camp_id": 1,
                    "hub_id": 1,
                    "district": "Alappuzha",
                },
            ):
                r_forbid = self._make_auth_client(self.main_app, role).post("/admin/forecast/retrain")
                self.assertEqual(r_forbid.status_code, 403, msg=f"role={role}")

        conn = self._make_retrain_conn(disaster_id=3, open_camps=6, qrf_eligible=2, real_rows=[])
        dash_conn = TestDashboardRouterAndGeoJSON()._make_empty_disaster_conn(with_disaster=True)
        empty_fva = {
            "disaster_id": 1,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 0.0, "forecast_median": 0.0, "forecast_high": 0.0, "actual_requested": 0, "n_open_camps": 0},
            "model": {"is_synthetic_trained": False, "training_rows": {"synthetic": 0, "real": 0}, "has_real_data": False},
        }
        with (
            patch.object(
                deps,
                "_resolve_user_from_db",
                return_value={
                    "user_id": 1,
                    "username": "admin1",
                    "role": "admin",
                    "disaster_id": 3,
                    "camp_id": None,
                    "hub_id": None,
                    "district": None,
                },
            ),
            patch.object(dashboard_router, "get_conn", return_value=conn),
        ):
            client = self._make_auth_client(self.main_app, "admin")
            r_ok = client.post("/admin/forecast/retrain")
            self.assertEqual(r_ok.status_code, 200, msg=r_ok.text)
            body = r_ok.json()
            json.dumps(body, allow_nan=False)
            for key in (
                "status",
                "disaster_id",
                "model_version",
                "qrf_usable",
                "training_rows",
                "camps_by_source",
                "metrics",
                "real_data_error",
            ):
                self.assertIn(key, body)
            self.assertEqual(body["disaster_id"], 3)
            self.assertFalse(conn.rolled_back)

            # Confirm SQL executed is strictly read-only
            all_sqls = [sql for c in conn.cursors for (sql, _) in c.execute_calls]
            for sql in all_sqls:
                upper = sql.upper()
                self.assertIsNone(
                    re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE)\b", upper),
                    msg=f"Unexpected write SQL: {sql}",
                )

        # Verify GET /dashboard?format=json still works unchanged via main.app
        with (
            patch.object(
                deps,
                "_resolve_user_from_db",
                return_value={
                    "user_id": 1,
                    "username": "admin1",
                    "role": "admin",
                    "disaster_id": 1,
                    "camp_id": None,
                    "hub_id": None,
                    "district": None,
                },
            ),
            patch.object(dashboard_router, "get_conn", return_value=dash_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=empty_fva),
        ):
            r_dash = self._make_auth_client(self.main_app, "admin").get("/dashboard?format=json")
            self.assertEqual(r_dash.status_code, 200)
            dash_body = r_dash.json()
            for key in ("disaster", "kpis", "forecast_vs_actual", "map_geojson"):
                self.assertIn(key, dash_body)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_retrain_0_real_rows_and_id_collision_returns_valid_json(self):
        config.DEV_BYPASS_LOGIN = True
        conn_zero = self._make_retrain_conn(disaster_id=7, open_camps=5, qrf_eligible=2, real_rows=[])
        with patch.object(dashboard_router, "get_conn", return_value=conn_zero):
            r_zero = TestClient(self.main_app).post("/admin/forecast/retrain")
        self.assertEqual(r_zero.status_code, 200, msg=r_zero.text)
        b_zero = r_zero.json()
        json.dumps(b_zero, allow_nan=False)
        self.assertEqual(b_zero["status"], "retrained")
        self.assertTrue(b_zero["qrf_usable"])
        self.assertEqual(b_zero["disaster_id"], 7)
        self.assertEqual(b_zero["camps_by_source"], {"qrf_synthetic_pilot": 2, "sphere_baseline": 3})
        self.assertEqual(b_zero["training_rows"]["real"], 0)
        self.assertGreater(b_zero["training_rows"]["synthetic"], 0)
        self.assertIsNone(b_zero["real_data_error"])
        self.assertIsNotNone(b_zero["metrics"])
        self.assertTrue(math.isfinite(b_zero["metrics"]["qrf_mae"]))
        self.assertTrue(math.isfinite(b_zero["metrics"]["baseline_mae"]))
        self.assertTrue(math.isfinite(b_zero["metrics"]["interval_coverage_80"]))

        # Now blend colliding real camp IDs (1 and 2) alongside synthetic IDs 1..50
        colliding_rows = [
            (1, 0, "FW01", "FW", 150, 20, 10, 2, 3, 2, 2, 430, date(2026, 12, 1)),
            (2, 1, "FW01", "FW", 180, 25, 15, 3, 2, 3, 2, 510, date(2026, 12, 2)),
        ]
        conn_col = self._make_retrain_conn(disaster_id=7, open_camps=5, qrf_eligible=2, real_rows=colliding_rows)
        with patch.object(dashboard_router, "get_conn", return_value=conn_col):
            r_col = TestClient(self.main_app).post("/admin/forecast/retrain")
        self.assertEqual(r_col.status_code, 200, msg=r_col.text)
        b_col = r_col.json()
        json.dumps(b_col, allow_nan=False)
        self.assertEqual(b_col["training_rows"]["real"], 2)
        self.assertGreater(b_col["model_version"], b_zero["model_version"])
        self.assertIsNotNone(b_col["metrics"])

    def test_retrain_when_qrf_unusable_returns_200_metrics_null_all_camps_baseline(self):
        from engines import forecast_engine as _fe

        config.DEV_BYPASS_LOGIN = True
        _fe.HAS_QRF = False
        _reset_qrf_probe()

        conn = self._make_retrain_conn(disaster_id=4, open_camps=5, qrf_eligible=3, real_rows=[])
        with patch.object(dashboard_router, "get_conn", return_value=conn):
            r = TestClient(self.main_app).post("/admin/forecast/retrain")
        self.assertEqual(r.status_code, 200, msg=r.text)
        body = r.json()
        json.dumps(body, allow_nan=False)
        self.assertEqual(body["status"], "baseline_fallback")
        self.assertFalse(body["qrf_usable"])
        self.assertIsNone(body["metrics"])
        self.assertEqual(body["camps_by_source"], {"qrf_synthetic_pilot": 0, "sphere_baseline": 5})

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_failed_retrain_keeps_old_model_and_concurrent_forecast_unblocked(self):
        from engines import forecast_engine as _fe

        config.DEV_BYPASS_LOGIN = True
        old_bundle = get_blended_model(conn=None, disaster_id=1)
        old_ver = _fe._MODEL_CACHE_VERSION

        # 1) Failed retrain returns 500 and preserves old cached model
        conn_fail = self._make_retrain_conn(disaster_id=1, open_camps=4, qrf_eligible=1, real_rows=[])
        with (
            patch.object(dashboard_router, "get_conn", return_value=conn_fail),
            patch.object(_fe, "train_qrf", side_effect=RuntimeError("boom")),
        ):
            r_fail = TestClient(self.main_app).post("/admin/forecast/retrain")
        self.assertEqual(r_fail.status_code, 500)
        self.assertEqual(_fe._MODEL_CACHE_VERSION, old_ver)
        self.assertIs(get_blended_model(conn=None, disaster_id=1), old_bundle)

        # 2) Concurrent forecast is not blocked while retrain runs outside _MODEL_TRAIN_LOCK
        started_evt = threading.Event()
        release_evt = threading.Event()
        real_train = _fe.train_qrf
        calls = {"n": 0}
        retrain_resp = {}

        def _slow_train(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                started_evt.set()
                release_evt.wait(timeout=10.0)
            return real_train(*args, **kwargs)

        conn_retrain = self._make_retrain_conn(disaster_id=1, open_camps=4, qrf_eligible=1, real_rows=[])
        conn_dash = TestDashboardRouterAndGeoJSON()._make_populated_conn()
        # Ensure cached old_bundle uses the populated conn's count signature (and stays warmed)
        old_bundle = get_blended_model(conn=conn_dash, force=True, disaster_id=1)
        old_ver = _fe._MODEL_CACHE_VERSION

        def _do_retrain():
            with patch.object(dashboard_router, "get_conn", return_value=conn_retrain):
                retrain_resp["r"] = TestClient(self.main_app).post("/admin/forecast/retrain")

        with patch.object(_fe, "train_qrf", side_effect=_slow_train):
            worker = threading.Thread(target=_do_retrain, daemon=True)
            worker.start()
            self.assertTrue(started_evt.wait(timeout=5.0))

            t0 = time.perf_counter()
            with patch.object(dashboard_router, "get_conn", return_value=conn_dash):
                r_conc = TestClient(self.main_app).get("/dashboard?format=json")
            elapsed = time.perf_counter() - t0
            self.assertEqual(r_conc.status_code, 200)
            self.assertLess(elapsed, 2.0)
            self.assertIs(get_blended_model(conn=conn_dash, disaster_id=1), old_bundle)

            release_evt.set()
            worker.join(timeout=15.0)
            self.assertFalse(worker.is_alive())

        self.assertEqual(retrain_resp["r"].status_code, 200)
        self.assertGreater(_fe._MODEL_CACHE_VERSION, old_ver)

    @unittest.skipUnless(qrf_usable(), "QRF dependencies unavailable or blocked")
    def test_live_read_only_retrain_on_relief_phase2(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            proxy = _RolledBackDay10ConnProxy(conn)
            t0 = time.perf_counter()
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                r = TestClient(self.main_app).post("/admin/forecast/retrain")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(r.status_code, 200, msg=r.text)
            body = r.json()
            json.dumps(body, allow_nan=False)
            print(f"[DAY14 RETRAIN] elapsed={elapsed_ms:.2f} ms response={json.dumps(body)}")
        finally:
            conn.rollback()
            conn.close()


class TestDay17DashboardSpeedAndFilters(unittest.TestCase):
    """
    Day 17 verification on the live scratch DB inside a rolled-back transaction:
      - Simulate 500+ open camps across all 6,377 permanent shelters
      - Measure /priority/run, /priority/latest, /dashboard (JSON + HTML, standby toggle, district filter)
      - Verify district filters, standby toggle HTML/GeoJSON, and synthetic vs real metrics rendering
    """

    def setUp(self):
        from routers import priority_router

        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.priority_router = priority_router
        self.app = FastAPI()
        self.app.include_router(dashboard_router.router)
        self.app.include_router(priority_router.router)

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_day17_6377_shelters_500_plus_open_camps_speed_filters_standby_and_metrics(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                db_name = str(cur.fetchone()[0])
                if db_name == "relief_phase2":
                    self.skipTest("Safety guard: Day 17 scale simulation runs on scratch DB only.")

                cur.execute("SELECT COUNT(*) FROM camps WHERE latitude IS NOT NULL AND longitude IS NOT NULL;")
                total_shelters_with_coords = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM camps;")
                total_shelters = int(cur.fetchone()[0])
                self.assertGreaterEqual(total_shelters, 6377)

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' ORDER BY disaster_id DESC LIMIT 1;")
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT hub_id FROM disaster_hubs WHERE disaster_id = %s AND status = 'active' ORDER BY hub_id ASC;",
                    (disaster_id,),
                )
                hub_ids = [int(r[0]) for r in cur.fetchall()]
                if not hub_ids:
                    self.skipTest("No active hub available for Day 17 scale fixture.")

                cur.execute(
                    """
                    SELECT c.camp_id, d.name
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE dc.camp_id IS NULL
                      AND c.latitude IS NOT NULL
                      AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC
                    LIMIT 550;
                    """,
                    (disaster_id,),
                )
                extra_camps = [(int(r[0]), str(r[1])) for r in cur.fetchall()]
                self.assertGreaterEqual(len(extra_camps), 550)

                for idx, (cid, _dname) in enumerate(extra_camps):
                    occ = 40 + (idx % 160)
                    dmg = 1 + (idx % 5)
                    cur.execute(
                        """
                        INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, inactive_flagged)
                        VALUES (%s, %s, 'open', %s, %s, %s);
                        """,
                        (disaster_id, cid, occ, dmg, idx < 5),
                    )
                    if idx < 100:
                        cur.execute(
                            """
                            INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id)
                            VALUES (%s, %s, %s);
                            """,
                            (disaster_id, cid, hub_ids[idx % len(hub_ids)]),
                        )

                cur.execute(
                    "SELECT COUNT(*) FROM disaster_camps WHERE disaster_id = %s AND status = 'open';",
                    (disaster_id,),
                )
                open_camps_total = int(cur.fetchone()[0])
                self.assertGreaterEqual(open_camps_total, 550)

                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM disaster_camps dc
                    JOIN camps c ON c.camp_id = dc.camp_id
                    JOIN districts d ON d.district_id = c.district_id
                    WHERE dc.disaster_id = %s
                      AND dc.status = 'open'
                      AND LOWER(d.name) = 'alappuzha';
                    """,
                    (disaster_id,),
                )
                alap_open_count = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT COUNT(*) FROM disaster_hubs WHERE disaster_id = %s AND status = 'active';",
                    (disaster_id,),
                )
                active_hubs_count = int(cur.fetchone()[0])

                cur.execute("SELECT COUNT(*) FROM offices WHERE active = TRUE AND latitude IS NOT NULL AND longitude IS NOT NULL;")
                total_offices_with_coords = int(cur.fetchone()[0])

            proxy = _RolledBackDay10ConnProxy(conn)
            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(self.priority_router, "get_conn", return_value=proxy),
            ):
                if qrf_usable():
                    get_blended_model(conn=proxy, disaster_id=disaster_id)

                client = TestClient(self.app)
                limit_ms = _bench_limit(1000.0, 5000.0)

                # 1) Measure /priority/run and verify /priority/latest district filter
                t0 = time.perf_counter()
                pr_resp = client.post("/priority/run", headers={"Accept": "application/json"})
                prio_run_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(pr_resp.status_code, 200, pr_resp.text)
                self.assertEqual(int(pr_resp.json()["camps_ranked"]), open_camps_total)
                self.assertLess(prio_run_ms, limit_ms)

                pr_html = client.get("/priority/latest?district=Alappuzha", headers={"Accept": "text/html"})
                self.assertEqual(pr_html.status_code, 200)
                self.assertIn("Alappuzha", pr_html.text)
                self.assertIn("TEAM_ASSUMPTION", pr_html.text)

                pr_json = client.get("/priority/latest?district=Alappuzha&format=json")
                self.assertEqual(pr_json.status_code, 200)
                self.assertEqual(int(pr_json.json()["total_count"]), alap_open_count)

                # 2) Measure /dashboard JSON and HTML with 550+ open camps
                t1 = time.perf_counter()
                dash_json = client.get("/dashboard?format=json")
                dash_json_ms = (time.perf_counter() - t1) * 1000.0
                self.assertEqual(dash_json.status_code, 200)
                dj = dash_json.json()
                self.assertEqual(int(dj["kpis"]["open_camps"]), open_camps_total)
                self.assertGreaterEqual(int(dj["triage"]["inactive_camps"]), 5)
                self.assertEqual(
                    len(dj["map_geojson"]["features"]),
                    open_camps_total + active_hubs_count,
                )
                self.assertLess(dash_json_ms, limit_ms)

                t2 = time.perf_counter()
                dash_html = client.get("/dashboard", headers={"Accept": "text/html"})
                dash_html_ms = (time.perf_counter() - t2) * 1000.0
                self.assertEqual(dash_html.status_code, 200)
                self.assertIn("Admin Control Room", dash_html.text)
                self.assertIn("preferCanvas: true", dash_html.text)
                self.assertLess(dash_html_ms, limit_ms)

                # 3) District filter on /dashboard (JSON + HTML)
                t3 = time.perf_counter()
                dist_json = client.get("/dashboard?district=Alappuzha&format=json")
                dist_json_ms = (time.perf_counter() - t3) * 1000.0
                self.assertEqual(dist_json.status_code, 200)
                dist_j = dist_json.json()
                self.assertEqual(int(dist_j["kpis"]["open_camps"]), alap_open_count)
                self.assertEqual(dist_j["district"], "Alappuzha")
                for feat in dist_j["map_geojson"]["features"]:
                    self.assertEqual(feat["properties"]["district"], "Alappuzha")
                self.assertEqual(
                    int(dist_j["forecast_vs_actual"]["totals"]["n_open_camps"]),
                    alap_open_count,
                )
                self.assertLess(
                    float(dist_j["forecast_vs_actual"]["totals"]["forecast_median"]),
                    float(dj["forecast_vs_actual"]["totals"]["forecast_median"]),
                )

                unk_json = client.get("/dashboard?district=NoSuchDistrict&format=json")
                self.assertEqual(unk_json.status_code, 200)
                unk_fva_tot = unk_json.json()["forecast_vs_actual"]["totals"]
                self.assertEqual(int(unk_fva_tot["n_open_camps"]), 0)
                self.assertEqual(float(unk_fva_tot["forecast_median"]), 0.0)
                self.assertEqual(int(unk_fva_tot["actual_requested"]), 0)

                dist_html = client.get("/dashboard?district=Alappuzha", headers={"Accept": "text/html"})
                self.assertEqual(dist_html.status_code, 200)
                self.assertIn("Filtered to", dist_html.text)
                self.assertRegex(dist_html.text, r'<option value="Alappuzha"[^>]*selected')

                # 4) Standby toggle on /dashboard (all 6,377 shelters + active offices)
                t4 = time.perf_counter()
                sb_json = client.get("/dashboard?include_standby=true&format=json")
                sb_json_ms = (time.perf_counter() - t4) * 1000.0
                self.assertEqual(sb_json.status_code, 200)
                sb_features = sb_json.json()["map_geojson"]["features"]
                expected_sb = total_shelters_with_coords + total_offices_with_coords
                self.assertEqual(len(sb_features), expected_sb)
                self.assertTrue(any(f["properties"].get("standby") is True for f in sb_features))
                self.assertLess(sb_json_ms, limit_ms)

                t5 = time.perf_counter()
                sb_html = client.get("/dashboard?include_standby=true", headers={"Accept": "text/html"})
                sb_html_ms = (time.perf_counter() - t5) * 1000.0
                self.assertEqual(sb_html.status_code, 200)
                self.assertRegex(sb_html.text, r'id="include-standby-toggle"[^>]*checked')
                self.assertLess(sb_html_ms, limit_ms)

                print(
                    f"[DAY17 BENCH] db={db_name} shelters={total_shelters} open_camps={open_camps_total} "
                    f"priority_run={prio_run_ms:.2f}ms dash_json={dash_json_ms:.2f}ms "
                    f"dash_html={dash_html_ms:.2f}ms dist_json={dist_json_ms:.2f}ms "
                    f"standby_json={sb_json_ms:.2f}ms ({len(sb_features)} feats) standby_html={sb_html_ms:.2f}ms"
                )
        finally:
            conn.rollback()
            conn.close()

    def test_day17_synthetic_vs_real_metrics_display_in_html(self):
        config.DEV_BYPASS_LOGIN = True
        client = TestClient(self.app)
        base_conn = TestDashboardRouterAndGeoJSON()._make_populated_conn()

        fake_fva_syn = {
            "disaster_id": 1,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 10.0, "forecast_median": 20.0, "forecast_high": 30.0, "actual_requested": 15, "n_open_camps": 4},
            "model": {"is_synthetic_trained": True, "has_real_data": False, "training_rows": {"synthetic": 9800, "real": 0}},
        }
        fake_fva_real = {
            "disaster_id": 1,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 12.0, "forecast_median": 22.0, "forecast_high": 35.0, "actual_requested": 18, "n_open_camps": 4},
            "model": {"is_synthetic_trained": True, "has_real_data": True, "training_rows": {"synthetic": 9800, "real": 12}},
        }
        fake_fva_base = {
            "disaster_id": 1,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 8.0, "forecast_median": 16.0, "forecast_high": 24.0, "actual_requested": 10, "n_open_camps": 4},
            "model": {"is_synthetic_trained": False, "has_real_data": False, "training_rows": {"synthetic": 0, "real": 0}},
        }

        with (
            patch.object(dashboard_router, "get_conn", return_value=base_conn),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fake_fva_syn),
        ):
            r_syn = client.get("/dashboard", headers={"Accept": "text/html"})
            self.assertEqual(r_syn.status_code, 200)
            self.assertIn("Synthetic rows: 9800 &middot; Real rows: 0", r_syn.text)
            self.assertIn("QRF Synthetic-Trained", r_syn.text)

        base_conn2 = TestDashboardRouterAndGeoJSON()._make_populated_conn()
        with (
            patch.object(dashboard_router, "get_conn", return_value=base_conn2),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fake_fva_real),
        ):
            r_real = client.get("/dashboard", headers={"Accept": "text/html"})
            self.assertEqual(r_real.status_code, 200)
            self.assertIn("Synthetic rows: 9800 &middot; Real rows: 12", r_real.text)
            self.assertIn("bg-emerald-100 text-emerald-800", r_real.text)

        base_conn3 = TestDashboardRouterAndGeoJSON()._make_populated_conn()
        with (
            patch.object(dashboard_router, "get_conn", return_value=base_conn3),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=fake_fva_base),
        ):
            r_base = client.get("/dashboard", headers={"Accept": "text/html"})
            self.assertEqual(r_base.status_code, 200)
            self.assertIn("Synthetic rows: 0 &middot; Real rows: 0", r_base.text)
            self.assertIn("Sphere Baseline Mode", r_base.text)

    def test_day17_forecast_vs_actual_follows_district_filter_totals_and_actuals(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                if str(cur.fetchone()[0]) == "relief_phase2":
                    self.skipTest("Safety guard: rolled-back district FVA test runs on scratch DB only.")

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' ORDER BY disaster_id DESC LIMIT 1;")
                disaster_id = int(cur.fetchone()[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE AND item_code = 'FW01' LIMIT 1;")
                fw01_id = int(cur.fetchone()[0])

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])

                cur.execute(
                    """
                    SELECT c.camp_id, d.district_id, d.name
                    FROM camps c
                    JOIN districts d ON c.district_id = d.district_id
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE LOWER(d.name) IN ('alappuzha', 'kottayam')
                      AND dc.camp_id IS NULL
                    ORDER BY d.name ASC, c.camp_id ASC;
                    """,
                    (disaster_id,),
                )
                rows = cur.fetchall()
                alap_camp = next((r for r in rows if r[2].lower() == "alappuzha"), None)
                kot_camp = next((r for r in rows if r[2].lower() == "kottayam"), None)
                if not alap_camp or not kot_camp:
                    self.skipTest("Need unused Alappuzha and Kottayam camps for district FVA fixture.")

                alap_cid, alap_did, _ = int(alap_camp[0]), int(alap_camp[1]), str(alap_camp[2])
                kot_cid, _kot_did, _ = int(kot_camp[0]), int(kot_camp[1]), str(kot_camp[2])

                for cid, occ in ((alap_cid, 120), (kot_cid, 150)):
                    cur.execute(
                        """
                        INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level)
                        VALUES (%s, %s, 'open', %s, 2);
                        """,
                        (disaster_id, cid, occ),
                    )

                for cid, qty in ((alap_cid, 42), (kot_cid, 99)):
                    cur.execute(
                        """
                        INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, created_at)
                        VALUES (%s, %s, %s, 'pending', FALSE, now())
                        RETURNING request_id;
                        """,
                        (disaster_id, cid, uid),
                    )
                    req_id = int(cur.fetchone()[0])
                    cur.execute(
                        """
                        INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status)
                        VALUES (%s, %s, %s, 0, 'approved');
                        """,
                        (req_id, fw01_id, qty),
                    )

            proxy = _RolledBackDay10ConnProxy(conn)
            with patch.object(dashboard_router, "get_conn", return_value=proxy):
                if qrf_usable():
                    get_blended_model(conn=proxy, disaster_id=disaster_id)

                client = TestClient(self.app)
                r_all = client.get("/dashboard?format=json")
                r_alap = client.get("/dashboard?district=alappuzha&format=json")
                r_alap_id = client.get(f"/dashboard?district={alap_did}&format=json")
                r_kot = client.get("/dashboard?district=Kottayam&format=json")
                r_none = client.get("/dashboard?district=NoSuchDistrictXYZ&format=json")

                for resp in (r_all, r_alap, r_alap_id, r_kot, r_none):
                    self.assertEqual(resp.status_code, 200, resp.text)

                j_all = r_all.json()
                j_alap = r_alap.json()
                j_alap_id = r_alap_id.json()
                j_kot = r_kot.json()
                j_none = r_none.json()

                def _fw01_actual(body):
                    return next(
                        int(it["actual_requested"])
                        for it in body["forecast_vs_actual"]["items"]
                        if it["item_code"] == "FW01"
                    )

                self.assertEqual(j_alap["forecast_vs_actual"]["totals"]["n_open_camps"], j_alap["kpis"]["open_camps"])
                self.assertEqual(j_kot["forecast_vs_actual"]["totals"]["n_open_camps"], j_kot["kpis"]["open_camps"])
                self.assertEqual(j_alap_id["forecast_vs_actual"]["totals"], j_alap["forecast_vs_actual"]["totals"])

                # Exact isolation of today's actual requested FW01 across districts
                self.assertLess(_fw01_actual(j_alap), _fw01_actual(j_all))
                self.assertLess(_fw01_actual(j_kot), _fw01_actual(j_all))
                self.assertGreaterEqual(_fw01_actual(j_alap), 42)
                self.assertGreaterEqual(_fw01_actual(j_kot), 99)
                self.assertGreaterEqual(_fw01_actual(j_all), _fw01_actual(j_alap) + _fw01_actual(j_kot))
                self.assertEqual(
                    int(j_all["forecast_vs_actual"]["totals"]["actual_requested"])
                    - int(j_alap["forecast_vs_actual"]["totals"]["actual_requested"])
                    - int(j_kot["forecast_vs_actual"]["totals"]["actual_requested"])
                    >= 0,
                    True,
                )
                self.assertEqual(j_none["forecast_vs_actual"]["totals"]["n_open_camps"], 0)
                self.assertEqual(j_none["forecast_vs_actual"]["totals"]["actual_requested"], 0)
                self.assertEqual(float(j_none["forecast_vs_actual"]["totals"]["forecast_median"]), 0.0)
        finally:
            conn.rollback()
            conn.close()


class TestDay18MultiDisasterScoping(unittest.TestCase):
    """
    Day 18 verification: switching active disasters via Member A's lifecycle routes
    strictly isolates /dashboard and /priority/latest & /priority/run across
    Disaster #1 and Disaster #2 (with and without ?district=, including shared shelters,
    empty priority runs, higher run_ids on another disaster, and QRF/Day 17 FVA).
    """

    def setUp(self):
        import main
        from routers import auth_router, priority_router

        self.original_bypass = config.DEV_BYPASS_LOGIN
        self.app = main.app
        self.auth_router = auth_router
        self.priority_router = priority_router

    def tearDown(self):
        config.DEV_BYPASS_LOGIN = self.original_bypass

    def test_day18_multi_disaster_switch_strict_isolation_and_empty_priority_state(self):
        import database
        from engines.forecast_engine import clear_model_cache, get_blended_model

        config.DEV_BYPASS_LOGIN = True
        clear_model_cache()
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                if str(cur.fetchone()[0]) == "relief_phase2":
                    self.skipTest("Safety guard: Day 18 multi-disaster test runs on scratch DB only.")

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' ORDER BY disaster_id DESC LIMIT 1;")
                d1_id = int(cur.fetchone()[0])

                # Pick 3 distinct camps:
                #   - shared_cid (Alappuzha, open in BOTH Disaster #1 and #2)
                #   - d1_only_cid (Kottayam, open ONLY in Disaster #1)
                #   - d2_only_cid (Ernakulam, open ONLY in Disaster #2)
                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM disaster_camps dc
                    JOIN camps c ON c.camp_id = dc.camp_id
                    JOIN districts d ON d.district_id = c.district_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open'
                      AND LOWER(d.name) = 'alappuzha'
                      AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC LIMIT 1;
                    """,
                    (d1_id,),
                )
                shared_row = cur.fetchone()
                if not shared_row:
                    cur.execute(
                        """
                        SELECT c.camp_id
                        FROM camps c
                        JOIN districts d ON d.district_id = c.district_id
                        WHERE LOWER(d.name) = 'alappuzha'
                          AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                        ORDER BY c.camp_id ASC LIMIT 1;
                        """
                    )
                    shared_row = cur.fetchone()
                shared_cid = int(shared_row[0])

                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    JOIN districts d ON d.district_id = c.district_id
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE LOWER(d.name) = 'kottayam'
                      AND dc.camp_id IS NULL
                      AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC LIMIT 1;
                    """,
                    (d1_id,),
                )
                d1_only_cid = int(cur.fetchone()[0])

                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    JOIN districts d ON d.district_id = c.district_id
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE LOWER(d.name) = 'ernakulam'
                      AND dc.camp_id IS NULL
                      AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL
                    ORDER BY c.camp_id ASC LIMIT 1;
                    """,
                    (d1_id,),
                )
                d2_only_cid = int(cur.fetchone()[0])

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])

                cur.execute("SELECT district_id FROM districts WHERE LOWER(name) = 'ernakulam' LIMIT 1;")
                ern_did = int(cur.fetchone()[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE AND item_code = 'FW01' LIMIT 1;")
                fw01_id = int(cur.fetchone()[0])
                cur.execute("SELECT item_id FROM items WHERE active = TRUE AND item_code = 'SH01' LIMIT 1;")
                sh01_id = int(cur.fetchone()[0])

                # Ensure shared_cid is open in D1 with occupancy=90 & >=3 camp_daily_updates (QRF active)
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, access_difficulty)
                    VALUES (%s, %s, 'open', 90, 3, 2)
                    ON CONFLICT (disaster_id, camp_id)
                    DO UPDATE SET status = 'open', occupancy = 90, damage_level = 3, access_difficulty = 2;
                    """,
                    (d1_id, shared_cid),
                )
                for offset_d in (2, 1, 0):
                    cur.execute(
                        """
                        INSERT INTO camp_daily_updates (disaster_id, camp_id, update_date, occupancy, damage_level, access_difficulty, updated_by)
                        VALUES (%s, %s, CURRENT_DATE - %s, 90, 3, 2, %s)
                        ON CONFLICT (disaster_id, camp_id, update_date)
                        DO UPDATE SET occupancy = 90, damage_level = 3, access_difficulty = 2;
                        """,
                        (d1_id, shared_cid, offset_d, uid),
                    )

                # Open d1_only_cid in D1 with occupancy=210, inactive_flagged=TRUE, anomaly+unlisted requests & donation
                cur.execute(
                    """
                    INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, inactive_flagged)
                    VALUES (%s, %s, 'open', 210, 4, TRUE);
                    """,
                    (d1_id, d1_only_cid),
                )
                cur.execute(
                    """
                    INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, is_anomaly, anomaly_reason, created_at)
                    VALUES (%s, %s, %s, 'pending', FALSE, TRUE, TRUE, 'D1 surge', now())
                    RETURNING request_id;
                    """,
                    (d1_id, d1_only_cid, uid),
                )
                d1_req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 75, 0, 'approved');",
                    (d1_req_id, fw01_id),
                )
                cur.execute(
                    "INSERT INTO unlisted_item_requests (disaster_id, camp_id, item_name, unit, qty, status, requested_by) VALUES (%s, %s, 'D1 Pump', 'unit', 2, 'pending', %s);",
                    (d1_id, d1_only_cid, uid),
                )
                cur.execute(
                    "INSERT INTO donations (disaster_id, donor_id, destination_type, status, assigned_camp_id) VALUES (%s, %s, 'camp', 'pledged', %s);",
                    (d1_id, uid, d1_only_cid),
                )

                cur.execute("SELECT COUNT(*) FROM disaster_camps WHERE disaster_id = %s AND status = 'open';", (d1_id,))
                d1_expected_open = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM disaster_camps dc
                    JOIN camps c ON c.camp_id = dc.camp_id
                    JOIN districts d ON d.district_id = c.district_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open' AND LOWER(d.name) = 'alappuzha';
                    """,
                    (d1_id,),
                )
                d1_alap_open = int(cur.fetchone()[0])

            proxy = _RolledBackDay10ConnProxy(conn)
            with (
                patch.object(database, "get_conn", return_value=proxy),
                patch.object(deps, "get_conn", return_value=proxy),
                patch.object(self.auth_router, "get_conn", return_value=proxy),
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(self.priority_router, "get_conn", return_value=proxy),
            ):
                if qrf_usable():
                    get_blended_model(conn=proxy, disaster_id=d1_id)

                client = TestClient(self.app)

                # Run priority on Disaster #1 so D1 has scores & run_id
                d1_prio = client.post("/priority/run", headers={"Accept": "application/json"})
                self.assertEqual(d1_prio.status_code, 200, d1_prio.text)
                d1_run_id = int(d1_prio.json()["run_id"])

                # Create Disaster #2 (closed initially), close #1, activate #2 using Member A's routes
                d2_create = client.post(
                    "/admin/disasters",
                    json={"name": "Day 18 Isolated Flood #2", "disaster_type": "flood", "status": "closed"},
                )
                self.assertEqual(d2_create.status_code, 201, d2_create.text)
                d2_id = int(d2_create.json()["disaster_id"])
                self.assertNotEqual(d2_id, d1_id)

                self.assertEqual(client.post(f"/admin/disasters/{d1_id}/close").status_code, 200)
                self.assertEqual(client.post(f"/admin/disasters/{d2_id}/activate").status_code, 200)

                # Step A: Fresh Disaster #2 with 0 priority runs and 0 camps/hubs -> clean empty states, NO D1 leaks
                d2_empty_dash = client.get("/dashboard?format=json")
                self.assertEqual(d2_empty_dash.status_code, 200)
                d2ej = d2_empty_dash.json()
                self.assertEqual(int(d2ej["disaster"]["disaster_id"]), d2_id)
                self.assertEqual(d2ej["kpis"]["open_camps"], 0)
                self.assertEqual(d2ej["kpis"]["active_hubs"], 0)
                self.assertEqual(d2ej["kpis"]["requests"]["total"], 0)
                self.assertEqual(d2ej["kpis"]["donations"]["total"], 0)
                self.assertEqual(d2ej["top_priorities"], [])
                self.assertEqual(d2ej["shortages_summary"]["open_lines"], 0)
                self.assertEqual(d2ej["hub_stock_summary"], [])
                self.assertEqual(d2ej["triage"], {"anomalies": 0, "inactive_camps": 0, "unlisted_requests": 0})
                self.assertEqual(d2ej["map_geojson"]["features"], [])
                self.assertEqual(d2ej["map_links_geojson"]["features"], [])
                self.assertEqual(d2ej["forecast_vs_actual"]["totals"]["n_open_camps"], 0)
                self.assertEqual(d2ej["forecast_vs_actual"]["totals"]["actual_requested"], 0)

                d2_empty_prio = client.get("/priority/latest?format=json")
                self.assertEqual(d2_empty_prio.status_code, 200)
                d2ep = d2_empty_prio.json()
                self.assertIsNone(d2ep["run"])
                self.assertFalse(d2ep["has_run"])
                self.assertEqual(d2ep["ranking"], [])
                self.assertEqual(d2ep["total_count"], 0)
                self.assertEqual(d2ep["empty_message"], "No priority ranking run has been calculated yet.")

                # HTML empty states on /dashboard and /priority/latest also render cleanly with 0 scores
                self.assertEqual(client.get("/dashboard", headers={"Accept": "text/html"}).status_code, 200)
                p_empty_html = client.get("/priority/latest", headers={"Accept": "text/html"})
                self.assertEqual(p_empty_html.status_code, 200)
                self.assertIn("No priority ranking run has been calculated yet.", p_empty_html.text)

                # Step B: Populate Disaster #2 with:
                #   - shared_cid open with DIFFERENT occupancy=35 and 0 camp_daily_updates (baseline_fallback!)
                #   - d2_only_cid open with occupancy=140
                #   - distinct Ernakulam office/hub with 77 stock units + SH01 request (qty=33)
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES ('Day18 D2 Hub Office', 'Depot', %s, 9.9816, 76.2999, TRUE) RETURNING office_id;",
                        (ern_did,),
                    )
                    d2_office_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                        (d2_id, d2_office_id),
                    )
                    d2_hub_id = int(cur.fetchone()[0])

                    cur.execute(
                        "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 77);",
                        (d2_hub_id, sh01_id),
                    )
                    cur.execute(
                        "INSERT INTO stock_batches (hub_id, item_id, qty_remaining, expiry_date) VALUES (%s, %s, 77, CURRENT_DATE + 1);",
                        (d2_hub_id, sh01_id),
                    )

                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, access_difficulty) VALUES (%s, %s, 'open', 35, 1, 1);",
                        (d2_id, shared_cid),
                    )
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level, inactive_flagged) VALUES (%s, %s, 'open', 140, 2, FALSE);",
                        (d2_id, d2_only_cid),
                    )
                    cur.execute(
                        "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s), (%s, %s, %s);",
                        (d2_id, shared_cid, d2_hub_id, d2_id, d2_only_cid, d2_hub_id),
                    )
                    cur.execute(
                        "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, created_at) VALUES (%s, %s, %s, 'pending', FALSE, now()) RETURNING request_id;",
                        (d2_id, shared_cid, uid),
                    )
                    d2_req_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 33, 0, 'approved');",
                        (d2_req_id, sh01_id),
                    )

                if qrf_usable():
                    get_blended_model(conn=proxy, disaster_id=d2_id)

                # Before running D2 priority: shared_cid & d2_only_cid map saw_score MUST still be None (never D1's score!)
                d2_pre_prio = client.get("/dashboard?format=json").json()
                for feat in d2_pre_prio["map_geojson"]["features"]:
                    if feat["properties"]["kind"] == "camp":
                        self.assertIsNone(feat["properties"]["saw_score"])

                # Run priority on Disaster #2 -> gets d2_run_id
                d2_prio_post = client.post("/priority/run", headers={"Accept": "application/json"})
                self.assertEqual(d2_prio_post.status_code, 200, d2_prio_post.text)
                d2_run_id = int(d2_prio_post.json()["run_id"])
                self.assertGreater(d2_run_id, d1_run_id)
                self.assertEqual(int(d2_prio_post.json()["disaster_id"]), d2_id)
                self.assertEqual(int(d2_prio_post.json()["camps_ranked"]), 2)

                # Step C: Create an EVEN HIGHER run_id on Disaster #1 (> d2_run_id) to prove newer run_ids on another disaster can't surface!
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO priority_runs (disaster_id, run_at, run_by, weights_json) VALUES (%s, now(), %s, '{}'::jsonb) RETURNING run_id;",
                        (d1_id, uid),
                    )
                    higher_d1_run_id = int(cur.fetchone()[0])
                    cur.execute(
                        "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 99.9, 1, '{}'::jsonb);",
                        (higher_d1_run_id, d1_only_cid),
                    )
                self.assertGreater(higher_d1_run_id, d2_run_id)

                # Verify Disaster #2 endpoints (all-district and ?district=Alappuzha / ?district=Ernakulam)
                d2_dash = client.get("/dashboard?format=json").json()
                self.assertEqual(int(d2_dash["disaster"]["disaster_id"]), d2_id)
                self.assertEqual(int(d2_dash["kpis"]["open_camps"]), 2)
                self.assertEqual(int(d2_dash["kpis"]["total_occupancy"]), 175)
                self.assertEqual(int(d2_dash["kpis"]["active_hubs"]), 1)
                self.assertEqual(int(d2_dash["kpis"]["requests"]["total"]), 1)
                self.assertEqual(d2_dash["triage"], {"anomalies": 0, "inactive_camps": 0, "unlisted_requests": 0})
                self.assertEqual(d2_dash["triage_alerts"]["anomalies"]["items"], [])
                self.assertEqual(int(d2_dash["shortages_summary"]["unmet_qty_total"]), 33)
                self.assertEqual([h["hub_id"] for h in d2_dash["hub_stock_summary"]], [d2_hub_id])
                self.assertEqual(int(d2_dash["hub_stock_summary"][0]["stock_units"]), 77)
                self.assertEqual(int(d2_dash["hub_stock_summary"][0]["batches_expiring_48h"]), 1)

                d2_top_camps = {tp["camp_id"] for tp in d2_dash["top_priorities"]}
                self.assertEqual(d2_top_camps, {shared_cid, d2_only_cid})
                self.assertNotIn(d1_only_cid, d2_top_camps)
                self.assertTrue(all(int(tp["run_id"]) == d2_run_id for tp in d2_dash["top_priorities"]))

                d2_map_camps = {
                    f["properties"]["camp_id"]: f["properties"]
                    for f in d2_dash["map_geojson"]["features"]
                    if f["properties"]["kind"] == "camp"
                }
                self.assertEqual(set(d2_map_camps.keys()), {shared_cid, d2_only_cid})
                self.assertEqual(int(d2_map_camps[shared_cid]["occupancy"]), 35)
                self.assertEqual(int(d2_map_camps[shared_cid]["assigned_hub_id"]), d2_hub_id)
                self.assertTrue(
                    all(
                        lp["properties"]["hub_id"] == d2_hub_id
                        and lp["properties"]["camp_id"] in {shared_cid, d2_only_cid}
                        for lp in d2_dash["map_links_geojson"]["features"]
                    )
                )

                d2_prio_get = client.get("/priority/latest?format=json").json()
                self.assertEqual(int(d2_prio_get["run"]["disaster_id"]), d2_id)
                self.assertEqual(int(d2_prio_get["run"]["run_id"]), d2_run_id)
                self.assertEqual({r["camp_id"] for r in d2_prio_get["ranking"]}, {shared_cid, d2_only_cid})

                # District filter on D2 (?district=Alappuzha -> only shared_cid occ=35 & D2 actuals, 0 QRF since 0 updates in D2)
                d2_alap_dash = client.get("/dashboard?district=Alappuzha&format=json").json()
                self.assertEqual(int(d2_alap_dash["kpis"]["open_camps"]), 1)
                self.assertEqual(int(d2_alap_dash["kpis"]["total_occupancy"]), 35)
                self.assertEqual(int(d2_alap_dash["forecast_vs_actual"]["totals"]["n_open_camps"]), 1)
                self.assertEqual(int(d2_alap_dash["forecast_vs_actual"]["totals"]["actual_requested"]), 33)
                # Shared camp has 0 updates in Disaster #2 -> uses Sphere baseline (not D1's QRF!)
                self.assertEqual(d2_alap_dash["forecast_vs_actual"]["items"][0]["camps_by_source"], {"qrf": 0, "baseline_fallback": 1})

                d2_alap_prio = client.get("/priority/latest?district=Alappuzha&format=json").json()
                self.assertEqual([r["camp_id"] for r in d2_alap_prio["ranking"]], [shared_cid])
                self.assertEqual(int(d2_alap_prio["ranking"][0]["occupancy"]), 35)

                # Step D: Switch BACK to Disaster #1 -> Disaster #2 records vanish completely, shared_cid shows D1 occ=90 + QRF!
                self.assertEqual(client.post(f"/admin/disasters/{d2_id}/close").status_code, 200)
                self.assertEqual(client.post(f"/admin/disasters/{d1_id}/activate").status_code, 200)

                d1_dash = client.get("/dashboard?format=json").json()
                self.assertEqual(int(d1_dash["disaster"]["disaster_id"]), d1_id)
                self.assertEqual(int(d1_dash["kpis"]["open_camps"]), d1_expected_open)
                self.assertGreaterEqual(int(d1_dash["triage"]["anomalies"]), 1)
                self.assertGreaterEqual(int(d1_dash["triage"]["unlisted_requests"]), 1)
                d1_map_camps = {
                    f["properties"]["camp_id"]: f["properties"]
                    for f in d1_dash["map_geojson"]["features"]
                    if f["properties"]["kind"] == "camp"
                }
                self.assertIn(shared_cid, d1_map_camps)
                self.assertIn(d1_only_cid, d1_map_camps)
                self.assertNotIn(d2_only_cid, d1_map_camps)
                self.assertEqual(int(d1_map_camps[shared_cid]["occupancy"]), 90)
                self.assertNotIn(d2_hub_id, [h["hub_id"] for h in d1_dash["hub_stock_summary"]])

                d1_alap_dash = client.get("/dashboard?district=Alappuzha&format=json").json()
                self.assertEqual(int(d1_alap_dash["kpis"]["open_camps"]), d1_alap_open)
                self.assertEqual(int(d1_alap_dash["forecast_vs_actual"]["totals"]["n_open_camps"]), d1_alap_open)
                # Shared camp has 3 updates in D1 -> QRF count >= 1 when QRF is usable
                if qrf_usable():
                    self.assertGreaterEqual(
                        int(d1_alap_dash["forecast_vs_actual"]["items"][0]["camps_by_source"]["qrf"]),
                        1,
                    )

                d1_prio_get = client.get("/priority/latest?format=json").json()
                self.assertEqual(int(d1_prio_get["run"]["disaster_id"]), d1_id)
                self.assertEqual(int(d1_prio_get["run"]["run_id"]), higher_d1_run_id)
                self.assertNotIn(d2_only_cid, {r["camp_id"] for r in d1_prio_get["ranking"]})
        finally:
            conn.rollback()
            conn.close()
            clear_model_cache()

    def test_day18_priority_latest_has_escalation_ignores_drafts(self):
        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database();")
                if str(cur.fetchone()[0]) == "relief_phase2":
                    self.skipTest("Safety guard: draft escalation test runs on scratch DB only.")

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' ORDER BY disaster_id DESC LIMIT 1;")
                disaster_id = int(cur.fetchone()[0])

                cur.execute(
                    """
                    SELECT c.camp_id
                    FROM camps c
                    LEFT JOIN disaster_camps dc ON dc.camp_id = c.camp_id AND dc.disaster_id = %s
                    WHERE dc.camp_id IS NULL
                    ORDER BY c.camp_id ASC LIMIT 2;
                    """,
                    (disaster_id,),
                )
                draft_cid, non_draft_cid = [int(r[0]) for r in cur.fetchall()]

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])

                for cid in (draft_cid, non_draft_cid):
                    cur.execute(
                        "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy, damage_level) VALUES (%s, %s, 'open', 50, 2);",
                        (disaster_id, cid),
                    )

                # Draft escalated request on draft_cid -> must NOT set has_escalation=True
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', TRUE, TRUE, now());",
                    (disaster_id, draft_cid, uid),
                )
                # Confirmed (non-draft) escalated request on non_draft_cid -> MUST set has_escalation=True
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, created_at) VALUES (%s, %s, %s, 'pending', FALSE, TRUE, now());",
                    (disaster_id, non_draft_cid, uid),
                )

            proxy = _RolledBackDay10ConnProxy(conn)
            with patch.object(self.priority_router, "get_conn", return_value=proxy):
                client = TestClient(self.app)
                post_resp = client.post("/priority/run", headers={"Accept": "application/json"})
                self.assertEqual(post_resp.status_code, 200, post_resp.text)
                post_by_camp = {int(r["camp_id"]): float(r["breakdown"]["escalation"]) > 0.0 for r in post_resp.json()["rankings"]}
                self.assertFalse(post_by_camp[draft_cid])
                self.assertTrue(post_by_camp[non_draft_cid])

                latest_resp = client.get("/priority/latest?format=json&per_page=50")
                self.assertEqual(latest_resp.status_code, 200, latest_resp.text)
                latest_by_camp = {int(r["camp_id"]): bool(r["has_escalation"]) for r in latest_resp.json()["ranking"]}
                self.assertFalse(latest_by_camp[draft_cid])
                self.assertTrue(latest_by_camp[non_draft_cid])
        finally:
            conn.rollback()
            conn.close()


class TestDay20DashboardActionsAndApprovalsBadge(unittest.TestCase):
    """Day 20: disaster-wide approvals_pending badge and admin dashboard action triggers."""

    def setUp(self):
        clear_model_cache()
        self.original_bypass = config.DEV_BYPASS_LOGIN
        from main import app as main_app

        self._main_app = main_app
        self._orig_overrides = dict(main_app.dependency_overrides)

    def tearDown(self):
        from engines.forecast_engine import wait_for_forecast_metrics

        wait_for_forecast_metrics(timeout=15.0)
        config.DEV_BYPASS_LOGIN = self.original_bypass
        self._main_app.dependency_overrides.clear()
        self._main_app.dependency_overrides.update(self._orig_overrides)
        clear_model_cache()

    @staticmethod
    def _guard_scratch_db(cur, test_case):
        cur.execute("SELECT current_database();")
        db_name = str(cur.fetchone()[0])
        if db_name != "relief_demo_scratch":
            test_case.skipTest(f"Safety guard: expected relief_demo_scratch, got {db_name}")
        return db_name

    def test_approvals_pending_matches_admin_approvals_and_ignores_district_filter(self):
        from routers import approvals_router

        config.DEV_BYPASS_LOGIN = True
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute(
                    "SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                )
                disaster_id = int(cur.fetchone()[0])

                # Ensure active disaster is 1 or align admin override to match active disaster in approvals_router
                cur.execute(
                    """
                    SELECT c.camp_id, d.name
                    FROM camps c
                    JOIN districts d ON d.district_id = c.district_id
                    ORDER BY c.camp_id ASC
                    LIMIT 2;
                    """
                )
                camp_rows = cur.fetchall()
                camp_1, dist_1 = int(camp_rows[0][0]), str(camp_rows[0][1])

                cur.execute("SELECT camp_id, d.name FROM camps c JOIN districts d ON d.district_id = c.district_id WHERE d.name <> %s ORDER BY c.camp_id ASC LIMIT 1;", (dist_1,))
                other_row = cur.fetchone()
                camp_2 = int(other_row[0]) if other_row else camp_1

                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])
                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id ASC LIMIT 1;")
                item_id = int(cur.fetchone()[0])

                # Read baseline counts inside tx before inserting controlled fixtures
                proxy = _RolledBackDay10ConnProxy(conn)
                with (
                    patch.object(dashboard_router, "get_conn", return_value=proxy),
                    patch.object(approvals_router, "get_conn", return_value=proxy),
                ):
                    client = TestClient(self._main_app)
                    base_ap = client.get("/admin/approvals?format=json").json()["counts"]

                # 1) Pending restricted item (and 1 cancelled that must be excluded)
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_1, uid),
                )
                req_pending = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 10, 'pending_approval');",
                    (req_pending, item_id),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'cancelled', FALSE) RETURNING request_id;",
                    (disaster_id, camp_1, uid),
                )
                req_cancelled = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 10, 'pending_approval');",
                    (req_cancelled, item_id),
                )

                # 2) Pending emergency overrides: 1 pending + 1 partially_allocated in different district; 1 approved excluded; 1 fulfilled excluded
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, emergency_override_approved) VALUES (%s, %s, %s, 'pending', FALSE, TRUE, FALSE);",
                    (disaster_id, camp_1, uid),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, emergency_override_approved) VALUES (%s, %s, %s, 'partially_allocated', FALSE, TRUE, FALSE);",
                    (disaster_id, camp_2, uid),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, emergency_override_approved) VALUES (%s, %s, %s, 'pending', FALSE, TRUE, TRUE);",
                    (disaster_id, camp_1, uid),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft, escalated, emergency_override_approved) VALUES (%s, %s, %s, 'fulfilled', FALSE, TRUE, FALSE);",
                    (disaster_id, camp_1, uid),
                )

                # 3) Pending unlisted request (and 1 approved excluded)
                cur.execute(
                    "INSERT INTO unlisted_item_requests (disaster_id, camp_id, item_name, unit, qty, reason, requested_by, status) VALUES (%s, %s, 'DAY20_Unlisted_A', 'box', 5, 'test', %s, 'pending');",
                    (disaster_id, camp_2, uid),
                )
                cur.execute(
                    "INSERT INTO unlisted_item_requests (disaster_id, camp_id, item_name, unit, qty, reason, requested_by, status) VALUES (%s, %s, 'DAY20_Unlisted_B', 'box', 5, 'test', %s, 'approved');",
                    (disaster_id, camp_1, uid),
                )

            captured_ctx = {}
            orig_tmpl = dashboard_router.templates.TemplateResponse

            def _capture_tmpl(*args, **kwargs):
                ctx = kwargs.get("context") or (args[2] if len(args) > 2 else {})
                captured_ctx.update(ctx)
                return orig_tmpl(*args, **kwargs)

            with (
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(approvals_router, "get_conn", return_value=proxy),
                patch.object(dashboard_router.templates, "TemplateResponse", side_effect=_capture_tmpl),
            ):
                client = TestClient(self._main_app)
                ap_resp = client.get("/admin/approvals?format=json")
                self.assertEqual(ap_resp.status_code, 200, ap_resp.text)
                ap_counts = ap_resp.json()["counts"]

                expected_badge = {
                    "items": int(ap_counts["items"]),
                    "overrides": int(ap_counts["overrides"]),
                    "unlisted": int(ap_counts["unlisted"]),
                    "total": int(ap_counts["items"]) + int(ap_counts["overrides"]) + int(ap_counts["unlisted"]),
                }
                self.assertEqual(expected_badge["items"], int(base_ap["items"]) + 1)
                self.assertEqual(expected_badge["overrides"], int(base_ap["overrides"]) + 2)
                self.assertEqual(expected_badge["unlisted"], int(base_ap["unlisted"]) + 1)

                dash_json = client.get("/dashboard?format=json")
                self.assertEqual(dash_json.status_code, 200, dash_json.text)
                self.assertEqual(dash_json.json()["approvals_pending"], expected_badge)

                # District filter must NOT shrink disaster-wide approvals_pending
                dash_dist = client.get(f"/dashboard?district={dist_1}&format=json")
                self.assertEqual(dash_dist.status_code, 200, dash_dist.text)
                self.assertEqual(dash_dist.json()["approvals_pending"], expected_badge)

                # Template context receives identical approvals_pending
                dash_html = client.get("/dashboard", headers={"Accept": "text/html"})
                self.assertEqual(dash_html.status_code, 200)
                self.assertEqual(captured_ctx.get("approvals_pending"), expected_badge)
        finally:
            conn.rollback()
            conn.close()

    def test_approvals_pending_empty_no_disaster_and_failed_count_degrades_gracefully(self):
        config.DEV_BYPASS_LOGIN = True
        app = FastAPI()
        app.include_router(dashboard_router.router)

        empty_unit = TestDashboardRouterAndGeoJSON()
        empty_fva = {
            "disaster_id": 2,
            "target_date": date.today().isoformat(),
            "items": [],
            "totals": {"forecast_low": 0.0, "forecast_median": 0.0, "forecast_high": 0.0, "actual_requested": 0, "n_open_camps": 0},
            "model": {"is_synthetic_trained": False, "training_rows": {"synthetic": 0, "real": 0}, "has_real_data": False},
        }
        zero_badge = {"items": 0, "overrides": 0, "unlisted": 0, "total": 0}

        # No active disaster -> zeros
        with (
            patch.object(dashboard_router, "get_conn", side_effect=lambda: empty_unit._make_empty_disaster_conn(with_disaster=False)),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=empty_fva),
        ):
            r_none = TestClient(app).get("/dashboard?format=json")
        self.assertEqual(r_none.status_code, 200)
        self.assertEqual(r_none.json()["approvals_pending"], zero_badge)

        # Active disaster with empty tables -> zeros
        with (
            patch.object(dashboard_router, "get_conn", side_effect=lambda: empty_unit._make_empty_disaster_conn(with_disaster=True)),
            patch.object(dashboard_router, "get_forecast_vs_actual", return_value=empty_fva),
        ):
            r_empty = TestClient(app).get("/dashboard?format=json")
        self.assertEqual(r_empty.status_code, 200)
        self.assertEqual(r_empty.json()["approvals_pending"], zero_badge)

        # Failed count query must NOT break /dashboard (savepoint rollback degrades failed count to 0)
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)
                cur.execute("SELECT disaster_id FROM disasters ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;")
                disaster_id = int(cur.fetchone()[0])
                cur.execute("SELECT camp_id FROM camps ORDER BY camp_id ASC LIMIT 1;")
                cid = int(cur.fetchone()[0])
                cur.execute("SELECT user_id FROM users WHERE active = TRUE ORDER BY user_id ASC LIMIT 1;")
                uid = int(cur.fetchone()[0])
                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id ASC LIMIT 1;")
                item_id = int(cur.fetchone()[0])

                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, cid, uid),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, approval_status) VALUES (%s, %s, 5, 'pending_approval');",
                    (req_id, item_id),
                )

            real_cur_fn = conn.cursor

            class _FailOverrideCountCursor:
                def __init__(self, inner):
                    self._inner = inner

                def __enter__(self):
                    self._inner.__enter__()
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return self._inner.__exit__(exc_type, exc, tb)

                def execute(self, sql, params=None):
                    if "emergency_override_approved = FALSE" in sql:
                        raise RuntimeError("Simulated overrides count SQL failure")
                    return self._inner.execute(sql, params)

                def fetchall(self):
                    return self._inner.fetchall()

                def fetchone(self):
                    return self._inner.fetchone()

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            class _FailOverrideProxy(_RolledBackDay10ConnProxy):
                def cursor(self, *args, **kwargs):
                    return _FailOverrideCountCursor(real_cur_fn(*args, **kwargs))

            with patch.object(dashboard_router, "get_conn", return_value=_FailOverrideProxy(conn)):
                r_fail = TestClient(self._main_app).get("/dashboard?format=json")
            self.assertEqual(r_fail.status_code, 200, r_fail.text)
            ap = r_fail.json()["approvals_pending"]
            self.assertGreaterEqual(ap["items"], 1)
            self.assertEqual(ap["overrides"], 0)
            self.assertEqual(ap["total"], ap["items"] + ap["overrides"] + ap["unlisted"])
        finally:
            conn.rollback()
            conn.close()

    def test_admin_triggers_and_non_admin_403_rbac(self):
        from routers import approvals_router, automation_router, hubs_router, priority_router

        config.DEV_BYPASS_LOGIN = False
        users_by_id = {
            1: {"user_id": 1, "username": "admin1", "full_name": "Admin", "role": "admin", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
            2: {"user_id": 2, "username": "officer1", "full_name": "Officer", "role": "camp_officer", "disaster_id": 1, "camp_id": 1, "hub_id": None, "district": "Alappuzha"},
            3: {"user_id": 3, "username": "hub1", "full_name": "Hub Coord", "role": "hub_coordinator", "disaster_id": 1, "camp_id": None, "hub_id": 1, "district": "Alappuzha"},
            4: {"user_id": 4, "username": "donor1", "full_name": "Donor", "role": "donor", "disaster_id": 1, "camp_id": None, "hub_id": None, "district": "Alappuzha"},
        }

        conn = get_conn()
        try:
            with conn.cursor() as cur:
                self._guard_scratch_db(cur, self)

            proxy = _RolledBackDay10ConnProxy(conn)
            with (
                patch.object(deps, "_resolve_user_from_db", side_effect=lambda uid: users_by_id.get(uid)),
                patch.object(dashboard_router, "get_conn", return_value=proxy),
                patch.object(approvals_router, "get_conn", return_value=proxy),
                patch.object(priority_router, "get_conn", return_value=proxy),
                patch.object(hubs_router, "get_conn", return_value=proxy),
                patch.object(
                    hubs_router,
                    "suggest_transfers",
                    return_value=[{"transfer_id": 901, "status": "suggested", "qty": 10}],
                ) as spy_suggest,
                patch.object(
                    automation_router,
                    "run_daily_draft_job",
                    return_value={"run_date": date.today().isoformat(), "drafts_created": 1, "errors": []},
                ) as spy_draft_job,
            ):
                client = TestClient(self._main_app)

                # Unauthenticated -> 401
                for method, path in (
                    ("GET", "/dashboard?format=json"),
                    ("POST", "/transfers/suggest"),
                    ("POST", "/priority/run"),
                    ("POST", "/automation/run-now"),
                    ("GET", "/admin/approvals?format=json"),
                ):
                    r_unauth = client.request(method, path)
                    self.assertEqual(r_unauth.status_code, 401, f"{method} {path} returned {r_unauth.status_code}")

                # Non-admin (camp_officer, hub_coordinator, donor) -> 403 on all triggers + dashboard
                for uid in (2, 3, 4):
                    tok = serializer.dumps(make_session_payload(users_by_id[uid]))
                    client.cookies.set("session_user", tok)
                    for method, path in (
                        ("GET", "/dashboard?format=json"),
                        ("POST", "/transfers/suggest"),
                        ("POST", "/priority/run"),
                        ("POST", "/automation/run-now"),
                        ("GET", "/admin/approvals?format=json"),
                    ):
                        r_forbid = client.request(method, path)
                        self.assertEqual(
                            r_forbid.status_code,
                            403,
                            f"uid={uid} {method} {path} expected 403, got {r_forbid.status_code}",
                        )
                self.assertEqual(spy_suggest.call_count, 0)
                self.assertEqual(spy_draft_job.call_count, 0)

                # Admin -> all triggers work cleanly without committing DB writes
                adm_tok = serializer.dumps(make_session_payload(users_by_id[1]))
                client.cookies.set("session_user", adm_tok)

                r_sug = client.post("/transfers/suggest")
                self.assertEqual(r_sug.status_code, 200, r_sug.text)
                self.assertEqual(r_sug.json(), [{"transfer_id": 901, "status": "suggested", "qty": 10}])
                self.assertEqual(spy_suggest.call_count, 1)

                # POST /priority/run: Accept text/html -> 303 to /priority/latest
                r_prio_html = client.post(
                    "/priority/run",
                    headers={"Accept": "text/html,application/xhtml+xml"},
                    follow_redirects=False,
                )
                self.assertEqual(r_prio_html.status_code, 303, r_prio_html.text)
                self.assertEqual(r_prio_html.headers.get("location"), "/priority/latest")

                # POST /priority/run: JSON otherwise (explicit Accept application/json and default)
                r_prio_json = client.post(
                    "/priority/run",
                    headers={"Accept": "application/json"},
                )
                self.assertEqual(r_prio_json.status_code, 200, r_prio_json.text)
                self.assertEqual(r_prio_json.json()["status"], "ok")
                self.assertIn("run_id", r_prio_json.json())

                r_prio_default = client.post("/priority/run")
                self.assertEqual(r_prio_default.status_code, 200, r_prio_default.text)
                self.assertEqual(r_prio_default.json()["status"], "ok")

                # POST /automation/run-now
                r_auto = client.post("/automation/run-now", headers={"Accept": "application/json"})
                self.assertEqual(r_auto.status_code, 200, r_auto.text)
                self.assertEqual(r_auto.json()["drafts_created"], 1)
                self.assertEqual(spy_draft_job.call_count, 1)

                # GET /admin/approvals (JSON and HTML)
                r_ap_json = client.get("/admin/approvals?format=json")
                self.assertEqual(r_ap_json.status_code, 200, r_ap_json.text)
                self.assertIn("counts", r_ap_json.json())
                self.assertIn("rows", r_ap_json.json())

                r_ap_html = client.get("/admin/approvals", headers={"Accept": "text/html"})
                self.assertEqual(r_ap_html.status_code, 200)
                self.assertIn("text/html", r_ap_html.headers.get("content-type", ""))
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
