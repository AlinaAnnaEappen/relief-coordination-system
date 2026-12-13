# DisasterReliefMVP — UI Architecture & Page Specification

> **UI Owner:** Member A (owns **all custom HTML/Tailwind templates** under `templates/` + `static/style.css`).
> **Backend Contract Rule:** Member A designs and builds the custom UI layer (`28` Jinja2 templates: `base.html`, `error.html`, and `26` role-scoped pages) without rewriting backend business SQL in B/C/D modules. Backend owners (`B`, `C`, `D`) provide the context dictionaries/JSON endpoints documented below.

---

## 1. Design System & Cross-Cutting Rules

1. **Phone-First Responsive Baseline (`375px` safe + Desktop `1280px`):**
   - Built with **Tailwind CSS via CDN** inside `templates/base.html` plus `static/style.css` overrides.
   - Zero horizontal page overflow at `375px` width (`overflow-x-hidden` shell, `overflow-x-auto` wrappers around wide data tables, stacked card views on small screens where helpful).
   - Minimum touch target height `44px` (`min-h-[44px]`) on primary form inputs, buttons, tabs, and mobile nav links.
2. **Global Navigation & Role Isolation (`base.html`):**
   - Navbar renders **only** links allowed for the signed-in role (`admin`, `camp_officer`, `hub_coordinator`, `donor`):
     - **`admin`**: `Dashboard`, `Camps`, `Priority`, `Allocation`, `Transfers`, `Approvals`, `Offices & Hubs`, `Disasters`, `Donations`, `Users & Invites`, `Catalog`.
     - **`camp_officer`**: `My Camp (Setup & Daily)`, `New Request`, `My Requests`, `Supplies Coming`, `Scan QR`.
     - **`hub_coordinator`**: `Hub Cockpit`, `Transfers`, `Active Hubs`.
     - **`donor`**: `Open Needs & Hubs`, `New Pledge`, `My Pledges`.
   - Top status bar always shows:
     - Active disaster pill (`{{ active_disaster.name }} [Active]` or `No Active Disaster`).
     - User identity + temporary assignment pill (`Camp #{{ camp_id }}` / `Hub #{{ hub_id }}` / `Admin` / `Donor`) + `Logout`.
   - **Sticky Emergency Shortcut:** A high-contrast red **Emergency Request** button (`/requests/new?emergency=1`) stays visible in the header/bottom mobile bar for `camp_officer` on every page.
3. **Unified Status Badge & Banner System:**
   - **Query banners:** `?saved=1` (green), `?expired=1` ("Session expired — please sign in again", amber), `?error=<msg>` (red).
   - **Semantic status pills:**
     - `open` / `delivered` / `completed` / `received` / `approved` -> Green
     - `pending` / `pledged` / `suggested` / `auto_generated` -> Amber
     - `dispatched` / `reserved` / `partial` -> Blue
     - `emergency` / `inactive_flagged` / `is_anomaly` / `expiring <48h` / `expired` -> Red
     - `closed` / `cancelled` / `rejected` -> Slate/Gray
4. **State-Scale Guardrails (6,377 Master Shelters / 1,000s of Operations):**
   - Every list view handling camps, requests, priorities, allocations, transfers, or audit logs uses **server-side pagination (`page`, `per_page=50`)** + search/district filters.
   - `camp_list.html` defaults to **`Open in Disaster`** (`?status=open`), never dumping 6,377 DOM rows at once.
   - `admin_dashboard.html` Leaflet map defaults to **Open Camps + Active Hubs + Hub Links**; standby shelters only load via an explicit toggle.

---

## 2. Template Inventory Summary (28 Templates)

| Category | Templates | Count |
| :--- | :--- | :---: |
| **Shared Shell & Error** | `base.html`, `error.html` | 2 |
| **Auth & Onboarding** | `login.html`, `accept_invite.html`, `register_donor.html` | 3 |
| **Camp Officer** | `camp_update.html`, `request_form.html`, `request_list.html`, `request_detail.html`, `camp_allocations.html`, `camp_qr_scan.html` | 6 |
| **Hub Coordinator** | `hub_dashboard.html`, `hub_transfers.html` | 2 |
| **Donor** | `donor_requirements.html`, `donor_form.html`, `donor_history.html` | 3 |
| **Admin Control Room & Catalog** | `admin_dashboard.html`, `camp_list.html`, `camp_form.html`, `admin_priority.html`, `allocation_results.html`, `admin_disasters.html`, `office_list.html`, `hub_list.html`, `admin_approvals.html`, `admin_users.html`, `admin_donations.html`, `items.html` | 12 |
| **Total** | | **28** |

