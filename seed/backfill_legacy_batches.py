"""
backfill_legacy_batches.py (Owner: Member D)
===========================================
Idempotently backfills baseline stock_batches (expiry_date NULL, donation_id NULL)
for legacy stock rows that have qty_available > 0 and no existing batch rows, and
records opening-balance 'manual_adjustment' stock_movements for positive ledger gaps.

Any negative ledger gap (SUM(stock_movements) > stock.qty_available) or partial
batch divergence (SUM(stock_batches.qty_remaining) != stock.qty_available where
batches already exist) is reported without modifying existing rows.
"""

import argparse
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from database import get_conn


def _fetch_table_counts(cur) -> Dict[str, int]:
    cur.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM stock) AS stock_count,
            (SELECT COUNT(*) FROM stock_batches) AS stock_batches_count,
            (SELECT COUNT(*) FROM stock_movements) AS stock_movements_count;
        """
    )
    row = cur.fetchone()
    return {
        "stock": int(row[0]),
        "stock_batches": int(row[1]),
        "stock_movements": int(row[2]),
    }


def _print_summary(summary: Dict[str, Any], dry_run: bool = False) -> None:
    print("Before counts:", summary["before_counts"])
    print("After counts: ", summary["after_counts"])
    print(
        f"Inserted: stock_batches={summary['batches_inserted']}, "
        f"stock_movements={summary['movements_inserted']}"
    )
    print("negative_gaps:", summary["negative_gaps"])
    print("remaining_divergence:", summary["remaining_divergence"])
    if dry_run:
        print("DRY RUN: rolled back")


def backfill_legacy_batches(conn, dry_run: bool = False) -> Dict[str, Any]:
    """
    Backfill unbatched positive stock rows and positive ledger opening gaps in one
    ACID transaction, returning counts plus negative_gaps and remaining_divergence.
    When ``dry_run`` is True, prints counts/lists and rolls back instead of committing.
    """
    try:
        with conn.cursor() as cur:
            before_counts = _fetch_table_counts(cur)

            cur.execute(
                """
                SELECT s.hub_id, s.item_id, s.qty_available
                FROM stock s
                WHERE s.qty_available > 0
                  AND NOT EXISTS (
                      SELECT 1
                      FROM stock_batches sb
                      WHERE sb.hub_id = s.hub_id
                        AND sb.item_id = s.item_id
                  )
                ORDER BY s.hub_id ASC, s.item_id ASC;
                """
            )
            missing_batch_rows: List[Tuple[int, int, int]] = cur.fetchall()
            batches_inserted = 0
            for hub_id, item_id, qty_available in missing_batch_rows:
                cur.execute(
                    """
                    INSERT INTO stock_batches (
                        hub_id, item_id, donation_id, qty_remaining, expiry_date, received_at
                    )
                    VALUES (%s, %s, NULL, %s, NULL, now());
                    """,
                    (int(hub_id), int(item_id), int(qty_available)),
                )
                batches_inserted += 1

            cur.execute(
                """
                SELECT
                    s.hub_id,
                    s.item_id,
                    s.qty_available,
                    COALESCE(sm.movement_sum, 0) AS movement_sum,
                    (s.qty_available - COALESCE(sm.movement_sum, 0)) AS gap
                FROM stock s
                LEFT JOIN (
                    SELECT hub_id, item_id, COALESCE(SUM(change_qty), 0) AS movement_sum
                    FROM stock_movements
                    GROUP BY hub_id, item_id
                ) sm ON sm.hub_id = s.hub_id AND sm.item_id = s.item_id
                WHERE s.qty_available <> COALESCE(sm.movement_sum, 0)
                ORDER BY s.hub_id ASC, s.item_id ASC;
                """
            )
            gap_rows = cur.fetchall()
            movements_inserted = 0
            negative_gaps: List[Dict[str, int]] = []
            for hub_id, item_id, qty_available, movement_sum, gap in gap_rows:
                gap_val = int(gap)
                if gap_val > 0:
                    cur.execute(
                        """
                        INSERT INTO stock_movements (
                            hub_id, item_id, change_qty, reason,
                            donation_id, allocation_id, transfer_id, created_by, created_at
                        )
                        VALUES (%s, %s, %s, 'manual_adjustment', NULL, NULL, NULL, NULL, now());
                        """,
                        (int(hub_id), int(item_id), gap_val),
                    )
                    movements_inserted += 1
                elif gap_val < 0:
                    negative_gaps.append(
                        {
                            "hub_id": int(hub_id),
                            "item_id": int(item_id),
                            "qty_available": int(qty_available),
                            "movement_sum": int(movement_sum),
                            "gap": gap_val,
                        }
                    )

            cur.execute(
                """
                SELECT
                    COALESCE(s.hub_id, b.hub_id) AS hub_id,
                    COALESCE(s.item_id, b.item_id) AS item_id,
                    COALESCE(s.qty_available, 0) AS qty_available,
                    COALESCE(b.batch_sum, 0) AS batch_sum
                FROM stock s
                FULL OUTER JOIN (
                    SELECT hub_id, item_id, COALESCE(SUM(qty_remaining), 0) AS batch_sum
                    FROM stock_batches
                    GROUP BY hub_id, item_id
                ) b ON b.hub_id = s.hub_id AND b.item_id = s.item_id
                WHERE COALESCE(s.qty_available, 0) <> COALESCE(b.batch_sum, 0)
                ORDER BY hub_id ASC, item_id ASC;
                """
            )
            remaining_divergence = [
                {
                    "hub_id": int(r[0]),
                    "item_id": int(r[1]),
                    "qty_available": int(r[2]),
                    "batch_sum": int(r[3]),
                }
                for r in cur.fetchall()
            ]

            after_counts = _fetch_table_counts(cur)

        summary = {
            "before_counts": before_counts,
            "after_counts": after_counts,
            "batches_inserted": batches_inserted,
            "movements_inserted": movements_inserted,
            "negative_gaps": negative_gaps,
            "remaining_divergence": remaining_divergence,
        }
        if dry_run:
            _print_summary(summary, dry_run=True)
            conn.rollback()
        else:
            _print_summary(summary, dry_run=False)
            conn.commit()
    except Exception:
        conn.rollback()
        raise

    return summary


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Backfill legacy stock batches and positive opening ledger gaps.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run all inserts inside a transaction, print counts and divergence lists, then roll back.",
    )
    args = parser.parse_args(argv)

    conn = get_conn()
    try:
        backfill_legacy_batches(conn, dry_run=args.dry_run)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
