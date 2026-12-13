# Sphere Handbook 2018, Kerala Standards & Team Demand Norms

> **Single Source of Truth:** This document mirrors `SPHERE_NORMS` in `engines/forecast_engine.py` for all 196 catalog items from `seed/seed_items.csv`. See [ASSUMPTIONS_AND_SOURCES.md](ASSUMPTIONS_AND_SOURCES.md) for verified citations, secondary checks, and internal document discrepancies.
>
> **Notice:** The project team cancelled the planned DDMA visit. Allowed `norm_status` values are strictly:
> `PUBLISHED_SPHERE_2018`, `PUBLISHED_NDMA`, `PUBLISHED_KERALA_STD`, `DERIVED`, `TEAM_ASSUMPTION`, and `officer_requested`.

## 1. Published Benchmarks Referenced

| Component | Published Figure | Planning Value Choice & Status | Source |
|---|---|---|---|
| Survival drinking water (`FW01`) | 2.5–3 L/person/day (Kerala/Sphere); 20 L sanitation (Kerala); 15 L total basic WASH (Sphere 2018) | **3.0 L/person/day** — `PUBLISHED_KERALA_STD` (**verify against the Orange Book page**) | Kerala State Minimum Standards (KSDMA Orange Book, Ed. 7, Aug 2025, 2.5–3 L) via Sphere India Wayanad Case Study (2024); Sphere 2018 WASH 2.1 |
| Basic hygiene water (reference) | 2–6 L/person/day | Reference in `SPHERE_WATER_RANGES_LITRES['basic_hygiene']` | Sphere Handbook 2018, WASH Standard 2.1 |
| Basic cooking water (reference) | 3–6 L/person/day | Reference in `SPHERE_WATER_RANGES_LITRES['basic_cooking']` | Sphere Handbook 2018, WASH Standard 2.1 |
| Total basic water needs (reference) | 7.5–15 L/person/day | Reference (`SPHERE_WATER_RANGES_LITRES['total_basic']`) | Sphere Handbook 2018, WASH Standard 2.1 |
| Dietary energy (reference) | 2,100 kcal/day (Sphere 2018); 2,400 kcal adult / 1,700 kcal child (NDMA) | Food staples kept as `TEAM_ASSUMPTION` (QRF only) or `officer_requested` (6 AM drafts excluded; IFCT 2017 official PDF table/page unverified) | Sphere 2018; NDMA Minimum Standards |

## 2. Eligibility Rule for `engines/norms_engine.py`

6 AM auto-drafts include **only** `item_type = 'Consumable'` (`requires_approval != 'Yes'`) with `norm_status IN ('PUBLISHED_SPHERE_2018', 'PUBLISHED_NDMA', 'PUBLISHED_KERALA_STD', 'DERIVED')` (currently **`FW01` = 3.0 L/person/day**). All **`TEAM_ASSUMPTION`** (`13` items used for QRF synthetic simulation) and **`officer_requested`** (`182` items) go to `skipped` with reason.

## 3. Complete Catalog Norms Table (All 196 Items)

