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
import math
import os
import sys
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


if __name__ == "__main__":
    unittest.main()
