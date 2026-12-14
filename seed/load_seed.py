"""
load_seed.py (Owner: Member C)
===============================
Standard Seed Data Loader for DisasterReliefMVP.

Loads test seed datasets into PostgreSQL in the exact required foreign-key sequence:
    1. Items (seed_items.csv)
    2. Camps (seed_camps.csv)
    3. Hubs (seed_hubs.csv)
    4. Users (seed/seed_users.py or fallback test users)
    5. Stock (seed_stock.csv)
    6. Requests & Request Items (seed_requests.csv)

Supports:
    --only items : Loads ONLY the item catalog (for Member B)
    --dry-run / --validate : Validates all CSV rows and foreign key integrity without connecting to DB

Reference: DisasterReliefMVP Team Guide - Section 7, 11 (Task C1)
"""

import argparse
import calendar
import csv
from datetime import date
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

SEED_DIR = os.path.dirname(__file__)


def get_db_connection():
    """
    Attempts to acquire a database connection:
    1. First tries to import get_conn() from database.py (Member A's module).
    2. Falls back to reading DATABASE_URL from .env or os.environ via psycopg2.
    Returns the connection or None if unavailable.
    """
    try:
        from database import get_conn
        return get_conn()
    except ImportError:
        pass

    try:
        import psycopg2
        from dotenv import load_dotenv
        # Load .env from project root if it exists
        load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
        db_url = os.environ.get("DATABASE_URL")
        if db_url:
            return psycopg2.connect(db_url)
    except Exception:
        pass

    return None


