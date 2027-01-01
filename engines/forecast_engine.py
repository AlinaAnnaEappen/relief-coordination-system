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
import logging
import math
import random
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

_logger = logging.getLogger(__name__)

# Lazy-import availability check: importing engines.forecast_engine stays safe
# and fast even on machines without numpy / quantile-forest installed.
HAS_QRF: bool = (
    importlib.util.find_spec("numpy") is not None
    and importlib.util.find_spec("quantile_forest") is not None
)
_QRF_USABLE: Optional[bool] = None
_QRF_UNAVAILABLE_REASON: Optional[str] = None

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
_BLENDED_MODEL_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
_EVAL_METRICS_CACHE: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
_EVAL_METRICS_ERRORS: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
_IN_FLIGHT_BLENDED_TRAINS: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
_IN_FLIGHT_EVAL_METRICS: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
_MODEL_CACHE_VERSION: int = 0
_MODEL_TRAIN_LOCK = threading.RLock()
_RETRAIN_ROWS_TLS = threading.local()
_WARMUP_STATE_LOCK = threading.Lock()
_WARMUP_THREAD: Optional[threading.Thread] = None

# ---------------------------------------------------------------------------
# Constants & Documented Scales
# ---------------------------------------------------------------------------

VALID_NORM_STATUSES: Tuple[str, ...] = (
    "PUBLISHED_SPHERE_2018",
    "PUBLISHED_NDMA",
    "PUBLISHED_KERALA_STD",
    "DERIVED",
    "TEAM_ASSUMPTION",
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
        "2.5-3 L/person/day (Kerala/Sphere drinking); 20 L sanitation (Kerala); 15 L total basic WASH (Sphere 2018)",
        3.0,
        "PUBLISHED_KERALA_STD",
        "Kerala State Minimum Standards (KSDMA Orange Book, Edition 7, Aug 2025, 2.5-3 L; via Sphere India Wayanad Case Study, 2024; Sphere 2018 2.5-3 L) - verify against the Orange Book page",
        "Planning value 3.0 L/person/day matches upper bound of Kerala/Sphere survival drinking-water norm (verify against the Orange Book page).",
    ),
    (
        "FW02",
        "Rice",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.40,
        "TEAM_ASSUMPTION",
        "Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit)",
        "Provisional (~1,400 kcal share). Team assumption for simulation only; official IFCT 2017 table/page unverified so excluded from 6 AM drafts.",
    ),
    (
        "FW03",
        "Pulses (dal)",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.06,
        "TEAM_ASSUMPTION",
        "Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit)",
        "Provisional (~200 kcal + protein share). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    (
        "FW04",
        "Wheat flour / atta",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.05,
        "TEAM_ASSUMPTION",
        "Provisional supplementary cereal ration; team assumption (no DDMA visit)",
        "Provisional supplementary grain share. Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    (
        "FW05",
        "Cooking oil",
        "FW",
        "litre",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item L provisional",
        0.03,
        "TEAM_ASSUMPTION",
        "Provisional lipid energy share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit)",
        "Provisional (~250 kcal share). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    (
        "FW06",
        "Sugar",
        "FW",
        "kg",
        "Consumable",
        "~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional",
        0.02,
        "TEAM_ASSUMPTION",
        "Provisional carbohydrate energy share; team assumption (no DDMA visit)",
        "Provisional (~80 kcal share). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    (
        "FW07",
        "Salt",
        "FW",
        "kg",
        "Consumable",
        "Provisional (no Sphere per-kg salt table applied)",
        0.005,
        "TEAM_ASSUMPTION",
        "Provisional placeholder; team assumption (no DDMA visit)",
        "Provisional iodised salt buffer (5 g/person/day). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    ("FW08", "Tea / coffee powder", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp kitchen staple; per-person norm camp officer sets quantity (no DDMA visit)."),
    ("FW09", "Spices", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp kitchen staple; per-person norm camp officer sets quantity (no DDMA visit)."),
    ("FW10", "Coconut", "FW", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Perishable Kerala kitchen staple; per-person norm camp officer sets quantity (no DDMA visit)."),
    ("FW11", "Eggs", "FW", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Perishable; per-person norm camp officer sets quantity (no DDMA visit)."),
    ("FW12", "Vegetables", "FW", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Perishable; menu-dependent, camp officer sets quantity (no DDMA visit)."),
    ("FW13", "Fruit", "FW", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Perishable; camp officer sets quantity (no DDMA visit)."),
    (
        "FW14",
        "Biscuits / dry snacks",
        "FW",
        "packet",
        "Consumable",
        "Provisional",
        0.25,
        "TEAM_ASSUMPTION",
        "Provisional immediate snack buffer; team assumption (no DDMA visit)",
        "Provisional (~1 packet per 4 persons/day). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    ("FW15", "Bread", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Perishable; camp officer sets quantity (no DDMA visit)."),
    ("FW16", "Ready-to-eat meals", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Semi-perishable; used when camp kitchen unavailable."),
    ("FW17", "Energy foods / high-energy biscuits", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Pending DDMA ration definition."),
    ("FW18", "Drinking water sachets", "FW", "pack", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Supplement to FW01; pack volume varies."),
    ("FW19", "Infant formula", "FW", "tin", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (infants); officer requests per infant count."),
    ("FW20", "Baby cereal", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (infants/toddlers); officer requested."),
    ("FW21", "Milk powder", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / health assessment", "Demographic-specific (children/elderly); officer requested."),
    ("FW22", "Special diet food (diabetic, elderly, soft food)", "FW", "packet", "Consumable", "", None, "officer_requested", "Camp officer / medical triage (requires approval)", "Team scope (officer requested); requires_approval=Yes."),
    ("FW23", "Jaggery", "FW", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp officer sets quantity based on camp conditions (no DDMA visit)."),
    ("FW24", "Pressed / beaten rice (aval)", "FW", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp officer sets quantity based on camp conditions (no DDMA visit)."),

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
        "TEAM_ASSUMPTION",
        "Team assumption (~1 bar per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece)",
        "Team assumption (~0.03 piece/person/day; excluded from 6 AM auto-drafts).",
    ),
    (
        "SH02",
        "Washing soap / detergent",
        "SH",
        "piece",
        "Consumable",
        "Provisional (Sphere 2018 specifies laundry soap access without fixed piece weight)",
        0.03,
        "TEAM_ASSUMPTION",
        "Team assumption (~1 piece per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece)",
        "Team assumption (~0.03 piece/person/day; excluded from 6 AM auto-drafts).",
    ),
    ("SH03", "Toothpaste", "SH", "tube", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Tube size varies; per-person rate camp officer sets quantity (no DDMA visit)."),
    ("SH04", "Toothbrush", "SH", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Arrival/periodic issue rather than daily consumption; camp officer sets quantity (no DDMA visit)."),
    ("SH05", "Shampoo", "SH", "sachet / bottle", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Unit varies (sachet vs bottle); camp officer sets quantity (no DDMA visit)."),
    ("SH06", "Coconut oil (hair and skin)", "SH", "bottle", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Bottle volume varies; camp officer sets quantity (no DDMA visit)."),
    ("SH07", "Comb", "SH", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "One-off issue per resident; camp officer sets quantity (no DDMA visit)."),
    ("SH08", "Nail clipper", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH09", "Razor", "SH", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp officer sets quantity based on camp conditions (no DDMA visit)."),
    (
        "SH10",
        "Sanitary napkins",
        "SH",
        "packet",
        "Consumable",
        "Provisional",
        0.03,
        "TEAM_ASSUMPTION",
        "Provisional camp-wide per-capita buffer; team assumption (no DDMA visit)",
        "Provisional (~1 packet/month averaged across total occupancy). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    ("SH11", "Baby diapers", "SH", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (infants); officer requests per infant count."),
    ("SH12", "Adult diapers", "SH", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (elderly/disabled); officer requested."),
    ("SH13", "Tissue / toilet paper", "SH", "roll", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp officer sets quantity based on camp conditions (no DDMA visit)."),
    ("SH14", "Hand sanitizer", "SH", "bottle", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Bottle size varies; camp officer sets quantity (no DDMA visit)."),
    ("SH15", "Handwash liquid", "SH", "bottle", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Shared handwashing station norm camp officer sets quantity (no DDMA visit)."),
    ("SH16", "Bleaching powder", "SH", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp sanitation disinfection norm camp officer sets quantity (no DDMA visit)."),
    ("SH17", "Phenyl / disinfectant", "SH", "litre", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp floor/toilet cleaning norm camp officer sets quantity (no DDMA visit)."),
    (
        "SH18",
        "Garbage bags",
        "SH",
        "packet",
        "Consumable",
        "Provisional",
        0.05,
        "TEAM_ASSUMPTION",
        "Provisional shared camp waste collection norm; team assumption (no DDMA visit)",
        "Provisional (~1 packet per 20 residents/day). Team assumption for simulation only; excluded from 6 AM auto-drafts.",
    ),
    ("SH19", "Dustbins", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH20", "Brooms", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH21", "Mops", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH22", "Buckets", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH23", "Mugs", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH24", "Scrubbing brushes", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SH25", "Portable / mobile toilets", "SH", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer / facility setup", "Infrastructure (Team scope (officer requested)); excluded from auto-drafts."),
    ("SH26", "Privacy screens (bathing and toilet areas)", "SH", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable (Team scope (officer requested)); excluded from auto-drafts."),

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
        "TEAM_ASSUMPTION",
        "Provisional dehydration prevention buffer; team assumption (no DDMA visit)",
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
    ("MF18", "Vaccines (e.g. tetanus)", "MF", "dose", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (cold chain); Team scope (officer requested)."),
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
        "TEAM_ASSUMPTION",
        "Provisional emergency water treatment buffer; team assumption (no DDMA visit)",
        "Provisional (~1 strip per 20 residents/day); track expiry.",
    ),
    ("MF22", "Oxygen cylinder", "MF", "unit", "Durable", "", None, "officer_requested", "Medical officer + admin approval", "Durable; requires_approval=Yes; Team scope (officer requested)."),
    ("MF23", "Stretcher", "MF", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("MF24", "Snake bite and rabies related supplies", "MF", "unit", "Consumable", "", None, "officer_requested", "Medical officer + admin approval", "requires_approval=Yes (expiry); Team scope (officer requested)."),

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
    ("KU13", "Firewood", "KU", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp kitchen fuel if LPG unavailable; camp officer sets quantity (no DDMA visit)."),
    ("KU14", "Kerosene", "KU", "litre", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp kitchen/lighting fuel; camp officer sets quantity (no DDMA visit)."),
    ("KU15", "Matchbox / lighter", "KU", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Kitchen utility consumable; camp officer sets quantity (no DDMA visit)."),
    ("KU16", "Kitchen towels", "KU", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Kitchen utility consumable; camp officer sets quantity (no DDMA visit)."),

    # --- SU: Shelter & Utility (20 items) ---
    ("SU01", "Tarpaulin", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU02", "Tent", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU03", "Plastic sheet", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU04", "Rope", "SU", "metre", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU05", "Poles", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU06", "Wooden planks", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU07", "Torch / flashlight", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU08", "Batteries", "SU", "pack", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Depends on camp torch/radio count; camp officer sets quantity (no DDMA visit)."),
    ("SU09", "Candles", "SU", "packet", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Power-outage dependent; camp officer sets quantity (no DDMA visit)."),
    ("SU10", "Solar lamp", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU11", "Power bank", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU12", "Generator", "SU", "unit", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU13", "Generator fuel", "SU", "litre", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Depends on generator runtime; camp officer sets quantity (no DDMA visit)."),
    ("SU14", "Extension board", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU15", "Bulbs", "SU", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Camp-fixture dependent; camp officer sets quantity (no DDMA visit)."),
    ("SU16", "Umbrella", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU17", "Fan", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU18", "Sandbags", "SU", "piece", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Flood-barrier site need; camp officer sets quantity (no DDMA visit)."),
    ("SU19", "Shovel", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),
    ("SU20", "Axe", "SU", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable/reusable; excluded from auto-drafts."),

    # --- SG: Special Groups (19 items) ---
    ("SG01", "Feeding bottles", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG02", "Baby wipes", "SG", "packet", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (infants); Team scope (officer requested)."),
    ("SG03", "Cradle / baby bed", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG04", "Toys / play materials", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG05", "School bags", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG06", "Notebooks", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); Team scope (officer requested)."),
    ("SG07", "Pencils / pens", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); Team scope (officer requested)."),
    ("SG08", "Textbooks", "SG", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Demographic-specific (students); Team scope (officer requested)."),
    ("SG09", "Walking sticks", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG10", "Crutches", "SG", "pair", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG11", "Wheelchairs", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG12", "Walking frames / aids", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG13", "Hearing aids", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; Team scope (officer requested)."),
    ("SG14", "Spectacles", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; Team scope (officer requested)."),
    ("SG15", "Special beds", "SG", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SG16", "Women-specific health supplies", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes (expiry); Team scope (officer requested)."),
    ("SG17", "Nutrition supplements for pregnant women", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes (expiry); Team scope (officer requested)."),
    ("SG18", "Nutrition packs for pregnant women", "SG", "pack", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "requires_approval=Yes; Team scope (officer requested)."),
    ("SG19", "Referral transport for pregnant women", "SG", "trip", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service (not physical stock); requires_approval=Yes; excluded from auto-drafts."),

    # --- CA: Communication & Administration (12 items) ---
    ("CA01", "Phones", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("CA02", "Chargers", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("CA03", "SIM cards", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Admin/camp-staff setup item; Team scope (officer requested)."),
    ("CA04", "Walkie-talkies", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("CA05", "Registers", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; Team scope (officer requested)."),
    ("CA06", "Stationery", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; Team scope (officer requested)."),
    ("CA07", "ID cards / wristbands", "CA", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp registration item; Team scope (officer requested)."),
    ("CA08", "Token slips", "CA", "pad", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp distribution item; Team scope (officer requested)."),
    ("CA09", "Printed forms", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin stationery; Team scope (officer requested)."),
    ("CA10", "Resident lists", "CA", "copy", "Consumable", "", None, "officer_requested", "Camp officer input", "Camp admin item; Team scope (officer requested)."),
    ("CA11", "Signboards", "CA", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("CA12", "QR code cards / delivery slips (added for this platform)", "CA", "pack", "Consumable", "", None, "officer_requested", "Camp officer input", "Platform delivery slips; Team scope (officer requested)."),

    # --- SS: Safety & Security (10 items) ---
    ("SS01", "Fire extinguishers", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS02", "Lifejackets", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS03", "Life buoys", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS04", "Rescue boats", "SS", "unit", "Durable", "", None, "officer_requested", "Camp officer + admin approval", "Durable; requires_approval=Yes; Team scope (officer requested)."),
    ("SS05", "Rescue ropes", "SS", "metre", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS06", "Helmets", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS07", "Whistles", "SS", "piece", "Consumable", "", None, "officer_requested", "Camp officer input", "Safety issue per volunteer/resident; Team scope (officer requested)."),
    ("SS08", "Safety lighting (including women-safe lighting)", "SS", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("SS09", "Emergency exits", "SS", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer / facility setup", "Infrastructure; Team scope (officer requested); excluded from auto-drafts."),
    ("SS10", "Security staff", "SS", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),

    # --- WI: Waste & WASH Infrastructure (6 items) ---
    ("WI01", "Waste collection vehicles", "WI", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
    ("WI02", "Waste pits / incinerators", "WI", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer + admin approval", "Infrastructure; requires_approval=Yes; Team scope (officer requested)."),
    ("WI03", "Drainage works", "WI", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer + admin approval", "Infrastructure; requires_approval=Yes; Team scope (officer requested)."),
    ("WI04", "Water filters", "WI", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("WI05", "Water tankers", "WI", "trip", "Service", "", None, "officer_requested", "Camp officer input", "Service (transport trip); Team scope (officer requested)."),
    ("WI06", "Chlorine", "WI", "kg", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Bulk water treatment chemical; dosage camp officer sets quantity (no DDMA visit)."),

    # --- PR: Psychosocial & Recreation (6 items) ---
    ("PR01", "Counselling support", "PR", "session", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
    ("PR02", "Games", "PR", "set", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("PR03", "Play mats", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("PR04", "Play area", "PR", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer input", "Infrastructure; Team scope (officer requested); excluded from auto-drafts."),
    ("PR05", "Radio", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("PR06", "TV", "PR", "piece", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),

    # --- LV: Livestock & Pets (3 items) ---
    ("LV01", "Fodder", "LV", "kg", "Consumable", "", None, "officer_requested", "Camp officer input", "Livestock-dependent (not human occupancy); Team scope (officer requested)."),
    ("LV02", "Veterinary supplies", "LV", "kit", "Consumable", "", None, "officer_requested", "Camp officer + admin approval", "Livestock-dependent; requires_approval=Yes (expiry); Team scope (officer requested)."),
    ("LV03", "Animal shelter", "LV", "unit", "Infrastructure", "", None, "officer_requested", "Camp officer input", "Infrastructure; Team scope (officer requested); excluded from auto-drafts."),

    # --- RC: Recovery & Cleaning (5 items) ---
    ("RC01", "Gum boots", "RC", "pair", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("RC02", "Cleaning gloves", "RC", "pair", "Consumable", "", None, "officer_requested", "Camp officer input", "Volunteer/cleanup team driven; Team scope (officer requested)."),
    ("RC03", "Cleaning tools", "RC", "set", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("RC04", "Water pumps", "RC", "unit", "Durable", "", None, "officer_requested", "Camp officer input", "Durable; Team scope (officer requested); excluded from auto-drafts."),
    ("RC05", "Re-entry household kits", "RC", "kit", "Consumable", "", None, "officer_requested", "Camp officer input", "Exit/re-entry phase per household; Team scope (officer requested)."),

    # --- TL: Transport & Logistics (5 items) ---
    ("TL01", "Vehicles", "TL", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
    ("TL02", "Vehicle fuel", "TL", "litre", "Consumable", "", None, "officer_requested", "Camp officer input (team scope, no DDMA visit)", "Trip/distance dependent; camp officer sets quantity (no DDMA visit)."),
    ("TL03", "Drivers", "TL", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
    ("TL04", "Loading / unloading support", "TL", "person", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
    ("TL05", "Boats (transport)", "TL", "unit", "Service", "", None, "officer_requested", "Camp officer + admin approval", "Service; requires_approval=Yes; Team scope (officer requested)."),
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


def _reset_qrf_probe() -> None:
    """Reset cached QRF availability probe state (intended for tests)."""
    global _QRF_USABLE, _QRF_UNAVAILABLE_REASON
    _QRF_USABLE = None
    _QRF_UNAVAILABLE_REASON = None


def qrf_unavailable_reason() -> Optional[str]:
    """Return a short reason string if QRF libraries cannot be imported/used, else None."""
    if not HAS_QRF:
        return _QRF_UNAVAILABLE_REASON or (
            "QRF dependencies (numpy / quantile-forest) not found via find_spec"
        )
    return _QRF_UNAVAILABLE_REASON


def qrf_usable() -> bool:
    """Probe whether numpy, scikit-learn, and quantile-forest actually import cleanly.

    Unlike HAS_QRF (which only calls importlib.util.find_spec), this performs a
    real lazy import on first call and catches ImportError, OSError (e.g. Windows
    Application Control DLL blocks), RuntimeError, or any other Exception.
    Result is cached for the lifetime of the process unless _reset_qrf_probe()
    is called.
    """
    global _QRF_USABLE, _QRF_UNAVAILABLE_REASON
    if not HAS_QRF:
        return False
    if _QRF_USABLE is not None:
        return _QRF_USABLE
    try:
        import numpy  # noqa: F401
        import sklearn  # noqa: F401
        from quantile_forest import RandomForestQuantileRegressor  # noqa: F401
    except Exception as exc:
        _QRF_USABLE = False
        _QRF_UNAVAILABLE_REASON = f"{type(exc).__name__}: {exc}"[:240]
        return False
    _QRF_USABLE = True
    _QRF_UNAVAILABLE_REASON = None
    return True


def _load_qrf_dependencies():
    """Lazily import numpy and RandomForestQuantileRegressor."""
    global _QRF_USABLE, _QRF_UNAVAILABLE_REASON
    if not qrf_usable():
        raise ImportError(
            f"QRF forecasting libraries unavailable ({qrf_unavailable_reason()})."
        )
    try:
        import numpy as np
        from quantile_forest import RandomForestQuantileRegressor
    except Exception as exc:
        _QRF_USABLE = False
        _QRF_UNAVAILABLE_REASON = f"{type(exc).__name__}: {exc}"[:240]
        raise ImportError(
            f"QRF forecasting libraries unavailable ({_QRF_UNAVAILABLE_REASON})."
        ) from exc

    return np, RandomForestQuantileRegressor


def invalidate_model_cache() -> int:
    """
    Bump the module-level model version and clear cached QRF model bundles.

    Day 14's ``/admin/forecast/retrain`` endpoint will call this to force the
    next forecast or background warm-up to retrain a fresh model bundle.
    """
    global _MODEL_CACHE_VERSION
    with _MODEL_TRAIN_LOCK:
        _MODEL_CACHE_VERSION += 1
        _DEFAULT_MODEL_CACHE.clear()
        _BLENDED_MODEL_CACHE.clear()
        _EVAL_METRICS_CACHE.clear()
        _EVAL_METRICS_ERRORS.clear()
        return _MODEL_CACHE_VERSION


def clear_model_cache() -> None:
    """Clears cached default and blended QRF model bundles (bumps model version)."""
    invalidate_model_cache()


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
    cache_key = (_MODEL_CACHE_VERSION, seed, n_estimators, min_samples_leaf, max_samples_leaf)
    if rows is None and use_cache:
        with _MODEL_TRAIN_LOCK:
            if cache_key in _DEFAULT_MODEL_CACHE:
                return _DEFAULT_MODEL_CACHE[cache_key]

    np, RandomForestQuantileRegressor = _load_qrf_dependencies()

    def _fit_bundle() -> Dict[str, Any]:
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

        return {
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
        with _MODEL_TRAIN_LOCK:
            current_key = (
                _MODEL_CACHE_VERSION,
                seed,
                n_estimators,
                min_samples_leaf,
                max_samples_leaf,
            )
            if current_key in _DEFAULT_MODEL_CACHE:
                return _DEFAULT_MODEL_CACHE[current_key]
            bundle = _fit_bundle()
            _DEFAULT_MODEL_CACHE[current_key] = bundle
            return bundle

    return _fit_bundle()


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
    allow_qrf: bool = True,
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
    use_qrf = (
        bool(allow_qrf)
        and int(n_updates) >= COLD_START_MIN_UPDATES
        and bool(is_known_camp)
        and qrf_usable()
    )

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

    def _baseline_result() -> Dict[str, Any]:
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

    if not use_qrf:
        return _baseline_result()

    try:
        np, _ = _load_qrf_dependencies()
        bundle = model_bundle if model_bundle is not None else train_qrf()
    except (ImportError, OSError, RuntimeError):
        return _baseline_result()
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


def _finite_float_or_none(val: Any, *, digits: int = 4) -> Optional[float]:
    """Convert numeric metric to a finite rounded float, or None (never NaN/Inf)."""
    if val is None:
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return round(f, digits)


def _offset_real_camp_ids_for_eval(
    rows: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return a non-mutating copy of ``rows`` with real ``camp_id``s offset past synthetic IDs."""
    synth_ids = [int(r["camp_id"]) for r in rows if bool(r.get("is_synthetic", False))]
    real_rows = [r for r in rows if not bool(r.get("is_synthetic", False))]
    if not synth_ids or not real_rows:
        return [dict(r) for r in rows]

    real_ids = [int(r["camp_id"]) for r in real_rows]
    offset = max(0, max(synth_ids) - min(real_ids)) + 1_000_000

    copied: List[Dict[str, Any]] = []
    for row in rows:
        row_copy = dict(row)
        if not bool(row_copy.get("is_synthetic", False)):
            row_copy["camp_id"] = int(row_copy["camp_id"]) + offset
        copied.append(row_copy)
    return copied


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

    # Prevent camp_id collisions (synthetic 1..50 vs real DB camp_ids) when splitting.
    synth_ids = {int(r["camp_id"]) for r in dataset if bool(r.get("is_synthetic", False))}
    real_ids = {int(r["camp_id"]) for r in dataset if not bool(r.get("is_synthetic", False))}
    if synth_ids & real_ids:
        dataset = _offset_real_camp_ids_for_eval(dataset)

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


# ---------------------------------------------------------------------------
# Phase 2 Day 3: DB Pilot + Synthetic Blending, Cache & Camp-Item API Helper
# ---------------------------------------------------------------------------

FORECAST_CAMP_ITEM_CONTRACT_KEYS: Tuple[str, ...] = (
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


def _row_get(row: Any, key: str, idx: int, default: Any = None) -> Any:
    """Reads a field from either a dict-like cursor row or a tuple cursor row."""
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    return row[idx] if idx < len(row) else default


def _safe_rollback(conn: Any) -> None:
    try:
        if conn is not None and hasattr(conn, "rollback"):
            conn.rollback()
    except Exception:
        pass


def load_training_data(
    conn: Any = None,
    disaster_id: Optional[int] = None,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> Dict[str, Any]:
    """
    Blend labeled synthetic history rows (``is_synthetic=True``) with real pilot
    rows from PostgreSQL (``is_synthetic=False``) when ``conn`` is provided.

    Real Pilot Demand Proxy Note:
    -----------------------------
    Realized camp demand is not logged directly as a separate consumption table;
    therefore, non-cancelled, non-draft, non-rejected ``request_items.qty_requested``
    (summed per camp, item, and request date, and joined to the latest
    ``camp_daily_updates`` row on or before that request date) is used as a proxy
    for realized camp demand.

    Only items present in ``SPHERE_NORMS`` with a numeric planning value and
    camp snapshots with ``occupancy > 0`` are included. If ``conn`` is ``None``
    or the database query fails, rolls back safely and returns synthetic-only
    rows with ``real_data_error`` populated instead of raising.
    """
    synthetic_rows = generate_synthetic_history(
        seed=seed, n_days=n_days, n_camps=n_camps
    )
    n_synthetic = len(synthetic_rows)

    if conn is None:
        return {
            "rows": synthetic_rows,
            "n_synthetic": n_synthetic,
            "n_real": 0,
            "n_real_camps": 0,
            "has_real_data": False,
            "real_data_error": None,
        }

    eligible_codes = [
        e["item_code"] for e in get_core_forecast_items()
    ]
    real_rows: List[Dict[str, Any]] = []
    real_camps: set[int] = set()
    real_data_error: Optional[str] = None

    query = """
        WITH daily_req AS (
            SELECT
                r.disaster_id,
                r.camp_id,
                r.created_at::date AS req_date,
                i.item_code,
                i.group_code AS item_group,
                SUM(ri.qty_requested) AS demand_qty
            FROM requests r
            JOIN request_items ri ON r.request_id = ri.request_id
            JOIN items i ON ri.item_id = i.item_id
            WHERE (%s IS NULL OR r.disaster_id = %s)
              AND r.status <> 'cancelled'
              AND r.is_draft = FALSE
              AND ri.approval_status <> 'rejected'
              AND i.item_code = ANY(%s)
            GROUP BY r.disaster_id, r.camp_id, r.created_at::date, i.item_code, i.group_code
        ),
        disaster_anchor AS (
            SELECT
                d.disaster_id,
                LEAST(
                    COALESCE(d.started_at::date, MIN(cdu.update_date)),
                    COALESCE(MIN(cdu.update_date), d.started_at::date)
                ) AS start_date
            FROM disasters d
            LEFT JOIN camp_daily_updates cdu ON cdu.disaster_id = d.disaster_id
            GROUP BY d.disaster_id, d.started_at
        )
        SELECT DISTINCT ON (dr.disaster_id, dr.camp_id, dr.req_date, dr.item_code)
            dr.camp_id,
            GREATEST(0, (dr.req_date - da.start_date)) AS day_index,
            dr.item_code,
            dr.item_group,
            cdu.occupancy,
            cdu.children_count,
            cdu.elderly_count,
            cdu.pregnant_count,
            cdu.disabled_count,
            cdu.damage_level,
            cdu.access_difficulty,
            dr.demand_qty,
            cdu.update_date
        FROM daily_req dr
        JOIN camp_daily_updates cdu
          ON cdu.disaster_id = dr.disaster_id
         AND cdu.camp_id = dr.camp_id
         AND cdu.update_date <= dr.req_date
        JOIN disaster_anchor da
          ON da.disaster_id = dr.disaster_id
        WHERE cdu.occupancy > 0
        ORDER BY dr.disaster_id, dr.camp_id, dr.req_date, dr.item_code, cdu.update_date DESC;
    """

    try:
        with conn.cursor() as cur:
            cur.execute(query, (disaster_id, disaster_id, eligible_codes))
            fetched = cur.fetchall()

        for row in fetched:
            occ = int(_row_get(row, "occupancy", 4, 0) or 0)
            if occ <= 0:
                continue

            camp_id_val = int(_row_get(row, "camp_id", 0))
            day_idx_val = max(0, int(_row_get(row, "day_index", 1, 0) or 0))
            item_code_val = str(_row_get(row, "item_code", 2))
            item_group_val = str(_row_get(row, "item_group", 3))
            if item_code_val not in SPHERE_NORMS:
                continue

            vuln_total = (
                int(_row_get(row, "children_count", 5, 0) or 0)
                + int(_row_get(row, "elderly_count", 6, 0) or 0)
                + int(_row_get(row, "pregnant_count", 7, 0) or 0)
                + int(_row_get(row, "disabled_count", 8, 0) or 0)
            )
            vuln_share = round(min(1.0, max(0.0, vuln_total / float(occ))), 4)
            dmg_lvl = min(5, max(1, int(_row_get(row, "damage_level", 9, 1) or 1)))
            acc_diff = min(5, max(1, int(_row_get(row, "access_difficulty", 10, 1) or 1)))
            demand_val = max(0, int(round(float(_row_get(row, "demand_qty", 11, 0) or 0))))

            real_rows.append(
                {
                    "camp_id": camp_id_val,
                    "day_index": day_idx_val,
                    "item_code": item_code_val,
                    "item_group": item_group_val,
                    "occupancy": occ,
                    "vulnerable_share": vuln_share,
                    "damage_level": dmg_lvl,
                    "access_difficulty": acc_diff,
                    "demand_qty": demand_val,
                    "is_synthetic": False,
                }
            )
            real_camps.add(camp_id_val)
    except Exception as exc:
        _safe_rollback(conn)
        real_rows = []
        real_camps = set()
        real_data_error = f"{type(exc).__name__}: {exc}"[:240]

    blended_rows = synthetic_rows + real_rows
    return {
        "rows": blended_rows,
        "n_synthetic": n_synthetic,
        "n_real": len(real_rows),
        "n_real_camps": len(real_camps),
        "has_real_data": len(real_rows) > 0,
        "real_data_error": real_data_error,
    }


def _get_real_data_count_signature(
    conn: Any, disaster_id: Optional[int]
) -> int:
    """Cheap COUNT-based cache signature over camp_daily_updates (excludes request_items)."""
    if conn is None:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS n_updates_total
                FROM camp_daily_updates
                WHERE (%s IS NULL OR disaster_id = %s);
                """,
                (disaster_id, disaster_id),
            )
            row = cur.fetchone()
        if row is None:
            return 0
        return int(_row_get(row, "n_updates_total", 0, 0) or 0)
    except Exception:
        _safe_rollback(conn)
        return -1


def is_model_ready(
    *,
    disaster_id: Optional[int] = None,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> bool:
    """Return True when a blended QRF model bundle is cached for the current version."""
    with _MODEL_TRAIN_LOCK:
        if disaster_id is None:
            return any(key[0] == _MODEL_CACHE_VERSION for key in _BLENDED_MODEL_CACHE)
        cache_key = (_MODEL_CACHE_VERSION, disaster_id, seed, n_days, n_camps)
        return cache_key in _BLENDED_MODEL_CACHE


def get_blended_model(
    conn: Any = None,
    force: bool = False,
    *,
    disaster_id: Optional[int] = None,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> Dict[str, Any]:
    """
    Return a cached QRF model bundle trained on blended synthetic + pilot rows.

    Uses a per-key single-flight guard (``_IN_FLIGHT_BLENDED_TRAINS``) while
    running ``load_training_data`` and ``train_qrf`` outside ``_MODEL_TRAIN_LOCK``:
    - When no model is cached yet, concurrent callers coalesce onto the single
      leader training and wait for that one training to finish.
    - When an older cached model exists and a retrain or new ``camp_daily_updates``
      row triggers retraining, one leader trains while other concurrent callers
      immediately receive the existing cached model without blocking.
    - Failed retrains preserve the existing cached model.
    """
    global _MODEL_CACHE_VERSION

    count_sig = _get_real_data_count_signature(conn, disaster_id)
    base_key = (disaster_id, seed, n_days, n_camps)

    while True:
        wait_flight: Optional[Dict[str, Any]] = None
        my_flight: Optional[Dict[str, Any]] = None
        is_leader = False

        with _MODEL_TRAIN_LOCK:
            start_version = _MODEL_CACHE_VERSION
            cache_key = (start_version, disaster_id, seed, n_days, n_camps)
            cached = _BLENDED_MODEL_CACHE.get(cache_key)
            if not force and cached is not None and cached.get("count_signature") == count_sig:
                return cached

            existing_flight = _IN_FLIGHT_BLENDED_TRAINS.get(base_key)
            if existing_flight is not None:
                if not force and cached is not None:
                    return cached
                wait_flight = existing_flight
            else:
                my_flight = {
                    "event": threading.Event(),
                    "bundle": None,
                    "error": None,
                    "is_force": bool(force),
                }
                _IN_FLIGHT_BLENDED_TRAINS[base_key] = my_flight
                is_leader = True

        if not is_leader:
            assert wait_flight is not None
            wait_flight["event"].wait()
            if wait_flight["error"] is not None:
                raise wait_flight["error"]
            if force and not wait_flight["is_force"]:
                continue
            return wait_flight["bundle"]

        assert my_flight is not None
        try:
            data = load_training_data(
                conn=conn,
                disaster_id=disaster_id,
                seed=seed,
                n_days=n_days,
                n_camps=n_camps,
            )
            bundle = train_qrf(rows=data["rows"], seed=seed, use_cache=False)
            bundle["n_synthetic"] = data["n_synthetic"]
            bundle["n_real"] = data["n_real"]
            bundle["n_real_camps"] = data["n_real_camps"]
            bundle["has_real_data"] = data["has_real_data"]
            bundle["real_data_error"] = data["real_data_error"]
            bundle["is_synthetic_trained"] = data["n_synthetic"] > 0
            bundle["count_signature"] = count_sig
            _RETRAIN_ROWS_TLS.rows = data["rows"]

            with _MODEL_TRAIN_LOCK:
                if force:
                    _MODEL_CACHE_VERSION += 1
                    _DEFAULT_MODEL_CACHE.clear()
                    _BLENDED_MODEL_CACHE.clear()
                    _EVAL_METRICS_CACHE.clear()
                    _EVAL_METRICS_ERRORS.clear()
                    bundle["model_version"] = _MODEL_CACHE_VERSION
                    store_key = (_MODEL_CACHE_VERSION, disaster_id, seed, n_days, n_camps)
                    _BLENDED_MODEL_CACHE[store_key] = bundle
                elif _MODEL_CACHE_VERSION == start_version:
                    bundle["model_version"] = _MODEL_CACHE_VERSION
                    store_key = (_MODEL_CACHE_VERSION, disaster_id, seed, n_days, n_camps)
                    _BLENDED_MODEL_CACHE[store_key] = bundle
                else:
                    cur_key = (_MODEL_CACHE_VERSION, disaster_id, seed, n_days, n_camps)
                    if cur_key in _BLENDED_MODEL_CACHE:
                        bundle = _BLENDED_MODEL_CACHE[cur_key]
                    else:
                        bundle["model_version"] = _MODEL_CACHE_VERSION

                my_flight["bundle"] = bundle
                return bundle
        except BaseException as exc:
            my_flight["error"] = exc
            raise
        finally:
            with _MODEL_TRAIN_LOCK:
                if _IN_FLIGHT_BLENDED_TRAINS.get(base_key) is my_flight:
                    _IN_FLIGHT_BLENDED_TRAINS.pop(base_key, None)
            my_flight["event"].set()


def warmup_model_async(
    *,
    disaster_id: Optional[int] = None,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> bool:
    """
    Start an idempotent, exception-safe daemon thread to warm the QRF model.

    Returns ``True`` if a background warm-up thread was launched, or ``False``
    if QRF is unusable, the model is already ready, or warm-up is in flight.
    """
    global _WARMUP_THREAD
    if not qrf_usable():
        return False
    if is_model_ready(disaster_id=disaster_id, seed=seed, n_days=n_days, n_camps=n_camps):
        return False

    with _WARMUP_STATE_LOCK:
        if is_model_ready(disaster_id=disaster_id, seed=seed, n_days=n_days, n_camps=n_camps):
            return False
        if _WARMUP_THREAD is not None and _WARMUP_THREAD.is_alive():
            return False

        def _worker() -> None:
            warm_conn = None
            resolved_did = disaster_id
            try:
                try:
                    from database import get_conn

                    warm_conn = get_conn()
                    if resolved_did is None and warm_conn is not None:
                        try:
                            with warm_conn.cursor() as cur:
                                cur.execute(
                                    "SELECT disaster_id FROM disasters "
                                    "ORDER BY (status = 'active') DESC, disaster_id DESC LIMIT 1;"
                                )
                                d_row = cur.fetchone()
                                if d_row is not None:
                                    resolved_did = int(_row_get(d_row, "disaster_id", 0))
                        except Exception:
                            _safe_rollback(warm_conn)
                except Exception:
                    warm_conn = None

                get_blended_model(
                    conn=warm_conn,
                    disaster_id=resolved_did,
                    seed=seed,
                    n_days=n_days,
                    n_camps=n_camps,
                )
            except Exception as exc:
                _logger.warning("Background QRF warm-up failed: %s", exc)
            finally:
                if warm_conn is not None:
                    try:
                        warm_conn.close()
                    except Exception:
                        pass

        thread = threading.Thread(
            target=_worker,
            name="qrf-model-warmup",
            daemon=True,
        )
        _WARMUP_THREAD = thread
        thread.start()
        return True


def load_camp_forecast_context(
    conn: Any, disaster_id: int, camp_id: int
) -> Dict[str, Any]:
    """
    Read a camp's existence, ``n_updates`` count, and latest feature snapshot
    from ``camp_daily_updates`` (falling back to ``disaster_camps``).
    Never raises for missing camps or DB errors.
    """
    default_ctx: Dict[str, Any] = {
        "is_known_camp": False,
        "n_updates": 0,
        "occupancy": 0,
        "vulnerable_share": 0.0,
        "damage_level": 1,
        "access_difficulty": 1,
        "day_index": 0,
    }
    if conn is None:
        return default_ctx

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT camp_id FROM camps WHERE camp_id = %s;", (camp_id,))
            camp_row = cur.fetchone()
            if camp_row is None:
                return default_ctx

            cur.execute(
                """
                SELECT COUNT(*) AS n_updates
                FROM camp_daily_updates
                WHERE disaster_id = %s AND camp_id = %s;
                """,
                (disaster_id, camp_id),
            )
            cnt_row = cur.fetchone()
            n_updates = int(_row_get(cnt_row, "n_updates", 0, 0) or 0)

            cur.execute(
                """
                SELECT occupancy, children_count, elderly_count, pregnant_count,
                       disabled_count, damage_level, access_difficulty, update_date
                FROM camp_daily_updates
                WHERE disaster_id = %s AND camp_id = %s
                ORDER BY update_date DESC, update_id DESC
                LIMIT 1;
                """,
                (disaster_id, camp_id),
            )
            snap = cur.fetchone()
            update_date = _row_get(snap, "update_date", 7, None) if snap is not None else None

            if snap is None:
                cur.execute(
                    """
                    SELECT occupancy, children_count, elderly_count, pregnant_count,
                           disabled_count, damage_level, access_difficulty
                    FROM disaster_camps
                    WHERE disaster_id = %s AND camp_id = %s;
                    """,
                    (disaster_id, camp_id),
                )
                snap = cur.fetchone()

            day_index = max(0, n_updates - 1) if n_updates > 0 else 0
            if update_date is not None:
                cur.execute(
                    "SELECT started_at::date AS start_date FROM disasters WHERE disaster_id = %s;",
                    (disaster_id,),
                )
                d_row = cur.fetchone()
                start_date = _row_get(d_row, "start_date", 0, None)
                if start_date is not None and hasattr(update_date, "__sub__"):
                    try:
                        day_index = max(0, int((update_date - start_date).days))
                    except Exception:
                        pass

        if snap is None:
            return {
                **default_ctx,
                "is_known_camp": True,
                "n_updates": n_updates,
                "day_index": day_index,
            }

        occ = max(0, int(_row_get(snap, "occupancy", 0, 0) or 0))
        vuln_total = (
            int(_row_get(snap, "children_count", 1, 0) or 0)
            + int(_row_get(snap, "elderly_count", 2, 0) or 0)
            + int(_row_get(snap, "pregnant_count", 3, 0) or 0)
            + int(_row_get(snap, "disabled_count", 4, 0) or 0)
        )
        vuln_share = (
            round(min(1.0, max(0.0, vuln_total / float(occ))), 4) if occ > 0 else 0.0
        )
        dmg = min(5, max(1, int(_row_get(snap, "damage_level", 5, 1) or 1)))
        acc = min(5, max(1, int(_row_get(snap, "access_difficulty", 6, 1) or 1)))

        return {
            "is_known_camp": True,
            "n_updates": n_updates,
            "occupancy": occ,
            "vulnerable_share": vuln_share,
            "damage_level": dmg,
            "access_difficulty": acc,
            "day_index": day_index,
        }
    except Exception:
        _safe_rollback(conn)
        return default_ctx


def forecast_camp_item(
    conn: Any,
    disaster_id: int,
    camp_id: int,
    item_id: int,
    *,
    model_bundle: Optional[Dict[str, Any]] = None,
    wait_for_model: bool = True,
) -> Dict[str, Any]:
    """
    Build a camp's current features from DB and forecast daily demand for one item.

    STABLE CONTRACT FOR MEMBER B (Day 5 Anomaly Triage):
    ----------------------------------------------------
    Returns a dict with exact keys:
      - ``low``: float | None
      - ``median``: float | None
      - ``high``: float | None
      - ``source``: ``"qrf"`` | ``"baseline_fallback"`` | ``"no_norm"``
      - ``interval_available``: bool (``True`` only when ``low..high`` are QRF bounds)
      - ``is_synthetic_trained``: bool
      - ``camp_id``: int
      - ``disaster_id``: int
      - ``item_id``: int
      - ``item_code``: str
      - ``n_updates``: int
      - ``occupancy``: int
      - ``training_rows``: ``{"synthetic": int, "real": int}``

    Never raises for an unknown camp, unknown item, or missing DB history:
    - Unknown camp -> ``source="baseline_fallback"`` with ``0.0`` bounds (if item has norm).
    - Unknown / non-consumable / unstandardized item -> ``source="no_norm"`` with ``None`` bounds.
    """
    item_code = ""
    item_group: Optional[str] = None
    if conn is not None:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT item_id, item_code, group_code
                    FROM items
                    WHERE item_id = %s;
                    """,
                    (item_id,),
                )
                i_row = cur.fetchone()
            if i_row is not None:
                item_code = str(_row_get(i_row, "item_code", 1, "") or "")
                item_group = _row_get(i_row, "group_code", 2, None)
        except Exception:
            _safe_rollback(conn)

    ctx = load_camp_forecast_context(conn, disaster_id, camp_id)

    bundle = model_bundle
    allow_qrf = True
    if bundle is None and qrf_usable():
        if not wait_for_model and not is_model_ready(disaster_id=disaster_id):
            warmup_model_async(disaster_id=disaster_id)
            allow_qrf = False
        else:
            try:
                bundle = get_blended_model(conn=conn, disaster_id=disaster_id)
            except Exception:
                bundle = None

    if bundle is not None:
        n_synth = int(bundle.get("n_synthetic", bundle.get("n_train_rows", 0)))
        n_real = int(bundle.get("n_real", 0))
    else:
        n_synth = len(generate_synthetic_history())
        n_real = 0

    raw_forecast = forecast_demand(
        occupancy=ctx["occupancy"],
        vulnerable_share=ctx["vulnerable_share"],
        damage_level=ctx["damage_level"],
        access_difficulty=ctx["access_difficulty"],
        item_group=item_group,
        day_index=ctx["day_index"],
        item_code=item_code,
        n_updates=ctx["n_updates"],
        is_known_camp=ctx["is_known_camp"],
        model_bundle=bundle,
        allow_qrf=allow_qrf,
    )

    is_synth_trained = (
        bool(bundle.get("is_synthetic_trained", False))
        if (bundle is not None and raw_forecast["source"] == "qrf")
        else bool(raw_forecast.get("is_synthetic_trained", False))
    )

    return {
        "low": raw_forecast["low"],
        "median": raw_forecast["median"],
        "high": raw_forecast["high"],
        "source": raw_forecast["source"],
        "interval_available": bool(raw_forecast["interval_available"]),
        "is_synthetic_trained": is_synth_trained,
        "camp_id": int(camp_id),
        "disaster_id": int(disaster_id),
        "item_id": int(item_id),
        "item_code": item_code,
        "n_updates": int(ctx["n_updates"]),
        "occupancy": int(ctx["occupancy"]),
        "training_rows": {"synthetic": n_synth, "real": n_real},
    }


# ---------------------------------------------------------------------------
# Phase 2 Day 5: Vectorized Forecast-vs-Actual Aggregation for Dashboard
# ---------------------------------------------------------------------------


def _resolve_target_date(target_date: Any):
    """Normalize target_date (None | date | datetime | ISO str) to datetime.date."""
    from datetime import date as _date, datetime as _datetime

    if target_date is None:
        return _date.today()
    if isinstance(target_date, _datetime):
        return target_date.date()
    if isinstance(target_date, _date):
        return target_date
    if isinstance(target_date, str):
        return _date.fromisoformat(target_date.strip())
    raise ValueError(f"Unsupported target_date value: {target_date!r}")


def get_forecast_vs_actual(
    conn: Any,
    disaster_id: Optional[int],
    target_date: Any = None,
    *,
    model_bundle: Optional[Dict[str, Any]] = None,
    max_camps: Optional[int] = None,
    wait_for_model: bool = True,
) -> Dict[str, Any]:
    """
    Compare total forecasted demand across open disaster camps against actual
    requested quantities for ``target_date`` (per forecastable Sphere-norm item).

    Proxy Disclosure:
    -----------------
    ``actual_requested`` sums ``request_items.qty_requested`` for non-cancelled,
    non-draft, non-rejected requests created on ``target_date`` as a proxy for
    camp consumption (actual consumption logs are not stored separately).

    Efficiency:
    -----------
    Uses a fixed small number of SQL queries (3 data SELECTs + optional 1 cache
    COUNT signature) independent of camp count, and executes a single vectorized
    QRF ``predict`` call across all eligible ``(camp, item)`` rows. Never raises
    for DB/model failures (returns zero totals with an ``"error"`` string).
    """
    try:
        resolved_date = _resolve_target_date(target_date)
    except Exception as exc:
        from datetime import date as _date

        return {
            "disaster_id": int(disaster_id) if disaster_id is not None else 0,
            "target_date": _date.today().isoformat(),
            "items": [],
            "totals": {
                "forecast_low": 0.0,
                "forecast_median": 0.0,
                "forecast_high": 0.0,
                "actual_requested": 0,
                "n_open_camps": 0,
            },
            "model": {
                "is_synthetic_trained": False,
                "training_rows": {"synthetic": 0, "real": 0},
                "has_real_data": False,
            },
            "error": f"{type(exc).__name__}: {exc}"[:240],
        }

    empty_model_meta = {
        "is_synthetic_trained": False,
        "training_rows": {"synthetic": 0, "real": 0},
        "has_real_data": False,
    }
    if conn is None or disaster_id is None:
        return {
            "disaster_id": int(disaster_id) if disaster_id is not None else 0,
            "target_date": resolved_date.isoformat(),
            "items": [],
            "totals": {
                "forecast_low": 0.0,
                "forecast_median": 0.0,
                "forecast_high": 0.0,
                "actual_requested": 0,
                "n_open_camps": 0,
            },
            "model": empty_model_meta,
        }

    did = int(disaster_id)
    eligible_codes = [e["item_code"] for e in get_core_forecast_items()]

    try:
        with conn.cursor() as cur:
            # Query 1: Forecastable catalog items
            cur.execute(
                """
                SELECT item_id, item_code, name, group_code, unit
                FROM items
                WHERE active = TRUE
                  AND item_code = ANY(%s)
                ORDER BY item_id ASC;
                """,
                (eligible_codes,),
            )
            item_rows = cur.fetchall()

            # Query 2: Open camps + latest camp_daily_updates snapshot + update count
            cur.execute(
                """
                WITH latest_updates AS (
                    SELECT DISTINCT ON (camp_id)
                        camp_id,
                        occupancy,
                        children_count,
                        elderly_count,
                        pregnant_count,
                        disabled_count,
                        damage_level,
                        access_difficulty,
                        update_date
                    FROM camp_daily_updates
                    WHERE disaster_id = %s
                    ORDER BY camp_id, update_date DESC, update_id DESC
                ),
                update_counts AS (
                    SELECT camp_id, COUNT(*) AS n_updates
                    FROM camp_daily_updates
                    WHERE disaster_id = %s
                    GROUP BY camp_id
                ),
                d_start AS (
                    SELECT started_at::date AS start_date
                    FROM disasters
                    WHERE disaster_id = %s
                )
                SELECT
                    dc.camp_id,
                    COALESCE(lu.occupancy, dc.occupancy, 0) AS occupancy,
                    COALESCE(lu.children_count, dc.children_count, 0) AS children_count,
                    COALESCE(lu.elderly_count, dc.elderly_count, 0) AS elderly_count,
                    COALESCE(lu.pregnant_count, dc.pregnant_count, 0) AS pregnant_count,
                    COALESCE(lu.disabled_count, dc.disabled_count, 0) AS disabled_count,
                    COALESCE(lu.damage_level, dc.damage_level, 1) AS damage_level,
                    COALESCE(lu.access_difficulty, dc.access_difficulty, 1) AS access_difficulty,
                    COALESCE(uc.n_updates, 0) AS n_updates,
                    lu.update_date,
                    (SELECT start_date FROM d_start) AS start_date
                FROM disaster_camps dc
                LEFT JOIN latest_updates lu ON lu.camp_id = dc.camp_id
                LEFT JOIN update_counts uc ON uc.camp_id = dc.camp_id
                WHERE dc.disaster_id = %s
                  AND dc.status = 'open'
                ORDER BY dc.camp_id ASC;
                """,
                (did, did, did, did),
            )
            camp_rows = cur.fetchall()

            # Query 3: Actual requested quantities for target_date
            cur.execute(
                """
                SELECT
                    ri.item_id,
                    COALESCE(SUM(ri.qty_requested), 0) AS actual_requested
                FROM requests r
                JOIN request_items ri ON r.request_id = ri.request_id
                WHERE r.disaster_id = %s
                  AND r.created_at::date = %s
                  AND r.status <> 'cancelled'
                  AND r.is_draft = FALSE
                  AND ri.approval_status <> 'rejected'
                GROUP BY ri.item_id;
                """,
                (did, resolved_date),
            )
            actual_rows = cur.fetchall()

        if max_camps is not None:
            camp_rows = camp_rows[: max(0, int(max_camps))]

        actual_by_item: Dict[int, int] = {}
        for arow in actual_rows:
            iid = int(_row_get(arow, "item_id", 0))
            qty = max(0, int(_row_get(arow, "actual_requested", 1, 0) or 0))
            actual_by_item[iid] = qty

        # Resolve forecastable items strictly matching SPHERE_NORMS planning values
        forecast_items: List[Dict[str, Any]] = []
        for irow in item_rows:
            code = str(_row_get(irow, "item_code", 1, "") or "")
            norm_entry = SPHERE_NORMS.get(code)
            if (
                norm_entry is None
                or norm_entry["consumable"] != "Y"
                or norm_entry["planning_value_per_person_per_day"] is None
            ):
                continue
            forecast_items.append(
                {
                    "item_id": int(_row_get(irow, "item_id", 0)),
                    "item_code": code,
                    "name": str(_row_get(irow, "name", 2, norm_entry["item_name"])),
                    "item_group": str(
                        _row_get(irow, "group_code", 3, norm_entry["item_group"])
                    ),
                    "unit": str(_row_get(irow, "unit", 4, norm_entry["unit"])),
                    "planning_value": float(
                        norm_entry["planning_value_per_person_per_day"]
                    ),
                }
            )

        bundle = model_bundle
        if bundle is None and qrf_usable() and forecast_items and camp_rows:
            if not wait_for_model:
                with _MODEL_TRAIN_LOCK:
                    bundle = _BLENDED_MODEL_CACHE.get((_MODEL_CACHE_VERSION, did, 42, 14, 50))
                if bundle is None:
                    warmup_model_async(disaster_id=did)
            else:
                try:
                    bundle = get_blended_model(conn=conn, disaster_id=did)
                except Exception:
                    bundle = None

        if bundle is not None:
            model_meta = {
                "is_synthetic_trained": bool(bundle.get("is_synthetic_trained", True)),
                "training_rows": {
                    "synthetic": int(
                        bundle.get("n_synthetic", bundle.get("n_train_rows", 0))
                    ),
                    "real": int(bundle.get("n_real", 0)),
                },
                "has_real_data": bool(bundle.get("has_real_data", False)),
            }
        else:
            model_meta = dict(empty_model_meta)

        n_items = len(forecast_items)
        n_open_camps = len(camp_rows)
        if n_items == 0:
            return {
                "disaster_id": did,
                "target_date": resolved_date.isoformat(),
                "items": [],
                "totals": {
                    "forecast_low": 0.0,
                    "forecast_median": 0.0,
                    "forecast_high": 0.0,
                    "actual_requested": 0,
                    "n_open_camps": n_open_camps,
                },
                "model": model_meta,
            }

        item_lows = [0.0] * n_items
        item_meds = [0.0] * n_items
        item_highs = [0.0] * n_items
        qrf_camp_count = 0
        baseline_camp_count = 0
        qrf_camp_features: List[Tuple[float, float, int, int, int]] = []

        can_use_qrf = qrf_usable() and bundle is not None
        for crow in camp_rows:
            occ = max(0, int(_row_get(crow, "occupancy", 1, 0) or 0))
            n_upd = int(_row_get(crow, "n_updates", 8, 0) or 0)
            use_qrf = can_use_qrf and n_upd >= COLD_START_MIN_UPDATES

            if use_qrf:
                qrf_camp_count += 1
            else:
                baseline_camp_count += 1

            if occ <= 0:
                continue

            if not use_qrf:
                occ_f = float(occ)
                for idx, it in enumerate(forecast_items):
                    val = occ_f * it["planning_value"]
                    item_lows[idx] += val
                    item_meds[idx] += val
                    item_highs[idx] += val
                continue

            vuln_total = (
                int(_row_get(crow, "children_count", 2, 0) or 0)
                + int(_row_get(crow, "elderly_count", 3, 0) or 0)
                + int(_row_get(crow, "pregnant_count", 4, 0) or 0)
                + int(_row_get(crow, "disabled_count", 5, 0) or 0)
            )
            vuln_share = round(min(1.0, max(0.0, vuln_total / float(occ))), 4)
            dmg = min(5, max(1, int(_row_get(crow, "damage_level", 6, 1) or 1)))
            acc = min(5, max(1, int(_row_get(crow, "access_difficulty", 7, 1) or 1)))

            day_idx = max(0, n_upd - 1) if n_upd > 0 else 0
            update_date = _row_get(crow, "update_date", 9, None)
            start_date = _row_get(crow, "start_date", 10, None)
            if update_date is not None and start_date is not None:
                try:
                    day_idx = max(0, int((update_date - start_date).days))
                except Exception:
                    pass

            qrf_camp_features.append((float(occ), vuln_share, dmg, acc, day_idx))

        if qrf_camp_features and bundle is not None:
            np, _ = _load_qrf_dependencies()
            group_map = bundle["group_map"]
            code_map = bundle["code_map"]
            item_encoded = [
                (
                    float(group_map.get(it["item_group"], -1)),
                    float(code_map.get(it["item_code"], -1)),
                )
                for it in forecast_items
            ]

            X_rows: List[List[float]] = []
            append_x = X_rows.append
            for occ_f, vuln_share, dmg, acc, day_idx in qrf_camp_features:
                dmg_f = float(dmg)
                acc_f = float(acc)
                day_f = float(day_idx)
                for grp_f, code_f in item_encoded:
                    append_x(
                        [occ_f, vuln_share, dmg_f, acc_f, grp_f, day_f, code_f]
                    )

            X_mat = np.asarray(X_rows, dtype=float)
            raw_preds = bundle["model"].predict(X_mat, quantiles=list(QRF_QUANTILES))
            clipped = np.maximum(0.0, np.asarray(raw_preds, dtype=float))
            sorted_q = np.sort(clipped, axis=1)
            reshaped = sorted_q.reshape(len(qrf_camp_features), n_items, 3)
            qrf_sums = reshaped.sum(axis=0)

            for idx in range(n_items):
                item_lows[idx] += float(qrf_sums[idx, 0])
                item_meds[idx] += float(qrf_sums[idx, 1])
                item_highs[idx] += float(qrf_sums[idx, 2])

        items_out: List[Dict[str, Any]] = []
        total_low = 0.0
        total_med = 0.0
        total_high = 0.0
        total_actual = 0

        for idx, it in enumerate(forecast_items):
            lo, md, hi = sorted(
                (
                    max(0.0, float(item_lows[idx])),
                    max(0.0, float(item_meds[idx])),
                    max(0.0, float(item_highs[idx])),
                )
            )
            lo_r = round(lo, 4)
            md_r = round(md, 4)
            hi_r = round(hi, 4)
            act = int(actual_by_item.get(it["item_id"], 0))

            total_low += lo_r
            total_med += md_r
            total_high += hi_r
            total_actual += act

            items_out.append(
                {
                    "item_id": it["item_id"],
                    "item_code": it["item_code"],
                    "name": it["name"],
                    "unit": it["unit"],
                    "forecast_low": lo_r,
                    "forecast_median": md_r,
                    "forecast_high": hi_r,
                    "actual_requested": act,
                    "n_camps": n_open_camps,
                    "camps_by_source": {
                        "qrf": qrf_camp_count,
                        "baseline_fallback": baseline_camp_count,
                    },
                }
            )

        return {
            "disaster_id": did,
            "target_date": resolved_date.isoformat(),
            "items": items_out,
            "totals": {
                "forecast_low": round(total_low, 4),
                "forecast_median": round(total_med, 4),
                "forecast_high": round(total_high, 4),
                "actual_requested": int(total_actual),
                "n_open_camps": n_open_camps,
            },
            "model": model_meta,
        }
    except Exception as exc:
        _safe_rollback(conn)
        return {
            "disaster_id": did,
            "target_date": resolved_date.isoformat(),
            "items": [],
            "totals": {
                "forecast_low": 0.0,
                "forecast_median": 0.0,
                "forecast_high": 0.0,
                "actual_requested": 0,
                "n_open_camps": 0,
            },
            "model": empty_model_meta,
            "error": f"{type(exc).__name__}: {exc}"[:240],
        }


# ---------------------------------------------------------------------------
# Phase 2 Day 6: Pure Evaluation Metric Helpers (Append-Only)
# ---------------------------------------------------------------------------


def mean_absolute_error(
    y_true: Sequence[float], y_pred: Sequence[float]
) -> float:
    """Return Mean Absolute Error (MAE); returns ``0.0`` for empty sequences."""
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have equal length.")
    n = len(y_true)
    if n == 0:
        return 0.0
    return float(sum(abs(float(t) - float(p)) for t, p in zip(y_true, y_pred)) / n)


def pinball_loss(
    y_true: Sequence[float], y_pred: Sequence[float], quantile: float
) -> float:
    """Return mean pinball (quantile) loss at ``quantile`` in ``(0, 1)``; ``0.0`` if empty."""
    q = float(quantile)
    if not (0.0 < q < 1.0):
        raise ValueError("quantile must be strictly between 0 and 1.")
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have equal length.")
    n = len(y_true)
    if n == 0:
        return 0.0
    total = 0.0
    for t, p in zip(y_true, y_pred):
        err = float(t) - float(p)
        total += max(q * err, (q - 1.0) * err)
    return float(total / n)


def interval_coverage(
    y_true: Sequence[float], low: Sequence[float], high: Sequence[float]
) -> float:
    """Return empirical fraction of targets inside ``[low, high]``; ``0.0`` if empty."""
    if len(y_true) != len(low) or len(y_true) != len(high):
        raise ValueError("y_true, low, and high must have equal length.")
    n = len(y_true)
    if n == 0:
        return 0.0
    covered = sum(
        1 for t, lo, hi in zip(y_true, low, high) if float(lo) <= float(t) <= float(hi)
    )
    return float(covered / n)


# ---------------------------------------------------------------------------
# Phase 2 Day 14: Non-Blocking Blended Model Retrain + Holdout Evaluation
# ---------------------------------------------------------------------------


def _build_forecast_metrics_dict(
    *,
    disaster_id: Optional[int],
    qrf_usable_flag: bool,
    model_version: int,
    synthetic_rows: int,
    real_pilot_rows: int,
    eval_res: Optional[Dict[str, Any]] = None,
    real_data_error: Optional[str] = None,
    unavailable_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble JSON-safe (no NaN/Inf) forecast evaluation metrics with explicit data disclosure."""
    did = int(disaster_id) if disaster_id is not None else 0
    n_synth = max(0, int(synthetic_rows))
    n_real = max(0, int(real_pilot_rows))

    qrf_mae = _finite_float_or_none(eval_res.get("qrf_mae")) if eval_res else None
    baseline_mae = _finite_float_or_none(eval_res.get("baseline_mae")) if eval_res else None
    coverage_80 = _finite_float_or_none(eval_res.get("interval_coverage_80")) if eval_res else None
    metrics_ready = (
        eval_res is not None
        and qrf_mae is not None
        and baseline_mae is not None
        and coverage_80 is not None
    )

    if not metrics_ready:
        evaluated_on = "unavailable"
        if unavailable_reason:
            disclosure = unavailable_reason
            data_label = "Forecast metrics unavailable"
        elif disaster_id is None:
            data_label = "No active disaster — forecast metrics unavailable"
            disclosure = "No active disaster selected; QRF MAE, baseline MAE, and 80% coverage are null."
        elif not qrf_usable_flag:
            data_label = "QRF unavailable (Sphere baseline mode)"
            disclosure = (
                "QRF dependencies are unavailable (Sphere baseline fallback active); "
                "MAE and 80% coverage metrics are null."
            )
        else:
            data_label = "Forecast evaluation unavailable"
            disclosure = "Holdout evaluation did not produce finite metrics; MAE and 80% coverage are null."
        is_synthetic = n_real == 0 or n_synth > 0
        split_strategy = None
        train_rows_cnt = None
        holdout_rows_cnt = None
    elif n_real == 0:
        evaluated_on = "synthetic_only"
        is_synthetic = True
        data_label = "Synthetic holdout only (not real accuracy)"
        disclosure = (
            f"Measured on camp-wise holdout of {n_synth} synthetic rows only (0 real pilot rows). "
            "Synthetic benchmark only — not real-world field accuracy."
        )
        split_strategy = str(eval_res.get("split_strategy") or "camp_wise_holdout")
        train_rows_cnt = int(eval_res["train_rows"]) if eval_res.get("train_rows") is not None else None
        holdout_rows_cnt = int(eval_res["holdout_rows"]) if eval_res.get("holdout_rows") is not None else None
    else:
        evaluated_on = "blended_synthetic_and_pilot"
        is_synthetic = bool(eval_res.get("is_synthetic", n_synth > 0))
        data_label = f"Blended holdout ({n_synth} synthetic + {n_real} real pilot rows)"
        disclosure = (
            f"Measured on camp-wise holdout combining {n_synth} synthetic rows and {n_real} real pilot rows "
            "(camp_daily_updates + requests demand proxy)."
        )
        split_strategy = str(eval_res.get("split_strategy") or "camp_wise_holdout")
        train_rows_cnt = int(eval_res["train_rows"]) if eval_res.get("train_rows") is not None else None
        holdout_rows_cnt = int(eval_res["holdout_rows"]) if eval_res.get("holdout_rows") is not None else None

    return {
        "disaster_id": did,
        "qrf_usable": bool(qrf_usable_flag),
        "model_version": int(model_version),
        "synthetic_rows": n_synth,
        "real_pilot_rows": n_real,
        "qrf_mae": qrf_mae,
        "baseline_mae": baseline_mae,
        "interval_coverage_80": coverage_80,
        "is_synthetic": bool(is_synthetic),
        "evaluated_on": evaluated_on,
        "data_label": data_label,
        "disclosure": disclosure,
        "split_strategy": split_strategy,
        "train_rows": train_rows_cnt,
        "holdout_rows": holdout_rows_cnt,
        "real_data_error": real_data_error,
    }


def empty_forecast_metrics(
    disaster_id: Optional[int] = None,
    *,
    qrf_usable_flag: Optional[bool] = None,
    synthetic_rows: int = 0,
    real_pilot_rows: int = 0,
    real_data_error: Optional[str] = None,
    unavailable_reason: Optional[str] = None,
    calculating: bool = False,
) -> Dict[str, Any]:
    """Return a clean empty/null or calculating forecast metrics object with zero NaN/Inf values."""
    with _MODEL_TRAIN_LOCK:
        cur_ver = _MODEL_CACHE_VERSION
    usable = qrf_usable() if qrf_usable_flag is None else bool(qrf_usable_flag)
    res = _build_forecast_metrics_dict(
        disaster_id=disaster_id,
        qrf_usable_flag=usable,
        model_version=cur_ver,
        synthetic_rows=synthetic_rows,
        real_pilot_rows=real_pilot_rows,
        eval_res=None,
        real_data_error=real_data_error,
        unavailable_reason=unavailable_reason,
    )
    if calculating:
        res["evaluated_on"] = "calculating"
        res["data_label"] = "Calculating forecast metrics..."
        res["disclosure"] = (
            "Holdout evaluation is calculating in the background; QRF MAE, baseline MAE, "
            "and 80% coverage are temporarily unavailable (null) and will appear on a later request."
        )
    return res


def _run_background_eval_worker(
    did: int,
    start_version: int,
    count_sig: int,
    seed: int,
    n_days: int,
    n_camps: int,
    base_key: Tuple[Any, ...],
    my_worker: Dict[str, Any],
) -> None:
    """Background daemon worker opening its own DB connection to compute forecast metrics."""
    bg_conn = None
    try:
        try:
            from database import get_conn as _db_get_conn

            bg_conn = _db_get_conn()
        except Exception as conn_exc:
            bg_conn = None
            raise RuntimeError(f"Failed to acquire DB connection: {conn_exc}") from conn_exc

        data = load_training_data(
            conn=bg_conn,
            disaster_id=did,
            seed=seed,
            n_days=n_days,
            n_camps=n_camps,
        )
        eval_rows = _offset_real_camp_ids_for_eval(data["rows"])
        eval_res = evaluate_models(rows=eval_rows, seed=seed)
        bg_count_sig = _get_real_data_count_signature(bg_conn, did)

        with _MODEL_TRAIN_LOCK:
            cur_version = _MODEL_CACHE_VERSION
            if cur_version == start_version:
                metrics_obj = _build_forecast_metrics_dict(
                    disaster_id=did,
                    qrf_usable_flag=True,
                    model_version=cur_version,
                    synthetic_rows=data["n_synthetic"],
                    real_pilot_rows=data["n_real"],
                    eval_res=eval_res,
                    real_data_error=data.get("real_data_error"),
                )
                cache_key = (cur_version, did, seed, n_days, n_camps)
                _EVAL_METRICS_CACHE[cache_key] = {
                    "count_signature": bg_count_sig,
                    "metrics": dict(metrics_obj),
                }
                _EVAL_METRICS_ERRORS.pop(cache_key, None)
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"[:240]
        _logger.warning(
            "Background forecast evaluation failed for disaster=%s: %s",
            did,
            err_msg,
        )
        with _MODEL_TRAIN_LOCK:
            if _MODEL_CACHE_VERSION == start_version:
                err_key = (start_version, did, seed, n_days, n_camps)
                _EVAL_METRICS_ERRORS[err_key] = {
                    "count_signature": count_sig,
                    "error": err_msg,
                }
    finally:
        if bg_conn is not None:
            try:
                bg_conn.close()
            except Exception:
                pass
        with _MODEL_TRAIN_LOCK:
            if _IN_FLIGHT_EVAL_METRICS.get(base_key) is my_worker:
                _IN_FLIGHT_EVAL_METRICS.pop(base_key, None)
        my_worker["event"].set()


def wait_for_forecast_metrics(
    disaster_id: Optional[int] = None,
    *,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
    timeout: float = 15.0,
) -> bool:
    """Wait for any in-flight background evaluation worker (helper for tests/diagnostics)."""
    workers: List[Dict[str, Any]] = []
    with _MODEL_TRAIN_LOCK:
        if disaster_id is None:
            workers = list(_IN_FLIGHT_EVAL_METRICS.values())
        else:
            w = _IN_FLIGHT_EVAL_METRICS.get((int(disaster_id), seed, n_days, n_camps))
            if w is not None:
                workers.append(w)
    if not workers:
        return True
    deadline = time.monotonic() + max(0.0, float(timeout))
    for w in workers:
        remaining = max(0.0, deadline - time.monotonic())
        if not w["event"].wait(timeout=remaining):
            return False
    return True


def get_forecast_metrics(
    conn: Any = None,
    disaster_id: Optional[int] = None,
    *,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> Dict[str, Any]:
    """
    Non-blocking lookup for per-disaster QRF vs baseline evaluation metrics.

    Never trains or evaluates synchronously on ``/dashboard``:
    - Cache hit -> returns cached metrics immediately.
    - Cache miss -> starts at most one background daemon thread per disaster
      (opening its own DB connection via ``database.get_conn()``) and immediately
      returns unavailable (null) metrics with a ``"calculating"`` label.
    - Background failure -> records error without hanging and returns unavailable (null)
      metrics cleanly (never NaN or Inf).
    """
    if disaster_id is None:
        return empty_forecast_metrics(disaster_id=None)

    did = int(disaster_id)
    usable = qrf_usable()
    count_sig = _get_real_data_count_signature(conn, did)

    if not usable:
        data = load_training_data(
            conn=conn,
            disaster_id=did,
            seed=seed,
            n_days=n_days,
            n_camps=n_camps,
        )
        return empty_forecast_metrics(
            disaster_id=did,
            qrf_usable_flag=False,
            synthetic_rows=data["n_synthetic"],
            real_pilot_rows=data["n_real"],
            real_data_error=data.get("real_data_error"),
        )

    base_key = (did, seed, n_days, n_camps)
    start_worker = False
    my_worker: Optional[Dict[str, Any]] = None
    start_version = 0

    with _MODEL_TRAIN_LOCK:
        start_version = _MODEL_CACHE_VERSION
        cache_key = (start_version, did, seed, n_days, n_camps)
        cached = _EVAL_METRICS_CACHE.get(cache_key)
        if cached is not None and cached.get("count_signature") == count_sig:
            return dict(cached["metrics"])

        prior_err = _EVAL_METRICS_ERRORS.get(cache_key)
        if (
            prior_err is not None
            and prior_err.get("count_signature") == count_sig
            and base_key not in _IN_FLIGHT_EVAL_METRICS
        ):
            err_msg = str(prior_err["error"])
            return empty_forecast_metrics(
                disaster_id=did,
                qrf_usable_flag=True,
                real_data_error=err_msg,
                unavailable_reason=f"Forecast evaluation failed: {err_msg}"[:240],
                calculating=False,
            )

        if base_key not in _IN_FLIGHT_EVAL_METRICS:
            my_worker = {"event": threading.Event(), "thread": None}
            thread = threading.Thread(
                target=_run_background_eval_worker,
                args=(did, start_version, count_sig, seed, n_days, n_camps, base_key, my_worker),
                name=f"qrf-eval-d{did}",
                daemon=True,
            )
            my_worker["thread"] = thread
            _IN_FLIGHT_EVAL_METRICS[base_key] = my_worker
            start_worker = True

    if start_worker and my_worker is not None:
        my_worker["thread"].start()

    return empty_forecast_metrics(
        disaster_id=did,
        qrf_usable_flag=True,
        calculating=True,
    )


def retrain_forecast_model(
    conn: Any = None,
    disaster_id: Optional[int] = None,
    *,
    seed: int = 42,
    n_days: int = 14,
    n_camps: int = 50,
) -> Dict[str, Any]:
    """
    Force-retrain the blended QRF model (synthetic + real pilot rows) and compute
    leak-free holdout evaluation metrics (with real camp IDs offset in a copy).

    When ``qrf_usable()`` is False, skips training, leaves cached versions untouched,
    and returns ``status="baseline_fallback"`` with ``metrics=None`` while still
    reporting ``training_rows`` and ``real_data_error``. Read-only on ``conn``.
    """
    usable = qrf_usable()
    if not usable:
        data = load_training_data(
            conn=conn,
            disaster_id=disaster_id,
            seed=seed,
            n_days=n_days,
            n_camps=n_camps,
        )
        with _MODEL_TRAIN_LOCK:
            current_version = _MODEL_CACHE_VERSION
        return {
            "status": "baseline_fallback",
            "disaster_id": int(disaster_id) if disaster_id is not None else 0,
            "model_version": int(current_version),
            "qrf_usable": False,
            "training_rows": {
                "synthetic": int(data["n_synthetic"]),
                "real": int(data["n_real"]),
            },
            "metrics": None,
            "real_data_error": data.get("real_data_error"),
        }

    _RETRAIN_ROWS_TLS.rows = None
    bundle = get_blended_model(
        conn=conn,
        force=True,
        disaster_id=disaster_id,
        seed=seed,
        n_days=n_days,
        n_camps=n_camps,
    )
    raw_rows = getattr(_RETRAIN_ROWS_TLS, "rows", None)
    _RETRAIN_ROWS_TLS.rows = None
    if raw_rows is None:
        raw_rows = load_training_data(
            conn=conn,
            disaster_id=disaster_id,
            seed=seed,
            n_days=n_days,
            n_camps=n_camps,
        )["rows"]

    eval_rows = _offset_real_camp_ids_for_eval(raw_rows)
    eval_res = evaluate_models(rows=eval_rows, seed=seed)
    model_ver = int(bundle.get("model_version", _MODEL_CACHE_VERSION))
    n_synth = int(bundle.get("n_synthetic", 0))
    n_real = int(bundle.get("n_real", 0))
    real_err = bundle.get("real_data_error")

    if disaster_id is not None:
        did = int(disaster_id)
        count_sig = bundle.get("count_signature")
        if count_sig is None:
            count_sig = _get_real_data_count_signature(conn, did)
        cached_metrics_obj = _build_forecast_metrics_dict(
            disaster_id=did,
            qrf_usable_flag=True,
            model_version=model_ver,
            synthetic_rows=n_synth,
            real_pilot_rows=n_real,
            eval_res=eval_res,
            real_data_error=real_err,
        )
        with _MODEL_TRAIN_LOCK:
            if _MODEL_CACHE_VERSION == model_ver:
                _EVAL_METRICS_CACHE[(model_ver, did, seed, n_days, n_camps)] = {
                    "count_signature": int(count_sig),
                    "metrics": cached_metrics_obj,
                }

    return {
        "status": "retrained",
        "disaster_id": int(disaster_id) if disaster_id is not None else 0,
        "model_version": model_ver,
        "qrf_usable": True,
        "training_rows": {
            "synthetic": n_synth,
            "real": n_real,
        },
        "metrics": {
            "qrf_mae": _finite_float_or_none(eval_res.get("qrf_mae")),
            "baseline_mae": _finite_float_or_none(eval_res.get("baseline_mae")),
            "interval_coverage_80": _finite_float_or_none(eval_res.get("interval_coverage_80")),
            "is_synthetic": bool(eval_res.get("is_synthetic", True)),
        },
        "real_data_error": real_err,
    }
