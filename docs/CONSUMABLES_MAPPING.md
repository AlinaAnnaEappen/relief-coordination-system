# Catalog Consumables vs Durable/Reusable Mapping (196 Items)

> **Owner:** Member B (6 AM Automation & Norms Alignment)
> **Sources Used:** `seed/seed_items.csv` (`item_code`, `item_type`, `requires_approval`), [SPHERE_NORMS.md](SPHERE_NORMS.md), and [ASSUMPTIONS_AND_SOURCES.md](ASSUMPTIONS_AND_SOURCES.md).
> **Notice:** No DDMA visit will happen. Allowed statuses are strictly `PUBLISHED_SPHERE_2018`, `PUBLISHED_NDMA`, `PUBLISHED_KERALA_STD`, `DERIVED`, `TEAM_ASSUMPTION`, and `officer_requested`.

## Summary Counts

| Category | Count | 6 AM Auto-Draft Rule |
|---|---:|---|
| `Consumable` — `PUBLISHED_KERALA_STD` (`FW01`) | 1 | **Auto-drafted at 6 AM** (`ceil(Headcount x 3.0 L)`) |
| `Consumable` — `TEAM_ASSUMPTION` (Provisional values) | 13 | **Excluded from 6 AM auto-drafts** (QRF synthetic simulation only) |
| `Consumable` — `officer_requested` | 88 | **Excluded from 6 AM auto-drafts** (officer enters quantity) |
| Non-Consumable (`Durable` 79, `Service` 9, `Infrastructure` 6) — `officer_requested` | 94 | **Excluded from 6 AM auto-drafts** (requested manually by officer) |
| **Total Catalog Items** | **196** | |

---

## 1. Consumable Items (`item_type = 'Consumable'`, 102 Items)

### 1A. Verified 6 AM Auto-Draft Benchmark (`PUBLISHED_KERALA_STD`, 1 Item)

| item_code | item_name | group | unit | item_type | requires_approval | per_person_daily_qty | norm_status | 6am_auto_draft_rule | source |
|---|---|---|---|---|---|---|---|---|---|
| FW01 | Drinking water (bottled or tanker) | FW | litre | Consumable | No | 3.0 | `PUBLISHED_KERALA_STD` | Included in 6 AM auto-drafts (ceil(Headcount x 3.0)) | Kerala State Minimum Standards (KSDMA Orange Book, Edition 7, Aug 2025, 2.5-3 L; via Sphere India Wayanad Case Study, 2024; Sphere 2018 2.5-3 L) - verify against the Orange Book page |

### 1B. Provisional Simulation Assumptions (`TEAM_ASSUMPTION`, 13 Items)

| item_code | item_name | group | unit | item_type | requires_approval | per_person_daily_qty | norm_status | 6am_auto_draft_rule | source |
|---|---|---|---|---|---|---|---|---|---|
| FW02 | Rice | FW | kg | Consumable | No | 0.4 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) |
| FW03 | Pulses (dal) | FW | kg | Consumable | No | 0.06 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional Kerala camp ration share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) |
| FW04 | Wheat flour / atta | FW | kg | Consumable | No | 0.05 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional supplementary cereal ration; team assumption (no DDMA visit) |
| FW05 | Cooking oil | FW | litre | Consumable | No | 0.03 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional lipid energy share toward Sphere 2018 2,100 kcal/person/day; team assumption (no DDMA visit) |
| FW06 | Sugar | FW | kg | Consumable | No | 0.02 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional carbohydrate energy share; team assumption (no DDMA visit) |
| FW07 | Salt | FW | kg | Consumable | No | 0.005 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional placeholder; team assumption (no DDMA visit) |
| FW14 | Biscuits / dry snacks | FW | packet | Consumable | No | 0.25 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional immediate snack buffer; team assumption (no DDMA visit) |
| SH01 | Bathing soap | SH | piece | Consumable | No | 0.03 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Team assumption (~1 bar per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece) |
| SH02 | Washing soap / detergent | SH | piece | Consumable | No | 0.03 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Team assumption (~1 piece per 30 days; Sphere 250 g/person/month = 8.33 g/day secondary source cannot be converted to unit piece) |
| SH10 | Sanitary napkins | SH | packet | Consumable | No | 0.03 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional camp-wide per-capita buffer; team assumption (no DDMA visit) |
| SH18 | Garbage bags | SH | packet | Consumable | No | 0.05 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional shared camp waste collection norm; team assumption (no DDMA visit) |
| MF02 | ORS packets | MF | packet | Consumable | No | 0.05 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional dehydration prevention buffer; team assumption (no DDMA visit) |
| MF21 | Water purification tablets | MF | strip | Consumable | No | 0.05 | `TEAM_ASSUMPTION` | Excluded from 6 AM auto-drafts (TEAM_ASSUMPTION used for QRF simulation only) | Provisional emergency water treatment buffer; team assumption (no DDMA visit) |

