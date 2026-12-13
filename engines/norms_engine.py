"""
norms_engine.py (Owner: Member B)
=================================

Pure deterministic Sphere-norm calculation for 6 AM daily draft requisitions.
No database connections, no HTTP/web imports, and no scheduler or insert side effects.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING
from typing import Any, Dict, Iterable, List

# ---------------------------------------------------------------------------
# Rate Table Access (Single Source of Truth: docs/SPHERE_NORMS.md mirrored in
# engines/forecast_engine.py -> SPHERE_NORMS).
# ---------------------------------------------------------------------------
from engines.forecast_engine import SPHERE_NORMS

AUTO_DRAFT_ELIGIBLE_STATUSES = (
    "PUBLISHED_SPHERE_2018",
    "PUBLISHED_NDMA",
    "PUBLISHED_KERALA_STD",
    "DERIVED",
)


def _get_norm_table() -> Dict[str, Dict[str, Any]]:
    """Return the read-only norms catalog mirroring docs/SPHERE_NORMS.md."""
    return SPHERE_NORMS


def _ceil_qty(occupancy: int, per_person_rate: Any) -> int:
    """Compute ceil(occupancy * per_person_rate) using exact Decimal arithmetic."""
    product = Decimal(str(occupancy)) * Decimal(str(per_person_rate))
    return int(product.to_integral_value(rounding=ROUND_CEILING))


def compute_daily_draft_items(
    camp_snapshot: Dict[str, Any],
    catalog_items: Iterable[Dict[str, Any]],
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Pure function computing deterministic 6 AM daily draft line items.

    Returns:
        {
            "items": [
                {"item_id": int, "item_code": str, "qty": int, "rate_source": str},
                ...
            ],
            "skipped": [
                {"item_id": int, "item_code": str, "item_type": str, "norm_status": str | None, "reason": str},
                ...
            ],
        }
    """
    occupancy = int(camp_snapshot.get("occupancy") or 0)
    if occupancy <= 0:
        return {"items": [], "skipped": []}

    norm_table = _get_norm_table()
    sorted_catalog = sorted(
        catalog_items,
        key=lambda row: (int(row.get("item_id") or 0), str(row.get("item_code") or "")),
    )

    draft_items: List[Dict[str, Any]] = []
    skipped_items: List[Dict[str, Any]] = []

    for item in sorted_catalog:
        item_id = int(item["item_id"])
        item_code = str(item.get("item_code") or "").strip()
        item_type = str(item.get("item_type") or "")
        requires_approval = str(item.get("requires_approval") or "No").strip().lower() in ("yes", "true", "1")
        active = item.get("active", True)

        if active is False:
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": None,
                "reason": "Item is inactive",
            })
            continue

        if item_type != "Consumable":
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": None,
                "reason": f"Excluded non-consumable item_type='{item_type}' (requested manually by officer)",
            })
            continue

        if requires_approval:
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": None,
                "reason": "Requires admin approval; excluded from unattended 6 AM auto-drafts",
            })
            continue

        norm = norm_table.get(item_code)
        if not norm:
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": None,
                "reason": "No entry in docs/SPHERE_NORMS.md",
            })
            continue

        norm_status = norm.get("norm_status")
        if norm_status not in AUTO_DRAFT_ELIGIBLE_STATUSES:
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": norm_status,
                "reason": f"Excluded norm_status='{norm_status}' ({norm.get('source', '')})",
            })
            continue

        rate = norm.get("planning_value_per_person_per_day")
        if rate is None or Decimal(str(rate)) <= 0:
            skipped_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "item_type": item_type,
                "norm_status": norm_status,
                "reason": "No numeric per-person daily rate in docs/SPHERE_NORMS.md",
            })
            continue

        qty = _ceil_qty(occupancy, rate)
        if qty > 0:
            draft_items.append({
                "item_id": item_id,
                "item_code": item_code,
                "qty": qty,
                "rate_source": f"{norm_status} ({norm.get('source', '')})",
            })

    return {"items": draft_items, "skipped": skipped_items}
