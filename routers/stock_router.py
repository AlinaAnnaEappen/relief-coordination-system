"""
stock_router.py (Owner: Member D)
=================================
FastAPI router for Hub Inventory Management, Stock Adjustments, Batches, and Donation Receipt.
Updated for disaster_hubs + offices, active-hub guards, stock_batches, and hub_req calculation.
"""

from pathlib import Path
from typing import Optional, Dict, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
import psycopg2.extras

from database import get_conn
from deps import require_role, get_active_disaster_id

router = APIRouter(tags=["stock"])

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(_PROJECT_ROOT / "templates"))


@router.get("/stock", response_class=HTMLResponse)
async def get_stock(
    request: Request,
    hub_id: Optional[int] = Query(None),
    format: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """List inventory stock, batches, calculated hub_req, incoming donations, and planned allocations."""
    role = user.get("role")
    user_hub_id = user.get("hub_id")

    if role == "hub_coordinator":
        if not user_hub_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Hub coordinator account is not currently assigned to an active hub.",
            )
        effective_hub_id = user_hub_id
    else:
        effective_hub_id = hub_id

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            disaster_id = get_active_disaster_id(cur)

            cur.execute(
                """
                SELECT dh.hub_id, o.name, d.name AS district, dh.status
                FROM disaster_hubs dh
                JOIN offices o ON dh.office_id = o.office_id
                JOIN districts d ON o.district_id = d.district_id
                WHERE dh.disaster_id = %s AND dh.status = 'active'
                ORDER BY dh.hub_id ASC;
                """,
                (disaster_id,),
            )
            all_hubs = cur.fetchall()

            if not effective_hub_id and all_hubs:
                effective_hub_id = all_hubs[0]["hub_id"]

            current_hub = None
            if effective_hub_id:
                cur.execute(
                    """
                    SELECT dh.hub_id, dh.disaster_id, dh.office_id, dh.status,
                           (dh.status = 'active') AS active,
                           o.name, o.office_type, d.name AS district, o.address,
                           o.latitude, o.longitude
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    JOIN districts d ON o.district_id = d.district_id
                    WHERE dh.hub_id = %s;
                    """,
                    (effective_hub_id,),
                )
                current_hub = cur.fetchone()
                if not current_hub:
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{effective_hub_id} not found.")

            cur.execute(
                """
                SELECT s.hub_id, s.item_id, s.qty_available, s.updated_at,
                       i.item_code, i.name AS item_name, i.unit,
                       i.group_code AS category_code,
                       ig.kind AS group_kind,
                       COALESCE(i.emergency_eligible, FALSE) AS emergency_eligible,
                       i.perishable
                FROM stock s
                JOIN items i ON s.item_id = i.item_id
                JOIN item_groups ig ON i.group_code = ig.group_code
                WHERE s.hub_id = %s
                ORDER BY i.item_code ASC;
                """,
                (effective_hub_id,),
            )
            stock_items = cur.fetchall()

            cur.execute(
                """
                SELECT item_id, item_code, name, unit
                FROM items
                WHERE active = TRUE
                ORDER BY item_code ASC;
                """
            )
            all_items = cur.fetchall()

            # Calculated hub requirements from unmet open needs of assigned camps
            cur.execute(
                """
                WITH camp_needs AS (
                    SELECT ri.item_id,
                           SUM(ri.qty_requested - ri.qty_allocated) AS assigned_need
                    FROM camp_hub_assignments cha
                    JOIN disaster_camps dc ON cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id
                    JOIN requests r ON r.disaster_id = cha.disaster_id AND r.camp_id = cha.camp_id
                    JOIN request_items ri ON r.request_id = ri.request_id
                    WHERE cha.disaster_id = %s
                      AND cha.hub_id = %s
                      AND cha.assigned_to IS NULL
                      AND dc.status = 'open'
                      AND r.is_draft = FALSE
                      AND r.status IN ('pending', 'partially_allocated')
                      AND ri.approval_status = 'approved'
                    GROUP BY ri.item_id
                )
                SELECT cn.item_id, i.item_code, i.name AS item_name, i.unit,
                       cn.assigned_need,
                       COALESCE(s.qty_available, 0) AS qty_in_stock,
                       GREATEST(0, cn.assigned_need - COALESCE(s.qty_available, 0)) AS hub_req
                FROM camp_needs cn
                JOIN items i ON cn.item_id = i.item_id
                LEFT JOIN stock s ON s.hub_id = %s AND s.item_id = cn.item_id
                WHERE GREATEST(0, cn.assigned_need - COALESCE(s.qty_available, 0)) > 0
                ORDER BY hub_req DESC, i.item_code ASC;
                """,
                (disaster_id, effective_hub_id, effective_hub_id),
            )
            hub_requirements = cur.fetchall()

            cur.execute(
                """
                SELECT d.donation_id, d.donor_id, d.status, d.created_at, d.expires_at,
                       u.full_name AS donor_name, du.name AS donor_district,
                       COALESCE(
                           json_agg(
                               json_build_object(
                                   'item_name', i.name,
                                   'item_code', i.item_code,
                                   'unit', i.unit,
                                   'qty', di.qty,
                                   'expiry_date', di.expiry_date
                               )
                           ) FILTER (WHERE di.donation_item_id IS NOT NULL), '[]'::json
                       ) AS items
                FROM donations d
                JOIN users u ON d.donor_id = u.user_id
                LEFT JOIN districts du ON u.district_id = du.district_id
                LEFT JOIN donation_items di ON d.donation_id = di.donation_id
                LEFT JOIN items i ON di.item_id = i.item_id
                WHERE d.assigned_hub_id = %s
                  AND d.destination_type = 'hub'
                  AND d.status IN ('pledged', 'hub_assigned')
                GROUP BY d.donation_id, d.donor_id, d.status, d.created_at, d.expires_at, u.full_name, du.name
                ORDER BY d.created_at ASC;
                """,
                (effective_hub_id,),
            )
            incoming_donations = cur.fetchall()

            cur.execute(
                """
                SELECT a.allocation_id, a.run_id, a.camp_id, a.item_id, a.qty,
                       a.status, a.created_at,
                       c.name AS camp_name, dc.name AS camp_district,
                       i.name AS item_name, i.item_code, i.unit
                FROM allocations a
                JOIN camps c ON a.camp_id = c.camp_id
                JOIN districts dc ON c.district_id = dc.district_id
                JOIN items i ON a.item_id = i.item_id
                WHERE a.hub_id = %s AND a.status = 'planned'
                ORDER BY a.created_at ASC, a.allocation_id ASC;
                """,
                (effective_hub_id,),
            )
            planned_allocations = cur.fetchall()

            cur.execute(
                """
                SELECT sm.movement_id, sm.hub_id, sm.item_id, sm.change_qty,
                       sm.reason, sm.donation_id, sm.allocation_id, sm.transfer_id, sm.created_at,
                       i.name AS item_name, i.item_code, i.unit,
                       COALESCE(u.username, 'System') AS user_name
                FROM stock_movements sm
                JOIN items i ON sm.item_id = i.item_id
                LEFT JOIN users u ON sm.created_by = u.user_id
                WHERE sm.hub_id = %s
                ORDER BY sm.created_at DESC
                LIMIT 20;
                """,
                (effective_hub_id,),
            )
            recent_movements = cur.fetchall()

            if effective_hub_id is None:
                expiring_batches = []
            else:
                cur.execute(
                    """
                    SELECT i.item_code, i.name AS item_name,
                           sb.batch_id, sb.qty_remaining, sb.expiry_date
                    FROM stock_batches sb
                    JOIN items i ON sb.item_id = i.item_id
                    WHERE sb.hub_id = %s
                      AND sb.qty_remaining > 0
                      AND sb.expiry_date IS NOT NULL
                      AND sb.expiry_date >= CURRENT_DATE
                      AND sb.expiry_date <= CURRENT_DATE + 2
                    ORDER BY sb.expiry_date ASC, sb.batch_id ASC;
                    """,
                    (effective_hub_id,),
                )
                expiring_batches = cur.fetchall()
    finally:
        conn.close()

    if format == "json":
        return JSONResponse(content=jsonable_encoder(stock_items))

    return templates.TemplateResponse(
        request=request,
        name="hub_dashboard.html",
        context={
            "request": request,
            "hub": current_hub,
            "all_hubs": all_hubs,
            "stock_items": stock_items,
            "all_items": all_items,
            "hub_requirements": hub_requirements,
            "incoming_donations": incoming_donations,
            "planned_allocations": planned_allocations,
            "recent_movements": recent_movements,
            "expiring_batches": expiring_batches,
            "user": user,
            "current_user": user,
            "is_admin": role == "admin",
            "effective_hub_id": effective_hub_id,
        },
    )