def read_csv(filename: str) -> List[Dict[str, str]]:
    """Reads a CSV file from the seed directory into a list of row dictionaries."""
    filepath = os.path.join(SEED_DIR, filename)
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Seed file not found: {filepath}")
    with open(filepath, mode="r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)


def validate_seed_data() -> Dict[str, Any]:
    """
    Validates CSV formats, headers, and foreign-key references across all seed files.
    Returns a dictionary of loaded and validated rows.
    """
    items = read_csv("seed_items.csv")
    camps = read_csv("seed_camps.csv")
    hubs = read_csv("seed_hubs.csv")
    stock = read_csv("seed_stock.csv")
    requests = read_csv("seed_requests.csv")

    item_codes = {r["item_code"] for r in items}
    camp_ids = {int(r["camp_id"]) for r in camps}
    hub_ids = {int(r["hub_id"]) for r in hubs}

    # Verify stock foreign keys
    for row in stock:
        hid = int(row["hub_id"])
        icode = row["item_code"]
        if hid not in hub_ids:
            raise ValueError(f"Stock references unknown hub_id: {hid}")
        if icode not in item_codes:
            raise ValueError(f"Stock references unknown item_code: {icode}")

    # Verify request foreign keys
    unique_requests = set()
    for row in requests:
        cid = int(row["camp_id"])
        icode = row["item_code"]
        rid = int(row["request_id"])
        unique_requests.add(rid)
        if cid not in camp_ids:
            raise ValueError(f"Request references unknown camp_id: {cid}")
        if icode not in item_codes:
            raise ValueError(f"Request references unknown item_code: {icode}")

    return {
        "items": items,
        "camps": camps,
        "hubs": hubs,
        "stock": stock,
        "requests": requests,
        "unique_requests_count": len(unique_requests),
    }


GROUP_NAMES = {
    "FW": "Food & Water",
    "CB": "Clothing & Bedding",
    "SH": "Sanitation & Hygiene",
    "MF": "Medical / First Aid",
    "KU": "Kitchen & Utensils",
    "SU": "Shelter & Utility",
    "SG": "Special Groups",
    "CA": "Communication & Administration",
    "SS": "Safety & Security",
    "WI": "Waste & WASH Infrastructure",
    "PR": "Psychosocial & Recreation",
    "LV": "Livestock & Pets",
    "RC": "Recovery & Cleaning",
    "TL": "Transport & Logistics",
}


def seed_item_groups_table(conn, items: List[Dict[str, str]]) -> int:
    """Seeds canonical item_groups from catalog rows."""
    seen_groups: Dict[str, str] = {}
    for r in items:
        code = r["group_code"].strip()
        kind = r.get("group_kind", "core").strip().lower()
        if code and code not in seen_groups:
            seen_groups[code] = kind

    with conn.cursor() as cur:
        for code, kind in seen_groups.items():
            name = GROUP_NAMES.get(code, code)
            cur.execute(
                """
                INSERT INTO item_groups (group_code, name, kind)
                VALUES (%s, %s, %s)
                ON CONFLICT (group_code) DO UPDATE SET
                    name = EXCLUDED.name,
                    kind = EXCLUDED.kind;
                """,
                (code, name, kind),
            )
    return len(seen_groups)


def seed_districts_table(conn, camps: List[Dict[str, str]], hubs: List[Dict[str, str]]) -> Dict[str, int]:
    """Seeds canonical districts table and returns {district_name: district_id}."""
    names = sorted({
        *(r["district"].strip() for r in camps if r.get("district", "").strip()),
        *(r["district"].strip() for r in hubs if r.get("district", "").strip()),
        "Alappuzha",
    })
    with conn.cursor() as cur:
        for name in names:
            cur.execute(
                """
                INSERT INTO districts (name)
                VALUES (%s)
                ON CONFLICT (name) DO NOTHING;
                """,
                (name,),
            )
        cur.execute("SELECT name, district_id FROM districts;")
        return {row[0]: row[1] for row in cur.fetchall()}


def seed_items_table(conn, items: List[Dict[str, str]]) -> int:
    """Inserts item records into the normalized items table (referencing item_groups)."""
    seed_item_groups_table(conn, items)
    with conn.cursor() as cur:
        for r in items:
            perishable = r.get("perishable", "No").strip()
            requires_approval = r.get("requires_approval", "No").strip()
            emergency_eligible = r.get("emergency_eligible", "no").strip().lower() in ("true", "1", "yes")

            cur.execute(
                """
                INSERT INTO items (
                    item_code, name, group_code, unit,
                    item_type, perishable, requires_approval, emergency_eligible,
                    notes, active
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (item_code) DO UPDATE SET
                    name = EXCLUDED.name,
                    group_code = EXCLUDED.group_code,
                    unit = EXCLUDED.unit,
                    item_type = EXCLUDED.item_type,
                    perishable = EXCLUDED.perishable,
                    requires_approval = EXCLUDED.requires_approval,
                    emergency_eligible = EXCLUDED.emergency_eligible,
                    notes = EXCLUDED.notes;
                """,
                (
                    r["item_code"],
                    r["name"],
                    r["group_code"],
                    r["unit"],
                    r.get("item_type", "Consumable"),
                    perishable,
                    requires_approval,
                    emergency_eligible,
                    r.get("notes") or None,
                ),
            )
    return len(items)



def ensure_active_disaster(conn) -> int:
    """Ensures disaster_id = 1 exists and is active cleanly."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO disasters (disaster_id, name, disaster_type, status)
            VALUES (1, 'Kerala Flood Relief 2026', 'flood', 'active')
            ON CONFLICT (disaster_id) DO NOTHING;
            """
        )
        cur.execute("SELECT setval(pg_get_serial_sequence('disasters', 'disaster_id'), COALESCE((SELECT MAX(disaster_id) FROM disasters), 1));")
    return 1


