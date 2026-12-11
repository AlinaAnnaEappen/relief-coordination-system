"""
transfer_engine.py (Owner: Member D)
====================================

Inter-hub stock transfer planning and lifecycle transitions for DisasterReliefMVP:
- ``suggest_transfers``: computes each active hub's surplus above assigned open-camp
  demand and matches nearest deficit active hubs within the same active disaster.
- ``dispatch_transfer``: transitions an ``approved`` transfer to ``dispatched`` with
  source-hub and active-disaster guards.
- ``confirm_transfer``: transitions a ``dispatched`` transfer to ``completed``,
  atomically crediting destination hub stock and logging a ``transfer_in`` movement.
"""

from typing import Any, Dict, List, Optional, Tuple
from psycopg2.extras import RealDictCursor

from engines.allocation_engine import calculate_haversine_metres


class TransferError(Exception):
    """Domain error raised for invalid hub transfer states, scopes, or permissions."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)


_TRANSFER_RETURNING_COLS = """
    transfer_id, disaster_id, from_hub_id, to_hub_id, item_id, qty,
    status, reason, suggested_at, approved_by, approved_at,
    dispatched_by, dispatched_at, completed_by, completed_at
"""


def _hub_distance_metres(
    hub_coords: Dict[int, Tuple[float, float]],
    from_hub_id: int,
    to_hub_id: int,
) -> float:
    lat1, lon1 = hub_coords[from_hub_id]
    lat2, lon2 = hub_coords[to_hub_id]
    return calculate_haversine_metres(lat1, lon1, lat2, lon2)


def plan_transfers(
    hub_coords: Dict[int, Tuple[float, float]],
    hub_stock: Dict[int, Dict[int, int]],
    assigned_needs: Dict[int, Dict[int, int]],
    pending_suggested_out: Optional[Dict[int, Dict[int, int]]] = None,
    pending_incoming: Optional[Dict[int, Dict[int, int]]] = None,
) -> List[Dict[str, Any]]:
    """
    Pure deterministic transfer planner (no DB side effects, never mutates inputs).

    Computes each hub's surplus strictly above its assigned camps' open needs and
    already-suggested outgoing transfers, and matches nearest deficit hubs within
    the same disaster.
    """
    active_hub_ids = sorted(hub_coords.keys())
    if len(active_hub_ids) < 2:
        return []

    sug_out = pending_suggested_out or {}
    inc_map = pending_incoming or {}

    all_items = sorted(
        {
            iid
            for hub_map in (hub_stock, assigned_needs)
            for items in hub_map.values()
            for iid, qty in items.items()
            if qty > 0
        }
    )

    suggestions: List[Dict[str, Any]] = []

    for item_id in all_items:
        surplus: Dict[int, int] = {}
        deficit: Dict[int, int] = {}

        for hid in active_hub_ids:
            avail = max(0, int(hub_stock.get(hid, {}).get(item_id, 0)))
            need = max(0, int(assigned_needs.get(hid, {}).get(item_id, 0)))
            already_out = max(0, int(sug_out.get(hid, {}).get(item_id, 0)))
            already_in = max(0, int(inc_map.get(hid, {}).get(item_id, 0)))

            hub_surplus = max(0, avail - need - already_out)
            hub_deficit = max(0, need - avail - already_in)

            if hub_surplus > 0:
                surplus[hid] = hub_surplus
            if hub_deficit > 0:
                deficit[hid] = hub_deficit

        if not surplus or not deficit:
            continue

        candidate_pairs = sorted(
            (
                (
                    _hub_distance_metres(hub_coords, from_hid, to_hid),
                    from_hid,
                    to_hid,
                )
                for from_hid in surplus
                for to_hid in deficit
                if from_hid != to_hid
            ),
            key=lambda pair: (pair[0], pair[1], pair[2]),
        )

        for dist_m, from_hid, to_hid in candidate_pairs:
            rem_surplus = surplus.get(from_hid, 0)
            rem_deficit = deficit.get(to_hid, 0)
            if rem_surplus <= 0 or rem_deficit <= 0:
                continue

            qty = min(rem_surplus, rem_deficit)
            surplus[from_hid] = rem_surplus - qty
            deficit[to_hid] = rem_deficit - qty

            suggestions.append(
                {
                    "from_hub_id": from_hid,
                    "to_hub_id": to_hid,
                    "item_id": item_id,
                    "qty": qty,
                    "distance_metres": round(dist_m, 2),
                    "reason": (
                        f"Auto-suggested rebalance: Hub #{from_hid} surplus covers "
                        f"Hub #{to_hid} deficit ({dist_m / 1000.0:.1f} km)"
                    ),
                }
            )

    return suggestions


def _resolve_active_disaster_id(cur, disaster_id: Optional[int]) -> int:
    if disaster_id is None:
        cur.execute(
            """
            SELECT disaster_id, status
            FROM disasters
            ORDER BY (status = 'active') DESC, disaster_id DESC
            LIMIT 1;
            """
        )
        row = cur.fetchone()
        if not row:
            raise TransferError("DISASTER_NOT_FOUND", "No disaster record found.")
    else:
        cur.execute(
            """
            SELECT disaster_id, status
            FROM disasters
            WHERE disaster_id = %s;
            """,
            (int(disaster_id),),
        )
        row = cur.fetchone()
        if not row:
            raise TransferError("DISASTER_NOT_FOUND", f"Disaster #{disaster_id} not found.")

    if row["status"] != "active":
        raise TransferError(
            "DISASTER_CLOSED",
            f"Disaster #{row['disaster_id']} is closed and cannot process transfers.",
        )
    return int(row["disaster_id"])


def suggest_transfers(conn, disaster_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Computes surplus/deficit across active hubs in the active disaster and persists
    new ``'suggested'`` rows in ``hub_transfers``.
    """
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            active_disaster_id = _resolve_active_disaster_id(cur, disaster_id)

            cur.execute(
                """
                SELECT dh.hub_id, o.latitude, o.longitude
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                WHERE dh.disaster_id = %s
                  AND dh.status = 'active'
                ORDER BY dh.hub_id ASC;
                """,
                (active_disaster_id,),
            )
            hub_rows = cur.fetchall()
            if len(hub_rows) < 2:
                conn.commit()
                return []

            hub_coords: Dict[int, Tuple[float, float]] = {
                int(r["hub_id"]): (float(r["latitude"]), float(r["longitude"]))
                for r in hub_rows
            }

            cur.execute(
                """
                SELECT s.hub_id, s.item_id, s.qty_available
                FROM stock s
                JOIN disaster_hubs dh ON s.hub_id = dh.hub_id
                WHERE dh.disaster_id = %s
                  AND dh.status = 'active'
                  AND s.qty_available > 0;
                """,
                (active_disaster_id,),
            )
            hub_stock: Dict[int, Dict[int, int]] = {}
            for r in cur.fetchall():
                hub_stock.setdefault(int(r["hub_id"]), {})[int(r["item_id"])] = int(r["qty_available"])

            cur.execute(
                """
                SELECT cha.hub_id,
                       ri.item_id,
                       SUM(ri.qty_requested - ri.qty_allocated) AS assigned_need
                FROM camp_hub_assignments cha
                JOIN disaster_hubs dh ON cha.hub_id = dh.hub_id
                JOIN disaster_camps dc
                  ON cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id
                JOIN requests r
                  ON r.disaster_id = cha.disaster_id AND r.camp_id = cha.camp_id
                JOIN request_items ri ON r.request_id = ri.request_id
                WHERE cha.disaster_id = %s
                  AND dh.disaster_id = %s
                  AND dh.status = 'active'
                  AND cha.assigned_to IS NULL
                  AND dc.status = 'open'
                  AND r.is_draft = FALSE
                  AND r.status IN ('pending', 'partially_allocated')
                  AND ri.approval_status = 'approved'
                  AND (ri.qty_requested - ri.qty_allocated) > 0
                  AND NOT EXISTS (
                      SELECT 1
                      FROM camp_hub_blocks chb
                      WHERE chb.disaster_id = cha.disaster_id
                        AND chb.camp_id = cha.camp_id
                        AND chb.hub_id = cha.hub_id
                        AND chb.cleared_at IS NULL
                  )
                GROUP BY cha.hub_id, ri.item_id;
                """,
                (active_disaster_id, active_disaster_id),
            )
            assigned_needs: Dict[int, Dict[int, int]] = {}
            for r in cur.fetchall():
                assigned_needs.setdefault(int(r["hub_id"]), {})[int(r["item_id"])] = int(r["assigned_need"])

            cur.execute(
                """
                SELECT from_hub_id AS hub_id, item_id, SUM(qty) AS qty
                FROM hub_transfers
                WHERE disaster_id = %s
                  AND status = 'suggested'
                GROUP BY from_hub_id, item_id;
                """,
                (active_disaster_id,),
            )
            pending_suggested_out: Dict[int, Dict[int, int]] = {}
            for r in cur.fetchall():
                pending_suggested_out.setdefault(int(r["hub_id"]), {})[int(r["item_id"])] = int(r["qty"])

            cur.execute(
                """
                SELECT to_hub_id AS hub_id, item_id, SUM(qty) AS qty
                FROM hub_transfers
                WHERE disaster_id = %s
                  AND status IN ('suggested', 'approved', 'dispatched')
                GROUP BY to_hub_id, item_id;
                """,
                (active_disaster_id,),
            )
            pending_incoming: Dict[int, Dict[int, int]] = {}
            for r in cur.fetchall():
                pending_incoming.setdefault(int(r["hub_id"]), {})[int(r["item_id"])] = int(r["qty"])

            planned = plan_transfers(
                hub_coords=hub_coords,
                hub_stock=hub_stock,
                assigned_needs=assigned_needs,
                pending_suggested_out=pending_suggested_out,
                pending_incoming=pending_incoming,
            )

            created: List[Dict[str, Any]] = []
            for entry in planned:
                cur.execute(
                    f"""
                    INSERT INTO hub_transfers (
                        disaster_id, from_hub_id, to_hub_id, item_id, qty, status, reason, suggested_at
                    )
                    VALUES (%s, %s, %s, %s, %s, 'suggested', %s, now())
                    RETURNING {_TRANSFER_RETURNING_COLS};
                    """,
                    (
                        active_disaster_id,
                        entry["from_hub_id"],
                        entry["to_hub_id"],
                        entry["item_id"],
                        entry["qty"],
                        entry["reason"],
                    ),
                )
                created.append(dict(cur.fetchone()))

        conn.commit()
        return created
    except Exception:
        conn.rollback()
        raise


