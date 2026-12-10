# Sphere Handbook 2018 & DDMA Relief Camp Demand Norms

> **Single Source of Truth:** This document mirrors `SPHERE_NORMS` in `engines/forecast_engine.py` for all 196 catalog items from `seed/seed_items.csv`.
>
> **Important:** Only values directly attributable to the **Sphere Handbook 2018** are marked `PUBLISHED_SPHERE_2018`. All other numeric per-person planning values are explicitly flagged `PLACEHOLDER_PENDING_DDMA` (provisional placeholders for DDMA review and synthetic QRF training) or `officer_requested`. Do **not** cite placeholder numbers as official Sphere or NDMA standards.

## 1. Published Sphere Handbook 2018 Benchmarks Used

| Component | Published Sphere 2018 Range / Figure | Planning Value Choice & Rationale | Source |
|---|---|---|---|
| Survival drinking water (`FW01`) | 2.5-3 L/person/day | **2.5 L/person/day** (lower bound of survival drinking water; conservative minimum for bottled/tanker drinking-water drafts) | Sphere Handbook 2018, WASH Standard 2.1 |
| Basic hygiene water (reference) | 2-6 L/person/day | Tracked in `SPHERE_WATER_RANGES_LITRES['basic_hygiene']` (lower bound 2.0 L) | Sphere Handbook 2018, WASH Standard 2.1 |
| Basic cooking water (reference) | 3-6 L/person/day | Tracked in `SPHERE_WATER_RANGES_LITRES['basic_cooking']` (lower bound 3.0 L) | Sphere Handbook 2018, WASH Standard 2.1 |
| Total basic water needs (reference) | 7.5-15 L/person/day | Sum of drinking + hygiene + cooking (`7.5` L lower bound) | Sphere Handbook 2018, WASH Standard 2.1 |
| Food energy requirement (reference) | ~2,100 kcal/person/day | Aggregate dietary energy benchmark across staples (`FW02`-`FW06`); individual kg/L shares are `PLACEHOLDER_PENDING_DDMA` pending DDMA ration confirmation | Sphere Handbook 2018, Food Security & Nutrition |

## 2. How Member B Should Use This (`engines/norms_engine.py`)

Match `norm_status` in code against these **exact four strings**:

- `PUBLISHED_SPHERE_2018` - Verified Sphere Handbook 2018 norm. **Safe for automatic 6 AM drafts.**
- `PUBLISHED_NDMA` - Verified NDMA India norm (reserved for DDMA/NDMA-confirmed additions). **Safe for automatic 6 AM drafts** once populated.
- `PLACEHOLDER_PENDING_DDMA` - Provisional or unconfirmed consumable:
  - Rows **with** a numeric `planning_value_per_person_per_day` (13 core daily consumables: `FW02`-`FW07`, `FW14`, `SH01`, `SH02`, `SH10`, `SH18`, `MF02`, `MF21`) are provisional placeholders. Exclude them from unattended auto-drafts by default (or gate behind an explicit provisional/demo flag and clearly warn officers/admins until DDMA confirms the numbers). Remember all 6 AM drafts remain `is_draft = TRUE` until officer confirmation.
  - Rows **without** a `planning_value_per_person_per_day` (blank) must **not** be auto-drafted.
- `officer_requested` - Camp officer explicitly states the quantity based on arrivals, demographics, clinical triage, or site conditions. **Never auto-drafted.**

### Summary Rule for Member B's `compute_daily_draft_items(...)`

1. **Exclude all `consumable == "N"` items** (`Durable`, `Infrastructure`, `Service` - e.g., blankets `CB11`, floor mats `CB12`, utensils `KU01`-`KU12`, tarpaulins `SU01`, medical devices, vehicles). Never auto-draft them.
2. **Auto-draft safely** when `consumable == "Y"`, `planning_value_per_person_per_day is not None`, `requires_approval != "Yes"`, and `norm_status in ("PUBLISHED_SPHERE_2018", "PUBLISHED_NDMA")` (currently `FW01` Drinking water at `2.5` L/person/day). Optionally include `PLACEHOLDER_PENDING_DDMA` rows with provisional values only if explicitly enabled and labelled provisional.
3. **Require officer input** for all `officer_requested` rows, all `requires_approval == "Yes"` items, and all rows where `planning_value_per_person_per_day is None`.
4. Import `SPHERE_NORMS` directly from `engines.forecast_engine` (no DB connection required).

## 3. Complete Catalog Norms Table (All 196 Items)