def seed_camps_table(conn, camps: List[Dict[str, str]], district_map: Optional[Dict[str, int]] = None) -> int:
    """Inserts permanent shelter locations into camps and activates initial disaster_camps."""
    disaster_id = ensure_active_disaster(conn)
    with conn.cursor() as cur:
        if district_map is None:
            cur.execute("SELECT name, district_id FROM districts;")
            district_map = {row[0]: row[1] for row in cur.fetchall()}

        for r in camps:
            last_supply = r.get("last_supply_at") or None
            dist_name = r["district"].strip()
            dist_id = district_map[dist_name]
            cid = int(r["camp_id"])
            occ = int(r.get("occupancy", 0))
            children = int(r.get("children_count", 0))
            elderly = int(r.get("elderly_count", 0))
            pregnant = int(r.get("pregnant_count", 0))
            disabled = int(r.get("disabled_count", 0))
            dmg = int(r.get("damage_level", 1))
            acc = int(r.get("access_difficulty", 1))

            raw_cap = str(r.get("capacity", "")).strip()
            cap_val = int(raw_cap) if raw_cap else None
            raw_df = str(r.get("disabled_friendly", "")).strip().lower()
            disabled_friendly_val = True if raw_df == "true" else (False if raw_df == "false" else None)

            cur.execute(
                """
                INSERT INTO camps (
                    camp_id, name, district_id, lsg, village, camp_type, disabled_friendly,
                    address, latitude, longitude, capacity
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (camp_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    district_id = EXCLUDED.district_id,
                    lsg = EXCLUDED.lsg,
                    village = EXCLUDED.village,
                    camp_type = EXCLUDED.camp_type,
                    disabled_friendly = EXCLUDED.disabled_friendly,
                    address = EXCLUDED.address,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude,
                    capacity = EXCLUDED.capacity;
                """,
                (
                    cid,
                    r["name"],
                    dist_id,
                    r.get("lsg") or None,
                    r.get("village") or None,
                    r.get("camp_type") or None,
                    disabled_friendly_val,
                    r.get("address") or None,
                    float(r["latitude"]),
                    float(r["longitude"]),
                    cap_val,
                ),
            )

            dc_status = "closed" if r.get("status", "active").strip().lower() == "closed" else "open"
            if cid <= 6 or occ > 0 or dmg > 1 or acc > 1:
                cur.execute(
                    """
                    INSERT INTO disaster_camps (
                        disaster_id, camp_id, status, occupancy, children_count,
                        elderly_count, pregnant_count, disabled_count, damage_level,
                        access_difficulty, last_supply_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (disaster_id, camp_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        occupancy = EXCLUDED.occupancy,
                        children_count = EXCLUDED.children_count,
                        elderly_count = EXCLUDED.elderly_count,
                        pregnant_count = EXCLUDED.pregnant_count,
                        disabled_count = EXCLUDED.disabled_count,
                        damage_level = EXCLUDED.damage_level,
                        access_difficulty = EXCLUDED.access_difficulty,
                        last_supply_at = EXCLUDED.last_supply_at;
                    """,
                    (disaster_id, cid, dc_status, occ, children, elderly, pregnant, disabled, dmg, acc, last_supply),
                )

            if occ > 0 or dmg > 1 or acc > 1:
                cur.execute(
                    """
                    INSERT INTO camp_daily_updates (
                        disaster_id, camp_id, update_date, occupancy, children_count, elderly_count,
                        pregnant_count, disabled_count, damage_level, access_difficulty
                    ) VALUES (%s, %s, CURRENT_DATE, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (disaster_id, camp_id, update_date) DO NOTHING;
                    """,
                    (disaster_id, cid, occ, children, elderly, pregnant, disabled, dmg, acc),
                )
        cur.execute("SELECT setval('camps_camp_id_seq', (SELECT COALESCE(MAX(camp_id), 1) FROM camps));")
    return len(camps)


def seed_hubs_table(conn, hubs: List[Dict[str, str]], district_map: Optional[Dict[str, int]] = None) -> int:
    """Seeds permanent offices and activates them in disaster_hubs for disaster_id = 1."""
    disaster_id = ensure_active_disaster(conn)
    with conn.cursor() as cur:
        if district_map is None:
            cur.execute("SELECT name, district_id FROM districts;")
            district_map = {row[0]: row[1] for row in cur.fetchall()}

        for r in hubs:
            active = r.get("active", "true").lower() in ("true", "1", "yes")
            hid = int(r["hub_id"])
            dist_id = district_map[r["district"].strip()]

            cur.execute(
                """
                INSERT INTO offices (
                    office_id, name, office_type, district_id, address, latitude, longitude, active
                ) VALUES (%s, %s, 'Government Supply Depot', %s, %s, %s, %s, TRUE)
                ON CONFLICT (office_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    district_id = EXCLUDED.district_id,
                    latitude = EXCLUDED.latitude,
                    longitude = EXCLUDED.longitude;
                """,
                (hid, r["name"], dist_id, r.get("address"), float(r["latitude"]), float(r["longitude"])),
            )

            hub_status = "active" if active else "closed"
            cur.execute(
                """
                INSERT INTO disaster_hubs (hub_id, disaster_id, office_id, status)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (hub_id) DO UPDATE SET
                    disaster_id = EXCLUDED.disaster_id,
                    office_id = EXCLUDED.office_id,
                    status = EXCLUDED.status;
                """,
                (hid, disaster_id, hid, hub_status),
            )

        cur.execute("SELECT setval(pg_get_serial_sequence('offices', 'office_id'), COALESCE((SELECT MAX(office_id) FROM offices), 1));")
        cur.execute("SELECT setval(pg_get_serial_sequence('disaster_hubs', 'hub_id'), COALESCE((SELECT MAX(hub_id) FROM disaster_hubs), 1));")

        # Assign open camps to nearest active hub
        cur.execute(
            """
            INSERT INTO camp_hub_assignments (disaster_id, camp_id, hub_id)
            SELECT
                dc.disaster_id,
                dc.camp_id,
                (
                    SELECT dh.hub_id
                    FROM disaster_hubs dh
                    JOIN offices o ON dh.office_id = o.office_id
                    WHERE dh.disaster_id = dc.disaster_id AND dh.status = 'active'
                    ORDER BY ((c.latitude - o.latitude)^2 + (c.longitude - o.longitude)^2) ASC, dh.hub_id ASC
                    LIMIT 1
                )
            FROM disaster_camps dc
            JOIN camps c ON dc.camp_id = c.camp_id
            WHERE dc.disaster_id = %s AND dc.status = 'open'
              AND NOT EXISTS (
                  SELECT 1 FROM camp_hub_assignments cha
                  WHERE cha.disaster_id = dc.disaster_id AND cha.camp_id = dc.camp_id AND cha.assigned_to IS NULL
              );
            """,
            (disaster_id,),
        )
    return len(hubs)


