"""
import_monsoon_camps.py (Owner: Member C)
========================================
Generates seed/seed_camps.csv directly from the official Kerala Government master
spreadsheet: docs/Monsoon-Camp-Details-ALL-Kerala.xlsx ('All Kerala ' sheet).

Rules:
- Preserves all 6,377 official shelter locations, Sl.No -> camp_id, names, districts,
  and authentic capacities (blank/0/unparseable survey entries remain empty -> NULL).
- Cleans malformed GPS strings (e.g. '10.43 46'), swapped lat/lon pairs, and missing
  or out-of-Kerala coordinates by falling back to the median valid coordinate of the
  camp's own district (computed from the Excel file itself).
- Keeps baseline operational occupancy at 0 (no fake pre-filled occupancies).
"""

import csv
import os
import re
import statistics
import sys
from pathlib import Path
from typing import Optional

import openpyxl

PROJECT_ROOT = Path(__file__).resolve().parent.parent
XLSX_PATH = PROJECT_ROOT / "docs" / "Monsoon-Camp-Details-ALL-Kerala.xlsx"
OUT_CSV_PATH = PROJECT_ROOT / "seed" / "seed_camps.csv"

# Geographic bounding box for Kerala
LAT_MIN, LAT_MAX = 8.0, 12.9
LON_MIN, LON_MAX = 74.8, 77.7


def _clean_text(val) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def _parse_capacity(val) -> Optional[int]:
    """
    Parses authentic capacity from Excel cells.
    Handles multi-building patterns found in Palakkad rows (e.g. '1.50, 2.50' -> 100,
    '150\\n100' -> 250, '1.150 2.100 3.250' -> 500, '1. 150' -> 150).
    Returns None when blank, 0, or non-numeric (e.g. '2hall').
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        num = int(round(val))
        return num if num > 0 else None

    s = str(val).strip()
    if not s:
        return None

    # Plain integer with trailing punctuation e.g. '100,'
    if re.fullmatch(r"\d+[,\s]*", s):
        num = int(re.sub(r"\D", "", s))
        return num if num > 0 else None

    # Numbered building list like '1. 150' or '2. 150'
    m_single = re.fullmatch(r"\d+\.\s*(\d+)", s)
    if m_single:
        num = int(m_single.group(1))
        return num if num > 0 else None

    # Multiple numbered entries like '1.50, 2.50' or '1.150 2.100 3.250'
    numbered = re.findall(r"\b\d+\.\s*(\d+)\b", s)
    if numbered:
        total = sum(int(x) for x in numbered)
        return total if total > 0 else None

    # Multiple newline/comma separated integers like '150\n100'
    if re.fullmatch(r"[\d\s,]+", s):
        parts = [int(p) for p in re.findall(r"\d+", s)]
        total = sum(parts)
        return total if total > 0 else None

    return None


def _parse_float(val) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(" ", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _in_kerala(lat: Optional[float], lon: Optional[float]) -> bool:
    if lat is None or lon is None:
        return False
    return (LAT_MIN <= lat <= LAT_MAX) and (LON_MIN <= lon <= LON_MAX)


def _normalize_bool_text(val) -> str:
    if val is None:
        return ""
    s = _clean_text(val).lower()
    if s in ("yes", "y", "അതെ") or s.startswith("yes") or s.startswith("yപ്പ"):
        return "true"
    if s in ("no", "n", "n0"):
        return "false"
    return ""


def _normalize_camp_type(val) -> str:
    if val is None:
        return ""
    s = re.sub(r"[^A-Za-z,]", " ", str(val)).upper()
    s = re.sub(r"\s+", " ", s).strip()
    if s in ("SCHOOL", "TOILET FACILITY"):
        return ""
    s = s.replace("TYPE ", "").strip()
    return s[:20] if s else ""


def generate_seed_camps() -> dict:
    wb = openpyxl.load_workbook(XLSX_PATH, data_only=True)
    ws = wb["All Kerala "]
    raw_rows = list(ws.iter_rows(values_only=True))[1:]

    # First pass: collect valid coordinates per district for median fallback
    dist_lats: dict[str, list[float]] = {}
    dist_lons: dict[str, list[float]] = {}
    for row in raw_rows:
        district = _clean_text(row[1])
        lat = _parse_float(row[6])
        lon = _parse_float(row[7])
        if lat is not None and lon is not None and (LON_MIN <= lat <= LON_MAX) and (LAT_MIN <= lon <= LAT_MAX):
            lat, lon = lon, lat
        if _in_kerala(lat, lon):
            dist_lats.setdefault(district, []).append(lat)
            dist_lons.setdefault(district, []).append(lon)

    district_centroids = {
        d: (round(statistics.median(dist_lats[d]), 6), round(statistics.median(dist_lons[d]), 6))
        for d in dist_lats
    }

    stats = {"total": 0, "swapped_coords": 0, "centroid_fallback": 0, "null_capacity": 0, "unnamed_fallback": 0}
    out_rows = []

    for row in raw_rows:
        sl_no = int(row[0])
        district = _clean_text(row[1])
        raw_name = _clean_text(row[2])
        ownership = _clean_text(row[3])
        lsg = _clean_text(row[4])
        village = _clean_text(row[5])
        lat = _parse_float(row[6])
        lon = _parse_float(row[7])
        camp_type = _normalize_camp_type(row[8])
        capacity = _parse_capacity(row[9])
        disabled_friendly = _normalize_bool_text(row[12])

        if not raw_name:
            stats["unnamed_fallback"] += 1
            loc_hint = village or lsg or district
            name = f"Unnamed Shelter #{sl_no} ({loc_hint})"
        else:
            name = raw_name

        if lat is not None and lon is not None and (LON_MIN <= lat <= LON_MAX) and (LAT_MIN <= lon <= LAT_MAX):
            lat, lon = lon, lat
            stats["swapped_coords"] += 1

        if not _in_kerala(lat, lon):
            lat, lon = district_centroids[district]
            stats["centroid_fallback"] += 1

        if capacity is None:
            stats["null_capacity"] += 1

        addr_parts = [p for p in (lsg, village, district, ownership) if p]
        address = ", ".join(addr_parts)

        out_rows.append({
            "camp_id": sl_no,
            "name": name,
            "district": district,
            "lsg": lsg,
            "village": village,
            "camp_type": camp_type,
            "disabled_friendly": disabled_friendly,
            "address": address,
            "latitude": round(lat, 6),
            "longitude": round(lon, 6),
            "capacity": "" if capacity is None else capacity,
            "occupancy": 0,
            "children_count": 0,
            "elderly_count": 0,
            "pregnant_count": 0,
            "disabled_count": 0,
            "damage_level": 1,
            "access_difficulty": 1,
            "status": "active",
            "last_supply_at": "",
        })
        stats["total"] += 1

    fieldnames = [
        "camp_id", "name", "district", "lsg", "village", "camp_type", "disabled_friendly",
        "address", "latitude", "longitude", "capacity", "occupancy",
        "children_count", "elderly_count", "pregnant_count", "disabled_count",
        "damage_level", "access_difficulty", "status", "last_supply_at",
    ]
    with open(OUT_CSV_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(out_rows)

    return stats


if __name__ == "__main__":
    summary = generate_seed_camps()
    print("Generated seed/seed_camps.csv from Monsoon-Camp-Details-ALL-Kerala.xlsx:")
    for k, v in summary.items():
        print(f" - {k}: {v}")