---

## 3. Page-by-Page UI Specification

### A. Shared Shell & Error Pages (`2` Templates)

#### `base.html` — Global Layout Shell
- **Applies to:** All authenticated and public pages.
- **Sections:**
  - Top bar: App title, Active Disaster badge, Role-scoped nav links, Desktop links + Mobile hamburger drawer (`375px`), User + Temp Assignment badge, `"Sign Out"`.
  - Mobile quick-action bar (only `camp_officer`): `"Daily Update"`, `"Scan QR"`, red `"Emergency"`.
  - Global flash/query alert container (`?saved=1`, `?expired=1`, `?error=...`).
  - `{% block content %}{% endblock %}` + `{% block scripts %}{% endblock %}`.

#### `error.html` — Friendly Error Page (`403` / `404` / `400`)
- **Applies to:** HTML requests hitting forbidden role boundaries, missing records, or missing assignment.
- **Listed:** Status code (`403` / `404`), plain-language explanation, `"Back to Home"` button (routes to role's landing page) and `"Sign In Again"` button if unauthenticated.

---

### B. Auth & Onboarding Pages (`3` Pages — Planned Phase 2 Auth Router)

#### Page 1: Login (`login.html`)
- **Routes:** `GET /auth/login`, `POST /auth/login` (plus `/login` redirect alias)
- **Roles:** Public
- **Sections:** Centered mobile-friendly sign-in card + onboarding links.
- **Listed Fields:** `username`, `password`, optional hidden `next` redirect target; amber banner when `?expired=1`.
- **Buttons:** `"Sign In"`, link `"Government Official? Activate Invite (OTP)"` -> `/auth/accept-invite`, link `"Donate Supplies? Donor Sign Up"` -> `/auth/register-donor`.

#### Page 2: Accept Official Invite (`accept_invite.html`)
- **Routes:** `GET /auth/accept-invite`, `POST /auth/accept-invite`
- **Roles:** Public (invited `camp_officer` or `hub_coordinator`)
- **Sections:** OTP Activation card + free zero-cost OTP banner (shown when `SMTP_HOST` is unset in dev/demo).
- **Listed Fields:** `username` (or email), `otp_code` (6-digit numeric input), `new_password`, `confirm_password`.
- **Buttons:** `"Verify & Activate Account"`, `"Resend OTP"` (with 60s countdown notice).

#### Page 3: Donor Self-Registration (`register_donor.html`)
- **Routes:** `GET /auth/register-donor`, `POST /auth/register-donor`, `POST /auth/verify-otp`
- **Roles:** Public (`donor`)
- **Tabs:**
  - **Tab 1 — Enter Details:** `full_name`, `username`, `email`, `phone`, `district_id` (dropdown), `password`. Button: `"Send 6-Digit OTP"`.
  - **Tab 2 — Verify OTP:** `otp_code` (6-digit input) + 15-minute expiry countdown note + free dev/demo OTP preview banner when `SMTP_HOST` is unset. Button: `"Verify & Create Donor Account"`.

---

### C. Camp Officer Pages (`6` Pages — `admin` Can Also Inspect)

#### Page 4: Camp Setup, Daily Update & 8-Q Assessment (`camp_update.html`)
- **Routes:** `GET /camps/{camp_id}/update`, `POST /camps/{camp_id}/update`, `POST /camps/{camp_id}/setup` (Phase 2), `POST /camps/{camp_id}/block-hub` (Phase 2)
- **Roles:** `camp_officer` (strictly own active camp), `admin`
- **Header Strip:** Camp Name, District, Shelter Capacity, Assigned Hub (`Hub #...` or `Unassigned`), Inactivity Warning pill if `inactive_flagged=TRUE`.
- **Tabs:**
  - **Tab 1 — Daily Headcount & Needs:**
    - Fields: `occupancy` (must satisfy `<= capacity`), `children`, `elderly`, `pregnant`, `disabled` (subgroups sum or individual bounds validated `<= occupancy`), notes.
    - Read-only badges: Current `damage_level` (`1–5`), `access_difficulty` (`1–5`), computed tier (`Minor`/`Moderate`/`Severe`), and `damage_override` indicator.
    - Admin-only accordion: `"Override Tier"` toggle + manual `damage_level` / `access_difficulty` selector (`admin` only).
    - Buttons: `"Save Daily Update"`, quick link `"Create Requisition"` -> `/requests/new`.
  - **Tab 2 — Camp Opening Checklist & 8 Factual Condition Questions:**
    - **Opening Facilities Checklist (Boolean toggles):** Drinking Water Available, Power/Generator Working, Separate Toilets Functional, Basic Medical Kit Present, Kitchen / Cooking Setup Ready.
    - **Part A — Human Impact (4 Factual Questions, `0–2` pts each, max `8`):**
      1. Proportion of shelter buildings unusable / flooded (`0 / 1 / 2`)
      2. People needing urgent first-aid or medical referral (`0 / 1 / 2`)
      3. Infants, pregnant/lactating women, or bedridden elderly ratio (`0 / 1 / 2`)
      4. Clean drinking water / sanitation disruption inside camp (`0 / 1 / 2`)
    - **Part B — Infrastructure & Road Access (4 Factual Questions, `0–2` pts each, max `8`):**
      5. Approach road passability for supply trucks (`0 / 1 / 2`)
      6. Floodwater depth / landslide blockage around compound (`0 / 1 / 2`)
      7. Grid electricity & mobile connectivity reliability (`0 / 1 / 2`)
      8. Safe dry storage room availability inside shelter (`0 / 1 / 2`)
    - **Live Tier Calculator Card:** Auto-displays total score (`0–16`) -> `Minor (0–5)` / `Moderate (6–11)` / `Severe (12–16)` matching `engines/assessment_engine.py`.
    - **Reachability Guard:** Assigned Hub status + `"Flag Hub Route Unreachable"` (`camp_hub_blocks` toggle) with optional reason.
    - Buttons: `"Submit Opening Assessment"`, `"Clear Road Block"` (when blocked).

#### Page 5: New Request & Unlisted Item (`request_form.html`)
- **Routes:** `GET /requests/new`, `POST /requests`, `POST /requests/unlisted`
- **Roles:** `camp_officer` (own camp), `admin` (picks open `camp_id`)
- **Tabs:**
  - **Tab 1 — Catalog Request (14 Item Groups):**
    - Filters: Search box + Core/Extended toggle + Group dropdown (`14` groups).
    - Item Table/Cards: Code, Name, Group, Unit, Consumable vs Reusable pill, `Emergency Eligible` badge, `Requires Approval` badge, Qty input (`>= 0`).
    - Submission Controls: `Escalate as Emergency` checkbox (pre-checked when opened from `?emergency=1` sticky button), `500`-char reason/comment, **Non-blocking Anomaly Check Card** (when entered qty falls outside QRF `[low, high]`, calmly displays forecast range and asks optional `anomaly_reason` without blocking submission).
    - Button: `"Submit Catalog Request"`.
  - **Tab 2 — Request Unlisted Item:**
    - Fields: `item_name` (non-empty), `unit` (non-empty), `qty` (`> 0` and `<= 100000`), `reason` (justification), Admin-only `camp_id` selector.
    - Button: `"Send Unlisted Item to Admin Queue"`.

#### Page 6: Requests List (`request_list.html`)
- **Route:** `GET /requests`
- **Roles:** `camp_officer` (own camp), `admin` (all open camps)
- **Tabs:** `All` | `Auto-Drafts` | `Pending` | `Partial` | `Fulfilled` | `Cancelled` | `Emergency`
- **Filters & Pagination:** Camp/District search (admin) + `page` / `per_page=50`.
- **Listed Columns:** Request #, Camp Name, Created Time, Badges (`Draft`, `Auto-Generated 6 AM`, `Inactive Flag`, `Emergency`, `Anomaly`), Requested vs Allocated item count summary, Overall Status.
- **Buttons (Row Actions):** `"Confirm Draft"` (post to `/requests/{id}/confirm-draft`), `"View Details"` -> `/requests/{id}`, `"Escalate Emergency"`, `"Cancel"`.

#### Page 7: Request Detail (`request_detail.html`)
- **Route:** `GET /requests/{request_id}`
- **Roles:** `camp_officer` (own camp), `admin`
- **Sections:** Request Metadata Header (Camp, Disaster, Escalation Status, Rule-4 Cross-Hub Override badge, Anomaly reason note) + Line Items Table.
- **Listed Columns:** Item Code, Item Name, Item Type, Qty Requested, Qty Allocated, Qty Remaining, Approval Status (`approved`/`pending_approval`/`rejected`), Last Updated.
- **Buttons:** `"Confirm / Edit Draft"`, `"Escalate to Emergency"`, `"Cancel Request"`.

#### Page 8: Supplies Coming & Direct Donations (`camp_allocations.html`)
- **Routes:** `GET /camps/{camp_id}/allocations`, `POST /camps/{camp_id}/donations/{donation_id}/receive`
- **Roles:** `camp_officer` (own camp), `admin`, `hub_coordinator` (read)
- **Tabs:**
  - **Tab 1 — Hub Allocations Coming:** Allocation #, Source Hub, Item Name, Qty, Status (`planned` / `dispatched` / `delivered`), Dispatched Time -> Button: `"Scan QR to Confirm Delivery"` (links to `/camps/qr-scan` for `dispatched` items).
  - **Tab 2 — Direct Donor Pledges:** Donation #, Donor Name, Item, Qty, Expiry Date, Status (`pledged` / `received` / `expired` / `cancelled`) -> Button: `"Confirm Direct Donation Received"` (`POST /camps/{camp_id}/donations/{did}/receive`, shown for `pledged` rows only).

#### Page 9: Phone QR Delivery Scanner (`camp_qr_scan.html`)
- **Routes:** `GET /camps/qr-scan`, `POST /allocation/verify-qr` (Phase 2)
- **Roles:** `camp_officer`, `admin`
- **Sections:** Live Rear Camera Viewfinder (`jsQR` + `static/jsQR.js` local fallback) + Manual Fallback Token Card.
- **Listed Fields:** Camera preview canvas, detected token status, manual `qr_token` input box.
- **Result Banner:** High-contrast Green confirmation card (`Allocation #X verified Delivered`) OR clear Red rejection card (`409 Already Scanned` / `403 Wrong Camp` / `400 Cancelled or Not Dispatched`).
- **Buttons:** `"Start / Switch Camera"`, `"Verify Manual Token"`.

---

### D. Hub Coordinator Pages (`2` Pages — `admin` Can Also Inspect)

#### Page 10: Hub Inventory & Dispatch Cockpit (`hub_dashboard.html`)
- **Routes:** `GET /stock`, `POST /stock/adjust`, `POST /hub/donations/{id}/receive`, `POST /allocation/{id}/dispatch`, `GET /allocation/{id}/qr.png` (Phase 2), `POST /stock/batches/{batch_id}/writeoff` (Phase 2)
- **Roles:** `hub_coordinator` (own active hub), `admin` (can switch between all active hubs)
- **Header & KPI Strip:** Active Hub selector (`admin`), Total Units in Stock, Calculated `hub_req` (sum of assigned camps' open needs), Expiring `< 48h` Batch Alert count.
- **Tabs:**
  - **Tab 1 — Stock & `hub_req`:** Item, Group, Qty Available, Qty Allocated/Reserved, Calculated `hub_req`, Net Surplus/Deficit -> `"Adjust Stock (+/-)"` inline/modal form.
  - **Tab 2 — Perishable Batches (FEFO):** Batch #, Item, Qty Remaining, Expiry Date, Status (`Safe` / `Expiring <48h` / `Expired`) -> `"Write Off Expired Batch"` button on expired batches.
  - **Tab 3 — Incoming Hub Donations:** Donation #, Donor, Item, Qty, Expiry Date, Status (`pledged`/`received`) -> `"Confirm Donation Received"` button.
  - **Tab 4 — Outgoing Allocations & QR Dispatch:** Allocation #, Target Camp, Item, Qty, Status (`planned`/`dispatched`/`delivered`), Rule-4 Override badge -> `"Mark Dispatched & Generate QR"` (`planned`), `"Show / Print QR Slip"` modal (`GET /allocation/{id}/qr.png` for `dispatched`).
  - **Tab 5 — Movement Audit Log (`LIMIT 20` + Pagination):** Timestamp, Item, Qty Change (`+/-`), Reason (`donation_received`, `allocation`, `manual_adjustment`, `transfer_reserve`, `transfer_in`, `transfer_cancel_refund`, `allocation_cancel_refund`, `batch_writeoff`), Ref (`Donation #` / `Alloc #` / `Transfer #`).

#### Page 11: Hub-to-Hub Transfers (`hub_transfers.html`)
- **Routes:** `GET /transfers`, `POST /transfers/suggest`, `POST /transfers/{id}/approve`, `POST /transfers/{id}/dispatch`, `POST /transfers/{id}/confirm`, `POST /transfers/{id}/cancel` (Phase 2)
- **Roles:** `admin`, `hub_coordinator`
- **Tabs:** `All` | `Suggested` | `Approved (Reserved)` | `Dispatched` | `Completed / Cancelled`
- **Pagination:** `50/page`.
- **Listed Columns:** Transfer #, From Hub, To Hub, Item, Qty, Reason/Deficit Covered, Status, Created/Updated timestamps.
- **Role-Scoped Buttons:**
  - `admin`: `"Suggest Rebalancing Transfers"`, `"Approve (Reserve Stock)"`, `"Cancel Transfer"`.
  - Source `hub_coordinator`: `"Mark Dispatched"` (only on `approved` transfers where `from_hub_id == my_hub_id`).
  - Destination `hub_coordinator`: `"Confirm Receipt"` (only on `dispatched` transfers where `to_hub_id == my_hub_id`).

---

### E. Donor Pages (`3` Pages — Planned Phase 2 Donors Router)

#### Page 12: Priority Needs & Surplus Hubs (`donor_requirements.html`)
- **Route:** `GET /donor/requirements`
- **Roles:** `donor`, `admin`
- **Filters:** District dropdown, Item search, `"Emergencies Only"` checkbox.
- **Tabs:**
  - **Tab 1 — Open Camps (Priority Ranked):** Rank #, Camp Name, District, SAW Score, Emergency badge, Open Item Requests (`Unmet = Req - Alloc - Active Pledges`) -> `"Pledge to This Camp"` button (pre-fills `donor_form.html`).
  - **Tab 2 — Active Hubs (Incl. Surplus Stock):** Hub Name, District, Assigned Camps count, `hub_req`, notice `"Hubs accept both needed items and buffer/surplus donations"` -> `"Donate to This Hub"` button.

#### Page 13: Create Donor Pledge (`donor_form.html`)
- **Routes:** `GET /donations`, `POST /donations`
- **Roles:** `donor`
- **Sections:** Destination Type Radio Toggle (`Direct to Open Camp` **XOR** `Active Disaster Hub`).
- **Listed Fields:** Target Camp (open only) OR Target Hub (active only), Searchable Item (`196` catalog items; when `Camp` selected, highlights items with open unmet need), `qty` (`> 0`), dynamic **`expiry_date`** field (automatically marked required `>= today + SAFE_PERISHABLE_MIN_DAYS` when selected item has `perishable IN ('Yes','Semi')`), donor note, 24h auto-expiry disclosure.
- **Buttons:** `"Confirm Pledge"`.

#### Page 14: Donor History (`donor_history.html`)
- **Route:** `GET /donor/history`
- **Roles:** `donor`
- **Tabs:** `All` | `Active Pledges` | `Received` | `Expired / Cancelled`
- **Listed Columns:** Donation #, Destination (`Camp` or `Hub`), Item, Qty, Expiry Date, Pledge Expiry Countdown (`"18h left"`), Status badge.

---

### F. Admin Control Room & Catalog Pages (`12` Pages)

#### Page 15: Admin Dashboard & Map (`admin_dashboard.html`)
- **Routes:** `GET /dashboard`, `GET /dashboard?format=json`, `POST /admin/forecast/retrain` (Phase 2), `POST /automation/run-now` (Phase 2)
- **Roles:** `admin`
- **Sections:**
  1. **KPI Strip:** Open Camps, Total Evacuees / Capacity %, Open Requests & Shortages, Emergency Requests, Expiring Perishables (`<48h`), Active Hub Transfers.
  2. **1-Click Operations Bar:** District Filter + `"Run Priority"`, `"Run Fair Allocation"`, `"Suggest Transfers"`, `"Run 6 AM Drafts Now"`, `"Retrain QRF Model"`.
  3. **Leaflet Map:** Plots **Open Camps + Active Hubs + Camp-to-Hub Polylines** by default, with an optional `"Show Standby Shelters"` toggle (never loads all 6,377 markers on initial render).
  4. **4 Analytics & Triage Tabs:**
     - **Tab 1 — Priorities & Shortages:** Top ranked camps, emergency rows, item shortage totals.
     - **Tab 2 — Hub Stock & Expiry:** Per-hub stock summary, `hub_req` vs available, `<48h` perishable alerts.
     - **Tab 3 — Forecast vs Actual:** Item-wise QRF `[low, median, high]` vs actual requested, plus transparent disclosure badge (`Synthetic Rows vs Real Pilot Rows | QRF MAE vs Baseline MAE | 80% Coverage`).
     - **Tab 4 — Triage Alerts:** Unlisted item queue preview, anomaly-flagged requests with officer reasons, and `>= 2`-day inactive camps.

#### Page 16: Camps Directory (`camp_list.html`)
- **Routes:** `GET /camps`, `POST /camps/{camp_id}/open`, `POST /camps/{camp_id}/close`
- **Roles:** `admin`, `camp_officer` (own camp quick-view)
- **Tabs:** `Open in Disaster (Default)` | `Closed` | `All 6,377 Master Shelters`
- **Filters & Pagination:** District dropdown + Search input (`name` / `address`) + `page` / `per_page=50`.
- **Listed Columns:** Shelter ID, Name, District, Capacity, Occupancy (in active disaster), Assigned Hub, Tier (`Minor`/`Moderate`/`Severe`), Disaster Status.
- **Buttons:** `"Open Camp"` (if closed), `"Close Camp"` (if open, with open-request/pledge cleanup confirmation), `"8-Q Setup / Update"`, `"Add Master Camp"` (`camp_form.html`).

#### Page 17: Camp Master Form (`camp_form.html`)
- **Routes:** `GET /camps/new`, `POST /camps`, `GET /camps/{camp_id}`
- **Roles:** `admin`
- **Listed Fields:** `name`, `district_id` (dropdown), `address`, `latitude`, `longitude`, `capacity` (`> 0`), initial disaster open toggle.
- **Buttons:** `"Save Shelter"`.

#### Page 18: Priority Ranking View (`admin_priority.html`)
- **Routes:** `GET /priority/latest`, `POST /priority/run`
- **Roles:** `admin`
- **Sections:** Last Run Timestamp + **Team-Set SAW Weights Disclosure** (`Vulnerable 0.25`, `People 0.20`, `Damage 0.20`, `Access 0.15`, `Time 0.10`, `Escalation 0.10` — set by project team; no DDMA visit; see `docs/ASSUMPTIONS_AND_SOURCES.md`) + District Filter + `50/page` Pagination.
- **Listed Columns:** Rank #, Camp Name, District, Total SAW Score (`0–100`), Criteria Sub-Scores, Tie-break fields (`Occupancy`, `Wait Time`), Emergency flag badge.
- **Buttons:** `"Recalculate Priority Ranking"`, `"Export / View JSON"`.

#### Page 19: Allocation & Shortages (`allocation_results.html`)
- **Routes:** `GET /allocation/latest`, `GET /allocation`, `POST /allocation/run`
- **Roles:** `admin` (`/latest`), authenticated staff (`/allocation` paginated view)
- **Header Summary:** Run ID, Timestamp, Emergencies-First count, Cross-Hub Rule-4 Overrides count, Unreachable (`camp_hub_blocks`) skipped pairs note.
- **Tabs:**
  - **Tab 1 — By Camp:** Camp Name, Item, Qty Allocated, Source Hub, Status (`planned`/`dispatched`/`delivered`), Override/Assigned Hub indicator.
  - **Tab 2 — Shortages Remaining:** Camp Name, Item, Qty Requested, Qty Unfulfilled, Reason (`No Stock` / `Assigned Hub Protected` / `Route Blocked`).
  - **Tab 3 — Run Ledger (`50/page`):** Historical allocation runs and summary metrics.
- **Buttons:** `"Trigger Fair Allocation Run"`.

#### Page 20: Disasters & Temporary Assignments (`admin_disasters.html`)
- **Routes (Planned Phase 2):** `GET/POST /admin/disasters`, `POST /admin/disasters/{id}/activate`, `POST /admin/disasters/{id}/close`, `POST /admin/camp-hub-assign`, `POST /admin/assign-officer`, `POST /admin/assign-hub-coordinator`
- **Roles:** `admin`
- **Tabs:**
  - **Tab 1 — Disasters:** Create new disaster, view active vs archived/closed disasters -> `"Activate"`, `"Close Disaster"`.
  - **Tab 2 — Camp -> Hub Links:** Reassign open camps to active hubs (`start_at` / `end_at` history preserved).
  - **Tab 3 — Camp Officers:** Assign or rotate temporary `camp_officer` (`assigned_from` / `assigned_to`).
  - **Tab 4 — Hub Coordinators:** Assign or rotate temporary `hub_coordinator` (`assigned_from` / `assigned_to`).

#### Page 21: Government Offices (`office_list.html`)
- **Routes:** `GET /offices`, `POST /offices`, `POST /hubs/activate`
- **Roles:** `admin`
- **Sections:** Permanent Government Offices Table + `"Add Office"` modal/collapse form (`name`, `office_code`, `office_type`, `district_id`, `address`, `latitude`, `longitude`).
- **Listed Columns:** Office Code, Name, Office Type, District, Current Active Hub Badge (`Active` / `Standby`).
- **Buttons:** `"Add Government Office"`, `"Activate as Disaster Hub"` (posts `office_id` to `/hubs/activate`).

#### Page 22: Active Disaster Hubs (`hub_list.html`)
- **Routes:** `GET /hubs`, `POST /hubs/{hub_id}/deactivate`, `GET /hubs/{hub_id}`
- **Roles:** `admin`, `hub_coordinator`
- **Listed Fields:** Hub #, Office Name, Office Type, District, Assigned Camps Count, Coordinator(s), Total Stock Units, Active Status.
- **Buttons:** `"Open Hub Cockpit"` (`/stock?hub_id=...`), `"Deactivate Hub"` (`admin` only).

#### Page 23: Admin Approvals Queue (`admin_approvals.html`)
- **Routes:** `GET /admin/approvals`, `POST /admin/requests/approve-item/{request_item_id}`, `POST /admin/requests/unlisted/{id}/decide`, `POST /admin/requests/{request_id}/approve-override`
- **Roles:** `admin`
- **Tabs:**
  - **Tab 1 — Restricted Catalog Items:** Items flagged `requires_approval = TRUE` -> Camp, Item, Qty, Anomaly Flag, Reason -> `"Approve Item"`, `"Reject Item"`.
  - **Tab 2 — Unlisted Item Requests:** Requests submitted via `/requests/unlisted` -> Camp, `item_name`, `unit`, `qty`, `reason`, Optional admin decision note -> `"Approve"`, `"Reject"`.
  - **Tab 3 — Rule-4 Cross-Hub Emergency Overrides:** Emergency requests requiring stock from another hub's buffer -> `"Approve Override"`.

#### Page 24: Users & OTP Invites (`admin_users.html`)
- **Routes (Planned Phase 2):** `GET /admin/users`, `POST /admin/users/invite`, `POST /admin/users/{id}/toggle-active`
- **Roles:** `admin`
- **Tabs:**
  - **Tab 1 — Invite Official (OTP):** `full_name`, `username`, `email`, `phone`, `role` (`camp_officer` | `hub_coordinator`), `district_id` -> `"Generate 6-Digit Invite OTP"` (displays OTP card cleanly in dev/demo when `SMTP_HOST` is unset).
  - **Tab 2 — Staff & Donors Directory:** Username, Role, District, Active Assignment, Verification Status (`Pending OTP` / `Active`), Account Toggle (`Active` / `Disabled`).

#### Page 25: Admin Donations Ledger (`admin_donations.html`)
- **Routes (Planned Phase 2):** `GET /admin/donations`, `POST /admin/donations/expire-stale`
- **Roles:** `admin`
- **Tabs:** `All` | `Pledged` | `Received` | `Expired` | `Cancelled`
- **Listed Columns:** Donation #, Donor, Destination Type (`Camp` / `Hub`), Destination Name, Item, Qty, Perishable Expiry, Pledge Expires At, Status.
- **Buttons:** `"Expire Stale Pledges Now"` + pagination (`50/page`).

#### Page 26: Items Catalog (`items.html`)
- **Routes:** `GET /items`, `POST /items`, `PUT /items/{item_id}`
- **Roles:** `admin` (read/write), staff (read-only)
- **Filters:** Item Name/Code search, Core vs Extended filter, Item Group (`14` groups) dropdown, Consumable/Reusable filter.
- **Listed Columns:** Code, Name, Group, Unit, `item_type` (`Consumable`/`Reusable`), Perishable (`Yes`/`Semi`/`No`), `requires_approval`, `emergency_eligible`.
- **Buttons:** `"Add Catalog Item"` modal (`admin`), `"Edit"` (`admin`).