| item_code | item_name | unit | norm_range | planning_value_per_person_per_day | norm_status | source/citation | consumable (Y/N) | notes |
|---|---|---|---|---:|---|---|---:|---|
| FW01 | Drinking water (bottled or tanker) | litre | 2.5-3 L/person/day (Kerala/Sphere drinking); 20 L sanitation (Kerala); 15 L total basic WASH (Sphere 2018) | 3.0 | `PUBLISHED_KERALA_STD` | Kerala State Minimum Standards (KSDMA Orange Book, Edition 7, Aug 2025, 2.5-3 L; via Sphere India Wayanad Case Study, 2024; Sphere 2018 2.5-3 L) - verify against the Orange Book page | Y | Planning value 3.0 L/person/day matches upper bound of Kerala/Sphere survival drinking-water norm (verify against the Orange Book page). |
| FW02 | Rice | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.4 | `TEAM_ASSUMPTION` | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) | Y | Provisional (~1,400 kcal share). Team assumption for simulation only; official IFCT 2017 table/page unverified so excluded from 6 AM drafts. |
| FW03 | Pulses (dal) | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.06 | `TEAM_ASSUMPTION` | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) | Y | Provisional (~200 kcal + protein share). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW04 | Wheat flour / atta | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.05 | `TEAM_ASSUMPTION` | Provisional supplementary cereal ration; team assumption (no DDMA visit) | Y | Provisional supplementary grain share. Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW05 | Cooking oil | litre | ~2,100 kcal/person/day total diet (Sphere 2018); single-item L provisional | 0.03 | `TEAM_ASSUMPTION` | Provisional lipid energy share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) | Y | Provisional (~250 kcal share). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW06 | Sugar | kg | ~2,100 kcal/person/day total diet (Sphere 2018); single-item kg provisional | 0.02 | `TEAM_ASSUMPTION` | Provisional carbohydrate energy share; team assumption (no DDMA visit) | Y | Provisional (~80 kcal share). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW07 | Salt | kg | Provisional (no Sphere per-kg salt table applied) | 0.005 | `TEAM_ASSUMPTION` | Provisional placeholder; team assumption (no DDMA visit) | Y | Provisional iodised salt buffer (5 g/person/day). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW08 | Tea / coffee powder | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp kitchen staple; per-person norm camp officer sets quantity (no DDMA visit). |
| FW09 | Spices | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp kitchen staple; per-person norm camp officer sets quantity (no DDMA visit). |
| FW10 | Coconut | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Perishable Kerala kitchen staple; per-person norm camp officer sets quantity (no DDMA visit). |
| FW11 | Eggs | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Perishable; per-person norm camp officer sets quantity (no DDMA visit). |
| FW12 | Vegetables | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Perishable; menu-dependent, camp officer sets quantity (no DDMA visit). |
| FW13 | Fruit | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Perishable; camp officer sets quantity (no DDMA visit). |
| FW14 | Biscuits / dry snacks | packet | Provisional | 0.25 | `TEAM_ASSUMPTION` | Provisional immediate snack buffer; team assumption (no DDMA visit) | Y | Provisional (~1 packet per 4 persons/day). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| FW15 | Bread | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Perishable; camp officer sets quantity (no DDMA visit). |
| FW16 | Ready-to-eat meals | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Semi-perishable; used when camp kitchen unavailable. |
| FW17 | Energy foods / high-energy biscuits | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Pending DDMA ration definition. |
| FW18 | Drinking water sachets | pack | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Supplement to FW01; pack volume varies. |
| FW19 | Infant formula | tin | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (infants); officer requests per infant count. |
| FW20 | Baby cereal | packet | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (infants/toddlers); officer requested. |
| FW21 | Milk powder | packet | - |  | `officer_requested` | Camp officer / health assessment | Y | Demographic-specific (children/elderly); officer requested. |
| FW22 | Special diet food (diabetic, elderly, soft food) | packet | - |  | `officer_requested` | Camp officer / medical triage (requires approval) | Y | Team scope (officer requested); requires_approval=Yes. |
| FW23 | Jaggery | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp officer sets quantity based on camp conditions (no DDMA visit). |
| FW24 | Pressed / beaten rice (aval) | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp officer sets quantity based on camp conditions (no DDMA visit). |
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
| SH01 | Bathing soap | piece | Provisional (Sphere 2018 specifies soap access without fixed piece weight) | 0.03 | `TEAM_ASSUMPTION` | Team assumption (~1 bar per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece) | Y | Team assumption (~0.03 piece/person/day; excluded from 6 AM auto-drafts). |
| SH02 | Washing soap / detergent | piece | Provisional (Sphere 2018 specifies laundry soap access without fixed piece weight) | 0.03 | `TEAM_ASSUMPTION` | Team assumption (~1 piece per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece) | Y | Team assumption (~0.03 piece/person/day; excluded from 6 AM auto-drafts). |
| SH03 | Toothpaste | tube | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Tube size varies; per-person rate camp officer sets quantity (no DDMA visit). |
| SH04 | Toothbrush | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Arrival/periodic issue rather than daily consumption; camp officer sets quantity (no DDMA visit). |
| SH05 | Shampoo | sachet / bottle | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Unit varies (sachet vs bottle); camp officer sets quantity (no DDMA visit). |
| SH06 | Coconut oil (hair and skin) | bottle | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Bottle volume varies; camp officer sets quantity (no DDMA visit). |
| SH07 | Comb | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | One-off issue per resident; camp officer sets quantity (no DDMA visit). |
| SH08 | Nail clipper | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH09 | Razor | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp officer sets quantity based on camp conditions (no DDMA visit). |
| SH10 | Sanitary napkins | packet | Provisional | 0.03 | `TEAM_ASSUMPTION` | Provisional camp-wide per-capita buffer; team assumption (no DDMA visit) | Y | Provisional (~1 packet/month averaged across total occupancy). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| SH11 | Baby diapers | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (infants); officer requests per infant count. |
| SH12 | Adult diapers | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (elderly/disabled); officer requested. |
| SH13 | Tissue / toilet paper | roll | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp officer sets quantity based on camp conditions (no DDMA visit). |
| SH14 | Hand sanitizer | bottle | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Bottle size varies; camp officer sets quantity (no DDMA visit). |
| SH15 | Handwash liquid | bottle | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Shared handwashing station norm camp officer sets quantity (no DDMA visit). |
| SH16 | Bleaching powder | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp sanitation disinfection norm camp officer sets quantity (no DDMA visit). |
| SH17 | Phenyl / disinfectant | litre | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp floor/toilet cleaning norm camp officer sets quantity (no DDMA visit). |
| SH18 | Garbage bags | packet | Provisional | 0.05 | `TEAM_ASSUMPTION` | Provisional shared camp waste collection norm; team assumption (no DDMA visit) | Y | Provisional (~1 packet per 20 residents/day). Team assumption for simulation only; excluded from 6 AM auto-drafts. |
| SH19 | Dustbins | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH20 | Brooms | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH21 | Mops | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH22 | Buckets | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH23 | Mugs | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH24 | Scrubbing brushes | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SH25 | Portable / mobile toilets | unit | - |  | `officer_requested` | Camp officer / facility setup | N | Infrastructure (Team scope (officer requested)); excluded from auto-drafts. |
| SH26 | Privacy screens (bathing and toilet areas) | piece | - |  | `officer_requested` | Camp officer input | N | Durable (Team scope (officer requested)); excluded from auto-drafts. |
| MF01 | First aid kit | kit | - |  | `officer_requested` | Camp officer / medical team | N | Durable kit; excluded from auto-drafts. |
| MF02 | ORS packets | packet | Provisional | 0.05 | `TEAM_ASSUMPTION` | Provisional dehydration prevention buffer; team assumption (no DDMA visit) | Y | Provisional (~1 packet per 20 residents/day); track expiry. |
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
| MF18 | Vaccines (e.g. tetanus) | dose | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (cold chain); Team scope (officer requested). |
| MF19 | Mosquito repellent | bottle | - |  | `officer_requested` | Camp officer / health assessment | Y | Vector-risk dependent; officer requested. |
| MF20 | Mosquito nets | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| MF21 | Water purification tablets | strip | Provisional | 0.05 | `TEAM_ASSUMPTION` | Provisional emergency water treatment buffer; team assumption (no DDMA visit) | Y | Provisional (~1 strip per 20 residents/day); track expiry. |
| MF22 | Oxygen cylinder | unit | - |  | `officer_requested` | Medical officer + admin approval | N | Durable; requires_approval=Yes; Team scope (officer requested). |
| MF23 | Stretcher | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| MF24 | Snake bite and rabies related supplies | unit | - |  | `officer_requested` | Medical officer + admin approval | Y | requires_approval=Yes (expiry); Team scope (officer requested). |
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
| KU13 | Firewood | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp kitchen fuel if LPG unavailable; camp officer sets quantity (no DDMA visit). |
| KU14 | Kerosene | litre | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp kitchen/lighting fuel; camp officer sets quantity (no DDMA visit). |
| KU15 | Matchbox / lighter | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Kitchen utility consumable; camp officer sets quantity (no DDMA visit). |
| KU16 | Kitchen towels | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Kitchen utility consumable; camp officer sets quantity (no DDMA visit). |
| SU01 | Tarpaulin | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU02 | Tent | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU03 | Plastic sheet | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU04 | Rope | metre | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU05 | Poles | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU06 | Wooden planks | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU07 | Torch / flashlight | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU08 | Batteries | pack | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Depends on camp torch/radio count; camp officer sets quantity (no DDMA visit). |
| SU09 | Candles | packet | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Power-outage dependent; camp officer sets quantity (no DDMA visit). |
| SU10 | Solar lamp | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU11 | Power bank | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU12 | Generator | unit | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU13 | Generator fuel | litre | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Depends on generator runtime; camp officer sets quantity (no DDMA visit). |
| SU14 | Extension board | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU15 | Bulbs | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Camp-fixture dependent; camp officer sets quantity (no DDMA visit). |
| SU16 | Umbrella | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU17 | Fan | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU18 | Sandbags | piece | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Flood-barrier site need; camp officer sets quantity (no DDMA visit). |
| SU19 | Shovel | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SU20 | Axe | piece | - |  | `officer_requested` | Camp officer input | N | Durable/reusable; excluded from auto-drafts. |
| SG01 | Feeding bottles | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG02 | Baby wipes | packet | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (infants); Team scope (officer requested). |
| SG03 | Cradle / baby bed | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG04 | Toys / play materials | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG05 | School bags | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG06 | Notebooks | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); Team scope (officer requested). |
| SG07 | Pencils / pens | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); Team scope (officer requested). |
| SG08 | Textbooks | piece | - |  | `officer_requested` | Camp officer input | Y | Demographic-specific (students); Team scope (officer requested). |
| SG09 | Walking sticks | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG10 | Crutches | pair | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG11 | Wheelchairs | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG12 | Walking frames / aids | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG13 | Hearing aids | piece | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; Team scope (officer requested). |
| SG14 | Spectacles | piece | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; Team scope (officer requested). |
| SG15 | Special beds | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SG16 | Women-specific health supplies | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes (expiry); Team scope (officer requested). |
| SG17 | Nutrition supplements for pregnant women | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes (expiry); Team scope (officer requested). |
| SG18 | Nutrition packs for pregnant women | pack | - |  | `officer_requested` | Camp officer + admin approval | Y | requires_approval=Yes; Team scope (officer requested). |
| SG19 | Referral transport for pregnant women | trip | - |  | `officer_requested` | Camp officer + admin approval | N | Service (not physical stock); requires_approval=Yes; excluded from auto-drafts. |
| CA01 | Phones | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| CA02 | Chargers | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| CA03 | SIM cards | piece | - |  | `officer_requested` | Camp officer input | Y | Admin/camp-staff setup item; Team scope (officer requested). |
| CA04 | Walkie-talkies | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| CA05 | Registers | piece | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; Team scope (officer requested). |
| CA06 | Stationery | pack | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; Team scope (officer requested). |
| CA07 | ID cards / wristbands | piece | - |  | `officer_requested` | Camp officer input | Y | Camp registration item; Team scope (officer requested). |
| CA08 | Token slips | pad | - |  | `officer_requested` | Camp officer input | Y | Camp distribution item; Team scope (officer requested). |
| CA09 | Printed forms | pack | - |  | `officer_requested` | Camp officer input | Y | Camp admin stationery; Team scope (officer requested). |
| CA10 | Resident lists | copy | - |  | `officer_requested` | Camp officer input | Y | Camp admin item; Team scope (officer requested). |
| CA11 | Signboards | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| CA12 | QR code cards / delivery slips (added for this platform) | pack | - |  | `officer_requested` | Camp officer input | Y | Platform delivery slips; Team scope (officer requested). |
| SS01 | Fire extinguishers | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS02 | Lifejackets | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS03 | Life buoys | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS04 | Rescue boats | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Durable; requires_approval=Yes; Team scope (officer requested). |
| SS05 | Rescue ropes | metre | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS06 | Helmets | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS07 | Whistles | piece | - |  | `officer_requested` | Camp officer input | Y | Safety issue per volunteer/resident; Team scope (officer requested). |
| SS08 | Safety lighting (including women-safe lighting) | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| SS09 | Emergency exits | unit | - |  | `officer_requested` | Camp officer / facility setup | N | Infrastructure; Team scope (officer requested); excluded from auto-drafts. |
| SS10 | Security staff | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| WI01 | Waste collection vehicles | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| WI02 | Waste pits / incinerators | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Infrastructure; requires_approval=Yes; Team scope (officer requested). |
| WI03 | Drainage works | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Infrastructure; requires_approval=Yes; Team scope (officer requested). |
| WI04 | Water filters | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| WI05 | Water tankers | trip | - |  | `officer_requested` | Camp officer input | N | Service (transport trip); Team scope (officer requested). |
| WI06 | Chlorine | kg | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Bulk water treatment chemical; dosage camp officer sets quantity (no DDMA visit). |
| PR01 | Counselling support | session | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| PR02 | Games | set | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| PR03 | Play mats | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| PR04 | Play area | unit | - |  | `officer_requested` | Camp officer input | N | Infrastructure; Team scope (officer requested); excluded from auto-drafts. |
| PR05 | Radio | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| PR06 | TV | piece | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| LV01 | Fodder | kg | - |  | `officer_requested` | Camp officer input | Y | Livestock-dependent (not human occupancy); Team scope (officer requested). |
| LV02 | Veterinary supplies | kit | - |  | `officer_requested` | Camp officer + admin approval | Y | Livestock-dependent; requires_approval=Yes (expiry); Team scope (officer requested). |
| LV03 | Animal shelter | unit | - |  | `officer_requested` | Camp officer input | N | Infrastructure; Team scope (officer requested); excluded from auto-drafts. |
| RC01 | Gum boots | pair | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| RC02 | Cleaning gloves | pair | - |  | `officer_requested` | Camp officer input | Y | Volunteer/cleanup team driven; Team scope (officer requested). |
| RC03 | Cleaning tools | set | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| RC04 | Water pumps | unit | - |  | `officer_requested` | Camp officer input | N | Durable; Team scope (officer requested); excluded from auto-drafts. |
| RC05 | Re-entry household kits | kit | - |  | `officer_requested` | Camp officer input | Y | Exit/re-entry phase per household; Team scope (officer requested). |
| TL01 | Vehicles | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| TL02 | Vehicle fuel | litre | - |  | `officer_requested` | Camp officer input (team scope, no DDMA visit) | Y | Trip/distance dependent; camp officer sets quantity (no DDMA visit). |
| TL03 | Drivers | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| TL04 | Loading / unloading support | person | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
| TL05 | Boats (transport) | unit | - |  | `officer_requested` | Camp officer + admin approval | N | Service; requires_approval=Yes; Team scope (officer requested). |