def _fetch_locked_transfer(cur, transfer_id: int, disaster_id: Optional[int]) -> Dict[str, Any]:
    cur.execute(
        """
        SELECT ht.transfer_id, ht.disaster_id, ht.from_hub_id, ht.to_hub_id,
               ht.item_id, ht.qty, ht.status, ht.reason,
               ht.suggested_at, ht.approved_by, ht.approved_at,
               ht.dispatched_by, ht.dispatched_at, ht.completed_by, ht.completed_at,
               d.status AS disaster_status,
               fh.status AS from_hub_status,
               fh.disaster_id AS from_hub_disaster_id,
               th.status AS to_hub_status,
               th.disaster_id AS to_hub_disaster_id
        FROM hub_transfers ht
        JOIN disasters d ON ht.disaster_id = d.disaster_id
        JOIN disaster_hubs fh ON ht.from_hub_id = fh.hub_id
        JOIN disaster_hubs th ON ht.to_hub_id = th.hub_id
        WHERE ht.transfer_id = %s
        FOR UPDATE OF ht;
        """,
        (int(transfer_id),),
    )
    row = cur.fetchone()
    if not row:
        raise TransferError("TRANSFER_NOT_FOUND", f"Transfer #{transfer_id} not found.")

    if disaster_id is not None and int(row["disaster_id"]) != int(disaster_id):
        raise TransferError(
            "DISASTER_MISMATCH",
            f"Transfer #{transfer_id} belongs to disaster #{row['disaster_id']}, not #{disaster_id}.",
        )

    if row["disaster_status"] != "active":
        raise TransferError(
            "DISASTER_CLOSED",
            f"Disaster #{row['disaster_id']} is closed and cannot modify transfer #{transfer_id}.",
        )

    if (
        int(row["from_hub_disaster_id"]) != int(row["disaster_id"])
        or int(row["to_hub_disaster_id"]) != int(row["disaster_id"])
    ):
        raise TransferError(
            "CROSS_DISASTER_TRANSFER",
            f"Transfer #{transfer_id} spans hubs outside disaster #{row['disaster_id']}.",
        )

    return dict(row)