### 1C. Officer-Requested Consumables (`officer_requested`, 88 Items)

| item_code | item_name | group | unit | item_type | requires_approval | per_person_daily_qty | norm_status | 6am_auto_draft_rule | source |
|---|---|---|---|---|---|---|---|---|---|
| FW08 | Tea / coffee powder | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW09 | Spices | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW10 | Coconut | FW | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW11 | Eggs | FW | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW12 | Vegetables | FW | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW13 | Fruit | FW | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW15 | Bread | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW16 | Ready-to-eat meals | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW17 | Energy foods / high-energy biscuits | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW18 | Drinking water sachets | FW | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW19 | Infant formula | FW | tin | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / health assessment |
| FW20 | Baby cereal | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / health assessment |
| FW21 | Milk powder | FW | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / health assessment |
| FW22 | Special diet food (diabetic, elderly, soft food) | FW | packet | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage (requires approval) |
| FW23 | Jaggery | FW | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| FW24 | Pressed / beaten rice (aval) | FW | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| CB01 | Men's clothing | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB02 | Women's clothing | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB03 | Children's clothing | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB04 | Infant clothing | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB05 | Nightwear | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB06 | Innerwear | CB | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB07 | Saree | CB | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB08 | Mundu | CB | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB09 | School uniform | CB | set | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB15 | Towel | CB | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB16 | Slippers | CB | pair | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB17 | Shoes | CB | pair | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CB20 | Headscarf | CB | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SH03 | Toothpaste | SH | tube | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH04 | Toothbrush | SH | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH05 | Shampoo | SH | sachet / bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH06 | Coconut oil (hair and skin) | SH | bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH07 | Comb | SH | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH09 | Razor | SH | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH11 | Baby diapers | SH | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SH12 | Adult diapers | SH | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SH13 | Tissue / toilet paper | SH | roll | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH14 | Hand sanitizer | SH | bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH15 | Handwash liquid | SH | bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH16 | Bleaching powder | SH | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SH17 | Phenyl / disinfectant | SH | litre | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| MF03 | Bandages | MF | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage |
| MF04 | Cotton | MF | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage |
| MF05 | Gauze | MF | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage |
| MF06 | Antiseptic solution / cream | MF | bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage |
| MF07 | Medical gloves | MF | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / medical triage |
| MF08 | Face masks | MF | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / health advisory |
| MF12 | Fever and pain medicines | MF | strip | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF13 | Anti-diarrhoeal medicines | MF | strip | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF14 | Antibiotics | MF | strip | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF15 | Anti-allergy medicines | MF | strip | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF16 | Skin infection / anti-fungal medicines | MF | tube / strip | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF17 | Chronic-illness medicines (BP, sugar) | MF | unit | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF18 | Vaccines (e.g. tetanus) | MF | dose | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| MF19 | Mosquito repellent | MF | bottle | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer / health assessment |
| MF24 | Snake bite and rabies related supplies | MF | unit | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Medical officer + admin approval |
| KU13 | Firewood | KU | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| KU14 | Kerosene | KU | litre | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| KU15 | Matchbox / lighter | KU | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| KU16 | Kitchen towels | KU | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SU08 | Batteries | SU | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SU09 | Candles | SU | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SU13 | Generator fuel | SU | litre | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SU15 | Bulbs | SU | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SU18 | Sandbags | SU | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| SG02 | Baby wipes | SG | packet | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SG06 | Notebooks | SG | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SG07 | Pencils / pens | SG | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SG08 | Textbooks | SG | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SG16 | Women-specific health supplies | SG | pack | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer + admin approval |
| SG17 | Nutrition supplements for pregnant women | SG | pack | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer + admin approval |
| SG18 | Nutrition packs for pregnant women | SG | pack | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer + admin approval |
| CA03 | SIM cards | CA | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA05 | Registers | CA | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA06 | Stationery | CA | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA07 | ID cards / wristbands | CA | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA08 | Token slips | CA | pad | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA09 | Printed forms | CA | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA10 | Resident lists | CA | copy | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| CA12 | QR code cards / delivery slips (added for this platform) | CA | pack | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| SS07 | Whistles | SS | piece | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| WI06 | Chlorine | WI | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |
| LV01 | Fodder | LV | kg | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| LV02 | Veterinary supplies | LV | kit | Consumable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer + admin approval |
| RC02 | Cleaning gloves | RC | pair | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| RC05 | Re-entry household kits | RC | kit | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input |
| TL02 | Vehicle fuel | TL | litre | Consumable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer enters quantity) | Camp officer input (team scope, no DDMA visit) |

