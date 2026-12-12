# Relief Norms, Sources, and Team Assumptions

> **Scope Notice:** The project team cancelled the planned DDMA office visit. Every demand norm and status in `engines/forecast_engine.py`, `engines/norms_engine.py`, `docs/SPHERE_NORMS.md`, and `docs/CONSUMABLES_MAPPING.md` now uses either a cited standard or an explicitly labeled `TEAM_ASSUMPTION` / `officer_requested` classification. **No numbers were invented.**

---

## 1. Standards Used

### A. Sphere Handbook (2018 Edition)
- **Total basic water needs:** `15 L/person/day` (`7.5–15 L/person/day` range across survival drinking, basic hygiene, and basic cooking) — WASH Standard 2.1.
- **Survival drinking water:** `2.5–3 L/person/day` — WASH Standard 2.1.
- **Basic hygiene water:** `2–6 L/person/day` — WASH Standard 2.1.
- **Dietary energy intake:** `2,100 kcal/person/day` — Food Security & Nutrition Standard.
- **Covered living space (shelter):** `3.5–4.5 m^2/person` — Shelter and Settlement Standard.
- **Sanitation (toilets):** `20 persons per toilet` maximum — WASH Excreta Management Standard.
- **Hygiene soap indicator:** `250 g/person/month` (`250 / 30 = 8.33 g/person/day`) — cited via secondary source (**secondary source, verify in handbook**). Not auto-drafted because catalog items `SH01` and `SH02` use unit `piece` rather than `g` or `kg`.

### B. NDMA Minimum Standards (India)
- **Dietary energy intake (adult):** `2,400 kcal/person/day`.
- **Dietary energy intake (child):** `1,700 kcal/person/day`.
- **Sanitation (toilets):** `1 toilet per 30 persons`.

### C. Kerala State Minimum Standards
- **Source cited:** KSDMA Orange Book (Edition 7, Aug 2025), as quoted in Sphere India *"Minimum Standards of Relief: Wayanad Case Study"* (2024).
- **Standards cited:**
  - **Drinking water:** `2.5–3 L/person/day`.
  - **Water for sanitation / other needs:** `20 L/person/day`.
  - **Sanitation (toilets):** `1 toilet per 20 persons`.
  - **Targeted provisions:** Dignity kits, LPG cooking fuel, and milk for children aged `0–12` and lactating mothers.
- **Internal Consistency Note (Important):** The Sphere India Wayanad Case Study contains an internal discrepancy — one table row prints `2 L` drinking water while another states `2.5–3 L`. Therefore the `3.0 L/person/day` rate chosen for `FW01` is tagged **`verify against the Orange Book page`** and checked directly against the `2.5–3 L` Sphere 2018 / Kerala survival ceiling.

### D. Indian Food Composition Tables (IFCT 2017 — ICMR-NIN) Investigation
- **Attempted check:** Searched via web for raw milled rice energy (`A015`, *Cereals and Millets*). Secondary web summaries returned `1,491 kJ` (`~356 kcal`) per `100 g` edible portion, **but no direct official ICMR-NIN PDF page/table could be opened and verified from the source document in this environment** (`secondary source, verify`).
- **Decision:** Per team verification rules, rice (`FW02`) and other food staples were **NOT** promoted to `DERIVED`.

---

## 2. Sourced & Numeric-Rate Items (`14` Items)

Only **`FW01`** (`PUBLISHED_KERALA_STD`) is eligible for **automatic 6 AM draft generation** via `engines/norms_engine.py`. The other `13` numeric rows remain **`TEAM_ASSUMPTION`** strictly for QRF synthetic simulation and baseline forecasting, and are **skipped by 6 AM auto-drafts**.