def seed_users_fallback(conn, district_map: Optional[Dict[str, int]] = None) -> int:
    """Seeds users without permanent camp_id/hub_id and populates temporary assignment tables."""
    try:
        import seed.seed_users as su
        if hasattr(su, "seed_users"):
            return su.seed_users(conn)
    except Exception:
        pass

    disaster_id = ensure_active_disaster(conn)
    test_users = [
        ("admin1", "District Admin Control Room", "admin", None, None, None),
        ("officer1", "Kaithottukonam Camp Officer", "camp_officer", 1, None, None),
        ("hub1", "Alappuzha Hub Coordinator", "hub_coordinator", None, 1, None),
        ("donor1", "Test Relief Donor", "donor", None, None, "Alappuzha"),
    ]
    test_hash = "$2b$12$e80MvQ0108u7c8FqTq8Q4eL3sB1Dk9P1A0X9M2W7F4G6H8J0K2L4"

    count = 0
    with conn.cursor() as cur:
        if district_map is None:
            cur.execute("SELECT name, district_id FROM districts;")
            district_map = {row[0]: row[1] for row in cur.fetchall()}

        for username, full_name, role, camp_id, hub_id, district in test_users:
            dist_id = district_map.get(district) if district else None
            cur.execute(
                """
                INSERT INTO users (username, full_name, password_hash, role, district_id, active)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (username) DO UPDATE SET
                    role = EXCLUDED.role,
                    district_id = EXCLUDED.district_id
                RETURNING user_id;
                """,
                (username, full_name, test_hash, role, dist_id),
            )
            uid = cur.fetchone()[0]
            if camp_id is not None and role == "camp_officer":
                cur.execute(
                    """
                    INSERT INTO camp_officer_assignments (disaster_id, user_id, camp_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT DO NOTHING;
                    """,
                    (disaster_id, uid, camp_id),
                )
            if hub_id is not None and role == "hub_coordinator":
                cur.execute(
                    """
                    INSERT INTO hub_coordinator_assignments (disaster_id, user_id, hub_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT DO NOTHING;
                    """,
                    (disaster_id, uid, hub_id),
                )
            count += 1
    return count


def seed_stock_table(conn, stock: List[Dict[str, str]]) -> int:
    """Inserts initial inventory records into the stock table."""
    with conn.cursor() as cur:
        # Build item_code -> item_id lookup
        cur.execute("SELECT item_code, item_id FROM items;")
        code_to_id = {row[0]: row[1] for row in cur.fetchall()}

        for r in stock:
            hid = int(r["hub_id"])
            item_code = r["item_code"]
            qty = int(r["qty_available"])
            item_id = code_to_id.get(item_code)
            if not item_id:
                continue

            cur.execute(
                """
                INSERT INTO stock (hub_id, item_id, qty_available, updated_at)
                VALUES (%s, %s, %s, NOW())
                ON CONFLICT (hub_id, item_id) DO UPDATE SET
                    qty_available = EXCLUDED.qty_available,
                    updated_at = NOW();
                """,
                (hid, item_id, qty),
            )
    return len(stock)


