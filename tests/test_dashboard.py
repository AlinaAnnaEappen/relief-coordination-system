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
        self.assertLess(elapsed_ms, 1000.0, f"1000-camp forecast_vs_actual took {elapsed_ms:.2f} ms")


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


if __name__ == "__main__":
    unittest.main()
