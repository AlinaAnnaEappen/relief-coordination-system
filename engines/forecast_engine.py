"""
forecast_engine.py (Owner: Member C)
====================================
Sphere Handbook 2018 / DDMA demand-norm table, reproducible labeled synthetic
demand history generator, and Quantile Regression Forest (QRF) demand
forecasting engine for DisasterReliefMVP (Phase 2 Days 1-2).

IMPORTANT SYNTHETIC DATA & EVALUATION DISCLOSURE
------------------------------------------------
- Training data for the default QRF model is **synthetic** (generated from
  Sphere Handbook 2018 WASH/food reference figures, provisional DDMA
  placeholders, and assumed operational multipliers), later blended with pilot
  records on Day 3. Every generated row carries ``is_synthetic=True``.
- Metrics computed by ``evaluate_models`` on synthetic holdouts measure how
  accurately the QRF recovers those assumed synthetic relationships -- **NOT**
  real-world field accuracy.
- Because the synthetic dataset is generated from the same underlying Sphere /
  placeholder norms, QRF outperforming the Sphere baseline on synthetic holdouts
  is partly circular and must always be disclosed as such in reports and
  dashboards.

DELIBERATE FEATURE DEVIATION (``item_code``)
--------------------------------------------
The Team Daily Guide lists 6 features (``occupancy``, ``vulnerable_share``,
``damage_level``, ``access_difficulty``, ``item_group``, ``day_index``). This
implementation adds ``item_code`` as a 7th deterministically encoded feature
because items inside a single ``item_group`` have heterogeneous units and
per-capita scales (for example, ``FW01`` drinking water in litres at 2.5 L/day
vs ``FW02`` rice in kg at 0.40 kg/day vs ``FW07`` salt in kg at 0.005 kg/day);
without ``item_code``, a single model would conflate incomparable item scales.
"""

from __future__ import annotations

import importlib.util
import random
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# Lazy-import availability check: importing engines.forecast_engine stays safe
# and fast even on machines without numpy / quantile-forest installed.
HAS_QRF: bool = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("quantile_forest") is not None
)

QRF_QUANTILES: Tuple[float, float, float] = (0.1, 0.5, 0.9)
COLD_START_MIN_UPDATES: int = 3
QRF_FEATURE_NAMES: Tuple[str, ...] = (
    "occupancy",
    "vulnerable_share",
    "damage_level",
    "access_difficulty",
    "item_group",
    "day_index",
    "item_code",
)
DEFAULT_QRF_PARAMS: Dict[str, Any] = {
    "n_estimators": 100,
    "min_samples_leaf": 5,
    "max_samples_leaf": None,
    "random_state": 42,
}

_DEFAULT_MODEL_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

# ---------------------------------------------------------------------------
# Constants & Documented Scales
# ---------------------------------------------------------------------------

VALID_NORM_STATUSES: Tuple[str, ...] = (
    "PUBLISHED_SPHERE_2018",
    "PUBLISHED_NDMA",
    "PLACEHOLDER_PENDING_DDMA",
    "officer_requested",
)

# Published Sphere Handbook 2018 (WASH Standard 2.1) per-person daily water ranges (litres)
SPHERE_WATER_RANGES_LITRES: Dict[str, Tuple[float, float]] = {
    "drinking": (2.5, 3.0),
    "basic_hygiene": (2.0, 6.0),
    "basic_cooking": (3.0, 6.0),
    "total_basic": (7.5, 15.0),
}

# Published Sphere Handbook 2018 (Food Security & Nutrition) dietary energy figure
SPHERE_FOOD_ENERGY_KCAL_PER_PERSON_PER_DAY: int = 2100

# Ordinal operational scales matching schema.sql (disaster_camps / camp_daily_updates)
DAMAGE_LEVEL_SCALE: Dict[int, str] = {
    1: "Minimal / no structural damage",
    2: "Minor damage",
    3: "Moderate damage",
    4: "Major damage",
    5: "Severe / catastrophic damage",
}

ACCESS_DIFFICULTY_SCALE: Dict[int, str] = {
    1: "Open road access",
    2: "Minor travel delay",
    3: "Partial / single-lane access",
    4: "Boat or foot-only detour",
    5: "Severely cut off",
}


def _norm_entry(
    item_code: str,
    item_name: str,
    item_group: str,
    unit: str,
    item_type: str,
    norm_range: str,
    planning_value: Optional[float],
    norm_status: str,
    source: str,
    consumable: str,
    notes: str = "",
    published_components: Optional[Dict[str, Tuple[float, float]]] = None,
) -> Dict[str, Any]:
    if norm_status not in VALID_NORM_STATUSES:
        raise ValueError(f"Invalid norm_status {norm_status!r} for {item_code}")
    if consumable not in ("Y", "N"):
        raise ValueError(f"Invalid consumable flag {consumable!r} for {item_code}")
    if consumable == "N" and planning_value is not None:
        raise ValueError(f"Non-consumable item {item_code} must not have a planning_value")

    entry: Dict[str, Any] = {
        "item_code": item_code,
        "item_name": item_name,
        "item_group": item_group,
        "unit": unit,
        "item_type": item_type,
        "norm_range": norm_range,
        "planning_value_per_person_per_day": planning_value,
        "norm_status": norm_status,
        "source": source,
        "consumable": consumable,
        "notes": notes,
    }
    if published_components is not None:
        entry["published_components"] = published_components
    return entry


# ---------------------------------------------------------------------------
# SPHERE_NORMS: Single Source of Truth for All 196 Catalog Items
# Tuple format:
#   (item_code, item_name, item_group, unit, item_type,
#    norm_range, planning_value_per_person_per_day, norm_status, source, notes)
# ---------------------------------------------------------------------------