def _add_months(base_date: date, months: int) -> date:
    """Add calendar months cleanly without external dateutil dependency."""
    total_months = base_date.year * 12 + (base_date.month - 1) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base_date.day, last_day))


def _expiry_windows_for_item(item_code: str, perishable: str) -> Optional[Tuple[int, int]]:
    """
    Return (early_months, late_months) relative to CURRENT_DATE for perishable/semi items,
    or None for non-perishable items (expiry_date NULL).
    """
    if perishable == "No":
        return None
    if item_code == "FW19":
        return (4, 10)
    if item_code == "SG17":
        return (6, 12)
    if item_code.startswith("MF"):
        return (9, 18)
    return (4, 10) if perishable == "Semi" else (6, 12)


def seed_stock_batches_table(conn) -> Dict[str, Any]:
    """
    Idempotently seed FEFO-ready ``stock_batches`` rows for existing ``stock`` rows.

    Rules:
    - Never alters ``stock.qty_available``, ``camps``, or ``items``.
    - Only seeds ``(hub_id, item_id)`` pairs with ``qty_available > 0`` and zero
      existing ``stock_batches`` rows.
    - If a pair already has batches whose sum differs from ``stock.qty_available``,
      it is left untouched and reported in ``mismatches``.
    - Non-perishables (``'No'``): 1 batch with ``expiry_date = NULL``.
    - Perishables (``'Yes'``, ``'Semi'``): 2 batches summing to ``qty_available``
      (smaller batch earlier, larger batch later); single batch at later expiry
      if ``qty_available == 1``.
    """
    inserted_rows = 0
    pairs_seeded = 0
    skipped_existing = 0
    mismatches: List[Dict[str, Any]] = []

    with conn.cursor() as cur:
        cur.execute("SELECT CURRENT_DATE;")
        current_dt = cur.fetchone()[0]

        cur.execute(
            """
            SELECT
                s.hub_id,
                s.item_id,
                i.item_code,
                i.perishable,
                s.qty_available,
                COALESCE(b.batch_count, 0) AS batch_count,
                COALESCE(b.batch_sum, 0) AS batch_sum
            FROM stock s
            JOIN items i ON s.item_id = i.item_id
            LEFT JOIN (
                SELECT
                    hub_id,
                    item_id,
                    COUNT(*) AS batch_count,
                    COALESCE(SUM(qty_remaining), 0) AS batch_sum
                FROM stock_batches
                GROUP BY hub_id, item_id
            ) b ON b.hub_id = s.hub_id AND b.item_id = s.item_id
            ORDER BY s.hub_id ASC, s.item_id ASC;
            """
        )
        rows = cur.fetchall()

        for hub_id, item_id, item_code, perishable, qty_avail, batch_count, batch_sum in rows:
            qty_avail = int(qty_avail)
            batch_count = int(batch_count)
            batch_sum = int(batch_sum)

            if batch_count > 0:
                skipped_existing += 1
                if batch_sum != qty_avail:
                    mismatches.append(
                        {
                            "hub_id": int(hub_id),
                            "item_id": int(item_id),
                            "item_code": str(item_code),
                            "stock_qty": qty_avail,
                            "batch_sum": batch_sum,
                            "batch_count": batch_count,
                        }
                    )
                continue

            if qty_avail <= 0:
                continue

            windows = _expiry_windows_for_item(str(item_code), str(perishable))
            if windows is None:
                batches = [(qty_avail, None)]
            else:
                early_months, late_months = windows
                late_exp = _add_months(current_dt, late_months)
                if qty_avail == 1:
                    batches = [(1, late_exp)]
                else:
                    early_exp = _add_months(current_dt, early_months)
                    early_qty = max(1, qty_avail // 3)
                    if early_qty >= qty_avail:
                        early_qty = 1
                    late_qty = qty_avail - early_qty
                    batches = [(early_qty, early_exp), (late_qty, late_exp)]

            for batch_qty, expiry_dt in batches:
                cur.execute(
                    """
                    INSERT INTO stock_batches (hub_id, item_id, donation_id, qty_remaining, expiry_date)
                    VALUES (%s, %s, NULL, %s, %s);
                    """,
                    (int(hub_id), int(item_id), int(batch_qty), expiry_dt),
                )
                inserted_rows += 1
            pairs_seeded += 1

    return {
        "inserted_rows": inserted_rows,
        "pairs_seeded": pairs_seeded,
        "skipped_existing": skipped_existing,
        "mismatches": mismatches,
    }


def validate_stock_batches_balance(conn) -> List[Dict[str, Any]]:
    """
    Verify ``stock.qty_available == SUM(stock_batches.qty_remaining)`` for every
    ``(hub_id, item_id)`` pair across ``stock`` and ``stock_batches``.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                COALESCE(s.hub_id, b.hub_id) AS hub_id,
                COALESCE(s.item_id, b.item_id) AS item_id,
                COALESCE(i.item_code, '') AS item_code,
                COALESCE(s.qty_available, 0) AS stock_qty,
                COALESCE(b.batch_sum, 0) AS batch_sum
            FROM stock s
            FULL OUTER JOIN (
                SELECT hub_id, item_id, COALESCE(SUM(qty_remaining), 0) AS batch_sum
                FROM stock_batches
                GROUP BY hub_id, item_id
            ) b ON b.hub_id = s.hub_id AND b.item_id = s.item_id
            LEFT JOIN items i ON i.item_id = COALESCE(s.item_id, b.item_id)
            WHERE COALESCE(s.qty_available, 0) <> COALESCE(b.batch_sum, 0)
            ORDER BY hub_id ASC, item_id ASC;
            """
        )
        return [
            {
                "hub_id": int(r[0]),
                "item_id": int(r[1]),
                "item_code": str(r[2]),
                "stock_qty": int(r[3]),
                "batch_sum": int(r[4]),
            }
            for r in cur.fetchall()
        ]


