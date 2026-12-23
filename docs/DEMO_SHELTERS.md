# Verified Demo Shelters Reference (Phase 2)

This document records the curated list of 8 Kerala relief shelter records verified by direct SQL (`SELECT` on `camps` joined with `districts`) against [seed/seed_camps.csv](../seed/seed_camps.csv) on `2026-12-23`, together with their nearest of the 3 seeded supply hubs ([seed/seed_hubs.csv](../seed/seed_hubs.csv)).

> **Data & Verification Disclosure:** All camp names, coordinates, and **capacities come strictly from the project seed data (`seed/seed_camps.csv` / `camps` table) and are NOT field-verified** for operational shelter capacity or current structural readiness. Distances below are straight-line great-circle (Haversine, $R = 6371\text{ km}$) distances rather than road travel distances.

---

## 1. Verified Demo Camps & Nearest Seeded Hub

All 8 `camp_id` values matched identically (`0` mismatches) between PostgreSQL `relief_phase2` (`camps` + `districts`) and `seed/seed_camps.csv` across `name`, `district`, `capacity`, `latitude`, and `longitude`:

| `camp_id` | Camp Name | District | Seed Capacity | Latitude | Longitude | Nearest Seeded Hub | Straight-Line Distance |
|---:|---|---|---:|---:|---:|---|---:|
| `903` | Catholicate HSS Pathanamthitta | Pathanamthitta | `4000` | `9.257899` | `76.778304` | Hub #3 (`Test Hub Pathanamthitta`) | `0.30 km` |
| `947` | M G M Auditorium Thekkemala | Pathanamthitta | `4000` | `9.328100` | `76.708800` | Hub #3 (`Test Hub Pathanamthitta`) | `10.88 km` |
| `1123` | Devaswam Board HSS | Pathanamthitta | `1500` | `9.332510` | `76.549916` | Hub #3 (`Test Hub Pathanamthitta`) | `26.50 km` |
| `1675` | Brahmamangalam Vocational Higher Secondary School | Kottayam | `4500` | `9.816020` | `76.423949` | Hub #2 (`Test Hub Kottayam`) | `27.25 km` |
| `2055` | Athurasramom School,Nanadom | Kottayam | `2600` | `9.782078` | `76.394499` | Hub #2 (`Test Hub Kottayam`) | `25.40 km` |
| `1711` | Town Hall | Kottayam | `1600` | `9.451318` | `76.535855` | Hub #2 (`Test Hub Kottayam`) | `15.52 km` |
| `1490` | s.n.m.h.s.s purakkad | Alappuzha | `2000` | `9.362690` | `76.362000` | Hub #1 (`Test Hub Alappuzha`) | `14.58 km` |
| `1586` | Kandamamgalam HSS | Alappuzha | `1500` | `9.704335` | `76.305715` | Hub #1 (`Test Hub Alappuzha`) | `23.98 km` |

---

## 2. Reference Seeded Hubs (`disaster_hubs` / `seed/seed_hubs.csv`)

| `hub_id` | Hub Name | District | Address | Latitude | Longitude |
|---:|---|---|---|---:|---:|
| `1` | Test Hub Alappuzha | Alappuzha | SDV School Ground Alappuzha | `9.490000` | `76.330000` |
| `2` | Test Hub Kottayam | Kottayam | Nehru Stadium Complex Nagampadam Kottayam | `9.590000` | `76.520000` |
| `3` | Test Hub Pathanamthitta | Pathanamthitta | Municipal Stadium Ring Road Pathanamthitta | `9.260000` | `76.780000` |
