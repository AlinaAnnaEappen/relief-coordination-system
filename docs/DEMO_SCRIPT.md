# DisasterReliefMVP — Phase 2 Live Demo Script

## 1. Non-Destructive One-Command Reset

> [!IMPORTANT]
> **Target Database Guard (`relief_demo` only):** `seed/demo_scenario.py --reset` enforces `REQUIRED_DEMO_DB = "relief_demo"` (`_assert_demo_target`) and requires `--confirm-db relief_demo`. It refuses to run unless both `--confirm-db` and `SELECT current_database()` equal `'relief_demo'`. Do **not** edit `.env` to point `--reset` at any other database.

1. **Back up `relief_demo` first** (into the git-ignored `backups/` folder):

```powershell
& "C:\Program Files\PostgreSQL\16\bin\pg_dump.exe" -U postgres -Fc -f backups\relief_demo_before_reset.dump relief_demo
```

2. **Verify `DATABASE_URL` points to `relief_demo` and run the guarded reset** (keeps all `6,377` permanent shelters and `196` catalog items intact while resetting only `disaster_id = 1` operational tables inside a single transaction):

```powershell
$env:DATABASE_URL = "postgresql://postgres:<password>@localhost:5432/relief_demo"
python seed/demo_scenario.py --reset --confirm-db relief_demo
```

---

## 2. Demo Logins

All local demo accounts use password `test1234` (seeded via `seed/seed_users.py`).

> [!IMPORTANT]
> **Security Notice:** Change the default `test1234` password before running any non-local demonstration, including any public/HTTPS tunnel session (such as remote phone QR scanning).