def _authorize_hub_actor(
    expected_hub_id: int,
    transfer_id: int,
    actor_hub_id: Optional[int],
    actor_role: Optional[str],
    action_label: str,
) -> None:
    if actor_role is not None and actor_role not in ("admin", "hub_coordinator"):
        raise TransferError(
            "FORBIDDEN_ROLE",
            f"Role '{actor_role}' is not permitted to {action_label} transfer #{transfer_id}.",
        )

    if actor_role == "hub_coordinator":
        if actor_hub_id is None or int(actor_hub_id) != int(expected_hub_id):
            raise TransferError(
                "FORBIDDEN_HUB",
                f"Only Hub #{expected_hub_id} coordinator or admin may {action_label} transfer #{transfer_id}.",
            )
    elif actor_role is None and actor_hub_id is not None:
        if int(actor_hub_id) != int(expected_hub_id):
            raise TransferError(
                "FORBIDDEN_HUB",
                f"Only Hub #{expected_hub_id} coordinator may {action_label} transfer #{transfer_id}.",
            )


def dispatch_transfer(
    conn,
    transfer_id: int,
    user_id: Optional[int] = None,
    actor_hub_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    disaster_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Transitions an ``'approved'`` hub transfer to ``'dispatched'``.
    Stock was already reserved on approval and is not altered here.
    """
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            row = _fetch_locked_transfer(cur, transfer_id, disaster_id)

            if row["from_hub_status"] != "active" or row["to_hub_status"] != "active":
                raise TransferError(
                    "HUB_INACTIVE",
                    f"Both source Hub #{row['from_hub_id']} and destination Hub #{row['to_hub_id']} "
                    f"must be active to dispatch transfer #{transfer_id}.",
                )

            _authorize_hub_actor(
                expected_hub_id=int(row["from_hub_id"]),
                transfer_id=int(transfer_id),
                actor_hub_id=actor_hub_id,
                actor_role=actor_role,
                action_label="dispatch",
            )

            if row["status"] == "dispatched":
                raise TransferError(
                    "INVALID_STATUS",
                    f"Transfer #{transfer_id} is already dispatched.",
                )
            if row["status"] != "approved":
                raise TransferError(
                    "INVALID_STATUS",
                    f"Transfer #{transfer_id} cannot be dispatched from status '{row['status']}'.",
                )

            cur.execute(
                f"""
                UPDATE hub_transfers
                SET status = 'dispatched',
                    dispatched_by = %s,
                    dispatched_at = now()
                WHERE transfer_id = %s
                RETURNING {_TRANSFER_RETURNING_COLS};
                """,
                (user_id, int(transfer_id)),
            )
            updated = dict(cur.fetchone())

        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise


def confirm_transfer(
    conn,
    transfer_id: int,
    user_id: Optional[int] = None,
    actor_hub_id: Optional[int] = None,
    actor_role: Optional[str] = None,
    disaster_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Confirms receipt of a ``'dispatched'`` hub transfer at the destination hub:
    locks destination stock, credits ``qty_available``, records a ``'transfer_in'``
    audit entry in ``stock_movements``, and marks the transfer ``'completed'``.
    """
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            row = _fetch_locked_transfer(cur, transfer_id, disaster_id)

            if row["to_hub_status"] != "active":
                raise TransferError(
                    "HUB_INACTIVE",
                    f"Destination Hub #{row['to_hub_id']} is closed and cannot receive transfer #{transfer_id}.",
                )

            _authorize_hub_actor(
                expected_hub_id=int(row["to_hub_id"]),
                transfer_id=int(transfer_id),
                actor_hub_id=actor_hub_id,
                actor_role=actor_role,
                action_label="confirm",
            )

            if row["status"] == "completed":
                raise TransferError(
                    "ALREADY_COMPLETED",
                    f"Transfer #{transfer_id} is already completed.",
                )
            if row["status"] != "dispatched":
                raise TransferError(
                    "INVALID_STATUS",
                    f"Transfer #{transfer_id} cannot be confirmed from status '{row['status']}'.",
                )

            to_hub_id = int(row["to_hub_id"])
            item_id = int(row["item_id"])
            qty = int(row["qty"])

            cur.execute(
                """
                SELECT qty_available
                FROM stock
                WHERE hub_id = %s AND item_id = %s
                FOR UPDATE;
                """,
                (to_hub_id, item_id),
            )
            cur.fetchone()

            cur.execute(
                """
                INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                VALUES (%s, %s, %s, now())
                ON CONFLICT (hub_id, item_id)
                DO UPDATE SET qty_available = stock.qty_available + %s, updated_at = now();
                """,
                (to_hub_id, item_id, qty, qty),
            )

            cur.execute(
                """
                INSERT INTO stock_movements (
                    hub_id, item_id, change_qty, reason,
                    donation_id, allocation_id, transfer_id, created_by, created_at
                )
                VALUES (%s, %s, %s, 'transfer_in', NULL, NULL, %s, %s, now());
                """,
                (to_hub_id, item_id, qty, int(transfer_id), user_id),
            )

            cur.execute(
                f"""
                UPDATE hub_transfers
                SET status = 'completed',
                    completed_by = %s,
                    completed_at = now()
                WHERE transfer_id = %s
                RETURNING {_TRANSFER_RETURNING_COLS};
                """,
                (user_id, int(transfer_id)),
            )
            updated = dict(cur.fetchone())

        conn.commit()
        return updated
    except Exception:
        conn.rollback()
        raise