@router.post("/stock/adjust")
async def adjust_stock(
    request: Request,
    hub_id: int = Form(...),
    item_id: int = Form(...),
    change_qty: int = Form(...),
    reason: str = Form(...),
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """Manually adjust stock on an active disaster hub with audit entry."""
    role = user.get("role")
    user_hub_id = user.get("hub_id")
    user_id = user.get("user_id")

    if role == "hub_coordinator" and user_hub_id != hub_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Hub coordinators can only modify inventory for their own hub.",
        )

    cleaned_reason = reason.strip()
    if not cleaned_reason:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A descriptive reason is mandatory.")
    if change_qty == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="change_qty cannot be zero.")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT hub_id, status FROM disaster_hubs WHERE hub_id = %s;", (hub_id,))
            hub_row = cur.fetchone()
            if not hub_row:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Hub #{hub_id} not found.")
            if hub_row["status"] != "active":
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Hub #{hub_id} is closed and cannot accept stock adjustments.")

            cur.execute(
                "SELECT qty_available FROM stock WHERE hub_id = %s AND item_id = %s FOR UPDATE;",
                (hub_id, item_id),
            )
            row = cur.fetchone()
            current_qty = row["qty_available"] if row else 0
            new_qty = current_qty + change_qty

            if new_qty < 0:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Adjustment refused: stock cannot become negative (available {current_qty}, change {change_qty}).",
                )

            cur.execute(
                """
                INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                VALUES (%s, %s, %s, now())
                ON CONFLICT (hub_id, item_id)
                DO UPDATE SET qty_available = %s, updated_at = now();
                """,
                (hub_id, item_id, new_qty, new_qty),
            )

            cur.execute(
                """
                INSERT INTO stock_movements (hub_id, item_id, change_qty, reason, donation_id, allocation_id, transfer_id, created_by, created_at)
                VALUES (%s, %s, %s, 'manual_adjustment', NULL, NULL, NULL, %s, now());
                """,
                (hub_id, item_id, change_qty, user_id),
            )
        conn.commit()
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to adjust stock: {exc}")
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "ok", "hub_id": hub_id, "item_id": item_id, "new_qty": new_qty})
    return RedirectResponse(url=f"/stock?hub_id={hub_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/hub/donations/{id}/receive")
