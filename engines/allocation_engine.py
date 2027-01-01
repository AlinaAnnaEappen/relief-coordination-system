"""
allocation_engine.py (Owner: Member D)
=======================================

Priority-weighted fair allocation across per-disaster hubs with:
- Rule 3: Hubs serve their own assigned camps first; only surplus helps other camps.
- Rule 4: Admin-approved emergency override (emergency_override_approved) can draw
          from another hub's non-surplus stock.
- Rule 5: Prefer nearest reachable hub (skipping blocked pairs); emergencies allocated
          first, then priority-weighted capped fair proportional split on shortages.
- Rule 8 / Safety: Excludes unconfirmed drafts, unapproved items, active unexpired direct
          camp donor pledges, and expired perishable stock batches.
- ACID + Concurrency: Deterministic ORDER BY hub_id, item_id FOR UPDATE stock locks.
"""

import math
from typing import Any, Dict, List, Optional, Set, Tuple
from psycopg2.extras import RealDictCursor


def calculate_haversine_metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Computes great-circle distance in metres between two coordinate pairs
    using the Haversine formula (fallback when PostGIS is unavailable).
    """
    radius_m = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(delta_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return radius_m * c


def apportion_fairly(
    demand_by_camp: Dict[int, int],
    weight_by_camp: Dict[int, float],
    available_qty: int,
    tie_order: Dict[int, int],
) -> Dict[int, int]:
    """
    Capped Hamilton largest-remainder proportional split weighted by priority score.
    Returns {camp_id: allocated_qty} summing to min(sum(demand), available_qty).
    """
    if available_qty <= 0 or not demand_by_camp:
        return {}

    remaining_demand = {cid: int(qty) for cid, qty in demand_by_camp.items() if qty > 0}
    if not remaining_demand:
        return {}

    total_demand = sum(remaining_demand.values())
    if available_qty >= total_demand:
        return remaining_demand

    allocated = {cid: 0 for cid in remaining_demand}
    remaining_stock = int(available_qty)
    active_camps = list(remaining_demand.keys())

    # Iteratively cap camps whose proportional share >= remaining demand
    while active_camps and remaining_stock > 0:
        weights = {cid: max(float(weight_by_camp.get(cid, 1.0)), 0.0001) for cid in active_camps}
        total_w = sum(weights.values())
        capped_any = False

        for cid in list(active_camps):
            exact_share = remaining_stock * (weights[cid] / total_w)
            if exact_share >= remaining_demand[cid]:
                give = remaining_demand[cid]
                allocated[cid] += give
                remaining_stock -= give
                remaining_demand[cid] = 0
                active_camps.remove(cid)
                capped_any = True

        if not capped_any:
            break

    if not active_camps or remaining_stock <= 0:
        return {cid: q for cid, q in allocated.items() if q > 0}

    # Final floor + largest-remainder distribution across uncapped active camps
    weights = {cid: max(float(weight_by_camp.get(cid, 1.0)), 0.0001) for cid in active_camps}
    total_w = sum(weights.values())
    exact = {cid: remaining_stock * (weights[cid] / total_w) for cid in active_camps}
    floors = {cid: min(remaining_demand[cid], int(math.floor(exact[cid]))) for cid in active_camps}

    for cid, f_qty in floors.items():
        allocated[cid] += f_qty
        remaining_demand[cid] -= f_qty
    leftover = remaining_stock - sum(floors.values())

    if leftover > 0:
        candidates = sorted(
            [cid for cid in active_camps if remaining_demand[cid] > 0],
            key=lambda cid: (
                -(exact[cid] - floors[cid]),
                -weights[cid],
                tie_order.get(cid, cid),
                cid,
            ),
        )
        for cid in candidates[:leftover]:
            allocated[cid] += 1

    return {cid: q for cid, q in allocated.items() if q > 0}


def plan_allocation(
    ranked_camp_ids: List[int],
    open_needs: Dict[int, Dict[int, int]],
    hub_stock: Dict[int, Dict[int, int]],
    distances: Dict[Tuple[int, int], float],
    camp_scores: Optional[Dict[int, float]] = None,
    emergency_camp_ids: Optional[Set[int]] = None,
    camp_assigned_hub: Optional[Dict[int, int]] = None,
    override_camp_ids: Optional[Set[int]] = None,
    blocked_pairs: Optional[Set[Tuple[int, int]]] = None,
    shortages_out: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, int]]:
    """
    PURE deterministic planner (no DB side effects, never mutates inputs).
    """
    stock_avail: Dict[int, Dict[int, int]] = {
        hid: dict(items) for hid, items in hub_stock.items()
    }
    needs_left: Dict[int, Dict[int, int]] = {
        cid: {iid: int(qty) for iid, qty in items.items() if qty > 0}
        for cid, items in open_needs.items()
    }

    emergency_set = set(emergency_camp_ids or ())
    assigned_map = dict(camp_assigned_hub or {})
    override_set = set(override_camp_ids or ())
    blocked_set = set(blocked_pairs or ())

    n_camps = max(len(ranked_camp_ids), 1)
    tie_order: Dict[int, int] = {cid: idx for idx, cid in enumerate(ranked_camp_ids)}
    weight_by_camp: Dict[int, float] = {}
    for idx, cid in enumerate(ranked_camp_ids):
        if camp_scores and cid in camp_scores and float(camp_scores[cid]) > 0:
            weight_by_camp[cid] = float(camp_scores[cid])
        else:
            weight_by_camp[cid] = float(n_camps - idx)

    def get_dist(cid: int, hid: int) -> float:
        d = distances.get((cid, hid))
        if d is None:
            d = distances.get((hid, cid))
        return float(d) if d is not None else float("inf")

    def is_reachable(cid: int, hid: int) -> bool:
        return (cid, hid) not in blocked_set

    # Collect all items needed across ranked camps
    all_items: List[int] = sorted(
        {
            iid
            for cid in ranked_camp_ids
            for iid, qty in needs_left.get(cid, {}).items()
            if qty > 0
        }
    )

    allocations_map: Dict[Tuple[int, int, int], int] = {}

    def record_alloc(cid: int, hid: int, iid: int, qty: int) -> None:
        if qty <= 0:
            return
        key = (cid, hid, iid)
        allocations_map[key] = allocations_map.get(key, 0) + qty
        stock_avail[hid][iid] -= qty
        needs_left[cid][iid] -= qty

    tier1 = [cid for cid in ranked_camp_ids if cid in emergency_set]
    tier2 = [cid for cid in ranked_camp_ids if cid not in emergency_set]
    tiers = [tier1, tier2] if tier1 else [ranked_camp_ids]

    for iid in all_items:
        for tier_camps in tiers:
            # Phase A: Hubs serve their own assigned camps first (Rule 3)
            hub_ids_sorted = sorted(stock_avail.keys())
            for hid in hub_ids_sorted:
                avail = stock_avail[hid].get(iid, 0)
                if avail <= 0:
                    continue
                own_demand = {
                    cid: needs_left.get(cid, {}).get(iid, 0)
                    for cid in tier_camps
                    if assigned_map.get(cid) == hid
                    and is_reachable(cid, hid)
                    and needs_left.get(cid, {}).get(iid, 0) > 0
                }
                if not own_demand:
                    continue
                split = apportion_fairly(own_demand, weight_by_camp, avail, tie_order)
                for cid, qty in split.items():
                    record_alloc(cid, hid, iid, qty)

            # Phase B: Draw remaining demand from nearest reachable allowed hubs
            # Loop while progress is possible across remaining hubs
            while True:
                needy_camps = [
                    cid for cid in tier_camps
                    if needs_left.get(cid, {}).get(iid, 0) > 0
                ]
                if not needy_camps:
                    break

                # Reserved own-camp demand still remaining across ALL tiers on each hub
                own_reserved: Dict[int, int] = {}
                for hid in stock_avail:
                    own_reserved[hid] = sum(
                        needs_left.get(ocid, {}).get(iid, 0)
                        for ocid in ranked_camp_ids
                        if assigned_map.get(ocid) == hid and is_reachable(ocid, hid)
                    )

                # Each needy camp picks its single nearest reachable hub that currently has allowed stock
                hub_bidders: Dict[int, Dict[int, int]] = {}
                for cid in needy_camps:
                    allowed_hubs = []
                    for hid, h_items in stock_avail.items():
                        raw_avail = h_items.get(iid, 0)
                        if raw_avail <= 0 or not is_reachable(cid, hid):
                            continue
                        is_own = assigned_map.get(cid) == hid
                        if is_own or (cid in override_set):
                            usable = raw_avail
                        else:
                            usable = max(0, raw_avail - own_reserved.get(hid, 0))
                        if usable > 0:
                            allowed_hubs.append(hid)
                    if not allowed_hubs:
                        continue
                    best_hid = min(allowed_hubs, key=lambda h: (get_dist(cid, h), h))
                    hub_bidders.setdefault(best_hid, {})[cid] = needs_left[cid][iid]

                if not hub_bidders:
                    break

                progressed = False
                for hid in sorted(hub_bidders.keys()):
                    bidders = hub_bidders[hid]
                    # Regular vs emergency-override allowance at hid
                    raw_avail = stock_avail[hid].get(iid, 0)
                    override_bidders = {c: q for c, q in bidders.items() if c in override_set or assigned_map.get(c) == hid}
                    regular_bidders = {c: q for c, q in bidders.items() if c not in override_bidders}

                    if override_bidders and raw_avail > 0:
                        split_ov = apportion_fairly(override_bidders, weight_by_camp, raw_avail, tie_order)
                        for cid, qty in split_ov.items():
                            record_alloc(cid, hid, iid, qty)
                            progressed = True

                    # Recompute surplus after any override draw
                    raw_after = stock_avail[hid].get(iid, 0)
                    surplus_after = max(0, raw_after - own_reserved.get(hid, 0))
                    if regular_bidders and surplus_after > 0:
                        split_reg = apportion_fairly(regular_bidders, weight_by_camp, surplus_after, tie_order)
                        for cid, qty in split_reg.items():
                            record_alloc(cid, hid, iid, qty)
                            progressed = True

                if not progressed:
                    break

    def classify_shortage_reason(cid: int, iid: int) -> str:
        """
        Determine why (cid, iid) remained unmet using reachability and initial hub_stock:
        - 'exhausted_by_priority': a reachable hub had initial stock that was consumed.
        - 'blocked': no reachable hub had stock, but a blocked hub held stock.
        - 'no_stock': reachable hubs (or all hubs) had zero stock of this item.
        """
        reachable_had_stock = any(
            is_reachable(cid, hid) and int(items.get(iid, 0)) > 0
            for hid, items in hub_stock.items()
        )
        if reachable_had_stock:
            return "exhausted_by_priority"

        blocked_had_stock = any(
            not is_reachable(cid, hid) and int(items.get(iid, 0)) > 0
            for hid, items in hub_stock.items()
        )
        if blocked_had_stock:
            return "blocked"

        return "no_stock"

    if shortages_out is not None:
        fallback_rank = len(ranked_camp_ids)
        shortage_pairs = sorted(
            (
                (cid, iid, int(unmet))
                for cid, item_map in needs_left.items()
                for iid, unmet in item_map.items()
                if int(unmet) > 0
            ),
            key=lambda pair: (tie_order.get(pair[0], fallback_rank), pair[0], pair[1]),
        )
        for cid, iid, unmet in shortage_pairs:
            shortages_out.append(
                {
                    "camp_id": int(cid),
                    "item_id": int(iid),
                    "unmet_qty": unmet,
                    "reason": classify_shortage_reason(cid, iid),
                }
            )

    # Preserve deterministic output order by priority rank then hub_id, item_id
    result: List[Dict[str, int]] = []
    for (cid, hid, iid) in sorted(
        allocations_map.keys(),
        key=lambda k: (tie_order.get(k[0], k[0]), k[1], k[2]),
    ):
        result.append({
            "camp_id": cid,
            "hub_id": hid,
            "item_id": iid,
            "qty": allocations_map[(cid, hid, iid)],
        })
    return result


def run_allocation(
    conn,
    priority_run_id: Optional[int] = None,
    user_id: Optional[int] = None,
    disaster_id: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Executes a complete disaster-scoped allocation cycle inside ONE ACID transaction
    using deterministic FOR UPDATE stock & request locks and FEFO perishable batches.
    """
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Step 1: Identify active disaster, acquire per-disaster lock, and resolve priority run
            if priority_run_id is None:
                if disaster_id is None:
                    cur.execute(
                        """
                        SELECT disaster_id
                        FROM disasters
                        ORDER BY (status = 'active') DESC, disaster_id DESC
                        LIMIT 1;
                        """
                    )
                    d_row = cur.fetchone()
                    active_disaster_id = int(d_row["disaster_id"]) if d_row else 1
                else:
                    active_disaster_id = int(disaster_id)

                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('run_allocation'), %s);",
                    (active_disaster_id,),
                )

                cur.execute(
                    """
                    SELECT run_id, disaster_id
                    FROM priority_runs
                    WHERE disaster_id = %s
                    ORDER BY run_at DESC, run_id DESC
                    LIMIT 1;
                    """,
                    (active_disaster_id,),
                )
                latest_run = cur.fetchone()
                if not latest_run:
                    raise ValueError("No priority ranking found. Admin must run Priority Ranking before Allocation.")
                p_run_id = latest_run["run_id"]
            else:
                p_run_id = priority_run_id
                cur.execute("SELECT disaster_id FROM priority_runs WHERE run_id = %s;", (p_run_id,))
                p_row = cur.fetchone()
                active_disaster_id = int(p_row["disaster_id"]) if p_row else int(disaster_id or 1)

                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('run_allocation'), %s);",
                    (active_disaster_id,),
                )

            # Expire stale donor pledges before computing net needs
            cur.execute(
                """
                UPDATE donations
                SET status = 'expired'
                WHERE disaster_id = %s
                  AND status = 'pledged'
                  AND expires_at IS NOT NULL
                  AND expires_at <= now();
                """,
                (active_disaster_id,),
            )

            # Ranked camp IDs & scores
            cur.execute(
                """
                SELECT camp_id, rank, score
                FROM priority_scores
                WHERE run_id = %s
                ORDER BY rank ASC, camp_id ASC;
                """,
                (p_run_id,),
            )
            ranked_camps = cur.fetchall()
            if not ranked_camps:
                raise ValueError(f"Priority run #{p_run_id} contains no ranked camps.")

            ranked_camp_ids = [row["camp_id"] for row in ranked_camps]
            camp_scores = {row["camp_id"]: float(row["score"]) for row in ranked_camps}

            # Step 2: Open net needs (excluding unconfirmed drafts, unapproved items,
            # per-request-item linked pledges, and camp-item unlinked pledges)
            cur.execute(
                """
                WITH linked_pledges AS (
                    SELECT di.request_item_id,
                           SUM(di.qty) AS pledged_qty
                    FROM donations d
                    JOIN donation_items di ON d.donation_id = di.donation_id
                    WHERE d.disaster_id = %s
                      AND d.destination_type = 'camp'
                      AND d.status = 'pledged'
                      AND (d.expires_at IS NULL OR d.expires_at > now())
                      AND di.request_item_id IS NOT NULL
                    GROUP BY di.request_item_id
                ),
                ri_nets AS (
                    SELECT r.camp_id,
                           ri.item_id,
                           GREATEST(0, (ri.qty_requested - ri.qty_allocated) - COALESCE(lp.pledged_qty, 0)) AS net_ri,
                           r.escalated,
                           r.emergency_override_approved
                    FROM requests r
                    JOIN request_items ri ON r.request_id = ri.request_id
                    JOIN disaster_camps dc ON dc.disaster_id = r.disaster_id AND dc.camp_id = r.camp_id
                    LEFT JOIN linked_pledges lp ON lp.request_item_id = ri.request_item_id
                    WHERE r.disaster_id = %s
                      AND dc.status = 'open'
                      AND r.is_draft = FALSE
                      AND r.status IN ('pending', 'partially_allocated')
                      AND ri.approval_status = 'approved'
                      AND (ri.qty_requested - ri.qty_allocated) > 0
                ),
                camp_item_needs AS (
                    SELECT camp_id,
                           item_id,
                           SUM(net_ri) AS net_unmet,
                           BOOL_OR(escalated) AS has_emergency,
                           BOOL_OR(emergency_override_approved) AS has_override
                    FROM ri_nets
                    GROUP BY camp_id, item_id
                ),
                unlinked_pledges AS (
                    SELECT d.assigned_camp_id AS camp_id,
                           di.item_id,
                           SUM(di.qty) AS pledged_qty
                    FROM donations d
                    JOIN donation_items di ON d.donation_id = di.donation_id
                    WHERE d.disaster_id = %s
                      AND d.destination_type = 'camp'
                      AND d.status = 'pledged'
                      AND (d.expires_at IS NULL OR d.expires_at > now())
                      AND di.request_item_id IS NULL
                    GROUP BY d.assigned_camp_id, di.item_id
                )
                SELECT cin.camp_id,
                       cin.item_id,
                       GREATEST(0, cin.net_unmet - COALESCE(up.pledged_qty, 0)) AS still_needed,
                       cin.has_emergency,
                       cin.has_override
                FROM camp_item_needs cin
                LEFT JOIN unlinked_pledges up
                       ON cin.camp_id = up.camp_id AND cin.item_id = up.item_id
                WHERE GREATEST(0, cin.net_unmet - COALESCE(up.pledged_qty, 0)) > 0;
                """,
                (active_disaster_id, active_disaster_id, active_disaster_id),
            )
            needs_rows = cur.fetchall()
            open_needs: Dict[int, Dict[int, int]] = {}
            emergency_camp_ids: Set[int] = set()
            override_camp_ids: Set[int] = set()
            for row in needs_rows:
                cid = row["camp_id"]
                iid = row["item_id"]
                open_needs.setdefault(cid, {})[iid] = int(row["still_needed"])
                if row["has_emergency"]:
                    emergency_camp_ids.add(cid)
                if row["has_override"]:
                    override_camp_ids.add(cid)

            # Step 3: Allocatable stock for active hubs in this disaster (excluding expired batches)
            cur.execute(
                """
                WITH expired_per_hub_item AS (
                    SELECT hub_id, item_id, SUM(qty_remaining) AS expired_qty
                    FROM stock_batches
                    WHERE qty_remaining > 0
                      AND expiry_date IS NOT NULL
                      AND expiry_date < CURRENT_DATE
                    GROUP BY hub_id, item_id
                )
                SELECT s.hub_id, s.item_id,
                       GREATEST(0, s.qty_available - COALESCE(ep.expired_qty, 0)) AS qty_usable
                FROM stock s
                JOIN disaster_hubs dh ON s.hub_id = dh.hub_id
                LEFT JOIN expired_per_hub_item ep ON s.hub_id = ep.hub_id AND s.item_id = ep.item_id
                WHERE dh.disaster_id = %s
                  AND dh.status = 'active'
                  AND GREATEST(0, s.qty_available - COALESCE(ep.expired_qty, 0)) > 0;
                """,
                (active_disaster_id,),
            )
            hub_stock: Dict[int, Dict[int, int]] = {}
            for row in cur.fetchall():
                hub_stock.setdefault(row["hub_id"], {})[row["item_id"]] = int(row["qty_usable"])

            # Step 4: Camp-to-hub assignments and reachability blocks
            cur.execute(
                """
                SELECT camp_id, hub_id
                FROM camp_hub_assignments
                WHERE disaster_id = %s AND assigned_to IS NULL;
                """,
                (active_disaster_id,),
            )
            camp_assigned_hub = {r["camp_id"]: r["hub_id"] for r in cur.fetchall()}

            cur.execute(
                """
                SELECT camp_id, hub_id
                FROM camp_hub_blocks
                WHERE disaster_id = %s AND cleared_at IS NULL;
                """,
                (active_disaster_id,),
            )
            blocked_pairs = {(r["camp_id"], r["hub_id"]) for r in cur.fetchall()}

            # Step 5: Distances between open camps and active hubs in this disaster
            distances: Dict[Tuple[int, int], float] = {}
            cur.execute("SAVEPOINT allocation_distance_calc;")
            try:
                cur.execute(
                    """
                    SELECT dc.camp_id, dh.hub_id,
                           ST_Distance(
                             ST_SetSRID(ST_MakePoint(o.longitude, o.latitude), 4326)::geography,
                             ST_SetSRID(ST_MakePoint(c.longitude, c.latitude), 4326)::geography
                           ) AS metres
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    CROSS JOIN disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    WHERE dc.disaster_id = %s
                      AND dc.status = 'open'
                      AND dh.disaster_id = %s
                      AND dh.status = 'active';
                    """,
                    (active_disaster_id, active_disaster_id),
                )
                for row in cur.fetchall():
                    distances[(row["camp_id"], row["hub_id"])] = float(row["metres"])
                cur.execute("RELEASE SAVEPOINT allocation_distance_calc;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT allocation_distance_calc;")
                cur.execute("RELEASE SAVEPOINT allocation_distance_calc;")
                cur.execute(
                    """
                    SELECT c.camp_id, c.latitude, c.longitude
                    FROM disaster_camps dc
                    JOIN camps c ON dc.camp_id = c.camp_id
                    WHERE dc.disaster_id = %s AND dc.status = 'open';
                    """,
                    (active_disaster_id,),
                )
                camps_geo = {r["camp_id"]: (float(r["latitude"]), float(r["longitude"])) for r in cur.fetchall()}
                cur.execute(
                    """
                    SELECT dh.hub_id, o.latitude, o.longitude
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    WHERE dh.disaster_id = %s AND dh.status = 'active';
                    """,
                    (active_disaster_id,),
                )
                hubs_geo = {r["hub_id"]: (float(r["latitude"]), float(r["longitude"])) for r in cur.fetchall()}
                for cid, (clat, clon) in camps_geo.items():
                    for hid, (hlat, hlon) in hubs_geo.items():
                        distances[(cid, hid)] = calculate_haversine_metres(clat, clon, hlat, hlon)

        shortages: List[Dict[str, Any]] = []
        planned_allocations = plan_allocation(
            ranked_camp_ids=ranked_camp_ids,
            open_needs=open_needs,
            hub_stock=hub_stock,
            distances=distances,
            camp_scores=camp_scores,
            emergency_camp_ids=emergency_camp_ids,
            camp_assigned_hub=camp_assigned_hub,
            override_camp_ids=override_camp_ids,
            blocked_pairs=blocked_pairs,
            shortages_out=shortages,
        )

        persisted_allocations: List[Dict[str, int]] = []
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Deterministic stock row locks before deducting (prevents race conditions & negative stock)
            hub_item_pairs = sorted({(a["hub_id"], a["item_id"]) for a in planned_allocations})
            locked_stock: Dict[Tuple[int, int], int] = {}
            for hid, iid in hub_item_pairs:
                cur.execute(
                    """
                    SELECT qty_available
                    FROM stock
                    WHERE hub_id = %s AND item_id = %s
                    FOR UPDATE;
                    """,
                    (hid, iid),
                )
                s_row = cur.fetchone()
                locked_stock[(hid, iid)] = int(s_row["qty_available"]) if s_row else 0

            needed_by_hub_item: Dict[Tuple[int, int], int] = {}
            for a in planned_allocations:
                k = (a["hub_id"], a["item_id"])
                needed_by_hub_item[k] = needed_by_hub_item.get(k, 0) + a["qty"]
            for k, total_need in needed_by_hub_item.items():
                if locked_stock.get(k, 0) < total_need:
                    raise ValueError(
                        f"Concurrent stock change detected at Hub #{k[0]} Item #{k[1]}: "
                        f"available {locked_stock.get(k, 0)} < needed {total_need}."
                    )

            cur.execute(
                """
                INSERT INTO allocation_runs (disaster_id, priority_run_id, run_at, run_by, note)
                VALUES (%s, %s, now(), %s, %s)
                RETURNING run_id;
                """,
                (
                    active_disaster_id,
                    p_run_id,
                    user_id,
                    f"Fair allocation planned {len(planned_allocations)} batches",
                ),
            )
            alloc_run_id = cur.fetchone()["run_id"]

            affected_request_ids = set()

            def _req_item_net_ri(req_item: Dict[str, Any]) -> int:
                """Use SQL-computed net_ri when present; fall back for legacy mocks."""
                if req_item.get("net_ri") is not None:
                    return max(0, int(req_item["net_ri"]))
                return max(0, int(req_item["qty_requested"]) - int(req_item["qty_allocated"]))

            for item_alloc in planned_allocations:
                cid = item_alloc["camp_id"]
                hid = item_alloc["hub_id"]
                iid = item_alloc["item_id"]
                alloc_qty = item_alloc["qty"]

                # Lock FEFO batches and open requests before any stock or batch deduction
                cur.execute(
                    """
                    SELECT batch_id, donation_id, expiry_date, qty_remaining
                    FROM stock_batches
                    WHERE hub_id = %s
                      AND item_id = %s
                      AND qty_remaining > 0
                      AND (expiry_date IS NULL OR expiry_date >= CURRENT_DATE)
                    ORDER BY expiry_date ASC NULLS LAST, batch_id ASC
                    FOR UPDATE;
                    """,
                    (hid, iid),
                )
                candidate_batches = cur.fetchall()

                # Apportion across camp's open requests, oldest request first
                cur.execute(
                    """
                    SELECT r.request_id,
                           ri.request_item_id,
                           ri.qty_requested,
                           ri.qty_allocated,
                           GREATEST(0, (ri.qty_requested - ri.qty_allocated) - COALESCE(lp.pledged_qty, 0)) AS net_ri
                    FROM requests r
                    JOIN request_items ri ON r.request_id = ri.request_id
                    LEFT JOIN (
                        SELECT di.request_item_id,
                               SUM(di.qty) AS pledged_qty
                        FROM donations d
                        JOIN donation_items di ON d.donation_id = di.donation_id
                        WHERE d.disaster_id = %s
                          AND d.destination_type = 'camp'
                          AND d.status = 'pledged'
                          AND (d.expires_at IS NULL OR d.expires_at > now())
                          AND di.request_item_id IS NOT NULL
                        GROUP BY di.request_item_id
                    ) lp ON lp.request_item_id = ri.request_item_id
                    WHERE r.disaster_id = %s
                      AND r.camp_id = %s
                      AND r.is_draft = FALSE
                      AND ri.item_id = %s
                      AND ri.approval_status = 'approved'
                      AND r.status IN ('pending', 'partially_allocated')
                      AND (ri.qty_requested - ri.qty_allocated) > 0
                    ORDER BY r.escalated DESC, r.created_at ASC, r.request_id ASC
                    FOR UPDATE OF ri;
                    """,
                    (active_disaster_id, active_disaster_id, cid, iid),
                )
                open_req_items = cur.fetchall()

                total_open_here = sum(_req_item_net_ri(req_item) for req_item in open_req_items)
                total_batched_here = sum(
                    max(0, int(batch_row["qty_remaining"]))
                    for batch_row in candidate_batches
                )
                effective_qty = min(int(alloc_qty), total_open_here, total_batched_here)
                if effective_qty <= 0:
                    continue

                # Deduct hub stock
                cur.execute(
                    """
                    UPDATE stock
                    SET qty_available = qty_available - %s, updated_at = now()
                    WHERE hub_id = %s AND item_id = %s;
                    """,
                    (effective_qty, hid, iid),
                )

                qty_left_to_assign = effective_qty
                persisted_entry_qty = 0
                batch_cursor = 0
                current_batch_avail = int(candidate_batches[0]["qty_remaining"]) if candidate_batches else 0
                total_batch_taken_here = 0

                for req_item in open_req_items:
                    req_id = req_item["request_id"]
                    ri_id = req_item["request_item_id"]
                    needed_here = _req_item_net_ri(req_item)

                    assign_here = min(qty_left_to_assign, needed_here)
                    if assign_here > 0:
                        cur.execute(
                            """
                            UPDATE request_items
                            SET qty_allocated = qty_allocated + %s
                            WHERE request_item_id = %s;
                            """,
                            (assign_here, ri_id),
                        )

                        cur.execute(
                            """
                            INSERT INTO allocations (run_id, camp_id, hub_id, item_id, request_item_id, qty, status, created_at)
                            VALUES (%s, %s, %s, %s, %s, %s, 'planned', now())
                            RETURNING allocation_id;
                            """,
                            (alloc_run_id, cid, hid, iid, ri_id, assign_here),
                        )
                        alloc_id = cur.fetchone()["allocation_id"]

                        cur.execute(
                            """
                            INSERT INTO stock_movements (hub_id, item_id, change_qty, reason, donation_id, allocation_id, transfer_id, created_by, created_at)
                            VALUES (%s, %s, %s, 'allocation', NULL, %s, NULL, %s, now());
                            """,
                            (hid, iid, -assign_here, alloc_id, user_id),
                        )

                        take_rem = assign_here
                        while take_rem > 0 and batch_cursor < len(candidate_batches):
                            if current_batch_avail <= 0:
                                batch_cursor += 1
                                if batch_cursor < len(candidate_batches):
                                    current_batch_avail = int(candidate_batches[batch_cursor]["qty_remaining"])
                                continue
                            batch_row = candidate_batches[batch_cursor]
                            take_b = min(take_rem, current_batch_avail)
                            cur.execute(
                                "UPDATE stock_batches SET qty_remaining = qty_remaining - %s WHERE batch_id = %s;",
                                (take_b, batch_row["batch_id"]),
                            )
                            cur.execute(
                                """
                                INSERT INTO allocation_batches (
                                    allocation_id, batch_id, donation_id, expiry_date, qty
                                )
                                VALUES (%s, %s, %s, %s, %s);
                                """,
                                (
                                    alloc_id,
                                    batch_row["batch_id"],
                                    batch_row.get("donation_id"),
                                    batch_row.get("expiry_date"),
                                    take_b,
                                ),
                            )
                            current_batch_avail -= take_b
                            take_rem -= take_b
                            total_batch_taken_here += take_b
                            if current_batch_avail == 0:
                                batch_cursor += 1
                                if batch_cursor < len(candidate_batches):
                                    current_batch_avail = int(candidate_batches[batch_cursor]["qty_remaining"])

                        affected_request_ids.add(req_id)
                        qty_left_to_assign -= assign_here
                        persisted_entry_qty += assign_here

                    if qty_left_to_assign <= 0:
                        break

                if total_batch_taken_here != effective_qty or persisted_entry_qty != effective_qty:
                    raise ValueError(
                        f"Allocation batch reconciliation failed at Hub #{hid} Item #{iid}: "
                        f"batch takes ({total_batch_taken_here}) != effective_qty ({effective_qty})."
                    )

                if persisted_entry_qty > 0:
                    persisted_allocations.append(
                        {
                            "camp_id": cid,
                            "hub_id": hid,
                            "item_id": iid,
                            "qty": persisted_entry_qty,
                        }
                    )

            for req_id in affected_request_ids:
                cur.execute(
                    """
                    SELECT qty_requested, qty_allocated, approval_status
                    FROM request_items
                    WHERE request_id = %s;
                    """,
                    (req_id,),
                )
                items = cur.fetchall()
                all_fulfilled = all(
                    it["qty_allocated"] >= it["qty_requested"]
                    for it in items
                    if it["approval_status"] != "rejected"
                )
                any_allocated = any(it["qty_allocated"] > 0 for it in items)

                new_status = "fulfilled" if all_fulfilled else ("partially_allocated" if any_allocated else "pending")
                cur.execute(
                    "UPDATE requests SET status = %s WHERE request_id = %s;",
                    (new_status, req_id),
                )

        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return {
        "run_id": alloc_run_id,
        "disaster_id": active_disaster_id,
        "priority_run_id": p_run_id,
        "allocations_count": len(persisted_allocations),
        "allocations": persisted_allocations,
        "shortages": shortages,
    }