| `item_code` | Item | Rate / person / day | Unit | Status | Exact Source & Edition | Calculation Shown | Verified |
|---|---|---:|---|---|---|---|---|
| `FW01` | Drinking water (bottled or tanker) | `3.0` | `litre` | `PUBLISHED_KERALA_STD` | KSDMA Orange Book (Ed. 7, Aug 2025, `2.5–3 L`) via Sphere India Wayanad Case Study (2024); Sphere 2018 (`2.5–3 L`) | Upper bound of `2.5–3 L/person/day` = `3.0` (`ceil(occ * 3.0)`) — **verify against the Orange Book page** | `secondary` |
| `FW02` | Rice | `0.40` | `kg` | `TEAM_ASSUMPTION` | Team provisional Kerala camp ration share toward `2,100 kcal/day` (Sphere 2018); IFCT 2017 `A015` PDF table/page unverified | Existing project assumption kept for QRF simulation only (`0.40 kg/person/day`); **excluded from 6 AM drafts** | `no` |
| `FW03` | Pulses (dal) | `0.06` | `kg` | `TEAM_ASSUMPTION` | Team provisional camp protein share | Existing project assumption (`0.06 kg/person/day`); **excluded from 6 AM drafts** | `no` |
| `FW04` | Wheat flour / atta | `0.05` | `kg` | `TEAM_ASSUMPTION` | Team provisional supplementary cereal share | Existing project assumption (`0.05 kg/person/day`); **excluded from 6 AM drafts** | `no` |
| `FW05` | Cooking oil | `0.03` | `litre` | `TEAM_ASSUMPTION` | Team provisional lipid energy share | Existing project assumption (`0.03 L/person/day`); **excluded from 6 AM drafts** | `no` |
| `FW06` | Sugar | `0.02` | `kg` | `TEAM_ASSUMPTION` | Team provisional carbohydrate energy share | Existing project assumption (`0.02 kg/person/day`); **excluded from 6 AM drafts** | `no` |
| `FW07` | Salt | `0.005` | `kg` | `TEAM_ASSUMPTION` | Team provisional iodised salt buffer | `5 g / 1000 = 0.005 kg/person/day`; **excluded from 6 AM drafts** | `no` |
| `FW14` | Biscuits / dry snacks | `0.25` | `packet` | `TEAM_ASSUMPTION` | Team provisional immediate snack buffer | `1 packet / 4 persons/day = 0.25`; **excluded from 6 AM drafts** | `no` |
| `SH01` | Bathing soap | `0.03` | `piece` | `TEAM_ASSUMPTION` | Team provisional bar estimate (Sphere `250 g/month = 8.33 g/day` secondary source cannot map to `piece`) | `1 piece / ~30 days ≈ 0.03`; **excluded from 6 AM drafts** | `secondary` (rate not applied due to unit) |
| `SH02` | Washing soap / detergent | `0.03` | `piece` | `TEAM_ASSUMPTION` | Team provisional bar estimate (Sphere `250 g/month = 8.33 g/day` secondary source cannot map to `piece`) | `1 piece / ~30 days ≈ 0.03`; **excluded from 6 AM drafts** | `secondary` (rate not applied due to unit) |
| `SH10` | Sanitary napkins | `0.03` | `packet` | `TEAM_ASSUMPTION` | Team camp-wide buffer assumption | `1 packet / ~30 days ≈ 0.03` averaged over occupancy; **excluded from 6 AM drafts** | `no` |
| `SH18` | Garbage bags | `0.05` | `packet` | `TEAM_ASSUMPTION` | Team shared camp waste collection estimate | `1 packet / 20 persons/day = 0.05`; **excluded from 6 AM drafts** | `no` |
| `MF02` | ORS packets | `0.05` | `packet` | `TEAM_ASSUMPTION` | Team dehydration prevention buffer | `1 packet / 20 persons/day = 0.05`; **excluded from 6 AM drafts** | `no` |
| `MF21` | Water purification tablets | `0.05` | `strip` | `TEAM_ASSUMPTION` | Team water treatment buffer | `1 strip / 20 persons/day = 0.05`; **excluded from 6 AM drafts** | `no` |

*(Summary across all 196 items: `PUBLISHED_KERALA_STD = 1`, `PUBLISHED_SPHERE_2018 = 0`, `PUBLISHED_NDMA = 0`, `DERIVED = 0`, `TEAM_ASSUMPTION = 13`, `officer_requested = 182`.)*

---

## 3. Not Published, Team Assumptions (`182` `officer_requested` Items)

For all remaining **`182` items** without a verified per-person daily rate, **no rate is invented**. Camp officers inspect site conditions and enter these quantities explicitly:
- **Food & Water without daily rates (`16` items):** `FW08`–`FW13` (tea/coffee, spices, coconut, eggs, vegetables, fruit), `FW15`–`FW24` (bread, RTE meals, energy biscuits, sachets, infant formula, baby cereal, milk powder, special diet food, jaggery, aval).
- **Sanitation, Hygiene & Fuel Consumables without daily rates (`18` items):** `SH03`–`SH07`, `SH09`, `SH13`–`SH17`, `KU13`–`KU16`, `SU08`, `SU09`, `SU13`, `SU15`, `SU18`, `WI06` (chlorine), `TL02` (fuel).
- **Officer-Requested Consumables (`54` items):** Demographics/medical/clothing consumables (`FW19`–`FW22`, `CB01`–`CB09`, `CB15`–`CB17`, `CB20`, `SH11`, `SH12`, `MF03`–`MF08`, `MF12`–`MF19`, `MF24`, `SG02`, `SG06`–`SG08`, `SG16`–`SG18`, `CA03`, `CA05`–`CA10`, `CA12`, `SS07`, `LV01`, `LV02`, `RC02`, `RC05`).
- **Non-Consumables (`94` items — `79` `Durable`, `9` `Service`, `6` `Infrastructure`):** Blankets, mats, utensils, tarpaulins, medical devices, transport services, sanitation works — always officer-requested.

---

## 4. SAW Weights (`engines/priority_engine.py`)

> **Status:** Set by the project team; no published standard exists; sensitivity not performed.

Current `DEFAULT_SAW_WEIGHTS` in `engines/priority_engine.py` (kept unchanged):

| Criterion Key | Field Basis | Weight |
|---|---|---:|
| `vulnerable` | `(children + elderly + pregnant + disabled) / occupancy` (capped at `1.0`) | `0.25` |
| `people` | `occupancy / max_occupancy` | `0.20` |
| `damage` | `(damage_level - 1) / 4.0` (`1..5`) | `0.20` |
| `access` | `(access_difficulty - 1) / 4.0` (`1..5`) | `0.15` |
| `time` | `min(hours_since_last_supply_or_created, 72) / 72.0` | `0.10` |
| `escalation` | `1.0` if active emergency request exists else `0.0` | `0.10` |
| **Total** | | **`1.00`** |