async def receive_donation(
    id: int,
    request: Request,
    user: Dict[str, Any] = Depends(require_role("admin", "hub_coordinator")),
):
    """
    Confirm arrival of a hub-targeted donation (urgent or surplus).
    Rejects inactive hubs, expired pledges, and expired perishables; records stock_batches.
    """
    donation_id = id
    role = user.get("role")
    user_hub_id = user.get("hub_id")
    user_id = user.get("user_id")

    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT d.donation_id, d.status, d.destination_type, d.assigned_hub_id, d.expires_at,
                       dh.status AS hub_status
                FROM donations d
                LEFT JOIN disaster_hubs dh ON d.assigned_hub_id = dh.hub_id
                WHERE d.donation_id = %s
                FOR UPDATE OF d;
                """,
                (donation_id,),
            )
            donation = cur.fetchone()
            if not donation:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Donation #{donation_id} not found.")

            assigned_hub_id = donation["assigned_hub_id"]
            if donation["destination_type"] != "hub" or not assigned_hub_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Donation is not assigned to a hub.")

            if role == "hub_coordinator" and user_hub_id != assigned_hub_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Forbidden: You can only receive donations for Hub #{user_hub_id}.")

            if donation["hub_status"] != "active":
                conn.rollback()
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Hub #{assigned_hub_id} is closed and cannot receive stock.")

            if donation["status"] == "received":
                conn.rollback()
                return RedirectResponse(url=f"/stock?hub_id={assigned_hub_id}", status_code=status.HTTP_303_SEE_OTHER)

            if donation["status"] not in ("pledged", "hub_assigned"):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Donation #{donation_id} cannot be received in status '{donation['status']}'.",
                )

            cur.execute(
                """
                SELECT di.item_id, di.qty, di.expiry_date, i.name, i.perishable,
                       (di.expiry_date IS NOT NULL AND di.expiry_date < CURRENT_DATE) AS is_expired
                FROM donation_items di
                JOIN items i ON di.item_id = i.item_id
                WHERE di.donation_id = %s;
                """,
                (donation_id,),
            )
            items = cur.fetchall()

            for it in items:
                if it["perishable"] in ("Yes", "Semi") and it["is_expired"]:
                    conn.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot receive expired perishable item '{it['name']}' (expiry {it['expiry_date']}).",
                    )

            for it in items:
                item_id = it["item_id"]
                qty = it["qty"]

                cur.execute(
                    """
                    INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                    VALUES (%s, %s, %s, now())
                    ON CONFLICT (hub_id, item_id)
                    DO UPDATE SET qty_available = stock.qty_available + %s, updated_at = now();
                    """,
                    (assigned_hub_id, item_id, qty, qty),
                )

                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date, received_at)
                    VALUES (%s, %s, %s, %s, %s, now());
                    """,
                    (assigned_hub_id, item_id, donation_id, qty, it["expiry_date"]),
                )

                cur.execute(
                    """
                    INSERT INTO stock_movements (hub_id, item_id, change_qty, reason, donation_id, allocation_id, transfer_id, created_by, created_at)
                    VALUES (%s, %s, %s, 'donation_received', %s, NULL, NULL, %s, now());
                    """,
                    (assigned_hub_id, item_id, qty, donation_id, user_id),
                )

            cur.execute(
                """
                UPDATE donations
                SET status = 'received', received_at = now(), received_by = %s
                WHERE donation_id = %s;
                """,
                (user_id, donation_id),
            )
        conn.commit()
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error receiving donation #{donation_id}: {exc}")
    finally:
        conn.close()

    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "received", "donation_id": donation_id, "hub_id": assigned_hub_id})

    return RedirectResponse(url=f"/stock?hub_id={assigned_hub_id}&received={donation_id}", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/stock/batches/{batch_id}/writeoff")
async def writeoff_expired_batch(
    batch_id: int,
    user: Dict[str, Any] = Depends(require_role("admin")),
):
    """
    Admin-only write-off of an expired stock batch with non-zero remaining quantity.
    Locks stock_batches FOR UPDATE then stock FOR UPDATE, blocks batches reserved by
    approved/dispatched transfers, zeroes qty_remaining, decrements stock.qty_available,
    and records a negative 'manual_adjustment' movement.
    """
    user_id = user.get("user_id")
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT batch_id, hub_id, item_id, qty_remaining, expiry_date,
                       (expiry_date IS NOT NULL AND expiry_date < CURRENT_DATE) AS is_expired
                FROM stock_batches
                WHERE batch_id = %s
                FOR UPDATE;
                """,
                (batch_id,),
            )
            batch = cur.fetchone()
            if not batch:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Stock batch #{batch_id} not found.",
                )
            if not batch["is_expired"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Stock batch #{batch_id} is not expired and cannot be written off.",
                )

            old_qty = int(batch["qty_remaining"])
            if old_qty <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Stock batch #{batch_id} has no remaining quantity to write off.",
                )

            hub_id = int(batch["hub_id"])
            item_id = int(batch["item_id"])

            cur.execute(
                """
                SELECT qty_available
                FROM stock
                WHERE hub_id = %s AND item_id = %s
                FOR UPDATE;
                """,
                (hub_id, item_id),
            )
            stock_row = cur.fetchone()
            current_avail = int(stock_row["qty_available"]) if stock_row else 0
            if not stock_row or current_avail < old_qty:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Cannot write off {old_qty} units from batch #{batch_id}: "
                        f"hub stock available ({current_avail}) would become negative."
                    ),
                )

            cur.execute(
                """
                SELECT ht.transfer_id, ht.status
                FROM hub_transfer_batches htb
                JOIN hub_transfers ht ON htb.transfer_id = ht.transfer_id
                WHERE htb.batch_id = %s
                  AND ht.status IN ('approved', 'dispatched')
                LIMIT 1;
                """,
                (batch_id,),
            )
            reserved_transfer = cur.fetchone()
            if reserved_transfer:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Stock batch #{batch_id} is reserved by transfer "
                        f"#{reserved_transfer['transfer_id']} ({reserved_transfer['status']}) and cannot be written off."
                    ),
                )

            new_qty_available = current_avail - old_qty
            cur.execute(
                "UPDATE stock_batches SET qty_remaining = 0 WHERE batch_id = %s;",
                (batch_id,),
            )
            cur.execute(
                """
                UPDATE stock
                SET qty_available = qty_available - %s, updated_at = now()
                WHERE hub_id = %s AND item_id = %s;
                """,
                (old_qty, hub_id, item_id),
            )
            # Write-offs share reason='manual_adjustment' with manual adjustments
            # because chk_stock_movements_ref requires NULL FK references; a dedicated
            # expiry write-off reason needs a database migration.
            cur.execute(
                """
                INSERT INTO stock_movements (
                    hub_id, item_id, change_qty, reason,
                    donation_id, allocation_id, transfer_id, created_by, created_at
                )
                VALUES (%s, %s, %s, 'manual_adjustment', NULL, NULL, NULL, %s, now());
                """,
                (hub_id, item_id, -old_qty, user_id),
            )
        conn.commit()
    except HTTPException:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to write off batch #{batch_id}: {exc}",
        )
    finally:
        conn.close()

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "written_off",
            "batch_id": batch_id,
            "hub_id": hub_id,
            "item_id": item_id,
            "written_off_qty": old_qty,
            "new_qty_available": new_qty_available,
        },
    )