---

## 2. Non-Consumables Excluded From 6 AM Auto-Drafts (`Durable` / `Service` / `Infrastructure`, 94 Items)

| item_code | item_name | group | unit | item_type | requires_approval | per_person_daily_qty | norm_status | 6am_auto_draft_rule | source |
|---|---|---|---|---|---|---|---|---|---|
| CB10 | Bed sheet | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB11 | Blanket | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB12 | Floor / sleeping mat | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB13 | Pillow | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB14 | Mattress | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB18 | Raincoat | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CB19 | Woollens / jackets (cold areas) | CB | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH08 | Nail clipper | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH19 | Dustbins | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH20 | Brooms | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH21 | Mops | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH22 | Buckets | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH23 | Mugs | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH24 | Scrubbing brushes | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SH25 | Portable / mobile toilets | SH | unit | Infrastructure | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / facility setup |
| SH26 | Privacy screens (bathing and toilet areas) | SH | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| MF01 | First aid kit | MF | kit | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / medical team |
| MF09 | Thermometer | MF | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / medical team |
| MF10 | BP apparatus | MF | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / medical team |
| MF11 | Glucometer (with strips) | MF | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / medical team |
| MF20 | Mosquito nets | MF | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| MF22 | Oxygen cylinder | MF | unit | Durable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Medical officer + admin approval |
| MF23 | Stretcher | MF | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU01 | Cooking vessels (large) | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU02 | Pressure cookers | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU03 | Ladles | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU04 | Spoons | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU05 | Knives | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU06 | Plates | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU07 | Cups / tumblers | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU08 | Serving containers | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU09 | Storage containers | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU10 | Water storage tanks / cans | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU11 | Gas stove | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| KU12 | Gas cylinder | KU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU01 | Tarpaulin | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU02 | Tent | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU03 | Plastic sheet | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU04 | Rope | SU | metre | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU05 | Poles | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU06 | Wooden planks | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU07 | Torch / flashlight | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU10 | Solar lamp | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU11 | Power bank | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU12 | Generator | SU | unit | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU14 | Extension board | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU16 | Umbrella | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU17 | Fan | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU19 | Shovel | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SU20 | Axe | SU | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG01 | Feeding bottles | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG03 | Cradle / baby bed | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG04 | Toys / play materials | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG05 | School bags | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG09 | Walking sticks | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG10 | Crutches | SG | pair | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG11 | Wheelchairs | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG12 | Walking frames / aids | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG13 | Hearing aids | SG | piece | Durable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| SG14 | Spectacles | SG | piece | Durable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| SG15 | Special beds | SG | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SG19 | Referral transport for pregnant women | SG | trip | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| CA01 | Phones | CA | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CA02 | Chargers | CA | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CA04 | Walkie-talkies | CA | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| CA11 | Signboards | CA | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS01 | Fire extinguishers | SS | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS02 | Lifejackets | SS | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS03 | Life buoys | SS | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS04 | Rescue boats | SS | unit | Durable | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| SS05 | Rescue ropes | SS | metre | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS06 | Helmets | SS | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS08 | Safety lighting (including women-safe lighting) | SS | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| SS09 | Emergency exits | SS | unit | Infrastructure | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer / facility setup |
| SS10 | Security staff | SS | person | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| WI01 | Waste collection vehicles | WI | unit | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| WI02 | Waste pits / incinerators | WI | unit | Infrastructure | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| WI03 | Drainage works | WI | unit | Infrastructure | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| WI04 | Water filters | WI | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| WI05 | Water tankers | WI | trip | Service | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| PR01 | Counselling support | PR | session | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| PR02 | Games | PR | set | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| PR03 | Play mats | PR | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| PR04 | Play area | PR | unit | Infrastructure | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| PR05 | Radio | PR | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| PR06 | TV | PR | piece | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| LV03 | Animal shelter | LV | unit | Infrastructure | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| RC01 | Gum boots | RC | pair | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| RC03 | Cleaning tools | RC | set | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| RC04 | Water pumps | RC | unit | Durable | No | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer input |
| TL01 | Vehicles | TL | unit | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| TL03 | Drivers | TL | person | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| TL04 | Loading / unloading support | TL | person | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
| TL05 | Boats (transport) | TL | unit | Service | Yes | officer_requested | `officer_requested` | Excluded from 6 AM auto-drafts (officer requested) | Camp officer + admin approval |