def seed_requests_tables(conn, request_rows: List[Dict[str, str]]) -> tuple[int, int]:
    """
    Inserts requests and their associated request_items into the database.
    Groups request lines by request_id.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT item_code, item_id FROM items;")
        code_to_id = {row[0]: row[1] for row in cur.fetchall()}

        # Group rows by request_id
        grouped = {}
        for r in request_rows:
            rid = int(r["request_id"])
            if rid not in grouped:
                grouped[rid] = {
                    "camp_id": int(r["camp_id"]),
                    "submitted_by": int(r.get("submitted_by", 2)),
                    "status": r.get("status", "pending"),
                    "escalated": r.get("escalated", "false").lower() in ("true", "1", "yes"),
                    "comment": r.get("comment", ""),
                    "created_at": r.get("created_at"),
                    "items": [],
                }
            grouped[rid]["items"].append((r["item_code"], int(r["qty_requested"])))

        total_requests = 0
        total_items = 0

        for rid, req in grouped.items():
            cur.execute(
                """
                INSERT INTO requests (request_id, disaster_id, camp_id, submitted_by, status, escalated, comment, created_at)
                VALUES (%s, 1, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (request_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    escalated = EXCLUDED.escalated,
                    comment = EXCLUDED.comment;
                """,
                (
                    rid,
                    req["camp_id"],
                    req["submitted_by"],
                    req["status"],
                    req["escalated"],
                    req["comment"],
                    req["created_at"],
                ),
            )
            total_requests += 1

            for item_code, qty in req["items"]:
                iid = code_to_id.get(item_code)
                if not iid:
                    continue
                cur.execute(
                    """
                    INSERT INTO request_items (request_id, item_id, qty_requested, qty_allocated)
                    VALUES (%s, %s, %s, 0)
                    ON CONFLICT (request_id, item_id) DO UPDATE SET
                        qty_requested = EXCLUDED.qty_requested;
                    """,
                    (rid, iid, qty),
                )
                total_items += 1

        cur.execute("SELECT setval('requests_request_id_seq', (SELECT COALESCE(MAX(request_id), 1) FROM requests));")
        return total_requests, total_items


def main():
    parser = argparse.ArgumentParser(description="DisasterReliefMVP Seed Data Loader")
    parser.add_argument(
        "--only",
        choices=["items", "batches"],
        help="Load only a specific dataset (e.g. --only items, --only batches)",
    )
    parser.add_argument("--validate", "--dry-run", action="store_true", help="Validate CSVs without database connection")
    args = parser.parse_args()

    # For --only batches we only inspect live DB stock & items; skip CSV validation only? No, keep validation optional or validate CSVs cleanly.
    try:
        data = validate_seed_data()
    except Exception as e:
        print(f"\n[ERROR] CSV Validation failed: {e}")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("      DISASTER RELIEF MVP - SEED DATA LOADER")
    print("=" * 60)

    # If dry-run / validation requested, check CSVs plus live stock==batches balance when DB is reachable
    if args.validate:
        print("[SUCCESS] All CSV files validated successfully (Dry-Run Mode):")
        print(f" - items:        {len(data['items'])} rows")
        print(f" - camps:        {len(data['camps'])} rows")
        print(f" - hubs:         {len(data['hubs'])} rows")
        print(f" - stock:        {len(data['stock'])} rows")
        print(f" - requests:     {data['unique_requests_count']} requests ({len(data['requests'])} item lines)")
        vconn = get_db_connection()
        if vconn is not None:
            try:
                mismatches = validate_stock_batches_balance(vconn)
                print(f" - stock/batch balance mismatches: {len(mismatches)}")
                if mismatches:
                    for m in mismatches[:10]:
                        print(f"   [MISMATCH] hub={m['hub_id']} item={m['item_code']} stock={m['stock_qty']} batches={m['batch_sum']}")
                    sys.exit(1)
            finally:
                vconn.close()
        else:
            print(" - stock/batch balance check: skipped (no DB connection)")
        print("=" * 60 + "\n")
        return

    # 2. Acquire Database Connection
    conn = get_db_connection()
    if conn is None:
        print("\n[NOTE] Database connection not found (PostgreSQL or database.py not yet configured).")
        print("Running automatic CSV validation summary instead:")
        print(f" - items:        {len(data['items'])} rows")
        print(f" - camps:        {len(data['camps'])} rows")
        print(f" - hubs:         {len(data['hubs'])} rows")
        print(f" - stock:        {len(data['stock'])} rows")
        print(f" - requests:     {data['unique_requests_count']} requests ({len(data['requests'])} item lines)")
        print("\nWhen Member A pushes database.py and PostgreSQL is started,")
        print("re-running 'python seed/load_seed.py' will populate the database automatically.")
        print("=" * 60 + "\n")
        return

    # 3. Perform Database Ingestion inside one transaction
    try:
        with conn:
            if args.only == "items":
                item_count = seed_items_table(conn, data["items"])
                print(f"[OK] Seeded items catalog: {item_count} items")
            elif args.only == "batches":
                batch_res = seed_stock_batches_table(conn)
                print(
                    f"[OK] Seeded stock_batches: inserted={batch_res['inserted_rows']} rows "
                    f"across {batch_res['pairs_seeded']} (hub, item) pairs "
                    f"(skipped_existing={batch_res['skipped_existing']})"
                )
                if batch_res["mismatches"]:
                    print(f"[WARNING] Pre-existing stock/batch mismatches left untouched: {len(batch_res['mismatches'])}")
                    for m in batch_res["mismatches"]:
                        print(f"  - hub_id={m['hub_id']} item_code={m['item_code']} stock={m['stock_qty']} batch_sum={m['batch_sum']}")
            else:
                district_map = seed_districts_table(conn, data["camps"], data["hubs"])
                item_count = seed_items_table(conn, data["items"])
                camp_count = seed_camps_table(conn, data["camps"], district_map)
                hub_count = seed_hubs_table(conn, data["hubs"], district_map)
                user_count = seed_users_fallback(conn, district_map)
                stock_count = seed_stock_table(conn, data["stock"])
                batch_res = seed_stock_batches_table(conn)
                req_count, req_item_count = seed_requests_tables(conn, data["requests"])

                print("[SUCCESS] All seed data loaded successfully into database:")
                print(f" - districts:     {len(district_map)}")
                print(f" - items:         {item_count}")
                print(f" - camps:         {camp_count}")
                print(f" - hubs:          {hub_count}")
                print(f" - users:         {user_count}")
                print(f" - stock:         {stock_count}")
                print(f" - stock_batches: +{batch_res['inserted_rows']} (skipped={batch_res['skipped_existing']})")
                print(f" - requests:      {req_count} requests ({req_item_count} items)")
        conn.close()
    except Exception as e:
        print(f"\n[ERROR] Database loading failed: {e}")
        conn.rollback()
        conn.close()
        sys.exit(1)

    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
