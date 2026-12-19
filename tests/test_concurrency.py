r"""
test_concurrency.py (Owner: Member D)
====================================
Opt-in PostgreSQL concurrency test for ``run_allocation`` (skipped unless ``RUN_CONCURRENCY_TESTS=1``).

Emergency one-line SQL cleanup (FK order, no TRUNCATE) for leftover ``CONC_`` rows:
DELETE FROM stock_movements WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocations WHERE run_id IN (SELECT ar.run_id FROM allocation_runs ar JOIN disasters d ON ar.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocation_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_scores WHERE run_id IN (SELECT pr.run_id FROM priority_runs pr JOIN disasters d ON pr.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT ht.transfer_id FROM hub_transfers ht JOIN disasters d ON ht.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfers WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM request_items WHERE request_id IN (SELECT r.request_id FROM requests r JOIN disasters d ON r.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR request_id IN (SELECT r.request_id FROM requests r JOIN camps c ON r.camp_id = c.camp_id WHERE c.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM requests WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock_batches WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_blocks WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_assignments WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_camps WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_hubs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR office_id IN (SELECT office_id FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\';
"""

import os
import sys
import threading
import unittest
import uuid

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn
from engines.allocation_engine import run_allocation


def _db_available() -> bool:
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT to_regclass('public.disasters'), to_regclass('public.allocations'), to_regclass('public.stock_batches');"
                )
                row = cur.fetchone()
                return bool(row and row[0] is not None and row[1] is not None and row[2] is not None)
        finally:
            conn.close()
    except Exception:
        return False