| item_code | item_name | unit | norm_range | planning_value_per_person_per_day | norm_status | source/citation | consumable (Y/N) | notes |
|---|---|---|---|---:|---|---|---:|---|
| FW01 | Drinking water (bottled or tanker) | litre | 2.5-3 L/person/day (drinking); 2-6 L/person/day (basic hygiene); 3-6 L/person/day (basic cooking); total 7.5-15 L/person/day | 2.5 | `PUBLISHED_SPHERE_2018` | Sphere Handbook 2018, WASH Standard 2.1 | Y | Planning value 2.5 L/person/day uses the lower bound of survival drinking water; total basic WASH water is 7.5-15 L/person/day. |
| FW02 | Rice | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.4 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; pending DDMA | Y | Provisional (~1,400 kcal share). Confirm exact daily gram ration with DDMA. |
| FW03 | Pulses (dal) | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.06 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; pending DDMA | Y | Provisional (~200 kcal + protein share). Confirm with DDMA. |
| FW04 | Wheat flour / atta | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.05 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional supplementary cereal ration; pending DDMA | Y | Provisional supplementary grain share. Confirm with DDMA. |
| FW05 | Cooking oil | litre | ~2,100 kcal/person/day total diet (Sphere 2018); single-item L provisional | 0.03 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional lipid energy share toward Sphere 2018 2,100 kcal/person/day; pending DDMA | Y | Provisional (~250 kcal share). Confirm with DDMA. |
| FW06 | Sugar | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.02 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional carbohydrate energy share; pending DDMA | Y | Provisional (~80 kcal share). Confirm with DDMA. |
| FW07 | Salt | kg | Provisional (no Sphere per-kg salt table applied) | 0.005 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional placeholder; pending DDMA | Y | Provisional iodised salt buffer (5 g/person/day). Confirm with DDMA. |
| FW08 | Tea / coffee powder | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp kitchen staple; per-person norm pending DDMA. |
| FW09 | Spices | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp kitchen staple; per-person norm pending DDMA. |
| FW10 | Coconut | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Perishable Kerala kitchen staple; per-person norm pending DDMA. |
| FW11 | Eggs | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Perishable; per-person norm pending DDMA. |
| FW12 | Vegetables | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Perishable; menu-dependent, pending DDMA. |
| FW13 | Fruit | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Perishable; pending DDMA. |
| FW14 | Biscuits / dry snacks | packet | Provisional | 0.25 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional immediate snack buffer; pending DDMA | Y | Provisional (~1 packet per 4 persons/day). Confirm packet weight with DDMA. |
| FW15 | Bread | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Perishable; pending DDMA. |
| FW16 | Ready-to-eat meals | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Semi-perishable; used when camp kitchen unavailable. |
| FW17 | Energy foods / high-energy biscuits | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Pending DDMA ration definition. |
| FW18 | Drinking water sachets | pack | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Supplement to FW01; pack volume varies. |
| FW19 | Infant formula | tin | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (infants); officer requests per infant count. |
| FW20 | Baby cereal | packet | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (infants/toddlers); officer requested. |
| FW21 | Milk powder | packet | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (children/elderly); officer requested. |
| FW22 | Special diet food (diabetic, elderly, soft food) | packet | - |  | `officer_requested` | Camp officer / medical triage (requires approval) | Y | TBC - confirm with DDMA; requires_approval=Yes. |
| FW23 | Jaggery | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Pending DDMA. |
| FW24 | Pressed / beaten rice (aval) | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Pending DDMA. |
| CB01 | Men's clothing | set | - |  | `officer_requested` | Camp officer input | Y | Issued based on arrivals/size need, not daily per-capita. |
| CB02 | Women's clothing | set | - |  | `officer_requested` | Camp officer input | Y | Issued based on arrivals/size need. |
| CB03 | Children's clothing | set | - |  | `officer_requested` | Camp officer input | Y | Issued based on children count and ages. |
| CB04 | Infant clothing | set | - |  | `officer_requested` | Camp officer input | Y | Issued based on infant count. |
| CB05 | Nightwear | set | - |  | `officer_requested` | Camp officer input | Y | Requested per camp assessment. |
| CB06 | Innerwear | piece | - |  | `officer_requested` | Camp officer input | Y | Requested per camp assessment. |
| CB07 | Saree | piece | - |  | `officer_requested` | Camp officer input | Y | Requested per camp assessment. |
| CB08 | Mundu | piece | - |  | `officer_requested` | Camp officer input | Y | Requested per camp assessment. |
| CB09 | School uniform | set | - |  | `officer_requested` | Camp officer input | Y | Requested for school-going children. |
| CB10 | Bed sheet | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB11 | Blanket | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB12 | Floor / sleeping mat | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB13 | Pillow | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB14 | Mattress | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB15 | Towel | piece | - |  | `officer_requested` | Camp officer input | Y | Issued on arrival/need, not daily auto-draft. |
| CB16 | Slippers | pair | - |  | `officer_requested` | Camp officer input | Y | Issued on arrival/size need. |
| CB17 | Shoes | pair | - |  | `officer_requested` | Camp officer input | Y | Issued on arrival/size need. |
| CB18 | Raincoat | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB19 | Woollens / jackets (cold areas) | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| CB20 | Headscarf | piece | - |  | `officer_requested` | Camp officer input | Y | Requested per camp assessment. |
| SH01 | Bathing soap | piece | Provisional (Sphere 2018 specifies soap access without fixed piece weight) | 0.03 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional (~1 bar per person per ~30 days); pending DDMA | Y | Provisional daily amortised rate (~0.03 piece/person/day). Confirm bar size with DDMA. |
| SH02 | Washing soap / detergent | piece | Provisional (Sphere 2018 specifies laundry soap access without fixed piece weight) | 0.03 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional (~1 piece per person per ~30 days); pending DDMA | Y | Provisional daily amortised rate (~0.03 piece/person/day). Confirm with DDMA. |
| SH03 | Toothpaste | tube | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Tube size varies; per-person rate pending DDMA. |
| SH04 | Toothbrush | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Arrival/periodic issue rather than daily consumption; pending DDMA. |
| SH05 | Shampoo | sachet / bottle | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Unit varies (sachet vs bottle); pending DDMA. |
| SH06 | Coconut oil (hair and skin) | bottle | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Bottle volume varies; pending DDMA. |
| SH07 | Comb | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | One-off issue per resident; pending DDMA. |
| SH08 | Nail clipper | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH09 | Razor | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Pending DDMA. |
| SH10 | Sanitary napkins | packet | Provisional | 0.03 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional camp-wide per-capita buffer; pending DDMA | Y | Provisional (~1 packet/month averaged across total occupancy). Confirm demographic rule with DDMA. |
| SH11 | Baby diapers | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (infants); officer requests per infant count. |
| SH12 | Adult diapers | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (elderly/disabled); officer requested. |
| SH13 | Tissue / toilet paper | roll | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Pending DDMA. |
| SH14 | Hand sanitizer | bottle | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Bottle size varies; pending DDMA. |
| SH15 | Handwash liquid | bottle | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Shared handwashing station norm pending DDMA. |
| SH16 | Bleaching powder | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp sanitation disinfection norm pending DDMA. |
| SH17 | Phenyl / disinfectant | litre | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp floor/toilet cleaning norm pending DDMA. |
| SH18 | Garbage bags | packet | Provisional | 0.05 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional shared camp waste collection norm; pending DDMA | Y | Provisional (~1 packet per 20 residents/day). Confirm bag count/packet with DDMA. |
| SH19 | Dustbins | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH20 | Brooms | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH21 | Mops | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH22 | Buckets | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH23 | Mugs | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH24 | Scrubbing brushes | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH25 | Portable / mobile toilets | unit | - |  | `officer_requested` | Camp officer / DDMA setup | N | Infrastructure (TBC - confirm with DDMA); excluded from auto-drafts. |
| SH26 | Privacy screens (bathing and toilet areas) | piece | - |  | `officer_requested` | Camp officer input | N | Durable (TBC - confirm with DDMA); excluded from auto-drafts. |
| MF01 | First aid kit | kit | - |  | `officer_requested` | Camp officer / medical team | N | Durable kit; excluded from auto-drafts. |
| MF02 | ORS packets | packet | Provisional | 0.05 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional dehydration prevention buffer; pending DDMA | Y | Provisional (~1 packet per 20 residents/day); track expiry. |
| MF03 | Bandages | pack | - |  | `officer_requested` | Camp officer / medical triage | Y | Clinical injury-driven demand; officer requested. |
| MF04 | Cotton | pack | - |  | `officer_requested` | Camp officer / medical triage | Y | Clinical demand; officer requested. |
| MF05 | Gauze | pack | - |  | `officer_requested` | Camp officer / medical triage | Y | Clinical demand; officer requested. |
| MF06 | Antiseptic solution / cream | bottle | - |  | `officer_requested` | Camp officer / medical triage | Y | Clinical demand (expiry tracked); officer requested. |
| MF07 | Medical gloves | pack | - |  | `officer_requested` | Camp officer / medical triage | Y | Medical staff/caregiver driven; officer requested. |
| MF08 | Face masks | piece | - |  | `officer_requested` | Camp officer / health advisory | Y | Outbreak/air-quality driven; officer requested. |
| MF09 | Thermometer | piece | - |  | `officer_requested` | Camp officer / medical team | N | Durable; excluded from auto-drafts. |
| MF10 | BP apparatus | piece | - |  | `officer_requested` | Camp officer / medical team | N | Durable; excluded from auto-drafts. |
| MF11 | Glucometer (with strips) | piece | - |  | `officer_requested` | Camp officer / medical team | N | Durable device (strip expiry); excluded from auto-drafts. |
| MF12 | Fever and pain medicines | strip | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF13 | Anti-diarrhoeal medicines | strip | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF14 | Antibiotics | strip | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF15 | Anti-allergy medicines | strip | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF16 | Skin infection / anti-fungal medicines | tube / strip | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF17 | Chronic-illness medicines (BP, sugar) | unit | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry tracked); never auto-drafted. |
| MF18 | Vaccines (e.g. tetanus) | dose | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (cold chain); TBC - confirm with DDMA. |
| MF19 | Mosquito repellent | bottle | - |  | `officer_requested` | Camp officer / health assessment | Y | Vector-risk dependent; officer requested. |
| MF20 | Mosquito nets | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| MF21 | Water purification tablets | strip | Provisional | 0.05 (provisional) | `PLACEHOLDER_PENDING_DDMA` | Provisional emergency water treatment buffer; pending DDMA | Y | Provisional (~1 strip per 20 residents/day); track expiry. |
| MF22 | Oxygen cylinder | unit | - |  | `officer_requested` | Medical officer + admin approval | N | Durable; requires_approval=Yes; TBC - confirm with DDMA. |
| MF23 | Stretcher | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| MF24 | Snake bite and rabies related supplies | unit | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry); TBC - confirm with DDMA. |
| KU01 | Cooking vessels (large) | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU02 | Pressure cookers | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU03 | Ladles | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU04 | Spoons | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU05 | Knives | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU06 | Plates | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU07 | Cups / tumblers | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU08 | Serving containers | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU09 | Storage containers | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU10 | Water storage tanks / cans | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU11 | Gas stove | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| KU12 | Gas cylinder | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable cylinder; excluded from auto-drafts. |
| KU13 | Firewood | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp kitchen fuel if LPG unavailable; pending DDMA. |
| KU14 | Kerosene | litre | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp kitchen/lighting fuel; pending DDMA. |
| KU15 | Matchbox / lighter | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Kitchen utility consumable; pending DDMA. |
| KU16 | Kitchen towels | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Kitchen utility consumable; pending DDMA. |
| SU01 | Tarpaulin | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU02 | Tent | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU03 | Plastic sheet | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU04 | Rope | metre | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU05 | Poles | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU06 | Wooden planks | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU07 | Torch / flashlight | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU08 | Batteries | pack | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Depends on camp torch/radio count; pending DDMA. |
| SU09 | Candles | packet | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Power-outage dependent; pending DDMA. |
| SU10 | Solar lamp | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU11 | Power bank | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU12 | Generator | unit | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU13 | Generator fuel | litre | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Depends on generator runtime; pending DDMA. |
| SU14 | Extension board | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU15 | Bulbs | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Camp-fixture dependent; pending DDMA. |
| SU16 | Umbrella | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU17 | Fan | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU18 | Sandbags | piece | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Flood-barrier site need; pending DDMA. |
| SU19 | Shovel | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU20 | Axe | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SG01 | Feeding bottles | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG02 | Baby wipes | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (infants); TBC - confirm with DDMA. |
| SG03 | Cradle / baby bed | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG04 | Toys / play materials | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG05 | School bags | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG06 | Notebooks | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); TBC - confirm with DDMA. |
| SG07 | Pencils / pens | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); TBC - confirm with DDMA. |
| SG08 | Textbooks | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); TBC - confirm with DDMA. |
| SG09 | Walking sticks | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG10 | Crutches | pair | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG11 | Wheelchairs | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG12 | Walking frames / aids | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG13 | Hearing aids | piece | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; TBC - confirm with DDMA. |
| SG14 | Spectacles | piece | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; TBC - confirm with DDMA. |
| SG15 | Special beds | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SG16 | Women-specific health supplies | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes (expiry); TBC - confirm with DDMA. |
| SG17 | Nutrition supplements for pregnant women | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes (expiry); TBC - confirm with DDMA. |
| SG18 | Nutrition packs for pregnant women | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes; TBC - confirm with DDMA. |
| SG19 | Referral transport for pregnant women | trip | - |  | `officer_requested` | Camp officer + admin approval | N | Service (not physical stock); requires_approval=Yes; excluded from auto-drafts. |
| CA01 | Phones | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| CA02 | Chargers | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| CA03 | SIM cards | piece | - |  | `officer_requested` | Camp officer input | Y | Admin/camp-staff setup item; TBC - confirm with DDMA. |
| CA04 | Walkie-talkies | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| CA05 | Registers | piece | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; TBC - confirm with DDMA. |
| CA06 | Stationery | pack | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; TBC - confirm with DDMA. |
| CA07 | ID cards / wristbands | piece | - |  | `officer_requested` | Camp officer input | Y | Camp registration item; TBC - confirm with DDMA. |
| CA08 | Token slips | pad | - |  | `officer_requested` | Camp officer input | Y | Camp distribution item; TBC - confirm with DDMA. |
| CA09 | Printed forms | pack | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; TBC - confirm with DDMA. |
| CA10 | Resident lists | copy | - |  | `officer_requested` | Camp officer input | Y | Camp admin item; TBC - confirm with DDMA. |
| CA11 | Signboards | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| CA12 | QR code cards / delivery slips (added for this platform) | pack | - |  | `officer_requested` | Camp officer input | Y | Platform delivery slips; TBC - confirm with DDMA. |
| SS01 | Fire extinguishers | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS02 | Lifejackets | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS03 | Life buoys | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS04 | Rescue boats | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; TBC - confirm with DDMA. |
| SS05 | Rescue ropes | metre | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS06 | Helmets | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS07 | Whistles | piece | - |  | `officer_requested` | Camp officer input | Y | Safety issue per volunteer/resident; TBC - confirm with DDMA. |
| SS08 | Safety lighting (including women-safe lighting) | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS09 | Emergency exits | unit | - |  | `officer_requested` | Camp officer / DDMA setup | N | Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts. |
| SS10 | Security staff | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| WI01 | Waste collection vehicles | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| WI02 | Waste pits / incinerators | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Infrastructure; requires_approval=Yes; TBC - confirm with DDMA. |
| WI03 | Drainage works | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Infrastructure; requires_approval=Yes; TBC - confirm with DDMA. |
| WI04 | Water filters | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| WI05 | Water tankers | trip | - |  | `officer_requested` | Camp officer input | N | Service (transport trip); TBC - confirm with DDMA. |
| WI06 | Chlorine | kg | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Bulk water treatment chemical; dosage pending DDMA. |
| PR01 | Counselling support | session | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| PR02 | Games | set | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| PR03 | Play mats | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| PR04 | Play area | unit | - |  | `officer_requested` | Camp officer input | N | Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts. |
| PR05 | Radio | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| PR06 | TV | piece | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| LV01 | Fodder | kg | - |  | `officer_requested` | Camp officer input | Y | Livestock-dependent (not human occupancy); TBC - confirm with DDMA. |
| LV02 | Veterinary supplies | kit | - |  | `officer_requested` | Camp officer + admin approval | Y | Livestock-dependent; requires_approval=Yes (expiry); TBC - confirm with DDMA. |
| LV03 | Animal shelter | unit | - |  | `officer_requested` | Camp officer input | N | Infrastructure; TBC - confirm with DDMA; excluded from auto-drafts. |
| RC01 | Gum boots | pair | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| RC02 | Cleaning gloves | pair | - |  | `officer_requested` | Camp officer input | Y | Volunteer/cleanup team driven; TBC - confirm with DDMA. |
| RC03 | Cleaning tools | set | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| RC04 | Water pumps | unit | - |  | `officer_requested` | Camp officer input | N | Durable; TBC - confirm with DDMA; excluded from auto-drafts. |
| RC05 | Re-entry household kits | kit | - |  | `officer_requested` | Camp officer input | Y | Exit/re-entry phase per household; TBC - confirm with DDMA. |
| TL01 | Vehicles | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| TL02 | Vehicle fuel | litre | - |  | `PLACEHOLDER_PENDING_DDMA` | Pending DDMA | Y | Trip/distance dependent; pending DDMA. |
| TL03 | Drivers | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| TL04 | Loading / unloading support | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
| TL05 | Boats (transport) | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; TBC - confirm with DDMA. |
