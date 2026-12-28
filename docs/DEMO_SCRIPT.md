# DisasterReliefMVP — Phase 2 Live Demo Script

## 1. Non-Destructive One-Command Reset

Run this before starting the demo (keeps all `6,377` permanent shelters and `196` catalog items intact while resetting only `disaster_id = 1` operational tables inside a single transaction):

```powershell
python seed/demo_scenario.py --reset
```

To target a scratch database for testing without modifying `.env`, override `DATABASE_URL` for that single shell session/process:

```powershell
$env:DATABASE_URL = "postgresql://postgres:<password>@localhost:5432/relief_demo_scratch"
python seed/demo_scenario.py --reset
```

---

## 2. Demo Logins

All local demo accounts use password `test1234` (seeded via `seed/seed_users.py`; local demo only).

| Username | Role | Assignment After `--reset` | Notes |
|---|---|---|---|
| `admin1` | `admin` | Control room (all hubs & camps, Disaster #1) | Active login |
| `officer1` | `camp_officer` | Camp `1490` — `s.n.m.h.s.s purakkad` (Alappuzha, Hub #1) | Active login |
| `officer2` | `camp_officer` | Camp `1586` — `Kandamamgalam HSS` (Alappuzha, Hub #1) | Active login |
| `hub1` | `hub_coordinator` | Hub `1` — `Test Hub Alappuzha` | Active login |
| `hub2` | `hub_coordinator` | Hub `2` — `Test Hub Kottayam` | **Pending Member A** (auto-assigned if `hub2` user exists; skipped with notice if absent) |
| `donor1` | `donor` | District `Alappuzha` | Active login |

---

## 3. Reset State Overview
- **Active Disaster:** `disaster_id = 1` (`Kerala Flood Relief 2026`).
- **Active Hubs (`3`):** Hub `1` (`Test Hub Alappuzha`), Hub `2` (`Test Hub Kottayam`), Hub `3` (`Test Hub Pathanamthitta`).
- **Open Shelters (`8` from `docs/DEMO_SHELTERS.md`):** `1490`, `1586` (Hub #1), `1675`, `1711`, `2055` (Hub #2), `903`, `947`, `1123` (Hub #3).
- **Pre-loaded Operational Data:** 3 consecutive days (`CURRENT_DATE - 2`, `CURRENT_DATE - 1`, `CURRENT_DATE`) of `camp_daily_updates` (`24` rows), 8-question condition assessments (`damage_assessment_json` + `opening_checklist_json`), and limited hub inventory across 12 essentials (`stock`, FEFO `stock_batches` including an expiring `MF02` ORS batch at `CURRENT_DATE + 2`, and balanced `manual_adjustment` `stock_movements`).