| Username | Role | Assignment After `--reset` | Notes |
|---|---|---|---|
| `admin1` | `admin` | Control room (all hubs & camps, Disaster #1) | Active login |
| `officer1` | `camp_officer` | Camp `1490` — `s.n.m.h.s.s purakkad` (Alappuzha, Hub #1) | Active login |
| `officer2` | `camp_officer` | Camp `1586` — `Kandamamgalam HSS` (Alappuzha, Hub #1) | Active login |
| `hub1` | `hub_coordinator` | Hub `1` — `Test Hub Alappuzha` | Active login |
| `hub2` | `hub_coordinator` | Hub `2` — `Test Hub Kottayam` | Active login (verified in `seed_users.py` + Hub #2 assignment) |
| `donor1` | `donor` | District `Alappuzha` | Active login |

---

## 3. Reset State Overview
- **Active Disaster:** `disaster_id = 1` (`Kerala Flood Relief 2026`).
- **Active Hubs (`3`):** Hub `1` (`Test Hub Alappuzha`), Hub `2` (`Test Hub Kottayam`), Hub `3` (`Test Hub Pathanamthitta`).
- **Open Shelters (`8` from `docs/DEMO_SHELTERS.md`):** `1490`, `1586` (Hub #1), `1675`, `1711`, `2055` (Hub #2), `903`, `947`, `1123` (Hub #3).
- **Pre-loaded Operational Data:** 3 consecutive days (`CURRENT_DATE - 2`, `CURRENT_DATE - 1`, `CURRENT_DATE`) of `camp_daily_updates` (`24` rows), 8-question condition assessments (`damage_assessment_json` + `opening_checklist_json`), and limited hub inventory across 12 essentials (`stock`, FEFO `stock_batches` including an expiring `MF02` ORS batch at `CURRENT_DATE + 2`, and balanced `manual_adjustment` `stock_movements`).

---

## 4. Live UI Walkthrough by Role

> [!NOTE]
> **Pending UI Controls (API-Ready Only):**
> - **QRF Forecast Retrain button:** `POST /admin/forecast/retrain` is live via API, but no button exists in `templates/admin_dashboard.html` yet (**Pending UI**).
> - **Suggest Inter-Hub Transfers button:** `POST /transfers/suggest` is live via API, but no trigger button exists in `templates/hub_transfers.html` or `templates/hub_list.html` yet (**Pending UI**; existing suggested rows are managed on `/transfers`).
> - **Camp Forecast View & Officer QR Nav Link:** `GET /forecast/camp/{camp_id}` is JSON API-only (**Pending UI**), and `/camps/qr-scan` loads the scanner page directly without a dedicated top-navbar link (**Pending UI nav link**).

### Role A — Administrator (`admin1`)
1. Open `/login`, enter `admin1` and your password, and click **`Sign In`** (lands on **`Admin Control Room`** at `/dashboard`).
2. Inspect KPIs, the Leaflet map, triage alerts, and the Forecast-vs-Actual section on `/dashboard`. *(Manual QRF retrain button is Pending UI; trigger `POST /automation/run-now` manually in UI by clicking **`Run 6 AM Drafts Now`** on `/dashboard`.)*
3. Click **`Disasters`** (`/admin/disasters`):
   - On **`Disasters`** tab: verify active disaster (or use **`Create Disaster`**, **`Close Disaster`**, **`Activate`**).
   - On **`Camp -> Hub Links`**, **`Camp Officers`**, and **`Hub Coordinators`** tabs: assign/rotate mappings using **`Save Camp-Hub Assignment`**, **`Assign Camp Officer`**, and **`Assign Hub Coordinator`**.
4. *(Optional new official onboarding)* Click **`Users`** -> **`Invite Official (OTP)`** tab (`/admin/users?tab=invite`), fill details, and click **`Generate 6-Digit Invite OTP`**; the official activates at `/auth/accept-invite`.
5. Click **`Approvals`** (`/admin/approvals`): switch across **`Restricted Items`**, **`Emergency Overrides`**, and **`Unlisted Items`** tabs and approve/reject pending items (`Approve Item` / etc.).
6. Click **`Priority`** (`/priority/latest`): click **`Run priority`** to recompute SAW rankings, filter by district, step through pages, and point out the **`TEAM_ASSUMPTION`** weights disclosure badge.
7. Click **`Allocation`** (`/allocation/latest`): click **`⚡ Run Allocation Engine`** to generate priority-weighted `planned` dispatches from nearest active hubs.
8. Click **`Hubs`** (`/hubs` -> **`Transfers`**, or `/transfers` directly): on any `suggested` transfer row *(generated via `POST /transfers/suggest`, Pending UI button)* click **`Approve`** (or **`Cancel`**).
9. Click **`Donations`** (`/admin/donations`): review camp/hub pledges and click **`Expire Stale Pledges Now`** to release overdue unreceived pledges.

### Role B — Camp Officer (`officer1` @ Camp `1490` / `officer2` @ Camp `1586`)
1. Open `/login`, enter `officer1` and your password, and click **`Sign In`**.
2. Click **`My Camp`** (`/camps/{camp_id}/update`):
   - On **`Daily Headcount & Needs`** tab: update occupancy/vulnerable counts and click **`Save Daily Update`**.
   - On **`Opening Checklist & 8-Q Assessment`** tab: check facility boxes, select **`Q1`**–**`Q8`** (`0`–`2` pts; observe Live Score & Tier Calculator), and click **`Submit Opening Assessment`**. Optionally use **`Flag Hub Route Unreachable`** / **`Clear Road Block`** under Hub Route Reachability Guard.
3. Click **`My Requests`** (`/requests`): open any auto-generated 6 AM draft and click **`Confirm Draft`** (or click **`Escalate (Mark Urgent)`**).
4. Click **`New Request`** (`/requests/new`):
   - On **`Catalog Request (14 Groups)`** tab: enter quantities, optionally check **`Escalate as Emergency Request`** (or submit an out-of-norm quantity to trigger the anomaly prompt and provide a justification reason), and click **`Submit Catalog Request`**.
   - On **`Request Unlisted Item`** tab: fill item name/unit/qty/reason and click **`Send Unlisted Item to Admin Queue`**.
5. Click **`Supplies Coming`** (`/camps/{camp_id}/allocations`):
   - On **`Hub Allocations`** tab: review incoming `dispatched` / `delivered` supplies.
   - On **`Direct Donor Pledges`** tab: click **`Confirm Direct Donation Received`** on pledged items arriving directly at the camp.
6. Confirm delivery by QR scan: open `/camps/qr-scan` *(no navbar link yet — Pending UI)* -> click **`Start Camera`** under **`Rear Camera Scanner`** (or paste token under **`Manual Token Entry`** -> **`QR Token`** -> **`Submit & Verify Delivery`**). Verify delivery flips status to `delivered` (and wrong-camp / duplicate scans are blocked with 403 / 409).

### Role C — Hub Coordinator (`hub1` @ Hub `1` / `hub2` @ Hub `2`)
1. Open `/login`, enter `hub1` (or `hub2`) and your password, and click **`Sign In`** (lands on **`Hub Cockpit`** at `/stock`).
2. Review **`1. Stock & hub_req`** (use **`Manual Stock Adjustment`** if needed) and **`2. Perishable Batches (FEFO)`** (notice the expiring `MF02` ORS batch flagged for priority dispatch).
3. Receive donor supplies: click **`3. Incoming Donations`** tab and click **`Confirm & Receive Stock`** on a pending hub donation.
4. Dispatch & QR slip for camp allocations: click **`4. Outgoing Allocations & QR`** tab:
   - Click **`Show / Print QR Slip`** to display/print the signed delivery QR.
   - Click **`Mark Dispatched`** when supplies depart the warehouse.
5. Rebalance stock between hubs: click **`Hub Transfers`** (`/transfers`):
   - At the source hub (`hub1`) for an `approved` transfer: click **`Dispatch`**.
   - At the destination hub (`hub2`) for a `dispatched` transfer: click **`Confirm Receipt`**.

### Role D — Donor (`donor1`, or new donor via `/auth/register-donor`)
1. Open `/login` and sign in as `donor1` (or click **`Want to donate supplies? Donor sign up`** -> `/auth/register-donor` and verify the 6-digit OTP).
2. Click **`Open Needs & Hubs`** (`/donor/requirements`): filter by **`District`**, **`Item Search`**, or **`Emergencies Only`**; switch between **`Open Camps (Priority Ranked)`** and **`Active Hubs (Incl. Surplus Stock)`**, and click **`Pledge to This Camp`** (or click **`New Pledge`** at `/donations`).
3. On **`Create Relief Pledge`** (`/donations`): choose **`Direct to Open Camp`** or **`Active Disaster Hub`**, pick target camp/hub, select item(s), enter quantity (plus a valid future `expiry_date` for perishables), and click **`Confirm Pledge`**.
4. Click **`My Pledges`** (`/donor/history`): inspect status tabs (**`All`**, **`Active Pledges`**, **`Received`**, **`Expired / Cancelled`**) and pledge expiry windows.