class TestAllocationConcurrencyPostgres(unittest.TestCase):
    """Multi-connection concurrency verification for run_allocation()."""

    @unittest.skipUnless(
        os.environ.get("RUN_CONCURRENCY_TESTS") == "1",
        "Opt-in concurrency test; set RUN_CONCURRENCY_TESTS=1 to run",
    )
    @unittest.skipUnless(_db_available(), "PostgreSQL not reachable or Phase 2 schema missing")
    def test_concurrent_run_allocation_conserves_stock_and_batches(self):
        r"""
        Emergency one-line cleanup SQL (FK order, no TRUNCATE):
        DELETE FROM stock_movements WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocations WHERE run_id IN (SELECT ar.run_id FROM allocation_runs ar JOIN disasters d ON ar.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocation_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_scores WHERE run_id IN (SELECT pr.run_id FROM priority_runs pr JOIN disasters d ON pr.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT ht.transfer_id FROM hub_transfers ht JOIN disasters d ON ht.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfers WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM request_items WHERE request_id IN (SELECT r.request_id FROM requests r JOIN disasters d ON r.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR request_id IN (SELECT r.request_id FROM requests r JOIN camps c ON r.camp_id = c.camp_id WHERE c.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM requests WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock_batches WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_blocks WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_assignments WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_camps WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_hubs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR office_id IN (SELECT office_id FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\';
        """
        setup_conn = get_conn()
        tag = f"CONC_{uuid.uuid4().hex[:8]}"
        orig_active_disaster_id = None
        disaster_id = None
        office_ids = []
        hub_ids = []
        camp_ids = []
        needs_teardown = False

        try:
            with setup_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM disasters WHERE name LIKE 'CONC\\_%' ESCAPE '\\')
                      + (SELECT COUNT(*) FROM camps WHERE name LIKE 'CONC\\_%' ESCAPE '\\')
                      + (SELECT COUNT(*) FROM offices WHERE name LIKE 'CONC\\_%' ESCAPE '\\');
                    """
                )
                leftover_count = int(cur.fetchone()[0])
                if leftover_count > 0:
                    self.skipTest("Leftover CONC_ rows found; run the emergency cleanup query first.")

                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded; reference data required for concurrency test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded; reference data required for concurrency test")
                item_id = int(item_row[0])

                cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
                user_row = cur.fetchone()
                if not user_row:
                    self.skipTest("No users seeded; reference data required for concurrency test")
                user_id = int(user_row[0])

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' LIMIT 1;")
                active_row = cur.fetchone()
                orig_active_disaster_id = int(active_row[0]) if active_row else None
                if orig_active_disaster_id is not None:
                    cur.execute(
                        "UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;",
                        (orig_active_disaster_id,),
                    )
                    needs_teardown = True

                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
                    (f"{tag}_disaster",),
                )
                disaster_id = int(cur.fetchone()[0])
                needs_teardown = True

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
                    (f"{tag}_office_a", district_id),
                )
                office_a = int(cur.fetchone()[0])
                office_ids.append(office_a)

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_a),
                )
                hub_a = int(cur.fetchone()[0])
                hub_ids.append(hub_a)

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.500000, 76.340000, 200) RETURNING camp_id;",
                    (f"{tag}_camp_1", district_id),
                )
                camp_id = int(cur.fetchone()[0])
                camp_ids.append(camp_id)

                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_a),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, user_id),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 30, 0, 'approved');",
                    (req_id, item_id),
                )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (disaster_id, user_id),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 80.00, 1, '{}'::jsonb);",
                    (p_run_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 30);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 30, CURRENT_DATE + 30);",
                    (hub_a, item_id),
                )
            setup_conn.commit()

            barrier = threading.Barrier(2)
            outcomes = []
            outcomes_lock = threading.Lock()

            def _worker():
                worker_conn = get_conn()
                try:
                    barrier.wait(timeout=10)
                    summary = run_allocation(
                        worker_conn,
                        priority_run_id=p_run_id,
                        user_id=user_id,
                        disaster_id=disaster_id,
                    )
                    outcome = ("ok", int(summary["allocations_count"]))
                except ValueError as exc:
                    outcome = ("value_error", str(exc))
                except Exception as exc:
                    outcome = ("unexpected", repr(exc))
                finally:
                    worker_conn.close()
                with outcomes_lock:
                    outcomes.append(outcome)

            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join(timeout=20)
            t2.join(timeout=20)

            self.assertFalse(t1.is_alive())
            self.assertFalse(t2.is_alive())
            self.assertEqual(len(outcomes), 2)
            self.assertEqual([o for o in outcomes if o[0] == "unexpected"], [])
            self.assertGreaterEqual(sum(1 for o in outcomes if o[0] == "ok"), 1)

            setup_conn.rollback()
            with setup_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(a.qty), 0)
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s;
                    """,
                    (disaster_id,),
                )
                total_allocated = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
                    (hub_a, item_id),
                )
                stock_remaining = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT COALESCE(SUM(qty_remaining), 0), MIN(qty_remaining) FROM stock_batches WHERE hub_id = %s AND item_id = %s;",
                    (hub_a, item_id),
                )
                batch_sum, batch_min = cur.fetchone()

            self.assertEqual(total_allocated + stock_remaining, 30)
            self.assertLessEqual(total_allocated, 30)
            self.assertGreaterEqual(stock_remaining, 0)
            self.assertGreaterEqual(int(batch_min), 0)
            self.assertGreaterEqual(int(batch_sum), 0)
        finally:
            try:
                setup_conn.rollback()
                if needs_teardown:
                    delete_counts = {}
                    with setup_conn.cursor() as cur:
                        if hub_ids:
                            cur.execute("DELETE FROM stock_movements WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock_movements"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute(
                                "DELETE FROM allocations WHERE run_id IN (SELECT run_id FROM allocation_runs WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["allocations"] = cur.rowcount
                            cur.execute("DELETE FROM allocation_runs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["allocation_runs"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM priority_scores WHERE run_id IN (SELECT run_id FROM priority_runs WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["priority_scores"] = cur.rowcount
                            cur.execute("DELETE FROM priority_runs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["priority_runs"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT transfer_id FROM hub_transfers WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["hub_transfer_batches"] = cur.rowcount
                            cur.execute("DELETE FROM hub_transfers WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["hub_transfers"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM request_items WHERE request_id IN (SELECT request_id FROM requests WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["request_items"] = cur.rowcount
                            cur.execute("DELETE FROM requests WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["requests"] = cur.rowcount
                        if hub_ids:
                            cur.execute("DELETE FROM stock_batches WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock_batches"] = cur.rowcount
                            cur.execute("DELETE FROM stock WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute("DELETE FROM camp_hub_blocks WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["camp_hub_blocks"] = cur.rowcount
                            cur.execute("DELETE FROM camp_hub_assignments WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["camp_hub_assignments"] = cur.rowcount
                            cur.execute("DELETE FROM disaster_camps WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disaster_camps"] = cur.rowcount
                            cur.execute("DELETE FROM disaster_hubs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disaster_hubs"] = cur.rowcount
                        if camp_ids:
                            cur.execute("DELETE FROM camps WHERE camp_id = ANY(%s);", (camp_ids,))
                            delete_counts["camps"] = cur.rowcount
                        if office_ids:
                            cur.execute("DELETE FROM offices WHERE office_id = ANY(%s);", (office_ids,))
                            delete_counts["offices"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute("DELETE FROM disasters WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disasters"] = cur.rowcount
                        if orig_active_disaster_id is not None:
                            cur.execute(
                                "UPDATE disasters SET status = 'active' WHERE disaster_id = %s;",
                                (orig_active_disaster_id,),
                            )
                    setup_conn.commit()
                    print(f"[CONCURRENCY TEARDOWN] delete_counts={delete_counts}")
                    if disaster_id is not None and delete_counts.get("disasters") != 1:
                        print(
                            f"TEARDOWN WARNING: expected disasters delete count == 1 for disaster_id={disaster_id}, "
                            f"got {delete_counts.get('disasters')}"
                        )
            finally:
                setup_conn.close()

    @unittest.skipUnless(
        os.environ.get("RUN_CONCURRENCY_TESTS") == "1",
        "Opt-in concurrency test; set RUN_CONCURRENCY_TESTS=1 to run",
    )
    @unittest.skipUnless(_db_available(), "PostgreSQL not reachable or Phase 2 schema missing")
    def test_concurrent_run_allocation_surplus_conserves_stock_and_movements(self):
        r"""
        Emergency one-line cleanup SQL (FK order, no TRUNCATE):
        DELETE FROM stock_movements WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocations WHERE run_id IN (SELECT ar.run_id FROM allocation_runs ar JOIN disasters d ON ar.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM allocation_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_scores WHERE run_id IN (SELECT pr.run_id FROM priority_runs pr JOIN disasters d ON pr.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM priority_runs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT ht.transfer_id FROM hub_transfers ht JOIN disasters d ON ht.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM hub_transfers WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM request_items WHERE request_id IN (SELECT r.request_id FROM requests r JOIN disasters d ON r.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR request_id IN (SELECT r.request_id FROM requests r JOIN camps c ON r.camp_id = c.camp_id WHERE c.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM requests WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR camp_id IN (SELECT camp_id FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock_batches WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM stock WHERE hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN disasters d ON dh.disaster_id = d.disaster_id WHERE d.name LIKE 'CONC\_%' ESCAPE '\') OR hub_id IN (SELECT dh.hub_id FROM disaster_hubs dh JOIN offices o ON dh.office_id = o.office_id WHERE o.name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_blocks WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camp_hub_assignments WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_camps WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM disaster_hubs WHERE disaster_id IN (SELECT disaster_id FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\') OR office_id IN (SELECT office_id FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'); DELETE FROM camps WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM offices WHERE name LIKE 'CONC\_%' ESCAPE '\'; DELETE FROM disasters WHERE name LIKE 'CONC\_%' ESCAPE '\';
        """
        setup_conn = get_conn()
        tag = f"CONC_{uuid.uuid4().hex[:8]}"
        orig_active_disaster_id = None
        disaster_id = None
        office_ids = []
        hub_ids = []
        camp_ids = []
        needs_teardown = False

        try:
            with setup_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM disasters WHERE name LIKE 'CONC\\_%' ESCAPE '\\')
                      + (SELECT COUNT(*) FROM camps WHERE name LIKE 'CONC\\_%' ESCAPE '\\')
                      + (SELECT COUNT(*) FROM offices WHERE name LIKE 'CONC\\_%' ESCAPE '\\');
                    """
                )
                leftover_count = int(cur.fetchone()[0])
                if leftover_count > 0:
                    self.skipTest("Leftover CONC_ rows found; run the emergency cleanup query first.")

                cur.execute("SELECT district_id FROM districts ORDER BY district_id LIMIT 1;")
                dist_row = cur.fetchone()
                if not dist_row:
                    self.skipTest("No districts seeded; reference data required for concurrency test")
                district_id = int(dist_row[0])

                cur.execute("SELECT item_id FROM items WHERE active = TRUE ORDER BY item_id LIMIT 1;")
                item_row = cur.fetchone()
                if not item_row:
                    self.skipTest("No active items seeded; reference data required for concurrency test")
                item_id = int(item_row[0])

                cur.execute("SELECT user_id FROM users ORDER BY user_id LIMIT 1;")
                user_row = cur.fetchone()
                if not user_row:
                    self.skipTest("No users seeded; reference data required for concurrency test")
                user_id = int(user_row[0])

                cur.execute("SELECT disaster_id FROM disasters WHERE status = 'active' LIMIT 1;")
                active_row = cur.fetchone()
                orig_active_disaster_id = int(active_row[0]) if active_row else None
                if orig_active_disaster_id is not None:
                    cur.execute(
                        "UPDATE disasters SET status = 'closed' WHERE disaster_id = %s;",
                        (orig_active_disaster_id,),
                    )
                    needs_teardown = True

                cur.execute(
                    "INSERT INTO disasters (name, disaster_type, status) VALUES (%s, 'test', 'active') RETURNING disaster_id;",
                    (f"{tag}_disaster",),
                )
                disaster_id = int(cur.fetchone()[0])
                needs_teardown = True

                cur.execute(
                    "INSERT INTO offices (name, office_type, district_id, latitude, longitude, active) VALUES (%s, 'Depot', %s, 9.498100, 76.338800, TRUE) RETURNING office_id;",
                    (f"{tag}_office_a", district_id),
                )
                office_a = int(cur.fetchone()[0])
                office_ids.append(office_a)

                cur.execute(
                    "INSERT INTO disaster_hubs (disaster_id, office_id, status) VALUES (%s, %s, 'active') RETURNING hub_id;",
                    (disaster_id, office_a),
                )
                hub_a = int(cur.fetchone()[0])
                hub_ids.append(hub_a)

                cur.execute(
                    "INSERT INTO camps (name, district_id, latitude, longitude, capacity) VALUES (%s, %s, 9.500000, 76.340000, 200) RETURNING camp_id;",
                    (f"{tag}_camp_1", district_id),
                )
                camp_id = int(cur.fetchone()[0])
                camp_ids.append(camp_id)

                cur.execute(
                    "INSERT INTO disaster_camps (disaster_id, camp_id, status, occupancy) VALUES (%s, %s, 'open', 100);",
                    (disaster_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id) VALUES (%s, %s, %s);",
                    (disaster_id, camp_id, hub_a),
                )
                cur.execute(
                    "INSERT INTO requests (disaster_id, camp_id, submitted_by, status, is_draft) VALUES (%s, %s, %s, 'pending', FALSE) RETURNING request_id;",
                    (disaster_id, camp_id, user_id),
                )
                req_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated, approval_status) VALUES (%s, %s, 30, 0, 'approved');",
                    (req_id, item_id),
                )
                cur.execute(
                    "INSERT INTO priority_runs (disaster_id, run_by, weights_json) VALUES (%s, %s, '{}'::jsonb) RETURNING run_id;",
                    (disaster_id, user_id),
                )
                p_run_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO priority_scores (run_id, camp_id, score, rank, breakdown) VALUES (%s, %s, 80.00, 1, '{}'::jsonb);",
                    (p_run_id, camp_id),
                )
                cur.execute(
                    "INSERT INTO stock (hub_id, item_id, qty_available) VALUES (%s, %s, 60);",
                    (hub_a, item_id),
                )
                cur.execute(
                    "INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date) VALUES (%s, %s, NULL, 60, CURRENT_DATE + 30);",
                    (hub_a, item_id),
                )
            setup_conn.commit()

            initial_stock = 60
            with setup_conn.cursor() as cur:
                cur.execute(
                    "SELECT COALESCE(SUM(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s AND item_id = %s;",
                    (hub_a, item_id),
                )
                initial_batch_total = int(cur.fetchone()[0])
            setup_conn.rollback()

            barrier = threading.Barrier(2)
            outcomes = []
            outcomes_lock = threading.Lock()

            def _worker():
                worker_conn = get_conn()
                try:
                    barrier.wait(timeout=10)
                    summary = run_allocation(
                        worker_conn,
                        priority_run_id=p_run_id,
                        user_id=user_id,
                        disaster_id=disaster_id,
                    )
                    outcome = ("ok", int(summary["allocations_count"]))
                except ValueError as exc:
                    outcome = ("value_error", str(exc))
                except Exception as exc:
                    outcome = ("unexpected", repr(exc))
                finally:
                    worker_conn.close()
                with outcomes_lock:
                    outcomes.append(outcome)

            t1 = threading.Thread(target=_worker)
            t2 = threading.Thread(target=_worker)
            t1.start()
            t2.start()
            t1.join(timeout=20)
            t2.join(timeout=20)

            self.assertFalse(t1.is_alive())
            self.assertFalse(t2.is_alive())
            self.assertEqual(len(outcomes), 2)
            self.assertEqual([o for o in outcomes if o[0] == "unexpected"], [])
            self.assertGreaterEqual(sum(1 for o in outcomes if o[0] == "ok"), 1)

            setup_conn.rollback()
            with setup_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COALESCE(SUM(a.qty), 0), COALESCE(MIN(a.qty), 0)
                    FROM allocations a
                    JOIN allocation_runs ar ON a.run_id = ar.run_id
                    WHERE ar.disaster_id = %s;
                    """,
                    (disaster_id,),
                )
                total_allocated, min_alloc = cur.fetchone()
                total_allocated = int(total_allocated)
                min_alloc = int(min_alloc)

                cur.execute(
                    "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s;",
                    (hub_a, item_id),
                )
                stock_remaining = int(cur.fetchone()[0])

                cur.execute(
                    """
                    SELECT COALESCE(SUM(change_qty), 0)
                    FROM stock_movements
                    WHERE hub_id = %s AND item_id = %s AND reason = 'allocation';
                    """,
                    (hub_a, item_id),
                )
                movement_sum = int(cur.fetchone()[0])

                cur.execute(
                    "SELECT COALESCE(SUM(qty_remaining), 0), COALESCE(MIN(qty_remaining), 0) FROM stock_batches WHERE hub_id = %s AND item_id = %s;",
                    (hub_a, item_id),
                )
                batch_sum, batch_min = cur.fetchone()
                batch_sum = int(batch_sum)
                batch_min = int(batch_min)

                cur.execute(
                    """
                    SELECT COUNT(*)
                    FROM allocation_runs ar
                    WHERE ar.disaster_id = %s
                      AND EXISTS (
                          SELECT 1
                          FROM allocations a
                          WHERE a.run_id = ar.run_id
                      );
                    """,
                    (disaster_id,),
                )
                alloc_runs_with_allocs = int(cur.fetchone()[0])

            diag = (
                f"stock_remaining={stock_remaining}, batch_sum={batch_sum}, "
                f"total_allocated={total_allocated}, movement_sum={movement_sum}, "
                f"outcomes={outcomes}, allocation_runs_with_allocations={alloc_runs_with_allocs}"
            )
            self.assertEqual(total_allocated, 30, f"Expected total_allocated == 30: {diag}")
            self.assertEqual(
                initial_stock - stock_remaining,
                30,
                f"Expected initial_stock ({initial_stock}) - stock_remaining == 30: {diag}",
            )
            self.assertEqual(
                initial_batch_total - batch_sum,
                30,
                f"Expected initial_batch_total ({initial_batch_total}) - batch_sum == 30: {diag}",
            )
            self.assertEqual(
                alloc_runs_with_allocs,
                1,
                f"Expected allocation_runs count with allocations == 1: {diag}",
            )

            self.assertGreaterEqual(stock_remaining, 0, diag)
            self.assertGreaterEqual(batch_min, 0, diag)
            self.assertGreaterEqual(batch_sum, 0, diag)
            self.assertGreaterEqual(min_alloc, 0, diag)
            self.assertGreaterEqual(total_allocated, 0, diag)
            self.assertEqual(
                total_allocated,
                60 - stock_remaining,
                f"Conservation failed (initial_stock={initial_stock}): {diag}",
            )
            self.assertEqual(
                movement_sum,
                -total_allocated,
                f"Movement mismatch: {diag}",
            )
            self.assertEqual(
                batch_sum,
                stock_remaining,
                f"Batch mismatch: {diag}",
            )
        finally:
            try:
                setup_conn.rollback()
                if needs_teardown:
                    delete_counts = {}
                    with setup_conn.cursor() as cur:
                        if hub_ids:
                            cur.execute("DELETE FROM stock_movements WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock_movements"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute(
                                "DELETE FROM allocations WHERE run_id IN (SELECT run_id FROM allocation_runs WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["allocations"] = cur.rowcount
                            cur.execute("DELETE FROM allocation_runs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["allocation_runs"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM priority_scores WHERE run_id IN (SELECT run_id FROM priority_runs WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["priority_scores"] = cur.rowcount
                            cur.execute("DELETE FROM priority_runs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["priority_runs"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM hub_transfer_batches WHERE transfer_id IN (SELECT transfer_id FROM hub_transfers WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["hub_transfer_batches"] = cur.rowcount
                            cur.execute("DELETE FROM hub_transfers WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["hub_transfers"] = cur.rowcount
                            cur.execute(
                                "DELETE FROM request_items WHERE request_id IN (SELECT request_id FROM requests WHERE disaster_id = %s);",
                                (disaster_id,),
                            )
                            delete_counts["request_items"] = cur.rowcount
                            cur.execute("DELETE FROM requests WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["requests"] = cur.rowcount
                        if hub_ids:
                            cur.execute("DELETE FROM stock_batches WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock_batches"] = cur.rowcount
                            cur.execute("DELETE FROM stock WHERE hub_id = ANY(%s);", (hub_ids,))
                            delete_counts["stock"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute("DELETE FROM camp_hub_blocks WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["camp_hub_blocks"] = cur.rowcount
                            cur.execute("DELETE FROM camp_hub_assignments WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["camp_hub_assignments"] = cur.rowcount
                            cur.execute("DELETE FROM disaster_camps WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disaster_camps"] = cur.rowcount
                            cur.execute("DELETE FROM disaster_hubs WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disaster_hubs"] = cur.rowcount
                        if camp_ids:
                            cur.execute("DELETE FROM camps WHERE camp_id = ANY(%s);", (camp_ids,))
                            delete_counts["camps"] = cur.rowcount
                        if office_ids:
                            cur.execute("DELETE FROM offices WHERE office_id = ANY(%s);", (office_ids,))
                            delete_counts["offices"] = cur.rowcount
                        if disaster_id is not None:
                            cur.execute("DELETE FROM disasters WHERE disaster_id = %s;", (disaster_id,))
                            delete_counts["disasters"] = cur.rowcount
                        if orig_active_disaster_id is not None:
                            cur.execute(
                                "UPDATE disasters SET status = 'active' WHERE disaster_id = %s;",
                                (orig_active_disaster_id,),
                            )
                    setup_conn.commit()
                    print(f"[CONCURRENCY TEARDOWN] delete_counts={delete_counts}")
                    if disaster_id is not None and delete_counts.get("disasters") != 1:
                        print(
                            f"TEARDOWN WARNING: expected disasters delete count == 1 for disaster_id={disaster_id}, "
                            f"got {delete_counts.get('disasters')}"
                        )
            finally:
                setup_conn.close()


if __name__ == "__main__":
    unittest.main()