_CATALOG_NORM_ROWS: Tuple[Tuple[Any, ...], ...] = (
    # --- FW: Food & Water (24 items) ---
    (
        "FW01",
        "Drinking water (bottled or tanker)",
        "FW",
        "litre",
        "Consumable",
        "2.5-3 L/person/day (drinking); 2-6 L/person/day (basic hygiene); 3-6 L/person/day (basic cooking); total 7.5-15 L/person/day",
        2.5,
        "PUBLISHED_SPHERE_2018",
        "Sphere Handbook 2018, WASH Standard 2.1",
        "Planning value 2.5 L/person/day uses the lower bound of survival drinking water; total basic WASH water is 7.5-15 L/person/day.",
    ),
    (
        "FW02",
        "Rice",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.40,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; pending DDMA",
        "Provisional (~1,400 kcal share). Confirm exact daily gram ration with DDMA.",
    ),
    (
        "FW03",
        "Pulses (dal)",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.06,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; pending DDMA",
        "Provisional (~200 kcal + protein share). Confirm with DDMA.",
    ),
    (
        "FW04",
        "Wheat flour / atta",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.05,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional supplementary cereal ration; pending DDMA",
        "Provisional supplementary grain share. Confirm with DDMA.",
    ),
    (
        "FW05",
        "Cooking oil",
        "FW",
        "litre",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item L provisional",
        0.03,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional lipid energy share toward Sphere 2018 2,100 kcal/person/day; pending DDMA",
        "Provisional (~250 kcal share). Confirm with DDMA.",
    ),
    (
        "FW06",
        "Sugar",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.02,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional carbohydrate energy share; pending DDMA",
        "Provisional (~80 kcal share). Confirm with DDMA.",
    ),
    (
        "FW07",
        "Salt",
        "FW",
        "kg",
        "Consumable",
        "Provisional (no Sphere per-kg salt table applied)",
        0.005,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional placeholder; pending DDMA",
        "Provisional iodised salt buffer (5 g/person/day). Confirm with DDMA.",
    ),
    ("FW08", "Tea / coffee powder", "FW", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp kitchen staple; per-person norm pending DDMA."),
    ("FW09", "Spices", "FW", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp kitchen staple; per-person norm pending DDMA."),
    ("FW10", "Coconut", "FW", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Perishable Kerala kitchen staple; per-person norm pending DDMA."),
    ("FW11", "Eggs", "FW", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Perishable; per-person norm pending DDMA."),
    ("FW12", "Vegetables", "FW", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Perishable; menu-dependent, pending DDMA."),
    ("FW13", "Fruit", "FW", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Perishable; pending DDMA."),
    (
        "FW14",
        "Biscuits / dry snacks",
        "FW",
        "packet",
        "Consumable",
        "Provisional",
        0.25,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional immediate snack buffer; pending DDMA",
        "Provisional (~1 packet per 4 persons/day). Confirm packet weight with DDMA.",
    ),
    ("FW15", "Bread", "FW", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Perishable; pending DDMA."),
    ("FW16", "Ready-to-eat meals", "FW", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Semi-perishable; used when camp kitchen unavailable."),
    ("FW17", "Energy foods / high-energy biscuits", "FW", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Pending DDMA ration definition."),
    ("FW18", "Drinking water sachets", "FW", "pack", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Supplement to FW01; pack volume varies."),
    ("FW19", "Infant formula", "FW", "tin", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (infants); officer requests per infant count."),
    ("FW20", "Baby cereal", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (infants/toddlers); officer requested."),
    ("FW21", "Milk powder", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (children/elderly); officer requested."),
    ("FW22", "Special diet food (diabetic, elderly, soft food)", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / medical triage (requires approval)", "TBC - confirm with DDMA; requires_approval=Yes."),
    ("FW23", "Jaggery", "FW", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Pending DDMA."),
    ("FW24", "Pressed / beaten rice (aval)", "FW", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Pending DDMA."),

    # --- CB: Clothing & Bedding (20 items) ---
    ("CB01", "Men's clothing", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued based on arrivals/size need, not daily per-capita."),
    ("CB02", "Women's clothing", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued based on arrivals/size need."),
    ("CB03", "Children's clothing", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued based on children count and ages."),
    ("CB04", "Infant clothing", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued based on infant count."),
    ("CB05", "Nightwear", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested per camp assessment."),
    ("CB06", "Innerwear", "CB", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested per camp assessment."),
    ("CB07", "Saree", "CB", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested per camp assessment."),
    ("CB08", "Mundu", "CB", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested per camp assessment."),
    ("CB09", "School uniform", "CB", "set", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested for school-going children."),
    ("CB10", "Bed sheet", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB11", "Blanket", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB12", "Floor / sleeping mat", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB13", "Pillow", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB14", "Mattress", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB15", "Towel", "CB", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued on arrival/need, not daily auto-draft."),
    ("CB16", "Slippers", "CB", "pair", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued on arrival/size need."),
    ("CB17", "Shoes", "CB", "pair", "Consumable", "", None, "officer_requested", "Camp officer input", "Issued on arrival/size need."),
    ("CB18", "Raincoat", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB19", "Woollens / jackets (cold areas)", "CB", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("CB20", "Headscarf", "CB", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Requested per camp assessment."),

    # --- SH: Sanitation & Hygiene (26 items) ---
    (
        "SH01",
        "Bathing soap",
        "SH",
        "piece",
        "Consumable",
        "Provisional (Sphere 2018 specifies soap access without fixed piece weight)",
        0.03,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional (~1 bar per person per ~30 days); pending DDMA",
        "Provisional daily amortised rate (~0.03 piece/person/day). Confirm bar size with DDMA.",
    ),
    (
        "SH02",
        "Washing soap / detergent",
        "SH",
        "piece",
        "Consumable",
        "Provisional (Sphere 2018 specifies laundry soap access without fixed piece weight)",
        0.03,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional (~1 piece per person per ~30 days); pending DDMA",
        "Provisional daily amortised rate (~0.03 piece/person/day). Confirm with DDMA.",
    ),
    ("SH03", "Toothpaste", "SH", "tube", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Tube size varies; per-person rate pending DDMA."),
    ("SH04", "Toothbrush", "SH", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Arrival/periodic issue rather than daily consumption; pending DDMA."),
    ("SH05", "Shampoo", "SH", "sachet / bottle", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Unit varies (sachet vs bottle); pending DDMA."),
    ("SH06", "Coconut oil (hair and skin)", "SH", "bottle", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Bottle volume varies; pending DDMA."),
    ("SH07", "Comb", "SH", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "One-off issue per resident; pending DDMA."),
    ("SH08", "Nail clipper", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH09", "Razor", "SH", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Pending DDMA."),
    (
        "SH10",
        "Sanitary napkins",
        "SH",
        "packet",
        "Consumable",
        "Provisional",
        0.03,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional camp-wide per-capita buffer; pending DDMA",
        "Provisional (~1 packet/month averaged across total occupancy). Confirm demographic rule with DDMA.",
    ),
    ("SH11", "Baby diapers", "SH", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (infants); officer requests per infant count."),
    ("SH12", "Adult diapers", "SH", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (elderly/disabled); officer requested."),
    ("SH13", "Tissue / toilet paper", "SH", "roll", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Pending DDMA."),
    ("SH14", "Hand sanitizer", "SH", "bottle", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Bottle size varies; pending DDMA."),
    ("SH15", "Handwash liquid", "SH", "bottle", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Shared handwashing station norm pending DDMA."),
    ("SH16", "Bleaching powder", "SH", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp sanitation disinfection norm pending DDMA."),
    ("SH17", "Phenyl / disinfectant", "SH", "litre", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp floor/toilet cleaning norm pending DDMA."),
    (
        "SH18",
        "Garbage bags",
        "SH",
        "packet",
        "Consumable",
        "Provisional",
        0.05,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional shared camp waste collection norm; pending DDMA",
        "Provisional (~1 packet per 20 residents/day). Confirm bag count/packet with DDMA.",
    ),
    ("SH19", "Dustbins", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH20", "Brooms", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH21", "Mops", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH22", "Buckets", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH23", "Mugs", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH24", "Scrubbing brushes", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH25", "Portable / mobile toilets", "SH", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer / DDMA setup", "Infrastructure (TBC - confirm with DDMA); excluded from auto-drafts."),
    ("SH26", "Privacy screens (bathing and toilet areas)", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable (TBC - confirm with DDMA); excluded from auto-drafts."),

    # --- MF: Medical / First Aid (24 items) ---
    ("MF01", "First aid kit", "MF", "kit", "Durable", "", None, "officer_requested", "Camp officer / medical team", "Durable kit; excluded from auto-drafts."),
    (
        "MF02",
        "ORS packets",
        "MF",
        "packet",
        "Consumable",
        "Provisional",
        0.05,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional dehydration prevention buffer; pending DDMA",
        "Provisional (~1 packet per 20 residents/day); track expiry.",
    ),
    ("MF03", "Bandages", "MF", "pack", "Consumable", "", None, "officer_requested", "Camp officer / medical triage", "Clinical injury-driven demand; officer requested."),
    ("MF04", "Cotton", "MF", "pack", "Consumable", "", None, "officer_requested", "Camp officer / medical triage", "Clinical demand; officer requested."),
    ("MF05", "Gauze", "MF", "pack", "Consumable", "", None, "officer_requested", "Camp officer / medical triage", "Clinical demand; officer requested."),
    ("MF06", "Antiseptic solution / cream", "MF", "bottle", "Consumable", "", None, "officer_requested", "Camp officer / medical triage", "Clinical demand (expiry tracked); officer requested."),
    ("MF07", "Medical gloves", "MF", "pack", "Consumable", "", None, "officer_requested", "Camp officer / medical triage", "Medical staff/caregiver driven; officer requested."),
    ("MF08", "Face masks", "MF", "piece", "Consumable", "", None, "officer_requested", "Camp officer / health advisory", "Outbreak/air-quality driven; officer requested."),
    ("MF09", "Thermometer", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer / medical team", "Durable; excluded from auto-drafts."),
    ("MF10", "BP apparatus", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer / medical team", "Durable; excluded from auto-drafts."),
    ("MF11", "Glucometer (with strips)", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer / medical team", "Durable device (strip expiry); excluded from auto-drafts."),
    ("MF12", "Fever and pain medicines", "MF", "strip", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF13", "Anti-diarrhoeal medicines", "MF", "strip", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF14", "Antibiotics", "MF", "strip", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF15", "Anti-allergy medicines", "MF", "strip", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF16", "Skin infection / anti-fungal medicines", "MF", "tube / strip", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF17", "Chronic-illness medicines (BP, sugar)", "MF", "unit", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry tracked); never auto-drafted."),
    ("MF18", "Vaccines (e.g. tetanus)", "MF", "dose", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (cold chain); TBC - confirm with DDMA."),
    ("MF19", "Mosquito repellent", "MF", "bottle", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Vector-risk dependent; officer requested."),
    ("MF20", "Mosquito nets", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    (
        "MF21",
        "Water purification tablets",
        "MF",
        "strip",
        "Consumable",
        "Provisional",
        0.05,
        "PLACEHOLDER_PENDING_DDMA",
        "Provisional emergency water treatment buffer; pending DDMA",
        "Provisional (~1 strip per 20 residents/day); track expiry.",
    ),
    ("MF22", "Oxygen cylinder", "MF", "unit", "Durable", "", None, "officer_requested", "Medical officer + admin approval", "Durable; requires_approval=Yes; TBC - confirm with DDMA."),
    ("MF23", "Stretcher", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("MF24", "Snake bite and rabies related supplies", "MF", "unit", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry); TBC - confirm with DDMA."),

    # --- KU: Kitchen & Utensils (16 items) ---
    ("KU01", "Cooking vessels (large)", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU02", "Pressure cookers", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU03", "Ladles", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU04", "Spoons", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU05", "Knives", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU06", "Plates", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU07", "Cups / tumblers", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU08", "Serving containers", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU09", "Storage containers", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU10", "Water storage tanks / cans", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU11", "Gas stove", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("KU12", "Gas cylinder", "KU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable cylinder; excluded from auto-drafts."),
    ("KU13", "Firewood", "KU", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp kitchen fuel if LPG unavailable; pending DDMA."),
    ("KU14", "Kerosene", "KU", "litre", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp kitchen/lighting fuel; pending DDMA."),
    ("KU15", "Matchbox / lighter", "KU", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Kitchen utility consumable; pending DDMA."),
    ("KU16", "Kitchen towels", "KU", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Kitchen utility consumable; pending DDMA."),

    # --- SU: Shelter & Utility (20 items) ---
    ("SU01", "Tarpaulin", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU02", "Tent", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU03", "Plastic sheet", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU04", "Rope", "SU", "metre", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU05", "Poles", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU06", "Wooden planks", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU07", "Torch / flashlight", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU08", "Batteries", "SU", "pack", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Depends on camp torch/radio count; pending DDMA."),
    ("SU09", "Candles", "SU", "packet", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Power-outage dependent; pending DDMA."),
    ("SU10", "Solar lamp", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU11", "Power bank", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU12", "Generator", "SU", "unit", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU13", "Generator fuel", "SU", "litre", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Depends on generator runtime; pending DDMA."),
    ("SU14", "Extension board", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU15", "Bulbs", "SU", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Camp-fixture dependent; pending DDMA."),
    ("SU16", "Umbrella", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU17", "Fan", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU18", "Sandbags", "SU", "piece", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Flood-barrier site need; pending DDMA."),
    ("SU19", "Shovel", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU20", "Axe", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),

    # --- SG: Special Groups (19 items) ---
    ("SG01", "Feeding bottles", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG02", "Baby wipes", "SG", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (infants); TBC - confirm with DDMA."),
    ("SG03", "Cradle / baby bed", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG04", "Toys / play materials", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG05", "School bags", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG06", "Notebooks", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); TBC - confirm with DDMA."),
    ("SG07", "Pencils / pens", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); TBC - confirm with DDMA."),
    ("SG08", "Textbooks", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); TBC - confirm with DDMA."),
    ("SG09", "Walking sticks", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG10", "Crutches", "SG", "pair", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG11", "Wheelchairs", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG12", "Walking frames / aids", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG13", "Hearing aids", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; TBC - confirm with DDMA."),
    ("SG14", "Spectacles", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; TBC - confirm with DDMA."),
    ("SG15", "Special beds", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SG16", "Women-specific health supplies", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes (expiry); TBC - confirm with DDMA."),
    ("SG17", "Nutrition supplements for pregnant women", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes (expiry); TBC - confirm with DDMA."),
    ("SG18", "Nutrition packs for pregnant women", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes; TBC - confirm with DDMA."),
    ("SG19", "Referral transport for pregnant women", "SG", "trip", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service (not physical stock); requires_approval=Yes; excluded from auto-drafts."),

    # --- CA: Communication & Administration (12 items) ---
    ("CA01", "Phones", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("CA02", "Chargers", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("CA03", "SIM cards", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Admin/camp-staff setup item; TBC - confirm with DDMA."),
    ("CA04", "Walkie-talkies", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("CA05", "Registers", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; TBC - confirm with DDMA."),
    ("CA06", "Stationery", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; TBC - confirm with DDMA."),
    ("CA07", "ID cards / wristbands", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp registration item; TBC - confirm with DDMA."),
    ("CA08", "Token slips", "CA", "pad", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp distribution item; TBC - confirm with DDMA."),
    ("CA09", "Printed forms", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; TBC - confirm with DDMA."),
    ("CA10", "Resident lists", "CA", "copy", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin item; TBC - confirm with DDMA."),
    ("CA11", "Signboards", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("CA12", "QR code cards / delivery slips (added for this platform)", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Platform delivery slips; TBC - confirm with DDMA."),

    # --- SS: Safety & Security (10 items) ---
    ("SS01", "Fire extinguishers", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS02", "Lifejackets", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS03", "Life buoys", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS04", "Rescue boats", "SS", "unit", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; TBC - confirm with DDMA."),
    ("SS05", "Rescue ropes", "SS", "metre", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS06", "Helmets", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS07", "Whistles", "SS", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Safety issue per volunteer/resident; TBC - confirm with DDMA."),
    ("SS08", "Safety lighting (including women-safe lighting)", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS09", "Emergency exits", "SS", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer / DDMA setup", "Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("SS10", "Security staff", "SS", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),

    # --- WI: Waste & WASH Infrastructure (6 items) ---
    ("WI01", "Waste collection vehicles", "WI", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
    ("WI02", "Waste pits / incinerators", "WI", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer + admin approval", "Infrastructure; requires_approval=Yes; TBC - confirm with DDMA."),
    ("WI03", "Drainage works", "WI", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer + admin approval", "Infrastructure; requires_approval=Yes; TBC - confirm with DDMA."),
    ("WI04", "Water filters", "WI", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("WI05", "Water tankers", "WI", "trip", "Service", "", None, "officer_requested", "Camp officer input", "Service (transport trip); TBC - confirm with DDMA."),
    ("WI06", "Chlorine", "WI", "kg", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Bulk water treatment chemical; dosage pending DDMA."),

    # --- PR: Psychosocial & Recreation (6 items) ---
    ("PR01", "Counselling support", "PR", "session", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
    ("PR02", "Games", "PR", "set", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("PR03", "Play mats", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("PR04", "Play area", "PR", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer input", "Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("PR05", "Radio", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("PR06", "TV", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),

    # --- LV: Livestock & Pets (3 items) ---
    ("LV01", "Fodder", "LV", "kg", "Consumable", "", None, "officer_requested", "Camp officer input", "Livestock-dependent (not human occupancy); TBC - confirm with DDMA."),
    ("LV02", "Veterinary supplies", "LV", "kit", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "Livestock-dependent; requires_approval=Yes (expiry); TBC - confirm with DDMA."),
    ("LV03", "Animal shelter", "LV", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer input", "Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts."),

    # --- RC: Recovery & Cleaning (5 items) ---
    ("RC01", "Gum boots", "RC", "pair", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("RC02", "Cleaning gloves", "RC", "pair", "Consumable", "", None, "officer_requested", "Camp officer input", "Volunteer/cleanup team driven; TBC - confirm with DDMA."),
    ("RC03", "Cleaning tools", "RC", "set", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("RC04", "Water pumps", "RC", "unit", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; TBC - confirm with DDMA; excluded from auto-drafts."),
    ("RC05", "Re-entry household kits", "RC", "kit", "Consumable", "", None, "officer_requested", "Camp officer input", "Exit/re-entry phase per household; TBC - confirm with DDMA."),

    # --- TL: Transport & Logistics (5 items) ---
    ("TL01", "Vehicles", "TL", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
    ("TL02", "Vehicle fuel", "TL", "litre", "Consumable", "", None, "PLACEHOLDER_PENDING_DDMA", "Pending DDMA", "Trip/distance dependent; pending DDMA."),
    ("TL03", "Drivers", "TL", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
    ("TL04", "Loading / unloading support", "TL", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
    ("TL05", "Boats (transport)", "TL", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; TBC - confirm with DDMA."),
)


def _build_sphere_norms() -> Dict[str, Dict[str, Any]]:
    norms: Dict[str, Dict[str, Any]] = {}
    for row in _CATALOG_NORM_ROWS:
        (
            item_code,
            item_name,
            item_group,
            unit,
            item_type,
            norm_range,
            planning_value,
            norm_status,
            source,
            notes,
        ) = row
        consumable = "Y" if item_type == "Consumable" else "N"
        extra_components = (
            {
                "drinking_water_l": SPHERE_WATER_RANGES_LITRES["drinking"],
                "basic_hygiene_l": SPHERE_WATER_RANGES_LITRES["basic_hygiene"],
                "basic_cooking_l": SPHERE_WATER_RANGES_LITRES["basic_cooking"],
                "total_basic_water_l": SPHERE_WATER_RANGES_LITRES["total_basic"],
            }
            if item_code == "FW01"
            else None
        )
        norms[item_code] = _norm_entry(
            item_code=item_code,
            item_name=item_name,
            item_group=item_group,
            unit=unit,
            item_type=item_type,
            norm_range=norm_range,
            planning_value=planning_value,
            norm_status=norm_status,
            source=source,
            consumable=consumable,
            notes=notes,
            published_components=extra_components,
        )
    return norms


SPHERE_NORMS: Dict[str, Dict[str, Any]] = _build_sphere_norms()


def get_core_forecast_items() -> List[Dict[str, Any]]:
    """
    Returns consumable items from ``SPHERE_NORMS`` that have a numeric
    ``planning_value_per_person_per_day`` (eligible for synthetic history
    generation and baseline demand estimation).
    """
    return [
        entry
        for entry in SPHERE_NORMS.values()
        if entry["consumable"] == "Y"
        and entry["planning_value_per_person_per_day"] is not None
    ]


def _resolve_items(
    items: Optional[Sequence[Union[str, Dict[str, Any]]]],
) -> List[Dict[str, Any]]:
    if items is None:
        return get_core_forecast_items()

    resolved: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            if item not in SPHERE_NORMS:
                raise ValueError(f"Unknown item_code {item!r} in SPHERE_NORMS")
            entry = SPHERE_NORMS[item]
        elif isinstance(item, dict):
            entry = item
        else:
            raise TypeError(f"Unsupported item specification: {type(item).__name__}")

        if (
            entry.get("consumable") == "Y"
            and entry.get("planning_value_per_person_per_day") is not None
        ):
            resolved.append(entry)
    return resolved


def generate_synthetic_history(
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
    items: Optional[Sequence[Union[str, Dict[str, Any]]]] = None,
    *,
    noise_std: float = 0.12,
    camp_profiles: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Generates a reproducible, labeled **synthetic** camp-item daily demand dataset.

    SYNTHETIC DATA NOTICE:
    ----------------------
    This data is **synthetic**, generated from Sphere-based norms plus
    provisional DDMA placeholders and assumed operational multipliers, strictly
    for QRF model training and demo purposes. Every row carries
    ``is_synthetic=True`` and must always be disclosed as synthetic.

    Documented Ordinal Scales (matching ``schema.sql``):
    ----------------------------------------------------
    - ``damage_level``: int in ``1..5`` (1=minimal, 2=minor, 3=moderate,
      4=major, 5=severe/catastrophic).
    - ``access_difficulty``: int in ``1..5`` (1=open road, 2=minor delay,
      3=partial/single-lane, 4=boat/foot detour, 5=severely cut off).
    - ``vulnerable_share``: float in ``[0.0, 1.0]`` (fraction of camp occupants
      who are children, elderly, pregnant, or disabled).

    Demand Model:
    -------------
    ``raw = occupancy * planning_value * vulnerable_mult * damage_mult * access_mult * noise``
    where:
    - ``vulnerable_mult = 1.0 + 0.25 * vulnerable_share``
    - ``damage_mult = 1.0 + 0.05 * (damage_level - 1)``
    - ``access_mult = 1.0 + 0.04 * (access_difficulty - 1)``
    - ``noise ~ Normal(1.0, noise_std)`` via isolated ``random.Random(seed)``
    ``demand_qty = max(0, int(round(raw)))`` (clamped non-negative).

    Pure function: uses no DB access, no network, and no global random state.
    """
    if n_days <= 0:
        raise ValueError("n_days must be > 0")
    if n_camps <= 0:
        raise ValueError("n_camps must be > 0")
    if noise_std < 0:
        raise ValueError("noise_std must be >= 0")

    selected_items = _resolve_items(items)
    if not selected_items:
        return []

    rng = random.Random(seed)

    # Build or normalize camp profiles
    profiles: List[Dict[str, Any]] = []
    if camp_profiles is None:
        for idx in range(1, n_camps + 1):
            profiles.append(
                {
                    "camp_id": idx,
                    "occupancy": rng.randint(25, 450),
                    "vulnerable_share": rng.uniform(0.05, 0.65),
                    "damage_level": rng.randint(1, 5),
                    "access_difficulty": rng.randint(1, 5),
                    "fixed": False,
                }
            )
    else:
        for idx, prof in enumerate(camp_profiles, start=1):
            occ = max(0, int(prof.get("occupancy", 0)))
            vuln = min(1.0, max(0.0, float(prof.get("vulnerable_share", 0.0))))
            dmg = min(5, max(1, int(prof.get("damage_level", 1))))
            acc = min(5, max(1, int(prof.get("access_difficulty", 1))))
            profiles.append(
                {
                    "camp_id": int(prof.get("camp_id", idx)),
                    "occupancy": occ,
                    "vulnerable_share": vuln,
                    "damage_level": dmg,
                    "access_difficulty": acc,
                    "fixed": True,
                }
            )

    gauss = rng.gauss
    randint = rng.randint
    uniform = rng.uniform

    # Pre-extract item tuples for fast inner loop (< 1s for 14*50*14 = 9,800 rows)
    item_specs: List[Tuple[str, str, float]] = [
        (
            str(it["item_code"]),
            str(it["item_group"]),
            float(it["planning_value_per_person_per_day"]),
        )
        for it in selected_items
    ]

    history: List[Dict[str, Any]] = []
    append_row = history.append

    for day_index in range(n_days):
        for camp in profiles:
            if day_index > 0 and not camp["fixed"]:
                # Gentle day-to-day occupancy & vulnerability drift
                camp["occupancy"] = max(0, camp["occupancy"] + randint(-15, 20))
                camp["vulnerable_share"] = min(
                    1.0, max(0.0, camp["vulnerable_share"] + uniform(-0.02, 0.02))
                )

            occupancy = camp["occupancy"]
            vuln_share = round(camp["vulnerable_share"], 4)
            damage_level = camp["damage_level"]
            access_difficulty = camp["access_difficulty"]
            camp_id = camp["camp_id"]

            combined_mult = (
                (1.0 + 0.25 * vuln_share)
                * (1.0 + 0.05 * (damage_level - 1))
                * (1.0 + 0.04 * (access_difficulty - 1))
            )
            base_scale = occupancy * combined_mult

            for item_code, item_group, planning_val in item_specs:
                noise = gauss(1.0, noise_std) if noise_std > 0.0 else 1.0
                raw_demand = base_scale * planning_val * noise
                demand_qty = int(round(raw_demand))
                if demand_qty < 0:
                    demand_qty = 0

                append_row(
                    {
                        "camp_id": camp_id,
                        "day_index": day_index,
                        "item_code": item_code,
                        "item_group": item_group,
                        "occupancy": occupancy,
                        "vulnerable_share": vuln_share,
                        "damage_level": damage_level,
                        "access_difficulty": access_difficulty,
                        "demand_qty": demand_qty,
                        "is_synthetic": True,
                    }
                )

    return history


# ---------------------------------------------------------------------------
# Phase 2 Day 2: Quantile Regression Forest (QRF) Training, Inference & Eval
# ---------------------------------------------------------------------------


def _load_qrf_dependencies():
    """Lazily import numpy and RandomForestQuantileRegressor."""
    if not HAS_QRF:
        raise ImportError(
            "QRF forecasting requires 'numpy' and 'quantile-forest'. "
            "Install them locally or use baseline_fallback."
        )
    import numpy as np
    from quantile_forest import RandomForestQuantileRegressor

    return np, RandomForestQuantileRegressor


def clear_model_cache() -> None:
    """Clears the cached default trained QRF model bundle."""
    _DEFAULT_MODEL_CACHE.clear()


def _build_category_maps(
    rows: Sequence[Dict[str, Any]],
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """
    Build deterministic integer encodings from sorted catalog + row symbols.
    Unknown values at prediction time map to -1 without crashing.
    """
    groups = sorted(
        {str(e["item_group"]) for e in SPHERE_NORMS.values()}
        | {str(r["item_group"]) for r in rows if r.get("item_group") is not None}
    )
    codes = sorted(
        {str(c) for c in SPHERE_NORMS.keys()}
        | {str(r["item_code"]) for r in rows if r.get("item_code") is not None}
    )
    return (
        {grp: idx for idx, grp in enumerate(groups)},
        {code: idx for idx, code in enumerate(codes)},
    )


def _encode_feature_row(
    occupancy: float,
    vulnerable_share: float,
    damage_level: int,
    access_difficulty: int,
    item_group: str,
    day_index: int,
    item_code: str,
    group_map: Dict[str, int],
    code_map: Dict[str, int],
) -> List[float]:
    return [
        float(max(0.0, occupancy)),
        float(min(1.0, max(0.0, vulnerable_share))),
        float(min(5, max(1, int(damage_level)))),
        float(min(5, max(1, int(access_difficulty)))),
        float(group_map.get(str(item_group), -1)),
        float(max(0, int(day_index))),
        float(code_map.get(str(item_code), -1)),
    ]


def _encode_rows(
    rows: Sequence[Dict[str, Any]],
    group_map: Dict[str, int],
    code_map: Dict[str, int],
):
    np, _ = _load_qrf_dependencies()
    X_list = [
        _encode_feature_row(
            occupancy=float(r["occupancy"]),
            vulnerable_share=float(r["vulnerable_share"]),
            damage_level=int(r["damage_level"]),
            access_difficulty=int(r["access_difficulty"]),
            item_group=str(r["item_group"]),
            day_index=int(r["day_index"]),
            item_code=str(r["item_code"]),
            group_map=group_map,
            code_map=code_map,
        )
        for r in rows
    ]
    y_list = [max(0.0, float(r["demand_qty"])) for r in rows]
    return np.asarray(X_list, dtype=float), np.asarray(y_list, dtype=float)


def train_qrf(
    rows: Optional[List[Dict[str, Any]]] = None,
    seed: int = 42,
    n_estimators: int = 100,
    min_samples_leaf: int = 5,
    max_samples_leaf: Optional[int] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """
    Train a ``RandomForestQuantileRegressor`` on labeled demand history rows.

    When ``rows is None``, generates the default synthetic history using
    ``generate_synthetic_history(seed=seed)`` and caches the fitted bundle in
    ``_DEFAULT_MODEL_CACHE`` when ``use_cache=True``.
    """
    cache_key = (seed, n_estimators, min_samples_leaf, max_samples_leaf)
    if rows is None and use_cache and cache_key in _DEFAULT_MODEL_CACHE:
        return _DEFAULT_MODEL_CACHE[cache_key]

    np, RandomForestQuantileRegressor = _load_qrf_dependencies()

    train_rows = generate_synthetic_history(seed=seed) if rows is None else list(rows)
    if not train_rows:
        raise ValueError("Cannot train QRF on an empty row list.")

    t0 = time.perf_counter()
    group_map, code_map = _build_category_maps(train_rows)
    X_train, y_train = _encode_rows(train_rows, group_map, code_map)

    model = RandomForestQuantileRegressor(
        n_estimators=n_estimators,
        min_samples_leaf=min_samples_leaf,
        max_samples_leaf=max_samples_leaf,
        random_state=seed,
    )
    model.fit(X_train, y_train)
    train_seconds = time.perf_counter() - t0

    bundle: Dict[str, Any] = {
        "model": model,
        "group_map": group_map,
        "code_map": code_map,
        "feature_names": QRF_FEATURE_NAMES,
        "seed": seed,
        "n_train_rows": len(train_rows),
        "is_synthetic_trained": any(bool(r.get("is_synthetic", False)) for r in train_rows),
        "hyperparams": {
            "n_estimators": n_estimators,
            "min_samples_leaf": min_samples_leaf,
            "max_samples_leaf": max_samples_leaf,
            "random_state": seed,
        },
        "training_time_seconds": train_seconds,
    }

    if rows is None and use_cache:
        _DEFAULT_MODEL_CACHE[cache_key] = bundle
    return bundle


def forecast_demand(
    occupancy: Optional[Union[int, float]],
    vulnerable_share: float = 0.0,
    damage_level: int = 1,
    access_difficulty: int = 1,
    item_group: Optional[str] = None,
    day_index: int = 0,
    item_code: str = "",
    n_updates: int = 0,
    *,
    is_known_camp: bool = True,
    model_bundle: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Predict daily demand quantiles ``{low, median, high, source, ...}`` for one camp-item.

    Routing rules:
    - Items missing from ``SPHERE_NORMS``, marked ``consumable == "N"``, or
      lacking a ``planning_value_per_person_per_day`` return ``source="no_norm"``
      with ``low=median=high=None`` (never inventing norms).
    - ``occupancy <= 0`` (or ``None``) returns ``0.0`` across ``low/median/high``.
    - ``n_updates < 3``, unknown camp (``is_known_camp=False``), or missing QRF
      dependencies return ``source="baseline_fallback"`` with point estimate
      ``occupancy * planning_value`` (``low = median = high``, ``interval_available=False``).
    - Otherwise uses QRF quantiles ``[0.1, 0.5, 0.9]`` clamped to ``>= 0`` and
      enforced monotonic ``low <= median <= high``.
    """
    norm_entry = SPHERE_NORMS.get(item_code)
    if (
        norm_entry is None
        or norm_entry["consumable"] != "Y"
        or norm_entry["planning_value_per_person_per_day"] is None
    ):
        return {
            "low": None,
            "median": None,
            "high": None,
            "source": "no_norm",
            "is_synthetic_trained": False,
            "interval_available": False,
            "item_code": item_code,
        }

    clean_occ = 0.0 if occupancy is None else max(0.0, float(occupancy))
    use_qrf = int(n_updates) >= COLD_START_MIN_UPDATES and bool(is_known_camp) and HAS_QRF

    if clean_occ == 0.0:
        return {
            "low": 0.0,
            "median": 0.0,
            "high": 0.0,
            "source": "qrf" if use_qrf else "baseline_fallback",
            "is_synthetic_trained": bool(use_qrf),
            "interval_available": bool(use_qrf),
            "item_code": item_code,
        }

    if not use_qrf:
        planning_val = float(norm_entry["planning_value_per_person_per_day"])
        point_est = float(clean_occ * planning_val)
        return {
            "low": point_est,
            "median": point_est,
            "high": point_est,
            "source": "baseline_fallback",
            "is_synthetic_trained": False,
            "interval_available": False,
            "item_code": item_code,
        }

    np, _ = _load_qrf_dependencies()
    bundle = model_bundle if model_bundle is not None else train_qrf()
    resolved_group = str(norm_entry["item_group"]) if item_group is None else str(item_group)

    X_row = np.asarray(
        [
            _encode_feature_row(
                occupancy=clean_occ,
                vulnerable_share=vulnerable_share,
                damage_level=damage_level,
                access_difficulty=access_difficulty,
                item_group=resolved_group,
                day_index=day_index,
                item_code=item_code,
                group_map=bundle["group_map"],
                code_map=bundle["code_map"],
            )
        ],
        dtype=float,
    )
    raw_preds = bundle["model"].predict(X_row, quantiles=list(QRF_QUANTILES))
    q_vals = sorted(max(0.0, float(v)) for v in raw_preds[0])

    return {
        "low": q_vals[0],
        "median": q_vals[1],
        "high": q_vals[2],
        "source": "qrf",
        "is_synthetic_trained": bool(bundle.get("is_synthetic_trained", True)),
        "interval_available": True,
        "item_code": item_code,
    }


def _mean_pinball_loss(y_true, y_pred, quantile: float) -> float:
    np, _ = _load_qrf_dependencies()
    err = np.asarray(y_true, dtype=float) - np.asarray(y_pred, dtype=float)
    loss = np.maximum(quantile * err, (quantile - 1.0) * err)
    return float(np.mean(loss))


def evaluate_models(
    seed: int = 42,
    rows: Optional[List[Dict[str, Any]]] = None,
    holdout_fraction: float = 0.2,
    n_estimators: int = 100,
    min_samples_leaf: int = 5,
    max_samples_leaf: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Evaluate QRF vs the Sphere point-estimate baseline using a camp-level split
    (whole camps held out to prevent temporal leakage across days of one camp).

    Note: For the baseline comparison, its single point estimate
    (``occupancy * planning_value``) is treated as the prediction at every
    quantile (0.1, 0.5, 0.9) when computing mean pinball loss.
    """
    if not (0.0 < holdout_fraction < 1.0):
        raise ValueError("holdout_fraction must be between 0 and 1.")

    np, _ = _load_qrf_dependencies()
    dataset = generate_synthetic_history(seed=seed) if rows is None else list(rows)
    if not dataset:
        raise ValueError("Cannot evaluate on an empty dataset.")

    all_camps = sorted({int(r["camp_id"]) for r in dataset})
    if len(all_camps) < 2:
        raise ValueError("Need at least 2 distinct camps for a camp-wise holdout split.")

    rng = random.Random(seed)
    shuffled_camps = list(all_camps)
    rng.shuffle(shuffled_camps)

    n_holdout = max(1, min(len(all_camps) - 1, int(round(len(all_camps) * holdout_fraction))))
    holdout_camp_set = set(shuffled_camps[:n_holdout])
    train_camp_set = set(shuffled_camps[n_holdout:])

    train_rows = [r for r in dataset if int(r["camp_id"]) in train_camp_set]
    holdout_rows = [r for r in dataset if int(r["camp_id"]) in holdout_camp_set]

    bundle = train_qrf(
        rows=train_rows,
        seed=seed,
        n_estimators=n_estimators,
        min_samples_leaf=min_samples_leaf,
        max_samples_leaf=max_samples_leaf,
        use_cache=False,
    )

    X_hold, y_hold = _encode_rows(holdout_rows, bundle["group_map"], bundle["code_map"])
    raw_qrf = bundle["model"].predict(X_hold, quantiles=list(QRF_QUANTILES))
    qrf_clipped = np.maximum(0.0, np.asarray(raw_qrf, dtype=float))
    qrf_sorted = np.sort(qrf_clipped, axis=1)

    qrf_low = qrf_sorted[:, 0]
    qrf_med = qrf_sorted[:, 1]
    qrf_high = qrf_sorted[:, 2]

    baseline_preds = np.asarray(
        [
            max(
                0.0,
                float(r["occupancy"])
                * float(
                    (SPHERE_NORMS.get(str(r["item_code"])) or {}).get(
                        "planning_value_per_person_per_day"
                    )
                    or 0.0
                ),
            )
            for r in holdout_rows
        ],
        dtype=float,
    )

    qrf_mae = float(np.mean(np.abs(y_hold - qrf_med)))
    baseline_mae = float(np.mean(np.abs(y_hold - baseline_preds)))

    qrf_pinball = {
        "q10": _mean_pinball_loss(y_hold, qrf_low, 0.1),
        "q50": _mean_pinball_loss(y_hold, qrf_med, 0.5),
        "q90": _mean_pinball_loss(y_hold, qrf_high, 0.9),
    }
    qrf_pinball["mean"] = float(
        (qrf_pinball["q10"] + qrf_pinball["q50"] + qrf_pinball["q90"]) / 3.0
    )

    # Baseline produces a point estimate only; treat that point estimate as every quantile.
    baseline_pinball = {
        "q10": _mean_pinball_loss(y_hold, baseline_preds, 0.1),
        "q50": _mean_pinball_loss(y_hold, baseline_preds, 0.5),
        "q90": _mean_pinball_loss(y_hold, baseline_preds, 0.9),
    }
    baseline_pinball["mean"] = float(
        (baseline_pinball["q10"] + baseline_pinball["q50"] + baseline_pinball["q90"]) / 3.0
    )

    coverage_80 = float(np.mean((y_hold >= qrf_low) & (y_hold <= qrf_high)))

    return {
        "is_synthetic": any(bool(r.get("is_synthetic", False)) for r in dataset),
        "split_strategy": "camp_wise_holdout",
        "train_rows": len(train_rows),
        "holdout_rows": len(holdout_rows),
        "train_camps": len(train_camp_set),
        "holdout_camps": len(holdout_camp_set),
        "train_camp_ids": sorted(train_camp_set),
        "holdout_camp_ids": sorted(holdout_camp_set),
        "qrf_mae": qrf_mae,
        "baseline_mae": baseline_mae,
        "qrf_pinball_loss": qrf_pinball,
        "baseline_pinball_loss": baseline_pinball,
        "interval_coverage_80": coverage_80,
        "training_time_seconds": bundle["training_time_seconds"],
    }
