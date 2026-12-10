# DisasterReliefMVP — Phase 2 Team Daily Guide (10 Dec 2026 – 15 Jan 2027)

> **Project Goal:** Turn our normalized Phase 1 database into a working, disaster-scoped decision-support platform that predicts camp demand, automates 6 AM draft requisitions, fairly allocates & transfers relief supplies across temporary government-office hubs, allows donors to pledge to any open camp or active hub (including surplus & perishables with safe expiry), and verifies physical deliveries via phone QR scanning over HTTPS.
>
> ### Already Completed Baseline (Commit `77ff76e` — 10 Dec 2026 Audit & Schema Sync)
> All prerequisite audit fixes across all 4 members are **already implemented, tested (`54 tests — OK`), and pushed to `origin/main` (`77ff76e`)**. Do **NOT** re-do them:
> - **Member A done:** Non-destructive `migrations/003_multi_disaster_and_rules.sql`, updated `schema.sql`, `config.py`, `deps.py` (cookie holds `{user_id, username, role}` only; temporary camp/hub resolved from DB), and `tests/test_normalization.py`.
> - **Member B done:** `disaster_camps` & `camp_daily_updates(disaster_id, ...)` in `camps_router.py` / `requests_router.py`, `/camps/{id}/open` & `/camps/{id}/close` (transactional cleanup), `/camps/{camp_id}/donations/{donation_id}/receive`, admin `POST/PUT /items`, same-day duplicate guard, `pending_approval` flags, and admin `emergency_override_approved`.
> - **Member C done:** `priority_router.py` disaster-scoped + `require_role("admin")`, `seed/load_seed.py` updated for `003` tables, `README.md` aligned.
> - **Member D done:** `offices` & `disaster_hubs` (`/offices`, `/hubs/activate`, `/hubs/{id}/deactivate`), active-hub stock/receipt guards, perishable `stock_batches` + FEFO deduction, calculated `hub_req`, `allocation_engine.py` emergencies-first capped fair proportional split + Rules 3/4/5 + `FOR UPDATE` row locks, and updated `test_allocation.py`.
>
> **Mandatory 5-Minute Teammate Setup After Pulling `origin/main`:**
> 1. `git -c http.sslBackend=openssl pull origin main`
> 2. `python migrations/run_migration.py` *(applies `003` non-destructively; keeps all 6,377 camps & 222 stock rows)*
> 3. `python -m unittest discover -s tests` *(confirm **54 passing tests** before branching)*
> *(Note: `DEV_BYPASS_LOGIN` temporarily stays `true` in `config.py` until Member A merges `auth_router.py` `/auth/login` on Day 3 so no teammate is locked out with `401` while coding.)*
>
> **Timeline Summary:**
> - **10 Dec – 22 Dec 2026 (13 working days):** Auth/OTP, Phone-first UI (`base.html` + template restyling), Donor/Perishable flows, Rule-based Hub Transfers, 6 AM Sphere Automation, QRF Demand Forecasting (`quantile-forest`), Anomaly Triage, QR Delivery API & Scanner UI, Admin Dashboard + Leaflet Map, and live phone HTTPS verification.
> - **23 Dec – 27 Dec 2026 (5 days):** **CHRISTMAS LEAVE — NO TASKS SCHEDULED.**
> - **28 Dec 2026 – 8 Jan 2027 (12 working days):** Multi-disaster switching, reachability blocks UI, Disaster Demo Mode (`--reset`), expanded E2E testing, PuLP stretch decision gate (Day 21), edge-case sweeps, and **Feature Freeze on 8 Jan 2027**.
> - **9 Jan – 12 Jan 2027 (4 working days):** Full integration testing, edge-case hardening, concurrency/QR/HTTPS phone bug fixing.
> - **13 Jan – 14 Jan 2027 (2 working days):** Final documentation, viva/demo script, and end-to-end laptop + phone rehearsals.
> - **15 Jan 2027:** **Final Submission.**

---

## 0. Feasibility & Scope Check

* **Can all requested features fit in 10 Dec 2026 – 15 Jan 2027?**
  **Yes — 25 feature days + 4 test/fix days + 2 doc/rehearsal days (32 working days total) is realistic**, because normalization (`001`–`003`), the 6,377 authentic Kerala shelters, the 196-item catalog, and **54 passing unit tests** are already done.
* **Hard conditions for this to fit:**
  1. **Rule-based hub-to-hub transfers are built now; PuLP LP optimization stays strictly a STRETCH goal** (only attempted if all 8 Jan features finish early).
  2. **Offline PWA sync remains out of scope** (already removed).
  3. **OTP delivery uses zero-cost in-app confirmation + console log + optional free Gmail SMTP** (never block on paid SMS gateways).
  4. **What we cut first if behind:** (1) PuLP LP optimization, (2) Chart.js graphical charts on the dashboard (keep numeric Forecast-vs-Actual tables + Leaflet map), (3) extra styling polish (keep mobile-first forms, status badges, emergency button, and core workflows).

---

## 1. Shared Daily Git & Testing Rules

* **Git TLS on Windows:** If `git pull` or `git push` gives `schannel: SEC_E_UNTRUSTED_ROOT`, run with `-c http.sslBackend=openssl`.
* **Branch Rule:** Never code directly on `main`. Each member uses their task branch (e.g., `a-p2-migration`, `b-p2-camps-reqs`, `c-p2-forecast-dash`, `d-p2-hubs-alloc`), pulls `main` every morning, merges only after tests pass.
* **Database Rule:** **NEVER** run `schema.sql` or `reset_db.py` on a database containing the 6,377 Kerala shelters or live records. Always use `python migrations/run_migration.py`.
* **Test Command (run before every commit):** `python -m unittest discover -s tests`

---

## 2. Working Days Schedule (10 Dec 2026 – 15 Jan 2027)

---

### DAY 1 — Thursday, 10 Dec 2026 (Pull Sync, Disasters/Users Admin, Unlisted Queue, Sphere Norms & Transfer Engine Core)

#### Member A — `a-p2-auth-otp`
* **Tasks:** Pull `77ff76e` (`003` migration already done!), create `seed/seed_users.py` (`bcrypt` password hashes), and build admin `/admin/disasters` create/activate + temporary assignment endpoints (`/admin/camp-hub-assign`, `/admin/assign-officer`, `/admin/assign-hub-coordinator`).
* **Exact Files:** `seed/seed_users.py`, `routers/auth_router.py`, `templates/admin_disasters.html`, `main.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> run `python migrations/run_migration.py` -> run `python -m unittest discover -s tests` (54 ok).
  2. Checkout `a-p2-auth-otp` from `main`.
  3. Build `seed/seed_users.py` creating `admin1`, `officer1`, `hub1`, `donor1` with real `bcrypt`/`passlib` hashes and seeding active temporary assignments (`camp_officer_assignments`, `hub_coordinator_assignments`) for `disaster_id = 1`.
  4. Build `/admin/disasters` create/activate routes and assignment rotation routes closing previous active rows (`assigned_to = now()`) before inserting the new one inside one transaction.
* **Dependencies:** Schema `003` already merged on `main`.
* **Branch & Commit:** `git checkout -b a-p2-auth-otp` -> `git commit -m "A: add seed_users bcrypt hashes, disaster management, and temporary assignment endpoints"`
* **Tests & Edge Cases:** Rotating an officer closes old assignment (`assigned_to = now()`) without deleting history; at most one active disaster exists (`uq_disasters_single_active`).
* **Done When:** Admin can create/switch disasters and assign camps to hubs or rotate officers/coordinators cleanly.

#### Member B — `b-p2-requests-extra`
* **Tasks:** Pull `77ff76e`, apply `003`, add `POST /requests/unlisted` (unlisted item submission into `unlisted_item_requests`) and admin queue review endpoints (`POST /admin/requests/unlisted/{id}/decide`), and verify all request tests.
* **Exact Files:** `routers/requests_router.py`, `tests/test_requests.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> run `python migrations/run_migration.py` -> checkout `b-p2-requests-extra`.
  2. Build `POST /requests/unlisted` (`camp_officer` / `admin`) validating non-empty `item_name`, `unit`, `qty > 0`, saving into `unlisted_item_requests`.
  3. Build admin approval/rejection handler for `unlisted_item_requests` (table already exists from `003`).
* **Dependencies:** Uses `unlisted_item_requests` from `003` on `main`.
* **Branch & Commit:** `git checkout -b b-p2-requests-extra` -> `git commit -m "B: add unlisted_item_requests endpoints and admin queue handlers"`
* **Tests & Edge Cases:** Unlisted qty `<= 0` rejected; non-admin trying to approve unlisted request returns `403`.
* **Done When:** `tests/test_requests.py` passes with unlisted item & approval queue tests.

#### Member C — `c-p2-norms-synthetic`
* **Tasks:** Pull `77ff76e`, compile verified Sphere Handbook 2018 / NDMA India per-person daily quantities for Member B, and build the labeled synthetic consumption dataset generator (`is_synthetic=True`) in `engines/forecast_engine.py`.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> run `python migrations/run_migration.py` -> checkout `c-p2-norms-synthetic`.
  2. Document published Sphere Handbook 2018 WASH/Food standards (drinking water 2.5–3 L/person/day, basic hygiene 2–6 L, cooking 3–6 L, etc.) and mark items without published per-person norms as `PLACEHOLDER_PENDING_DDMA` or `officer_requested`; share table with Member B.
  3. Build reproducible synthetic history generator (`14+` days x `50+` camps x core items) using occupancy, vulnerable share, damage, access, and noise, explicitly tagged `is_synthetic=True`.
* **Dependencies:** Unblocks B's `norms_engine.py`.
* **Branch & Commit:** `git checkout -b c-p2-norms-synthetic` -> `git commit -m "C: add labeled synthetic demand data generator for QRF training"`
* **Tests & Edge Cases:** Zero negative demand values; `is_synthetic=True` tag preserved on all generated rows.
* **Done When:** Synthetic dataset generates reproducibly in `< 1s`.

#### Member D — `d-p2-transfers`
* **Tasks:** Pull `77ff76e`, run `run_migration.py`, verify live PostgreSQL `stock_batches` FEFO behavior, and build `engines/transfer_engine.py` rule-based transfer state machine (Rules 3, 6, 7).
* **Exact Files:** `engines/transfer_engine.py`, `tests/test_transfers.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> run `python migrations/run_migration.py` -> checkout `d-p2-transfers`.
  2. Implement `suggest_transfers(conn, disaster_id)`: compute each active hub's surplus strictly above its own assigned camps' open unmet demand and match nearest deficit active hubs (`hub_req`) in the **same disaster**, inserting `hub_transfers(..., status='suggested')`.
  3. Implement transactional state helpers: `approve_transfer` (`FOR UPDATE` stock lock, check both hubs active & same disaster & `qty_available >= qty`, deduct stock immediately via `stock_movements(reason='transfer_reserve', transfer_id=...)`), `dispatch_transfer` (`approved -> dispatched`), `confirm_transfer` (`dispatched -> completed`, credit destination stock via `transfer_in`), and `cancel_transfer` (`approved -> cancelled`, refund source via `transfer_cancel_refund`).
* **Dependencies:** Uses `hub_transfers` and `stock_movements` CHECK constraint already applied in `003`.
* **Branch & Commit:** `git checkout -b d-p2-transfers` -> `git commit -m "D: implement rule-based hub transfer engine with stock reservation"`
* **Tests & Edge Cases:** Inactive/closed hub transfer rejected; cross-disaster transfer rejected; cancelling approved transfer restores source stock.
* **Done When:** Unit tests for `transfer_engine.py` pass 100%.

---

### DAY 2 — Friday, 11 Dec 2026 (Real Login & OTP Flows, Sphere Norms Mapping, QRF Training & Transfer API Routes)

#### Member A — `a-p2-auth-otp`
* **Tasks:** Build `routers/auth_router.py`: `/auth/login`, `/auth/logout`, `/auth/me`, `/admin/users/invite` + OTP, `/auth/accept-invite`, `/auth/register-donor` + OTP, `/auth/verify-otp`, auth HTML templates, and `tests/test_auth.py`. Keep `DEV_BYPASS_LOGIN` default `"true"` until Day 3 smoke check.
* **Exact Files:** `routers/auth_router.py`, `templates/login.html`, `templates/accept_invite.html`, `templates/register_donor.html`, `templates/admin_users.html`, `tests/test_auth.py`
* **Step-by-step:**
  1. Generate 6-digit OTP via `secrets.randbelow(900000) + 100000`; store hash in `otp_tokens` (15-min expiry, max 5 attempts).
  2. Deliver via free `smtplib` when `SMTP_HOST` is set, **and** display OTP on admin invite confirmation card / donor verification banner when `SMTP_HOST` is unset (zero-cost demo guarantee).
  3. `POST /auth/login` verifies `bcrypt` hash & `users.active`, sets `HttpOnly`, `SameSite=Lax` cookie (`make_session_payload(user)` -> `{user_id, username, role}` only).
  4. Write `tests/test_auth.py` testing wrong password, expired OTP, >5 attempts lockout, donor OTP, officer invite OTP, deactivated user `401`, and RBAC `403`.
* **Dependencies:** Mount `auth_router` in `main.py` cleanly.
* **Branch & Commit:** `git commit -m "A: implement auth_router bcrypt login, OTP invites, and donor registration"`
* **Tests & Edge Cases:** Wrong OTP >5 tries locked; ended assignment yields `camp_id=None`.
* **Done When:** `test_auth.py` passes with `DEV_BYPASS_LOGIN=False`.

#### Member B — `b-p2-requests-extra`
* **Tasks:** Coordinate Sphere Handbook 2018 mapping with C for `seed_items.csv` consumables, add negative RBAC `TestClient` tests confirming officers cannot approve their own `requires_approval` items or `emergency_override_approved` (`403`), and merge `b-p2-requests-extra` -> `main`.
* **Exact Files:** `routers/requests_router.py`, `tests/test_requests.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. Map core daily consumables (`FW01` drinking water, `FW02` rice/staples, hygiene consumables) vs durable/reusable items excluded from auto-drafts.
  2. Add `TestClient` RBAC negative tests for `POST /admin/requests/{id}/approve-override` and `POST /admin/requests/approve-item/{id}` (`camp_officer` gets `403`).
  3. Pull `main` and merge `b-p2-requests-extra` -> `main`.
* **Dependencies:** Coordinates norms table with C.
* **Branch & Commit:** `git commit -m "B: verify admin approval RBAC and unlisted item tests"` -> merge to `main`.
* **Tests & Edge Cases:** Officer self-approval rejected (`403`); absurd qty `> 100000` rejected.
* **Done When:** All B suites pass on `main` and Sphere table ready for `norms_engine.py`.

#### Member C — `c-p2-qrf-forecast`
* **Tasks:** Implement `engines/forecast_engine.py` using `quantile-forest` (`RandomForestQuantileRegressor`, `q=[0.1, 0.5, 0.9]`) returning `{low, median, high, source}`, plus Sphere baseline fallback (`source="baseline_fallback"`) when camp history `< 3` updates.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Checkout `c-p2-qrf-forecast`; merge `c-p2-norms-synthetic`.
  2. Train QRF on features: `occupancy`, `vulnerable_share`, `damage_level`, `access_difficulty`, `item_group`, `day_index` using labeled synthetic + pilot `camp_daily_updates`/`requests`.
  3. Compute evaluation report: MAE, Pinball Loss (`0.1, 0.5, 0.9`), and 80% Interval Coverage (`%` inside `[low, high]`) vs Sphere baseline.
* **Dependencies:** Uses Day 1 synthetic data generator.
* **Branch & Commit:** `git commit -m "C: implement QRF forecast engine with baseline fallback and evaluation metrics"`
* **Tests & Edge Cases:** `low <= median <= high` invariant; zero occupancy -> `0`; cold-start camp -> baseline fallback cleanly.
* **Done When:** `tests/test_forecast.py` passes and evaluation script prints MAE & coverage.

#### Member D — `d-p2-transfers`
* **Tasks:** Build rule-based transfer routes (`/transfers`, `POST /transfers/suggest`, `/{id}/approve`, `/{id}/dispatch`, `/{id}/confirm`, `/{id}/cancel`) and full `tests/test_transfers.py`; verify role boundaries cleanly.
* **Exact Files:** `routers/hubs_router.py` (or `routers/transfers_router.py`), `tests/test_transfers.py`
* **Step-by-step:**
  1. Wire transfer routes guarded strictly by role (`admin` suggests/approves/cancels; `source hub_coordinator` dispatches; `dest hub_coordinator` confirms).
  2. Write `tests/test_transfers.py` covering concurrent approval locks, double-confirm rejection, wrong hub coordinator `403`, cross-disaster rejection, and stock refund on cancel.
* **Dependencies:** Built on Day 1 `transfer_engine.py`.
* **Branch & Commit:** `git commit -m "D: add rule-based transfer endpoints and test_transfers suite"`
* **Tests & Edge Cases:** Source coordinator cannot click Confirm Receipt for destination hub (`403`); cancelling approved transfer restores stock.
* **Done When:** `tests/test_transfers.py` is 100% green.

---

### DAY 3 — Saturday, 12 Dec 2026 (Flip Real Login ON, Unified Phone Base UI, Forecast Endpoint & Transfer Merge)

#### Member A — `a-p2-base-ui`
* **Tasks:** Test all 4 roles via `/auth/login` live, flip `DEV_BYPASS_LOGIN` default to `"false"` in `config.py`, merge `a-p2-auth-otp` -> `main`; build unified phone-first Tailwind CDN `templates/base.html` + `static/style.css` status badges + sticky **Emergency Request** button.
* **Exact Files:** `config.py`, `templates/base.html`, `static/style.css`, `main.py`, `requirements.txt`
* **Step-by-step:**
  1. Add HTML `401` redirect to `/login?next=<path>&expired=1` (preserving JSON `401` for API calls).
  2. Flip `DEV_BYPASS_LOGIN` default to `"false"` in `config.py` and merge `a-p2-auth-otp` -> `main` (unblocking real login across team!).
  3. Build Tailwind CDN `templates/base.html` (mobile drawer, role-based navbar, active disaster badge, user/assignment pill, sticky red Emergency button for camp officers) + status badges in `static/style.css`.
  4. Add free `requirements.txt` deps (`quantile-forest`, `scikit-learn`, `apscheduler`, `qrcode`/`segno`, `passlib`/`bcrypt`) and mount `auth_router`, `transfers_router` (if separate), `donors_router`, `automation_router`, `dashboard_router` cleanly in `main.py`.
* **Dependencies:** Merge `a-p2-base-ui` -> `main` by EOD to unblock Day 4–5 UI restyling.
* **Branch & Commit:** `git commit -m "A: enable real login, build phone-first Tailwind base.html, and mount Phase 2 routers"` -> merge to `main`.
* **Tests & Edge Cases:** Mobile `375px` has no horizontal overflow; session expiry redirects cleanly to `/login?next=...`.
* **Done When:** All 4 roles log in cleanly with `DEV_BYPASS_LOGIN=false`, `base.html` merged to `main`, and full suite passes.

#### Member B — `b-p2-automation`
* **Tasks:** Build `engines/norms_engine.py` (Sphere Handbook 2018 daily draft calculation for consumables only, excluding durable/reusable items) and idempotent `(disaster_id, camp_id, draft_date)` draft logic.
* **Exact Files:** `engines/norms_engine.py`, `tests/test_automation.py`
* **Step-by-step:**
  1. Pull `main`, checkout `b-p2-automation`.
  2. Implement `compute_daily_draft_items(camp_snapshot, catalog_items)` excluding `item_type != 'Consumable'`.
  3. Add unit tests for zero-occupancy camps, reusable-item exclusion, and duplicate-run idempotency.
* **Dependencies:** Uses Sphere table from C + `draft_date` columns already in `003`.
* **Branch & Commit:** `git commit -m "B: implement Sphere-norm daily draft generator in norms_engine.py"`
* **Tests & Edge Cases:** Running twice for the same date creates 0 duplicate drafts.
* **Done When:** `tests/test_automation.py` unit tests pass.

#### Member C — `c-p2-qrf-forecast`
* **Tasks:** Expose `/forecast/camp/{camp_id}` JSON endpoint + `forecast_camp_item(conn, disaster_id, camp_id, item_id)` helper (returning `{low, median, high, source, is_synthetic}`) and blend synthetic + real pilot `camp_daily_updates`/`requests`; merge -> `main`.
* **Exact Files:** `routers/priority_router.py` (or `routers/forecast_router.py`), `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Add `load_training_data(conn)` combining labeled `is_synthetic=True` rows with real pilot rows.
  2. Expose `forecast_camp_item()` and `/forecast/camp/{camp_id}` JSON endpoint.
  3. Pull `main`, run tests, merge `c-p2-qrf-forecast` -> `main`.
* **Dependencies:** Unlocks B's anomaly-aware triage integration.
* **Branch & Commit:** `git commit -m "C: expose forecast_camp_item API and synthetic+pilot blending"` -> merge to `main`.
* **Tests & Edge Cases:** Missing history falls back to baseline cleanly even with 0 real rows.
* **Done When:** JSON endpoint returns valid `[low, median, high]` and `test_forecast.py` passes on `main`.

#### Member D — `d-p2-transfers`
* **Tasks:** Verify live PostgreSQL `run_allocation()` + `stock_batches` + `hub_transfers` integration under real auth (`DEV_BYPASS_LOGIN=false`), merge `d-p2-transfers` -> `main`.
* **Exact Files:** `tests/test_transfers.py`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Pull `main` (`auth_router` + `seed_users`), run end-to-end DB test of suggest -> approve (stock reserved) -> dispatch -> confirm.
  2. Merge `d-p2-transfers` -> `main`.
* **Dependencies:** Needs A's merge on `main`.
* **Branch & Commit:** `git commit -m "D: verify transfers and allocation end-to-end on real DB and merge"` -> merge to `main`.
* **Tests & Edge Cases:** Reserved stock is excluded from `run_allocation()`.
* **Done When:** All D suites pass 100% on `main`.

---

### DAY 4 — Sunday, 13 Dec 2026 (Donor Flows + Perishables, Admin Approval UI, Priority UI Restyle & Office/Hub/Transfer UI)

#### Member A — `a-p2-donors`
* **Tasks:** Build `routers/donors_router.py` and donor templates (`donor_requirements.html`, `donor_form.html`, `donor_history.html`, `admin_donations.html`) supporting **any open camp OR any active hub** (including surplus items and safe expiry dates for perishables).
* **Exact Files:** `routers/donors_router.py`, `templates/donor_requirements.html`, `templates/donor_form.html`, `templates/donor_history.html`, `templates/admin_donations.html`
* **Step-by-step:**
  1. `GET /donor/requirements`: call `expire_stale_pledges()`, display active disaster SAW ranking, open camp needs (`qty_requested - qty_allocated - active_pledged > 0`), and all active hubs with calculated `hub_req` + surplus acceptance note.
  2. `POST /donations`: accept `destination_type='camp'` (with `expires_at` default `+24h`) or `'hub'`; enforce `perishable IN ('Yes','Semi')` -> `expiry_date >= CURRENT_DATE + SAFE_PERISHABLE_MIN_DAYS`.
* **Dependencies:** Uses `base.html` from Day 3.
* **Branch & Commit:** `git commit -m "A: build donor requirements view, camp/hub pledges, expiry, and perishable checks"`
* **Tests & Edge Cases:** Perishable without safe expiry rejected; single destination enforced (`camp` XOR `hub`).
* **Done When:** Donors see priorities and pledge cleanly to any open camp or active hub.

#### Member B — `b-p2-ui-and-receipt`
* **Tasks:** Pull `main` (`base.html`); restyle `items.html`, `camp_list.html`, `camp_form.html`, `camp_update.html` using phone-first Tailwind + build `templates/admin_approvals.html` (restricted items, unlisted queue, cross-hub emergency overrides).
* **Exact Files:** `templates/items.html`, `templates/camp_list.html`, `templates/camp_form.html`, `templates/camp_update.html`, `templates/admin_approvals.html`
* **Step-by-step:**
  1. Restyle items & camp templates with Tailwind responsive cards/tables and `>= 44px` buttons (zero backend changes while restyling).
  2. Build `/admin/approvals` page wired to B's restricted-item, unlisted-item, and override endpoints.
* **Dependencies:** Uses `base.html` from Day 3.
* **Branch & Commit:** `git commit -m "B: restyle camp/items templates and build admin_approvals UI"`
* **Tests & Edge Cases:** `375px` mobile layout has no horizontal scroll.
* **Done When:** Camp, item, and approval UI pages render cleanly on mobile & desktop.

#### Member C — `c-p2-ui-and-eval`
* **Tasks:** Pull `main` (`base.html`); restyle `admin_priority.html` to extend `base.html` (keeping SAW criteria bars) and save formal QRF vs Baseline evaluation benchmark (`MAE`, Pinball Loss, 80% Interval Coverage).
* **Exact Files:** `templates/admin_priority.html`, `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Convert `admin_priority.html` from standalone dark CSS to extend `base.html` with Tailwind styling.
  2. Run formal evaluation and record metrics.
* **Dependencies:** Uses `base.html`.
* **Branch & Commit:** `git commit -m "C: extend base.html in admin_priority and add formal QRF benchmark"`
* **Tests & Edge Cases:** `/priority/latest` handles both empty (`0` runs) and populated states.
* **Done When:** `admin_priority.html` extends `base.html`; `test_priority.py` + `test_forecast.py` pass.

#### Member D — `d-p2-hub-ui`
* **Tasks:** Pull `main` (`base.html`); build/restyle `templates/office_list.html`, `templates/hub_list.html` (register office + activate/deactivate hub), and `templates/hub_transfers.html` (4-step role pipeline).
* **Exact Files:** `templates/office_list.html`, `templates/hub_list.html`, `templates/hub_transfers.html`, `routers/hubs_router.py`
* **Step-by-step:**
  1. Build `office_list.html` (`admin` creates permanent government offices & clicks **Activate for Active Disaster**).
  2. Restyle `hub_list.html` and `hub_transfers.html` extending `base.html`, showing role-appropriate buttons (`admin` approves/cancels, `source hub` dispatches, `dest hub` confirms).
* **Dependencies:** Uses `base.html`.
* **Branch & Commit:** `git commit -m "D: restyle hub_list, office_list, and 4-step hub_transfers UI"`
* **Tests & Edge Cases:** Role boundaries enforced on transfer action buttons & APIs.
* **Done When:** Admin and coordinators manage offices, hubs, and transfers cleanly on mobile & desktop.

---

### DAY 5 — Monday, 14 Dec 2026 (Donor Tests, Request Templates Restyle, Forecast-vs-Actual & Hub UI)

#### Member A — `a-p2-donors`
* **Tasks:** Write `tests/test_donations.py` covering camp destination, hub destination (including surplus items), pledge expiry restoration, single-destination constraint, and perishable expiry rejection; merge `a-p2-donors` -> `main`.
* **Exact Files:** `tests/test_donations.py`, `routers/donors_router.py`
* **Step-by-step:** Write unit & `TestClient` tests; integrate cleanly with B's direct camp receipt and D's hub receipt; merge to `main`.
* **Dependencies:** Integrates B & D receipt flows.
* **Branch & Commit:** `git commit -m "A: add test_donations suite for camp/hub routing, expiry, and perishables"` -> merge to `main`.
* **Tests & Edge Cases:** Expired pledge releases camp open need; negative/zero qty rejected.
* **Done When:** `test_donations.py` and full suite pass on `main`.

#### Member B — `b-p2-ui-and-receipt`
* **Tasks:** Restyle `request_form.html`, `request_list.html`, `request_detail.html`, `camp_allocations.html` (displaying incoming hub allocations + direct-to-camp pledges with **"Confirm Direct Donation Received"** button) -> merge to `main`.
* **Exact Files:** `templates/request_form.html`, `templates/request_list.html`, `templates/request_detail.html`, `templates/camp_allocations.html`
* **Step-by-step:** Extend `base.html` across all 4 templates (preserving all form names & logic); merge `b-p2-ui-and-receipt` -> `main`.
* **Dependencies:** Uses `base.html` and `donors_router`.
* **Branch & Commit:** `git commit -m "B: restyle request/allocation templates and add direct camp donation button"` -> merge to `main`.
* **Tests & Edge Cases:** Officer restricted to own camp's direct donations (`403` otherwise).
* **Done When:** Templates extend `base.html` and full suite passes on `main`.

#### Member C — `c-p2-dashboard-prep`
* **Tasks:** Add `get_forecast_vs_actual(conn, disaster_id)` helper in `forecast_engine.py` and build `routers/dashboard_router.py` SQL KPIs (`GET /dashboard` & `/dashboard?format=json`) scoped to active `disaster_id`.
* **Exact Files:** `engines/forecast_engine.py`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Guard `/dashboard` with `require_role("admin")`; aggregate open camps, evacuees, active hubs, stock per hub, pending/dispatched/delivered allocations, active pledges, suggested/in-transit transfers, and inactive/anomalous counts.
* **Dependencies:** Uses merged `main` tables.
* **Branch & Commit:** `git commit -m "C: add forecast_vs_actual and admin dashboard KPI backend"`
* **Tests & Edge Cases:** Empty disaster (`0` requests/allocations) renders `0` counts cleanly without division by zero.
* **Done When:** `/dashboard?format=json` and `tests/test_forecast.py` + `tests/test_dashboard.py` pass.

#### Member D — `d-p2-hub-ui`
* **Tasks:** Restyle `hub_dashboard.html` (displaying calculated `hub_req`, expiring perishable `stock_batches`, incoming donations, planned dispatches) & `allocation_results.html`; add **"Write Off Expired Batch"** handler; merge -> `main`.
* **Exact Files:** `templates/hub_dashboard.html`, `templates/allocation_results.html`, `routers/stock_router.py`, `tests/test_allocation.py`
* **Step-by-step:** Extend `base.html` cleanly; add one-click write-off for expired batches (`stock_movements` audit entry); merge -> `main`.
* **Dependencies:** Uses `base.html`.
* **Branch & Commit:** `git commit -m "D: restyle hub_dashboard and allocation_results, add expired batch write-off"` -> merge to `main`.
* **Tests & Edge Cases:** Expired batch never counts as allocatable even before manual write-off.
* **Done When:** All D templates extend `base.html` and Part 1 UI is complete on `main`!

---

### DAY 6 — Tuesday, 15 Dec 2026 (6 AM Automation Router, QR Signing & Verify API, Admin Dashboard UI & Auth Security Check)

#### Member A — `a-p2-security-check`
* **Tasks:** Audit all merged endpoints (`auth`, `donors`, `transfers`, `camps`, `requests`, `hubs`, `stock`, `allocation`) with negative RBAC `TestClient` matrix + friendly `templates/error.html` (`403`/`404` HTML pages).
* **Exact Files:** `tests/test_auth.py`, `templates/error.html`, `main.py`
* **Step-by-step:** Test every role against forbidden endpoints (`0` unhandled `500`s); add clean HTML error handler preserving JSON API errors.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: expand RBAC negative test matrix and add friendly 403/404 HTML handler"` -> merge to `main`.
* **Tests & Edge Cases:** Wrong role gets friendly `403`; expired session redirects cleanly to `/login?next=...`.
* **Done When:** Full RBAC negative matrix passes in `test_auth.py`.

#### Member B — `b-p2-automation`
* **Tasks:** Build `routers/automation_router.py`: APScheduler 6 AM daily cron + **"Run 6 AM Job Now"** admin button + 2-day inactivity carry-forward (`inactive_flagged = TRUE`) + officer **"Confirm / Edit Draft"** flow.
* **Exact Files:** `routers/automation_router.py`, `routers/requests_router.py`, `templates/request_list.html`, `tests/test_automation.py`
* **Step-by-step:**
  1. `run_daily_draft_job(now=None)`: per open camp (`occupancy > 0`), generate Sphere draft if `(disaster_id, camp_id, today)` doesn't exist yet; carry forward yesterday's unconfirmed draft marking `auto_generated = TRUE`; flag `inactive_flagged = TRUE` after `>= 2` days (`INACTIVITY_THRESHOLD_DAYS`).
  2. Expose `POST /automation/run-now` (admin) and `POST /requests/{id}/confirm-draft` (officer flips `is_draft = FALSE`).
  3. Register APScheduler cron once safely in app lifespan/startup.
* **Dependencies:** Uses `norms_engine.py` from Day 3.
* **Branch & Commit:** `git commit -m "B: add 6 AM scheduler, Run Now endpoint, draft confirmation, and inactivity carry-forward"` -> merge to `main`.
* **Tests & Edge Cases:** Running job twice produces 0 duplicate drafts; 2-day inactive officer flags camp; failed mid-camp run rolls back cleanly.
* **Done When:** `tests/test_automation.py` passes 100%.

#### Member C — `c-p2-dashboard-prep`
* **Tasks:** Build `templates/admin_dashboard.html` extending `base.html`: ranked priority table, stock per hub, hub requirements (`hub_req`), pending/dispatched/delivered counts, forecast vs actual table (clearly disclosing `Synthetic + Pilot` vs `Sphere Baseline`), and flagged anomalies / inactive officers / unlisted queue links.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`
* **Step-by-step:** Build clean Tailwind responsive dashboard grid wiring shortcut links to `/admin/approvals` and `POST /transfers/suggest`.
* **Dependencies:** Uses `base.html` and Day 5 backend queries.
* **Branch & Commit:** `git commit -m "C: build admin_dashboard.html with KPIs, forecast vs actual, and triage flags"`
* **Tests & Edge Cases:** Anomalies show officer explanation plainly without accusing language.
* **Done When:** `/dashboard` renders cleanly for `admin1`.

#### Member D — `d-p2-qr-backend`
* **Tasks:** Add HMAC-signed `qr_token` generation (`itsdangerous` `{allocation_id, camp_id, disaster_id}`) on `POST /allocation/{id}/dispatch`, printable QR image (`GET /allocation/{id}/qr.png`), and transactional QR verification API (`POST /allocation/verify-qr`, `POST /allocation/{id}/deliver` with `FOR UPDATE` locks) + `tests/test_qr.py`.
* **Exact Files:** `routers/allocation_router.py`, `templates/hub_dashboard.html`, `tests/test_qr.py`
* **Step-by-step:**
  1. Generate and store `qr_token` on dispatch; add QR display/print card on `hub_dashboard.html`.
  2. On `/verify-qr`: decode HMAC, verify owning `camp_officer` (or `admin`, rejecting wrong camp `403`), lock row `FOR UPDATE`, reject `'delivered'`/`'cancelled'`/`'planned'`, flip `'dispatched'` -> `'delivered'` + set `delivered_at`/`delivered_by`.
  3. Write `tests/test_qr.py` testing valid scan, double-scan, wrong camp, cancelled, planned-not-dispatched, and tampered token.
* **Dependencies:** Uses `qrcode`/`segno` in `requirements.txt`.
* **Branch & Commit:** `git commit -m "D: implement signed QR generation, printable QR slips, and verify-qr API"` -> merge to `main`.
* **Tests & Edge Cases:** All 6 QR edge cases pass 100%.
* **Done When:** `tests/test_qr.py` is 100% green on `main`.

---

### DAY 7 — Wednesday, 16 Dec 2026 (Anomaly-Aware Triage, Phone QR Scanner UI, Leaflet Map & HTTPS Guide)

#### Member A — `a-p2-https-guide`
* **Tasks:** Write `docs/HTTPS_DEMO_SETUP.md` (free `cloudflared` quick tunnel for phone camera QR + `localhost` fallback) and add OTP resend with cooldown (`POST /auth/resend-otp`) + mobile auth UI polish.
* **Exact Files:** `docs/HTTPS_DEMO_SETUP.md`, `routers/auth_router.py`, `templates/accept_invite.html`, `templates/register_donor.html`, `tests/test_auth.py`
* **Step-by-step:** Document exact Windows `uvicorn` + `cloudflared tunnel --url http://127.0.0.1:8000` commands; verify expired OTP resend preserves user details.
* **Dependencies:** Unlocks Day 8 live phone HTTPS testing.
* **Branch & Commit:** `git commit -m "A: add free cloudflared HTTPS setup guide and OTP resend endpoint"` -> merge to `main`.
* **Tests & Edge Cases:** Tunnel unavailable -> plain `localhost` manual QR entry fallback documented cleanly.
* **Done When:** `HTTPS_DEMO_SETUP.md` ready and `test_auth.py` passes.

#### Member B — `b-p2-anomaly-qr-ui`
* **Tasks:** Add non-blocking **Anomaly-Aware Triage** to `request_form.html`/`requests_router.py` and build `templates/camp_qr_scan.html` (`jsQR` rear camera + local `static/jsQR.js` + manual QR token paste fallback).
* **Exact Files:** `routers/requests_router.py`, `templates/request_form.html`, `templates/camp_qr_scan.html`, `tests/test_requests.py`
* **Step-by-step:**
  1. Compare requested quantity against C's `forecast_camp_item()` `[low, high]`; if outside and `anomaly_reason` empty, prompt gently without blocking or accusing; with reason, save `is_anomaly = TRUE` + `anomaly_reason` for admin dashboard.
  2. Build `camp_qr_scan.html` calling D's `POST /allocation/verify-qr`.
* **Dependencies:** Uses C's `forecast_camp_item()` and D's `/verify-qr`.
* **Branch & Commit:** `git commit -m "B: add non-blocking anomaly triage and jsQR phone scanner UI"` -> merge to `main`.
* **Tests & Edge Cases:** Out-of-range qty prompts once without blocking; camera permission denied falls back cleanly to manual input.
* **Done When:** `test_requests.py` passes and scanner UI loads cleanly.

#### Member C — `c-p2-dashboard-map`
* **Tasks:** Add interactive **Leaflet map** (free OpenStreetMap tiles via CDN) to `admin_dashboard.html` plotting active disaster camps (colored by priority/emergency), active hubs, and camp-to-hub assignment lines -> merge to `main`.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Pass GeoJSON/JSON coordinates for open `disaster_camps` (with optional standby toggle), active `disaster_hubs`, and `camp_hub_assignments` lines; test empty & district-filtered states.
* **Dependencies:** Uses `base.html`.
* **Branch & Commit:** `git commit -m "C: add interactive Leaflet map to admin_dashboard"` -> merge to `main`.
* **Tests & Edge Cases:** Handles `0` open camps and missing coordinates safely.
* **Done When:** Leaflet map renders cleanly on laptop and phone; `test_dashboard.py` passes on `main`.

#### Member D — `d-p2-stock-tests`
* **Tasks:** Expand `test_allocation.py`, `test_transfers.py`, and `test_qr.py` for combined Rule 3/4/5 edge cases, concurrent locks, and audit ledger (`SUM(stock_movements) == stock.qty_available`).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Pull `main` and add multi-hub/transfer/QR integration edge-case tests.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: expand Rule 3/4/5, transfer, and QR verification tests"` -> merge to `main`.
* **Tests & Edge Cases:** Zero negative stock, zero double allocations across all tests.
* **Done When:** All D suites are 100% green on `main`.

---

### DAY 8 — Thursday, 17 Dec 2026 (Live Laptop + Phone HTTPS & `jsQR` End-to-End Test)

#### Member A — `a-p2-https-test`
* **Tasks:** Start `uvicorn` + `cloudflared` HTTPS tunnel on laptop; verify login, OTP, camp update, and donor pledge on a real phone browser (`375px`); finalize role navbar links in `templates/base.html`.
* **Exact Files:** `templates/base.html`, `static/style.css`
* **Step-by-step:** Test every role navbar link on phone & desktop over HTTPS; fix any mobile CSS spacing glitches.
* **Dependencies:** Pairs with B & D live QR test.
* **Branch & Commit:** `git commit -m "A: verify live phone HTTPS tunnel session and finalize role navbar links"` -> merge to `main`.
* **Tests & Edge Cases:** Cookie `SameSite=Lax` works seamlessly over HTTPS tunnel.
* **Done When:** Phone logs in and navigates all role views smoothly.

#### Member B — `b-p2-qr-live`
* **Tasks:** Execute live phone `jsQR` camera scan over HTTPS against D's QR slip; verify status flips to `'delivered'`, double-scan rejects cleanly, and manual fallback works; test full officer automation + anomaly flow.
* **Exact Files:** `templates/camp_qr_scan.html`, `templates/request_form.html`, `tests/test_automation.py`
* **Step-by-step:** Scan laptop screen QR with phone rear camera; confirm `'delivered'`; test manual paste fallback.
* **Dependencies:** Pairs with A (HTTPS) & D (QR dispatch).
* **Branch & Commit:** `git commit -m "B: verify live phone jsQR delivery scan and camera fallback"` -> merge to `main`.
* **Tests & Edge Cases:** Dim lighting / camera denied fallback works cleanly.
* **Done When:** Live phone scan updates PostgreSQL allocation to `'delivered'`.

#### Member C — `c-p2-dashboard-polish`
* **Tasks:** Polish `admin_dashboard.html` district filter, Leaflet map popup readability on mobile screens, and 1-click **"Suggest Rebalancing Transfers"** + **"Run 6 AM Job Now"** shortcuts.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Verify map & KPI cards render smoothly on phone and laptop side by side; test empty-district filter.
* **Dependencies:** Uses A's HTTPS tunnel for phone preview.
* **Branch & Commit:** `git commit -m "C: polish admin_dashboard map popups and district filter for mobile"` -> merge to `main`.
* **Tests & Edge Cases:** District with 0 active camps shows clean empty notice.
* **Done When:** `test_dashboard.py` passes and mobile dashboard looks sharp.

#### Member D — `d-p2-qr-live`
* **Tasks:** Verify Hub Coordinator flow live on phone & laptop (receive urgent/surplus + perishable donations, suggest/approve/dispatch/confirm transfer, generate & display QR slip for B's phone scan, write off expired batch).
* **Exact Files:** `templates/hub_dashboard.html`, `templates/hub_transfers.html`
* **Step-by-step:** Walk through full Hub 1 -> Hub 2 transfer + allocation dispatch + B's phone scan verification.
* **Dependencies:** Pairs with B & A live test.
* **Branch & Commit:** `git commit -m "D: polish hub mobile QR slips and transfer action UX from live test"` -> merge to `main`.
* **Tests & Edge Cases:** Transfer role boundaries and stock ledger totals match 1:1.
* **Done When:** Full hub & QR dispatch flow verified live.

---

### DAY 9 — Friday, 18 Dec 2026 (Concurrency, Scheduler Lock & Edge-Case Hardening I)

#### Member A — `a-p2-hardening`
* **Tasks:** Test session expiry mid-form across every POST route (`login`, `donors`, `disasters`, `assignments`) and verify zero `500` errors on expired cookies -> `tests/test_auth.py`.
* **Exact Files:** `deps.py`, `tests/test_auth.py`
* **Step-by-step:** Submit expired-cookie POST and GET requests; verify HTML redirects to `/login?next=...&expired=1` cleanly and JSON returns `401`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: verify mid-form session expiry handling across all A POST routes"` -> merge to `main`.
* **Tests & Edge Cases:** Session expiry preserves safe `next` path.
* **Done When:** `test_auth.py` passes 100%.

#### Member B — `b-p2-hardening`
* **Tasks:** Harden APScheduler singleton startup guard (no duplicate 6 AM cron jobs under `uvicorn --reload`), test combined `requires_approval` + `is_anomaly`, and test `pending` direct pledge cancellation when a camp closes -> `tests/test_automation.py`, `tests/test_camps.py`.
* **Exact Files:** `routers/automation_router.py`, `routers/camps_router.py`, `tests/test_automation.py`, `tests/test_camps.py`
* **Step-by-step:** Add scheduler guard + rollback-on-failure test for `run_daily_draft_job`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: harden APScheduler startup guard and combined request edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Failure mid-camp rolls back cleanly with zero partial drafts.
* **Done When:** `test_automation.py` & `test_camps.py` pass 100%.

#### Member C — `c-p2-hardening`
* **Tasks:** Enforce deterministic `random_state=42` across synthetic generator & QRF training and verify cold-start fallback & evaluation metrics are 100% reproducible across runs -> `tests/test_forecast.py`.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:** Run forecast twice on identical inputs and assert identical `[low, median, high]` & MAE/coverage outputs.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: enforce deterministic random_state=42 in forecast_engine"` -> merge to `main`.
* **Tests & Edge Cases:** Identical inputs always yield identical intervals.
* **Done When:** `test_forecast.py` passes 100%.

#### Member D — `d-p2-hardening`
* **Tasks:** Build multi-threaded simultaneous `run_allocation()` stress test in `tests/test_allocation.py` proving `SELECT ... FOR UPDATE` prevents negative stock and double allocation when two admins click Allocate simultaneously -> `tests/test_allocation.py`.
* **Exact Files:** `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:** Launch 2 concurrent threads running `run_allocation()` on scarce stock; assert total allocated <= available stock and zero unhandled `500`s.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: add concurrent run_allocation lock stress test"` -> merge to `main`.
* **Tests & Edge Cases:** Concurrent admins cannot oversell stock.
* **Done When:** Concurrency test passes 100%.

---

### DAY 10 — Saturday, 19 Dec 2026 (Fresh Schema Parity & Audit Completeness)

#### Member A — `a-p2-parity`
* **Tasks:** Verify fresh DB bootstrap (`schema.sql` -> `load_seed.py`) produces identical tables, columns, and constraints as migrated DB (`001 -> 002 -> 003`), verify `stock_movements` CHECK constraint covers all 7 reasons, verify `.env.example` lists every env key.
* **Exact Files:** `schema.sql`, `migrations/*`, `.env.example`, `tests/test_normalization.py`
* **Step-by-step:** Diff `information_schema.columns` between fresh schema and migrated DB; resolve any drift.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: verify schema.sql matches migrations 001-003 column-for-column"` -> merge to `main`.
* **Tests & Edge Cases:** Invalid `stock_movements` reason/FK pair raises `IntegrityError`.
* **Done When:** Fresh and migrated DBs match 100%.

#### Member B — `b-p2-officer-e2e`
* **Tasks:** Run complete Camp Officer UI audit under `DEV_BYPASS_LOGIN=false`: OTP invite accept -> daily update -> 6 AM Run Now -> confirm draft -> anomaly reason -> emergency -> direct camp donation -> phone QR scan.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Execute every officer flow end-to-end and fix any form/redirect edge glitches.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "B: resolve officer E2E polish findings"` -> merge to `main`.
* **Tests & Edge Cases:** Cancelled request cannot be escalated (`400`).
* **Done When:** All B suites pass 100%.

#### Member C — `c-p2-eval-check`
* **Tasks:** Verify SAW priority runs, QRF synthetic vs pilot metrics, and Leaflet map across all 14 Kerala districts; write initial `docs/FORECAST_EVAL.md` metrics draft from actual script output.
* **Exact Files:** `docs/FORECAST_EVAL.md`, `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`
* **Step-by-step:** Run evaluation benchmark and copy observed numbers into `FORECAST_EVAL.md` (no invented metrics!).
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "C: record verified QRF vs baseline evaluation metrics in FORECAST_EVAL.md"` -> merge to `main`.
* **Tests & Edge Cases:** Cold-start baseline fallback confirmed.
* **Done When:** All C suites pass 100%.

#### Member D — `d-p2-hub-e2e`
* **Tasks:** Verify full Hub Coordinator supply lifecycle under `DEV_BYPASS_LOGIN=false` (register office -> activate hub -> receive surplus + perishable -> rule-based transfer -> fair allocation -> printable QR -> dispatch -> deliver).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify `stock.qty_available` equals `SUM(stock_movements.change_qty)` at every step.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "D: verify full hub supply lifecycle and movement ledger parity"` -> merge to `main`.
* **Tests & Edge Cases:** Double-confirm transfer and expired batch rejection verified.
* **Done When:** All D suites pass 100%.

---

### DAY 11 — Sunday, 20 Dec 2026 (Buddy Verification Round 1 Across A/B/C/D)

#### Member A
* **Tasks:** Buddy-check Member B's entire officer/automation workflow on phone & laptop; fix any A-side auth/donor bugs logged by Member D.
* **Exact Files:** `tests/test_auth.py`, `tests/test_donations.py`
* **Step-by-step:** Exercise B's pages in browser; fix any A issues found by D.
* **Dependencies:** Buddy matrix (`A->B`, `B->C`, `C->D`, `D->A`).
* **Branch & Commit:** `git commit -m "A: fix Round-1 buddy-check findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** D signs off on A's auth/donor flows.

#### Member B
* **Tasks:** Buddy-check Member C's priority, QRF forecast, dashboard & map; fix any B-side issues logged by Member A.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Exercise C's dashboard/priority pages; fix any B issues found by A.
* **Dependencies:** Buddy matrix.
* **Branch & Commit:** `git commit -m "B: fix Round-1 buddy-check findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** A signs off on B's officer/automation flows.

#### Member C
* **Tasks:** Buddy-check Member D's offices, hubs, transfers, fair allocation & QR API; fix any C-side issues logged by Member B.
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`
* **Step-by-step:** Exercise D's hub/transfer pages; fix any C issues found by B.
* **Dependencies:** Buddy matrix.
* **Branch & Commit:** `git commit -m "C: fix Round-1 buddy-check findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** B signs off on C's forecast/dashboard flows.

#### Member D
* **Tasks:** Buddy-check Member A's OTP invites, donor self-registration, donor camp/hub pledges & disaster switching prep; fix any D-side issues logged by Member C.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Exercise A's auth/donor flows; fix any D issues found by C.
* **Dependencies:** Buddy matrix.
* **Branch & Commit:** `git commit -m "D: fix Round-1 buddy-check findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** C signs off on D's hub/allocation/QR flows.

---

### DAY 12 — Monday, 21 Dec 2026 (Code Cleanup & Pre-Break Regression Gate)

#### Member A
* **Tasks:** Clean up unused imports/routes across `main.py`, `deps.py`, `auth_router.py`, `donors_router.py`; run `python -m compileall .` and full test suite; push clean `main`.
* **Exact Files:** `main.py`, `deps.py`, `routers/auth_router.py`, `routers/donors_router.py`
* **Step-by-step:** Pull all buddy fixes into `main`, verify `compileall`, push `origin/main`.
* **Dependencies:** Coordinates with B, C, D before Christmas leave.
* **Branch & Commit:** `git commit -m "A: pre-break code cleanup and full regression verification"` -> push `main`.
* **Tests & Edge Cases:** `python -m unittest discover -s tests` passes 100%.
* **Done When:** Clean `main` pushed to GitHub (`origin/main`) with 0 failures.

#### Member B
* **Tasks:** Clean up B routers/engines (`camps`, `requests`, `items`, `automation`, `norms_engine`); verify zero debug prints and 100% passing B tests on `main`.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`, `engines/norms_engine.py`
* **Step-by-step:** Pull `main`, remove debug code, re-run full test suite.
* **Dependencies:** Synced with `main`.
* **Branch & Commit:** `git commit -m "B: pre-break cleanup and test verification"` -> merge to `main`.
* **Tests & Edge Cases:** All B tests pass 100%.
* **Done When:** Zero open B issues before break.

#### Member C
* **Tasks:** Verify C modules (`priority_router`, `forecast_engine`, `dashboard_router`) pass cleanly on fresh pull of `main`.
* **Exact Files:** `routers/priority_router.py`, `engines/forecast_engine.py`, `routers/dashboard_router.py`
* **Step-by-step:** Pull `main`, verify metrics & map routes cleanly, run full suite.
* **Dependencies:** Synced with `main`.
* **Branch & Commit:** `git commit -m "C: pre-break cleanup and test verification"` -> merge to `main`.
* **Tests & Edge Cases:** All C tests pass 100%.
* **Done When:** Zero open C issues before break.

#### Member D
* **Tasks:** Verify D modules (`hubs_router`, `stock_router`, `allocation_router`, `transfer_engine`, `allocation_engine`) pass cleanly on fresh pull of `main`.
* **Exact Files:** `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`, `engines/transfer_engine.py`, `engines/allocation_engine.py`
* **Step-by-step:** Pull `main`, verify no leftover TODOs or failures, run full suite.
* **Dependencies:** Synced with `main`.
* **Branch & Commit:** `git commit -m "D: pre-break cleanup and test verification"` -> merge to `main`.
* **Tests & Edge Cases:** All D tests pass 100%.
* **Done When:** Team enters Christmas leave with a clean, green `origin/main`!

---

### DAY 13 — Tuesday, 22 Dec 2026 (Light Sync & Pre-Leave Checkpoint Buffer)

#### Member A
* **Tasks:** Verify PostgreSQL backup (`pg_dump`), confirm every teammate's laptop passes `unittest discover -s tests` on latest `origin/main`, lock pre-leave checkpoint tag.
* **Exact Files:** `.env.example`, `migrations/*`
* **Step-by-step:** Run `python migrations/run_migration.py`, assert `6,377` camps preserved, verify `DEV_BYPASS_LOGIN=false` startup works cleanly.
* **Dependencies:** All members pulled `main`.
* **Branch & Commit:** `git tag pre-christmas-checkpoint` (optional local/remote tag).
* **Tests & Edge Cases:** Fresh clone + migration check passes.
* **Done When:** Pre-break checkpoint verified across all 4 laptops.

#### Member B
* **Tasks:** Confirm all officer workflows work cleanly on teammate/phone browser and review Day 14 post-break reachability specs (`camp_hub_blocks`).
* **Exact Files:** `tests/test_camps.py`
* **Step-by-step:** Run `python -m unittest discover -s tests` on latest `main`.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** Clean working tree before break.
* **Tests & Edge Cases:** Zero failures.
* **Done When:** Ready for Christmas leave; Day 14 task queued cleanly.

#### Member C
* **Tasks:** Verify authentic high-capacity Kerala shelter IDs/names to feature in Day 15 `seed/demo_scenario.py` and confirm Day 13 regression pass.
* **Exact Files:** `seed/seed_camps.csv` (read-only lookup)
* **Step-by-step:** List exact 6–8 Kerala camp IDs from `camps` (capacities 300–500) so `demo_scenario.py` writes cleanly on Day 15.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** Clean working tree before break.
* **Tests & Edge Cases:** Zero failures.
* **Done When:** Shelter IDs documented for Day 15 demo seed script.

#### Member D
* **Tasks:** Confirm all hub, batch, transfer, fair allocation, and QR tests pass cleanly on latest `origin/main` and review Day 14 `camp_hub_blocks` skip filter.
* **Exact Files:** `tests/test_allocation.py`
* **Step-by-step:** Run `python -m unittest discover -s tests` on latest `main`.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** Clean working tree before break.
* **Tests & Edge Cases:** Zero failures.
* **Done When:** Ready for Christmas leave cleanly!

---

### CHRISTMAS LEAVE — 23 Dec to 27 Dec 2026 (5 Days)
* **23 Dec (Wed):** Christmas Leave — **No tasks scheduled.**
* **24 Dec (Thu):** Christmas Leave — **No tasks scheduled.**
* **25 Dec (Fri):** Christmas Leave — **No tasks scheduled.**
* **26 Dec (Sat):** Christmas Leave — **No tasks scheduled.**
* **27 Dec (Sun):** Christmas Leave — **No tasks scheduled.**

---

### DAY 14 — Monday, 28 Dec 2026 (Post-Break Sync, Multi-Disaster Switching & Pledge Expiry)

#### Member A — `a-p2-multi-disaster`
* **Tasks:** Add active-disaster switcher in `admin_disasters.html` + `deps.py` (`get_active_disaster(conn)`), and build automatic/manual `expire_stale_pledges()` trigger on donor & allocation views.
* **Exact Files:** `deps.py`, `routers/donors_router.py`, `templates/admin_disasters.html`, `tests/test_donations.py`
* **Step-by-step:**
  1. `git checkout main` -> `git pull` -> `git checkout -b a-p2-multi-disaster`.
  2. Add `POST /admin/disasters/{id}/activate` + `POST /admin/disasters/{id}/close` (marking closed disaster's camps/hubs closed).
  3. Ensure `expire_stale_pledges()` runs before rendering donor requirements and before allocation runs, flipping `status='pledged'` with `expires_at <= now()` to `'expired'`.
* **Dependencies:** Unlocks multi-disaster demo testing on Day 17+.
* **Branch & Commit:** `git commit -m "A: add disaster lifecycle switching and automatic pledge expiry"`
* **Tests & Edge Cases:** Closing Disaster 1 and opening Disaster 2 cleanly isolates camps, hubs, officers, requests, and stock.
* **Done When:** Switching active disasters changes dashboard/camps/hubs cleanly and expired pledges release needs.

#### Member B — `b-p2-reachability`
* **Tasks:** Add camp-to-hub reachability blocking UI/check (supporting Rule 5: *"Prefer the nearest reachable hub"*) and verify emergency button workflow on mobile.
* **Exact Files:** `routers/camps_router.py`, `templates/camp_update.html`, `tests/test_camps.py`
* **Step-by-step:**
  1. `git checkout main` -> `git pull` -> `git checkout -b b-p2-reachability`.
  2. Allow admin (or officer flagging road cut-off) to mark a specific `(disaster_id, camp_id, hub_id)` link unreachable (`camp_hub_blocks` or `is_reachable = FALSE`) when floodwaters cut a bridge.
  3. Test sticky red **Emergency Request** button in `base.html` routes directly to `/requests/new?emergency=1`.
* **Dependencies:** Allocation engine (D) reads `camp_hub_blocks` on Day 15.
* **Branch & Commit:** `git commit -m "B: add unreachable hub flagging and emergency shortcut"`
* **Tests & Edge Cases:** Marking Hub 1 unreachable from Camp 1 does not block Hub 1 from serving Camp 2.
* **Done When:** `test_camps.py` passes with reachability block tests.

#### Member C — `c-p2-forecast-real`
* **Tasks:** Connect QRF forecast engine to real `camp_daily_updates` & `requests` history so live/demo pilot entries incrementally refine predictions alongside synthetic data.
* **Exact Files:** `engines/forecast_engine.py`, `routers/dashboard_router.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. `git checkout main` -> `git pull` -> `git checkout -b c-p2-forecast-real`.
  2. Add `/admin/forecast/retrain` (`admin` only) button on `admin_dashboard.html` to re-fit QRF using synthetic + current `camp_daily_updates` + `requests`.
  3. Show explicit badge `Model: QRF (Synthetic + Pilot)` vs `Fallback: Sphere Baseline` on dashboard.
* **Dependencies:** Uses `camp_daily_updates(disaster_id, camp_id, update_date)` from `003`.
* **Branch & Commit:** `git commit -m "C: wire live camp_daily_updates into QRF retraining and dashboard indicator"`
* **Tests & Edge Cases:** Retraining with `0` real updates still succeeds using synthetic baseline.
* **Done When:** Retrain endpoint returns MAE & interval coverage JSON and `test_forecast.py` passes.

#### Member D — `d-p2-reachability`
* **Tasks:** Update `engines/allocation_engine.py` and `engines/transfer_engine.py` to skip `(camp_id, hub_id)` pairs flagged unreachable in `camp_hub_blocks`, and add hub-level requirement breakdown on `hub_dashboard.html`.
* **Exact Files:** `engines/allocation_engine.py`, `engines/transfer_engine.py`, `templates/hub_dashboard.html`, `tests/test_allocation.py`
* **Step-by-step:**
  1. `git checkout main` -> `git pull` -> `git checkout -b d-p2-reachability`.
  2. Filter out unreachable hubs in `plan_allocation` and `run_allocation` before selecting nearest hub.
  3. Show calculated `hub_req` (open needs of assigned camps minus hub stock) on `hub_dashboard.html` so coordinators know what donors can see.
* **Dependencies:** Integrates with B's `camp_hub_blocks`.
* **Branch & Commit:** `git commit -m "D: skip unreachable hubs in allocation and display hub_req on hub_dashboard"`
* **Tests & Edge Cases:** If assigned hub is marked unreachable, allocation falls back to next nearest reachable active hub (or surplus/override rule).
* **Done When:** `test_allocation.py` passes with reachability test cases.

---

### DAY 15 — Tuesday, 29 Dec 2026 (Disaster Demo Mode Architecture & Seed Data)

#### Member A — `a-p2-multi-disaster`
* **Tasks:** Merge `a-p2-multi-disaster` -> `main`; verify `seed/seed_users.py` and demo OTP credentials work cleanly for demo script (`admin1`, invited `officer1`/`officer2`, `hub1`/`hub2`, self-registered `donor1`).
* **Exact Files:** `seed/seed_users.py`, `tests/test_auth.py`
* **Step-by-step:**
  1. Ensure `seed_users.py` creates deterministic demo accounts with real `bcrypt` hashes and prints test credentials clearly (`# TEST ONLY`).
  2. Merge `a-p2-multi-disaster` -> `main`.
* **Dependencies:** Unlocks C's `seed/demo_scenario.py`.
* **Branch & Commit:** `git commit -m "A: finalize demo user accounts and merge multi-disaster switcher"` -> merge to `main`.
* **Tests & Edge Cases:** Re-running `seed_users.py` is idempotent.
* **Done When:** All 4 demo accounts log in smoothly with `DEV_BYPASS_LOGIN=false`.

#### Member B — `b-p2-reachability`
* **Tasks:** Merge `b-p2-reachability` -> `main`; verify camp officer workflows work smoothly across multiple open camps (e.g., Camp A, Camp B, Camp C with different capacities and vulnerabilities).
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. Test officer login -> headcount update -> 6 AM draft confirm -> anomaly reason -> emergency submit across 2 different officer accounts.
  2. Merge `b-p2-reachability` -> `main`.
* **Dependencies:** Needs A's assignment lookup.
* **Branch & Commit:** `git commit -m "B: verify multi-officer isolation and merge reachability feature"` -> merge to `main`.
* **Tests & Edge Cases:** Officer 1 gets `403` when accessing Officer 2's camp ID.
* **Done When:** All B tests pass on `main`.

#### Member C — `c-p2-demo-mode`
* **Tasks:** Design and build `seed/demo_scenario.py` (1-command seed & reset activating 6–8 **real high-capacity Kerala camps** from `camps`, 3 **real government offices** activated as `disaster_hubs`, camp-to-hub assignments, temporary officer/coordinator assignments, limited stock, perishable batch, and multi-day `camp_daily_updates`).
* **Exact Files:** `seed/demo_scenario.py`, `docs/DEMO_SCRIPT.md`
* **Step-by-step:**
  1. Create `c-p2-demo-mode` from `main`.
  2. Build `python seed/demo_scenario.py --reset` so it **resets only demo disaster operational tables** (preserving all 6,377 authentic Kerala shelters and 196 items—never truncating `camps` or `items`!), activates real high-capacity camps (e.g., `Govt College, Ambalapuzha` cap 500, `Govt Model HSS Ambalapuzha` cap 400, `NSS GIRLS HS Pandalam` cap 300, `Govt VHSS Vellanad` cap 500, `GLPS Kaithakkal Kappamchal` cap 500, `Govt Tribal HSS Peringasherri` cap 400), activates 3 government office hubs, seeds 3 days of realistic `camp_daily_updates`, and sets limited hub stock.
* **Dependencies:** Uses `seed_users.py` (A) and the migrated `003` multi-disaster schema.
* **Branch & Commit:** `git commit -m "C: implement non-destructive 1-command Disaster Demo Mode reset script"`
* **Tests & Edge Cases:** Running `--reset` twice produces identical clean counts and preserves 6,377 camps.
* **Done When:** `python seed/demo_scenario.py --reset` runs in `< 3s` cleanly.

#### Member D — `d-p2-reachability`
* **Tasks:** Merge `d-p2-reachability` -> `main`; verify `hub_transfers` and `allocation_engine` work cleanly on the Demo Mode hubs and stock.
* **Exact Files:** `engines/allocation_engine.py`, `engines/transfer_engine.py`, `tests/test_transfers.py`
* **Step-by-step:**
  1. Pull `main` and run all allocation & transfer tests.
  2. Verify Hub 1 surplus transfers cleanly to Hub 2 in Demo Mode.
  3. Merge `d-p2-reachability` -> `main`.
* **Dependencies:** Integrates with C's demo scenario.
* **Branch & Commit:** `git commit -m "D: verify allocation and transfers with demo hubs and merge reachability"` -> merge to `main`.
* **Tests & Edge Cases:** Transfer reservation prevents allocation from double-spending reserved stock.
* **Done When:** All D tests pass on `main`.

---

### DAY 16 — Wednesday, 30 Dec 2026 (Demo Walkthrough Build & Expanded E2E Flow Test)

#### Member A — `a-p2-otp-polish`
* **Tasks:** Add admin invite & donor OTP UI polish (clear countdown/expiry feedback, resend OTP button with cooldown, visible free-mode OTP notice when SMTP is off).
* **Exact Files:** `routers/auth_router.py`, `templates/accept_invite.html`, `templates/register_donor.html`, `tests/test_auth.py`
* **Step-by-step:**
  1. Add `POST /auth/resend-otp` (with simple rate check).
  2. Verify mobile ergonomics of `login.html`, `accept_invite.html`, `register_donor.html`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: add OTP resend and mobile polish on auth pages"` -> merge to `main`.
* **Tests & Edge Cases:** Expired OTP prompts resend cleanly without losing user details.
* **Done When:** `test_auth.py` passes cleanly.

#### Member B — `b-p2-demo-verify`
* **Tasks:** Verify 6 AM auto-drafts, anomaly prompt, and emergency button inside C's `demo_scenario.py` (flood begins -> headcount rises -> 6 AM auto-request -> anomaly entry -> emergency).
* **Exact Files:** `routers/automation_router.py`, `routers/requests_router.py`, `tests/test_automation.py`
* **Step-by-step:**
  1. Run `python seed/demo_scenario.py --reset`.
  2. Click **"Run 6 AM Job Now"** as admin, log in as `officer1` to confirm draft, then enter an anomalous high item qty and verify the non-blocking reason modal works smoothly.
* **Dependencies:** Uses `demo_scenario.py` from C.
* **Branch & Commit:** `git commit -m "B: fix automation and anomaly UI issues found in demo walkthrough"` -> merge to `main`.
* **Tests & Edge Cases:** Officer inactivity flag triggers for a camp left untouched for 2 days in the demo scenario.
* **Done When:** Steps 1–4 of the scripted demo execute cleanly.

#### Member C — `c-p2-demo-mode`
* **Tasks:** Expand `tests/test_flow.py` to test the full Phase 2 operational lifecycle end-to-end via `TestClient`: OTP invite/donor register -> disaster/office/hub activation -> camp/officer assignment -> 6 AM draft -> QRF + anomaly -> donor camp/hub pledge + perishable expiry -> rule-based transfer -> fair allocation -> QR delivery -> dashboard counts.
* **Exact Files:** `tests/test_flow.py`, `docs/DEMO_SCRIPT.md`
* **Step-by-step:**
  1. Write automated E2E tests in `tests/test_flow.py`.
  2. Write `docs/DEMO_SCRIPT.md` with exact clicks, logins, URLs, and expected outputs for laptop + phone demo.
* **Dependencies:** Integrates all A, B, C, D modules.
* **Branch & Commit:** `git commit -m "C: expand test_flow.py for full Phase 2 E2E lifecycle and write DEMO_SCRIPT.md"` -> merge to `main`.
* **Tests & Edge Cases:** Full Phase 2 lifecycle passes in `< 3s`.
* **Done When:** `python -m unittest tests/test_flow.py` passes completely.

#### Member D — `d-p2-demo-verify`
* **Tasks:** Verify donor surplus/perishable donation -> hub receipt -> rule-based transfer suggest/approve/dispatch/confirm -> fair split allocation -> QR dispatch -> officer QR scan inside `demo_scenario.py`.
* **Exact Files:** `routers/stock_router.py`, `routers/allocation_router.py`, `tests/test_qr.py`
* **Step-by-step:**
  1. Test shortage split (emergencies first, priority-weighted) inside demo scenario.
  2. Verify direct camp pledge vs hub allocation never double-allocate the same request item.
* **Dependencies:** Uses `demo_scenario.py` from C.
* **Branch & Commit:** `git commit -m "D: verify shortage split, transfers, and QR flow in demo scenario"` -> merge to `main`.
* **Tests & Edge Cases:** Direct camp pledge expires -> next allocation run automatically allocates that unmet need.
* **Done When:** All D tests pass cleanly on `main`.

---

### DAY 17 — Thursday, 31 Dec 2026 (UI Consistency, Mobile Audit & Edge Case Sweep I)

#### Member A
* **Tasks:** Full audit of `base.html`, `donor_*.html`, `admin_*.html` on mobile (`375x667`) and desktop (`1280x800`); check session expiry mid-form behavior on every POST form.
* **Exact Files:** `templates/base.html`, `templates/donor_form.html`, `templates/admin_disasters.html`, `tests/test_auth.py`
* **Step-by-step:** Test expired cookie while submitting a form -> verify redirect to `/login?next=...` with clear banner (no `500` crash).
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: verify session expiry redirect and mobile layout on A templates"`
* **Tests & Edge Cases:** Session expiry on POST and GET handled gracefully.
* **Done When:** Zero 500s on expired sessions.

#### Member B
* **Tasks:** Mobile audit of `camp_update.html`, `request_form.html`, `camp_allocations.html`, `camp_qr_scan.html`; verify clear status badges and large tap targets (`>= 44px`).
* **Exact Files:** `templates/camp_update.html`, `templates/request_form.html`, `templates/camp_qr_scan.html`
* **Step-by-step:** Open each page in mobile devtools & phone via HTTPS; fix any cramped tables by adding `overflow-x-auto` or mobile card layout.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: refine mobile touch targets and responsive tables on B templates"`
* **Tests & Edge Cases:** `test_camps.py`, `test_requests.py`, `test_automation.py` pass.
* **Done When:** All camp officer pages work comfortably one-handed on a phone.

#### Member C
* **Tasks:** Polish `admin_dashboard.html` and `admin_priority.html` mobile responsiveness + Leaflet map popup info (showing camp priority rank, assigned hub, active officer, emergency status).
* **Exact Files:** `templates/admin_dashboard.html`, `templates/admin_priority.html`, `tests/test_dashboard.py`
* **Step-by-step:** Verify Leaflet map resizes cleanly on mobile and desktop; add district filter on priority/dashboard views.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: add district filter and mobile map polish on dashboard"`
* **Tests & Edge Cases:** District filter with `0` active camps shows clean empty message.
* **Done When:** `test_dashboard.py` and `test_priority.py` pass.

#### Member D
* **Tasks:** Polish `hub_dashboard.html`, `hub_transfers.html`, and `allocation_results.html` mobile layout; verify `stock_movements` reference labels (`Donation #`, `Alloc #`, `Transfer #`, `Manual`).
* **Exact Files:** `templates/hub_dashboard.html`, `templates/hub_transfers.html`, `templates/allocation_results.html`
* **Step-by-step:** Verify hub coordinator can receive donations, mark dispatches, and confirm transfers from a phone browser cleanly.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: polish hub mobile views and movement audit labels"`
* **Tests & Edge Cases:** All D tests pass.
* **Done When:** Hub pages pass mobile usability check.

---

### DAY 18 — Friday, 1 Jan 2027 (Multi-Disaster Switching & Historical Isolation Check)

#### Member A
* **Tasks:** Test creating **Disaster #2**, activating different offices as hubs, changing a camp's assigned hub and assigned officer between Disaster #1 and Disaster #2, and verifying Disaster #1's history remains untouched.
* **Exact Files:** `routers/auth_router.py`, `tests/test_auth.py`
* **Step-by-step:** Write an automated test in `test_auth.py` verifying officer reassigned in Disaster #2 loses write access to Disaster #1's camp (`403`).
* **Dependencies:** Integrates with B, C, D.
* **Branch & Commit:** `git commit -m "A: add multi-disaster officer rotation test"` -> merge to `main`.
* **Tests & Edge Cases:** Ended assignment (`assigned_to < now()`) blocked immediately.
* **Done When:** `test_auth.py` passes.

#### Member B
* **Tasks:** Verify `camp_daily_updates` tracks separate histories per `(disaster_id, camp_id, update_date)` and opening a shelter in Disaster #2 starts cleanly at `occupancy = 0`.
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`
* **Step-by-step:** Add test confirming Disaster #2 shelter activation does not leak Disaster #1's occupancy or requests.
* **Dependencies:** Uses A's disaster switcher.
* **Branch & Commit:** `git commit -m "B: verify per-disaster camp snapshot isolation in test_camps"` -> merge to `main`.
* **Tests & Edge Cases:** Re-opening a previously closed camp in a new disaster works cleanly.
* **Done When:** `test_camps.py` passes.

#### Member C
* **Tasks:** Verify `priority_router.py` and `dashboard_router.py` strictly scope priority scores, forecasts, and Leaflet markers to the currently active `disaster_id`.
* **Exact Files:** `routers/priority_router.py`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Add test switching active disaster and verifying dashboard KPIs reflect only the active disaster.
* **Dependencies:** Uses A's disaster switcher.
* **Branch & Commit:** `git commit -m "C: verify disaster scoping in priority and dashboard routers"` -> merge to `main`.
* **Tests & Edge Cases:** New disaster with 0 priority runs renders empty state cleanly.
* **Done When:** `test_dashboard.py` passes.

#### Member D
* **Tasks:** Verify `hubs_router.py`, `stock_router.py`, `transfer_engine.py`, and `allocation_engine.py` enforce `same disaster_id` and `active` hub status across all transfers and allocations.
* **Exact Files:** `engines/transfer_engine.py`, `engines/allocation_engine.py`, `tests/test_transfers.py`
* **Step-by-step:** Write explicit test attempting a transfer between a Disaster #1 hub and a Disaster #2 hub -> verify rejection (`400`).
* **Dependencies:** Uses A's multi-disaster schema.
* **Branch & Commit:** `git commit -m "D: add cross-disaster transfer rejection test"` -> merge to `main`.
* **Tests & Edge Cases:** Cross-disaster transfer rejected; inactive hub transfer rejected.
* **Done When:** `test_transfers.py` and `test_allocation.py` pass.

---

### DAY 19 — Saturday, 2 Jan 2027 (Donor Experience & Perishable Batch Hardening)

#### Member A
* **Tasks:** Verify donor visibility of priority ranking, camp open needs, and hub open needs + hub surplus acceptance; polish `donor_requirements.html` filtering by district/item.
* **Exact Files:** `routers/donors_router.py`, `templates/donor_requirements.html`, `tests/test_donations.py`
* **Step-by-step:** Add district/urgency filter on `/donor/requirements`; confirm donors see SAW priority order & exact unmet quantities (excluding already-pledged amounts).
* **Dependencies:** Coordinates with B & D on live updates after receipt.
* **Branch & Commit:** `git commit -m "A: add filters and priority visibility on donor requirements page"` -> merge to `main`.
* **Tests & Edge Cases:** Pledge expiry immediately restores the camp's open need on `/donor/requirements`.
* **Done When:** `test_donations.py` passes.

#### Member B
* **Tasks:** Verify camp officer direct-donation receipt updates `request_items.qty_allocated`, `requests.status`, and `disaster_camps.last_supply_at`, and cancels/cleans up if camp closes before arrival.
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`
* **Step-by-step:** Add edge case test: camp closes while a donor pledge to that camp is still `'pledged'` -> pledge is cancelled cleanly and donor sees status `'cancelled'`.
* **Dependencies:** Uses A's `donations` table.
* **Branch & Commit:** `git commit -m "B: handle open camp pledges cleanly on camp close"` -> merge to `main`.
* **Tests & Edge Cases:** Closing a camp cancels open requests, planned allocations, and unreceived camp pledges.
* **Done When:** `test_camps.py` passes.

#### Member C
* **Tasks:** Add synthetic-vs-real dataset inspection panel or summary stats to `admin_dashboard.html` so evaluators can clearly see QRF training sample counts (`synthetic` vs `real`), MAE, and 80% coverage.
* **Exact Files:** `templates/admin_dashboard.html`, `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:** Display `Synthetic rows: N | Real pilot rows: M | QRF MAE vs Baseline MAE | 80% Coverage` clearly on the dashboard.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: surface QRF evaluation metrics and synthetic data disclosure on dashboard"` -> merge to `main`.
* **Tests & Edge Cases:** Metrics card never displays NaN when real rows = 0.
* **Done When:** `test_forecast.py` and `test_dashboard.py` pass.

#### Member D
* **Tasks:** Add perishable expiry alerts on `hub_dashboard.html` (highlighting batches expiring within 48 hours and automatically excluding expired batches from allocation).
* **Exact Files:** `routers/stock_router.py`, `templates/hub_dashboard.html`, `tests/test_allocation.py`
* **Step-by-step:** Query `stock_batches` expiring soon on `/stock`; verify FEFO picks earliest-expiring valid batch first.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: highlight expiring perishable batches and verify FEFO allocation"` -> merge to `main`.
* **Tests & Edge Cases:** Expired batch is excluded from `run_allocation()` even if `stock.qty_available` hasn't been manually adjusted yet (and provide one-click "Write off expired batch" button).
* **Done When:** `test_allocation.py` passes.

---

### DAY 20 — Sunday, 3 Jan 2027 (Rule-Based Transfers UI & Emergency Override Flow Polish)

#### Member A
* **Tasks:** Review `stock_movements` audit trail completeness across all operations (`donation_received`, `allocation`, `manual_adjustment`, `transfer_reserve`, `transfer_in`, `transfer_cancel_refund`, camp-close refund).
* **Exact Files:** `migrations/003_multi_disaster_and_rules.sql` (verify constraint covers all movement reasons), `tests/test_normalization.py`
* **Step-by-step:** Verify `chk_stock_movements_ref` accepts transfer movements with `transfer_id` and rejects invalid reason/FK combinations.
* **Dependencies:** Coordinates with D.
* **Branch & Commit:** `git commit -m "A: verify stock_movements CHECK constraint for all transfer reasons"` -> merge to `main`.
* **Tests & Edge Cases:** Invalid movement insert raises `IntegrityError`.
* **Done When:** `test_normalization.py` passes.

#### Member B
* **Tasks:** Verify officer request workflow when an item triggers **both** `requires_approval` and `is_anomaly`, and test `escalate` + `cancel` permissions with DB-backed temporary assignments.
* **Exact Files:** `routers/requests_router.py`, `tests/test_requests.py`
* **Step-by-step:** Add combined edge-case tests in `test_requests.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: test combined approval + anomaly request edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Cancelled request cannot be escalated (`400`).
* **Done When:** `test_requests.py` passes.

#### Member C
* **Tasks:** Add 1-click **"Suggest Rebalancing Transfers"** shortcut and emergency-override notification banner on `admin_dashboard.html`.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`
* **Step-by-step:** Wire admin dashboard directly to D's `POST /transfers/suggest` and B's `/admin/approvals`.
* **Dependencies:** Uses D's `/transfers/suggest` and B's `/admin/approvals`.
* **Branch & Commit:** `git commit -m "C: integrate transfer suggestions and approval alerts on admin dashboard"` -> merge to `main`.
* **Tests & Edge Cases:** `test_dashboard.py` passes.
* **Done When:** Admin can jump straight from shortage alert -> suggest transfers -> approve.

#### Member D
* **Tasks:** Polish `hub_transfers.html` showing full 4-step pipeline (`suggested` -> `approved (stock reserved)` -> `dispatched` -> `completed`), plus clear button visibility per role (`admin` approves, `source hub` dispatches, `dest hub` confirms).
* **Exact Files:** `templates/hub_transfers.html`, `routers/hubs_router.py` (or `transfers_router.py`), `tests/test_transfers.py`
* **Step-by-step:** Ensure wrong hub coordinator cannot dispatch someone else's transfer (`403`) or confirm receipt at source hub (`403`).
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: enforce transfer role boundaries and polish 4-step transfer UI"` -> merge to `main`.
* **Tests & Edge Cases:** Source coordinator trying to click "Confirm Receipt" for destination hub gets `403`.
* **Done When:** `test_transfers.py` passes 100%.

---

### DAY 21 — Monday, 4 Jan 2027 (Optional PuLP Stretch Check OR Hardening)

* **Decision Gate on Day 21:** Check status of all MUST/SHOULD features.
  * **If ahead of schedule (all tests green):** Member D + Member C may optionally add `engines/rebalance_engine.py` (PuLP Transportation Problem stretch goal generating `suggested` transfers alongside rule-based transfers).
  * **If on schedule or tight:** **Keep rule-based transfers only (skip PuLP)** and execute the hardening tasks below:

#### Member A
* **Tasks:** Verify fresh database bootstrap path (`schema.sql` -> `load_seed.py`) AND existing database upgrade path (`migrations/run_migration.py`) produce identical schemas.
* **Exact Files:** `schema.sql`, `migrations/*`, `tests/test_normalization.py`
* **Step-by-step:** Compare column lists in a clean DB created from `schema.sql` vs migrated DB; fix any discrepancy.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: align schema.sql 100% with migrations 001-003"` -> merge to `main`.
* **Tests & Edge Cases:** `test_normalization.py` passes.
* **Done When:** Fresh DB and migrated DB schemas match column-for-column.

#### Member B
* **Tasks:** Verify 6 AM APScheduler runs cleanly without duplicating scheduler jobs under `uvicorn --reload` or multi-worker setups, and test manual `"Run Now"` button.
* **Exact Files:** `routers/automation_router.py`, `tests/test_automation.py`
* **Step-by-step:** Add file/process guard or scheduler singleton check; test `run_daily_draft_job` under duplicate invocation.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: harden APScheduler startup guard and draft idempotency"` -> merge to `main`.
* **Tests & Edge Cases:** Scheduler failure mid-camp rolls back cleanly without partial drafts.
* **Done When:** `test_automation.py` passes.

#### Member C
* **Tasks:** Run full synthetic + demo pilot QRF benchmark and verify forecast intervals are deterministic with fixed `random_state`.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:** Fix `random_state=42` in QRF and synthetic generator; verify repeatable results across runs.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: enforce deterministic random_state in QRF forecast engine"` -> merge to `main`.
* **Tests & Edge Cases:** Running forecast twice on same inputs returns identical `[low, median, high]`.
* **Done When:** `test_forecast.py` passes.

#### Member D
* **Tasks:** Build multi-threaded simultaneous `run_allocation()` concurrency test in `tests/test_allocation.py` against PostgreSQL (or realistic lock simulation) proving zero negative stock and zero double allocation. *(Or optional PuLP stretch prototype if ahead.)*
* **Exact Files:** `tests/test_allocation.py`, `engines/allocation_engine.py`
* **Step-by-step:** Spawn 2 concurrent threads calling `run_allocation()` on scarce stock; assert total allocated <= available stock and no `IntegrityError` leaks unhandled `500`s.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: add multi-threaded concurrent allocation stress test"` -> merge to `main`.
* **Tests & Edge Cases:** Two admins click Allocate at the exact same instant.
* **Done When:** `test_allocation.py` passes.

---

### DAY 22 — Tuesday, 5 Jan 2027 (Phone + Laptop End-to-End Integration)

#### Member A
* **Tasks:** Test complete laptop + phone HTTPS workflow using `docs/HTTPS_DEMO_SETUP.md` (`cloudflared` tunnel) + test plain `http://localhost:8000` fallback with manual QR entry.
* **Exact Files:** `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Verify tunnel startup command, cookie behavior, and fallback steps work from a cold terminal.
* **Dependencies:** Integrates all modules.
* **Branch & Commit:** `git commit -m "A: verify and refine HTTPS_DEMO_SETUP.md from live laptop+phone test"`

#### Member B
* **Tasks:** Run full phone test of Camp Officer workflows: accept OTP invite -> update camp -> confirm 6 AM draft -> trigger anomaly reason -> submit emergency -> scan QR on phone camera -> confirm direct camp donation.
* **Exact Files:** `templates/camp_qr_scan.html`, `templates/request_form.html`
* **Step-by-step:** Fix any minor mobile keyboard/input or camera orientation quirks found during phone testing.
* **Dependencies:** Uses A's HTTPS tunnel and D's QR generation.
* **Branch & Commit:** `git commit -m "B: fix phone camera/form UX details from E2E test"`

#### Member C
* **Tasks:** Run full Admin Dashboard + Leaflet Map + Forecast vs Actual + Demo Mode reset verification on both laptop and phone screens.
* **Exact Files:** `templates/admin_dashboard.html`, `seed/demo_scenario.py`
* **Step-by-step:** Reset demo -> walk through 3 simulated disaster days -> verify dashboard numbers, priority ranks, and map popups match ground truth.
* **Dependencies:** Integrates A, B, D.
* **Branch & Commit:** `git commit -m "C: refine demo_scenario realistic progression and dashboard alignment"`

#### Member D
* **Tasks:** Run full Hub Coordinator + Donor workflows: donor self-registers via OTP -> donates surplus + perishable to Hub 1 & urgent item to Camp 2 -> Hub 1 receives -> suggests/approves/dispatches/confirms transfer -> runs fair allocation -> prints/shows QR -> marks dispatched.
* **Exact Files:** `templates/hub_dashboard.html`, `templates/hub_transfers.html`
* **Step-by-step:** Verify `stock.qty_available` matches `SUM(stock_movements.change_qty)` after every step.
* **Dependencies:** Integrates A, B, C.
* **Branch & Commit:** `git commit -m "D: verify stock ledger consistency after full E2E scenario"`

---

### DAY 23 — Wednesday, 6 Jan 2027 (Code Cleanup & Edge-Case Gap Fill I)

#### Member A
* **Tasks:** Clean up any unused imports/dead routes in `main.py`, `deps.py`, `auth_router.py`, `donors_router.py`; verify `.env.example` lists every config key (`DATABASE_URL`, `SECRET_KEY`, `DEV_BYPASS_LOGIN=false`, optional `SMTP_*`).
* **Exact Files:** `main.py`, `deps.py`, `.env.example`, `routers/auth_router.py`, `routers/donors_router.py`
* **Step-by-step:** Run linter/syntax check (`python -m compileall .`) and full test suite.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: clean up auth/donor code and verify .env.example completeness"` -> merge to `main`.
* **Tests & Edge Cases:** `test_auth.py`, `test_donations.py`, `test_normalization.py` pass.
* **Done When:** Zero unused code or missing env vars.

#### Member B
* **Tasks:** Audit all B edge cases (closed camp cancels open requests & camp pledges, duplicate same-day request, `subgroups <= occupancy <= capacity`, negative/zero/absurd qty, approval & unlisted items, 2-day inactive carry-forward, scheduler run twice).
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Verify every edge case has a dedicated named test method and friendly user-facing HTML error message.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: verify all B edge-case tests and error messages"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on all B suites.
* **Done When:** All edge cases verified.

#### Member C
* **Tasks:** Audit all C edge cases (priority tie-break, cold-start forecast baseline fallback, zero active camps, synthetic data labeling, 1-command demo reset idempotency).
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`, `seed/demo_scenario.py`
* **Step-by-step:** Run `demo_scenario.py --reset` twice back-to-back and verify identical database state and 6,377 camps intact.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: verify all C edge-case tests and demo reset idempotency"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on all C suites.
* **Done When:** All C suites pass cleanly.

#### Member D
* **Tasks:** Audit all D edge cases (QR scanned twice / wrong camp / cancelled, simultaneous allocation locks, zero stock at all hubs, unreachable hub skipped, inactive hub transfer blocked, expired perishable excluded).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify every edge case has an automated test and clean HTTP status code (`400`/`403`/`409`).
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: verify all D edge-case tests and HTTP error handling"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on all D suites.
* **Done When:** All D suites pass cleanly.

---

### DAY 24 — Thursday, 7 Jan 2027 (Pre-Freeze Integration & Cross-Verification)

#### Member A
* **Tasks:** Buddy-check Member B's complete workflow (catalog, camps, requests, 6 AM automation, anomaly triage, QR scan UI) on a fresh browser session.
* **Exact Files:** `tests/test_auth.py`, `tests/test_donations.py`
* **Step-by-step:** Log bugs in team tracker; fix any A-side issues found by D's buddy-check.
* **Dependencies:** Buddy-check matrix (`A checks B`, `B checks C`, `C checks D`, `D checks A`).
* **Branch & Commit:** `git commit -m "A: resolve integration findings from buddy checks"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite green.
* **Done When:** D signs off on A's modules.

#### Member B
* **Tasks:** Buddy-check Member C's complete workflow (SAW priority, QRF forecasting, dashboard, Leaflet map, demo mode reset).
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`
* **Step-by-step:** Verify C's dashboard numbers match B's submitted requests & anomalies; fix any B-side issues found by A.
* **Dependencies:** Buddy-check matrix.
* **Branch & Commit:** `git commit -m "B: resolve integration findings from buddy checks"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite green.
* **Done When:** A signs off on B's modules.

#### Member C
* **Tasks:** Buddy-check Member D's complete workflow (offices, disaster hubs, perishable stock batches, rule-based transfers, fair allocation, QR verify API).
* **Exact Files:** `tests/test_flow.py`, `tests/test_dashboard.py`
* **Step-by-step:** Verify D's allocations/transfers update dashboard metrics properly; fix any C-side issues found by B.
* **Dependencies:** Buddy-check matrix.
* **Branch & Commit:** `git commit -m "C: resolve integration findings from buddy checks"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite green.
* **Done When:** B signs off on C's modules.

#### Member D
* **Tasks:** Buddy-check Member A's complete workflow (migrations, OTP invites, donor self-register, session expiry, camp/hub donor requirements, `base.html`).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify A's donor pledges flow seamlessly into D's hub receipt and allocation exclusions; fix any D-side issues found by C.
* **Dependencies:** Buddy-check matrix.
* **Branch & Commit:** `git commit -m "D: resolve integration findings from buddy checks"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite green.
* **Done When:** C signs off on D's modules.

---

### DAY 25 — Friday, 8 Jan 2027 (FEATURE FREEZE GATE — Finish All Features)

#### Member A
* **Tasks:** Merge final feature PRs into `main`; verify `DEV_BYPASS_LOGIN=false` in `.env.example`; tag feature-freeze checkpoint (`git tag phase2-feature-freeze`).
* **Exact Files:** `main.py`, `config.py`, `requirements.txt`
* **Step-by-step:** Verify clean `pip install -r requirements.txt` inside a fresh `venv`, run migrations, run full test suite.
* **Dependencies:** All 4 members merged to `main`.
* **Branch & Commit:** `git commit -m "A: finalize feature freeze configuration"` -> merge & push `main`.
* **Tests & Edge Cases:** `python -m unittest discover -s tests` passes 100%.
* **Done When:** **Feature Freeze complete on 8 Jan 2027.**

#### Member B
* **Tasks:** Final feature freeze check on all B routers/templates (`items`, `camps`, `requests`, `automation`, `camp_qr_scan`).
* **Exact Files:** `routers/items_router.py`, `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`
* **Step-by-step:** Pull `main`, run all B tests, verify no leftover TODOs or debug prints.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean `main` verification.
* **Tests & Edge Cases:** All B suites pass.
* **Done When:** B features frozen.

#### Member C
* **Tasks:** Final feature freeze check on `priority_engine`, `forecast_engine`, `dashboard_router`, and `demo_scenario.py`.
* **Exact Files:** `engines/priority_engine.py`, `engines/forecast_engine.py`, `routers/dashboard_router.py`, `seed/demo_scenario.py`
* **Step-by-step:** Pull `main`, run `demo_scenario.py --reset`, run `tests/test_flow.py` and full suite.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean `main` verification.
* **Tests & Edge Cases:** All C suites pass.
* **Done When:** C features frozen.

#### Member D
* **Tasks:** Final feature freeze check on `offices`/`hubs`, `stock`, `transfers`, `allocation_engine`, and QR verify API.
* **Exact Files:** `engines/allocation_engine.py`, `engines/transfer_engine.py`, `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`
* **Step-by-step:** Pull `main`, run all D tests, verify no negative stock or unhandled 500s.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean `main` verification.
* **Tests & Edge Cases:** All D suites pass.
* **Done When:** D features frozen.

---

### DAY 26 — Saturday, 9 Jan 2027 (Testing & Bug Fixing Day 1: Fresh Setup & Auth/Donor Flows)

#### Member A
* **Tasks:** Test fresh laptop setup from scratch (`git clone` -> `venv` -> `pip install` -> `schema.sql` -> `load_seed.py` -> `demo_scenario.py`) and fix any setup/auth/OTP bugs.
* **Exact Files:** `requirements.txt`, `seed/seed_users.py`, `routers/auth_router.py`, `routers/donors_router.py`
* **Step-by-step:** Record every step/error during fresh setup; patch immediately on branch `fix-jan9-a`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "fix(A): resolve fresh-setup and OTP/donor bugs"` -> merge to `main`.
* **Tests & Edge Cases:** Donor self-register OTP + officer invite OTP tested live.
* **Done When:** Brand-new environment boots and runs tests with 0 errors.

#### Member B
* **Tasks:** Regression-test all camp/request/automation/anomaly edge cases against live DB (`6,377` camps intact); fix any bugs found.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`
* **Step-by-step:** Test capacity rejection, closed camp cleanup, same-day duplicate, approval queue, unlisted items, and 2-day inactivity carry-forward in browser.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(B): patch camp/request/automation edge-case bugs"` -> merge to `main`.
* **Tests & Edge Cases:** All B unit + browser checks pass.
* **Done When:** Zero open B bugs.

#### Member C
* **Tasks:** Verify QRF predictions, forecast vs actual metrics, SAW tie-breaks, and Leaflet map performance across 6,377 shelters (ensuring map only plots open `disaster_camps` by default so browser stays fast!).
* **Exact Files:** `routers/dashboard_router.py`, `templates/admin_dashboard.html`, `engines/forecast_engine.py`
* **Step-by-step:** Measure `/dashboard` and `/priority/run` response times; optimize any slow query.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(C): optimize dashboard/map query performance"` -> merge to `main`.
* **Tests & Edge Cases:** Dashboard loads in `< 1s` on laptop and mobile.
* **Done When:** Zero open C bugs.

#### Member D
* **Tasks:** Stress-test simultaneous allocation runs, expired perishable batches, rule-based transfer approvals/cancellations, and hub stock audit consistency.
* **Exact Files:** `engines/allocation_engine.py`, `engines/transfer_engine.py`, `routers/stock_router.py`
* **Step-by-step:** Run concurrent tests and inspect `stock_movements` vs `stock.qty_available` totals.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(D): resolve transfer/allocation concurrency edge bugs"` -> merge to `main`.
* **Tests & Edge Cases:** `SUM(stock_movements)` matches `stock.qty_available` 100%.
* **Done When:** Zero open D bugs.

---

### DAY 27 — Sunday, 10 Jan 2027 (Testing & Bug Fixing Day 2: Live Phone HTTPS & QR Stress Test)

#### Member A
* **Tasks:** Test `cloudflared` HTTPS tunnel + session expiry + role switching across 2 phones and 1 laptop simultaneously; fix any cookie/CORS/redirect bugs.
* **Exact Files:** `deps.py`, `routers/auth_router.py`, `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Log in as 4 different roles on separate devices/incognito sessions over HTTPS simultaneously.
* **Dependencies:** Coordinates live test with B, C, D.
* **Branch & Commit:** `git commit -m "fix(A): harden multi-device HTTPS cookie and redirect handling"` -> merge to `main`.
* **Tests & Edge Cases:** Mid-form session expiry redirects and preserves login `next` URL cleanly.
* **Done When:** Multi-device HTTPS test runs without session clashes.

#### Member B
* **Tasks:** Test `jsQR` camera scanning across Android Chrome and iOS Safari (or laptop webcam + manual fallback) under bright/dim lighting; fix any UI/JS errors.
* **Exact Files:** `templates/camp_qr_scan.html`, `static/jsQR.js`
* **Step-by-step:** Verify rear camera selection (`facingMode: "environment"`), clear success/error feedback banner, and manual QR fallback.
* **Dependencies:** Uses A's HTTPS tunnel and D's QR API.
* **Branch & Commit:** `git commit -m "fix(B): improve phone rear-camera selection and QR scan feedback"` -> merge to `main`.
* **Tests & Edge Cases:** Wrong-camp scan, double-scan, and cancelled allocation show clear red alert boxes.
* **Done When:** Phone scans QR reliably in `< 3` seconds.

#### Member C
* **Tasks:** Verify full `demo_scenario.py --reset` restores database cleanly after messy multi-device testing; fix any leftover state bugs in reset script.
* **Exact Files:** `seed/demo_scenario.py`, `tests/test_flow.py`
* **Step-by-step:** Run messy test -> reset -> re-run `test_flow.py` -> assert 6,377 camps and exact initial counts.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(C): ensure demo_scenario reset clears all transient demo artifacts"` -> merge to `main`.
* **Tests & Edge Cases:** Repeated resets never duplicate users, hubs, or camps.
* **Done When:** Demo reset is 100% deterministic.

#### Member D
* **Tasks:** Verify printable QR codes, FEFO perishable allocation, and transfer cycle during live multi-device test; fix any dispatch/delivery state bugs.
* **Exact Files:** `routers/allocation_router.py`, `templates/hub_dashboard.html`
* **Step-by-step:** Check that once B scans QR on phone, Hub Dashboard updates allocation status to `delivered` and camp's "What is coming" updates immediately.
* **Dependencies:** Pairs with B.
* **Branch & Commit:** `git commit -m "fix(D): sync dispatch/delivery UI states across hub and camp views"` -> merge to `main`.
* **Tests & Edge Cases:** `test_qr.py` passes 100%.
* **Done When:** Live laptop-to-phone delivery loop works end-to-end.

---

### DAY 28 — Monday, 11 Jan 2027 (Testing & Bug Fixing Day 3: Full Edge-Case Matrix Verification)

#### Member A
* **Tasks:** Verify every A-owned edge case in automated tests (`test_auth.py`, `test_donations.py`, `test_normalization.py`) and fix any failure or warning.
* **Exact Files:** `tests/test_auth.py`, `tests/test_donations.py`, `tests/test_normalization.py`
* **Step-by-step:** Run `python -m unittest -v tests/test_auth.py tests/test_donations.py tests/test_normalization.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(A): verify all auth, donor, and normalization edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Expired OTP, stale assignment cookie, donor perishable expiry, single-destination check.
* **Done When:** All A test files pass with 0 skips/failures.

#### Member B
* **Tasks:** Verify every B-owned edge case (`test_camps.py`, `test_requests.py`, `test_automation.py`) and fix any failure.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Run `python -m unittest -v tests/test_camps.py tests/test_requests.py tests/test_automation.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(B): verify all camp, request, automation, and anomaly edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Scheduler run twice, 2-day inactivity, closed camp cleanup, same-day duplicate, capacity bounds.
* **Done When:** All B test files pass with 0 skips/failures.

#### Member C
* **Tasks:** Verify every C-owned edge case (`test_priority.py`, `test_forecast.py`, `test_dashboard.py`, `test_flow.py`) and fix any failure.
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`, `tests/test_flow.py`
* **Step-by-step:** Run `python -m unittest -v tests/test_priority.py tests/test_forecast.py tests/test_dashboard.py tests/test_flow.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(C): verify all priority, forecast, dashboard, and E2E edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Tie-break, cold-start baseline fallback, empty disaster dashboard.
* **Done When:** All C test files pass with 0 skips/failures.

#### Member D
* **Tasks:** Verify every D-owned edge case (`test_allocation.py`, `test_transfers.py`, `test_qr.py`) and fix any failure.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Run `python -m unittest -v tests/test_allocation.py tests/test_transfers.py tests/test_qr.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(D): verify all allocation, transfer, and QR edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Simultaneous allocation locks, own-camp priority vs emergency override, inactive hub transfer rejection, QR double-scan.
* **Done When:** All D test files pass with 0 skips/failures.

---

### DAY 29 — Tuesday, 12 Jan 2027 (Testing & Bug Fixing Day 4: Final Bug Closure & Test Lock)

#### Member A
* **Tasks:** Final security & clean-repo pass (confirm no secrets in git, `DEV_BYPASS_LOGIN=false`, all migrations clean, `git push` working).
* **Exact Files:** `.gitignore`, `.env.example`, `config.py`
* **Step-by-step:** Run `git status` and search repo for accidental hardcoded passwords/keys.
* **Dependencies:** All PRs merged.
* **Branch & Commit:** `git commit -m "chore(A): final pre-doc security and config lock"` -> merge & push `main`.
* **Tests & Edge Cases:** Full test suite passes after final merge.
* **Done When:** **0 known bugs** across the entire codebase.

#### Member B
* **Tasks:** Final check of all officer/catalog HTML pages and test suite pass after A's final config lock.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Run full `unittest discover -s tests` after pulling `main`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push any final test/typo polish.
* **Tests & Edge Cases:** Full suite passes.
* **Done When:** Clean working tree on `main`.

#### Member C
* **Tasks:** Final check of `demo_scenario.py --reset` + full `unittest discover -s tests` + record exact final test count and QRF evaluation numbers for documentation.
* **Exact Files:** `tests/test_flow.py`, `seed/demo_scenario.py`
* **Step-by-step:** Run `python seed/demo_scenario.py --reset` and `python -m unittest discover -s tests -v`; save exact pass output.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push any final demo polish.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Final test counts & metrics verified and recorded.

#### Member D
* **Tasks:** Final check of `hubs`, `stock`, `transfers`, `allocation`, and `qr` routes after final lock; verify `localhost` fallback + HTTPS tunnel both work.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Run full test suite on `main`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push any final polish.
* **Tests & Edge Cases:** Full suite passes.
* **Done When:** Codebase locked for documentation & rehearsals (13–14 Jan).

---

### DAY 30 — Wednesday, 13 Jan 2027 (Documentation Day)

#### Member A
* **Tasks:** Update `README.md`, `docs/NORMALIZATION_NOTES.md` (with `003` multi-disaster/assignment/batch schema), and `docs/HTTPS_DEMO_SETUP.md`.
* **Exact Files:** `README.md`, `docs/NORMALIZATION_NOTES.md`, `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Ensure every file link, setup command, and placeholder disclosure (`SAW_WEIGHTS`, Sphere norms, synthetic QRF data) is 100% accurate to final code.
* **Dependencies:** Code locked on Day 29.
* **Branch & Commit:** `git commit -m "docs(A): update README, normalization report, and HTTPS demo guide"` -> merge & push `main`.
* **Tests & Edge Cases:** Re-run `python -m unittest discover -s tests` (docs commit breaks nothing).
* **Done When:** Setup instructions verified by another teammate.

#### Member B
* **Tasks:** Update [docs/DisasterRelief_Team_Guide.md](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/docs/DisasterRelief_Team_Guide.md) Change Log + API/Role tables and document Member B modules (Catalog, Camps, 6 AM Automation, Anomaly Triage, QR Scan UI) for project report/viva.
* **Exact Files:** `docs/DisasterRelief_Team_Guide.md`, `VIVA_PREP.md` (or viva notes)
* **Step-by-step:** Document exact Sphere Handbook 2018 citations used in `norms_engine.py`, 2-day inactivity rule, and non-blocking anomaly triage design.
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(B): update Team Guide contracts and Member B viva docs"` -> merge & push `main`.
* **Tests & Edge Cases:** Verify all documented routes match `/docs` OpenAPI output.
* **Done When:** B documentation matches code 100%.

#### Member C
* **Tasks:** Finalize `docs/DEMO_SCRIPT.md`, QRF Evaluation Summary (synthetic vs pilot data disclosure, MAE, pinball loss, 80% interval coverage vs baseline), and Architecture/Dashboard guide.
* **Exact Files:** `docs/DEMO_SCRIPT.md`, `docs/FORECAST_EVAL.md`
* **Step-by-step:** Verify every number in `FORECAST_EVAL.md` comes directly from running `engines/forecast_engine.py`.
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(C): finalize DEMO_SCRIPT.md and QRF evaluation report"` -> merge & push `main`.
* **Tests & Edge Cases:** Run `demo_scenario.py --reset` following `DEMO_SCRIPT.md` line-by-line.
* **Done When:** Anyone on the team can run the full demo from `DEMO_SCRIPT.md`.

#### Member D
* **Tasks:** Document Fair Priority-Weighted Allocation, Own-Camp Protection vs Admin Emergency Override, Perishable FEFO Batches, and Rule-Based Hub-to-Hub Transfers for the final report and viva.
* **Exact Files:** `docs/ALLOCATION_AND_TRANSFERS.md` (or section in `VIVA_PREP.md`)
* **Step-by-step:** Include a worked numeric example of the proportional fair split + transfer reservation lifecycle (`suggested -> approved -> dispatched -> completed`).
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(D): document fair allocation, FEFO batches, and rule-based transfers"` -> merge & push `main`.
* **Tests & Edge Cases:** Worked example numbers match `tests/test_allocation.py` 100%.
* **Done When:** D documentation complete and pushed.

---

### DAY 31 — Thursday, 14 Jan 2027 (Full Dress Rehearsal & Backup Packaging)

#### Member A
* **Tasks:** Lead **Rehearsal #1** (HTTPS phone + laptop) and **Rehearsal #2** (plain `localhost` fallback), acting as Admin + Donor; prepare offline backup copy (zip/USB of repo + DB dump `pg_dump`).
* **Exact Files:** `docs/DEMO_SCRIPT.md` (minor timing tweaks if needed)
* **Step-by-step:**
  1. Run `python seed/demo_scenario.py --reset`.
  2. Walk full 10-minute demo script twice with timer (`cloudflared` HTTPS + phone camera).
  3. Create `pg_dump` backup + verified `.env` checklist.
* **Dependencies:** All 4 members present together.
* **Branch & Commit:** Push any tiny doc timing edits to `main`.
* **Tests & Edge Cases:** Practice recovery if tunnel drops (switch to `localhost:8000` + manual QR token paste).
* **Done When:** Both Rehearsal #1 and #2 finish under time limit with zero crashes.

#### Member B
* **Tasks:** Present Officer & Automation segment in Rehearsals #1 and #2 (OTP invite accept -> daily update -> 6 AM Run Now -> anomaly explanation -> emergency -> phone `jsQR` scan -> direct camp donation confirm).
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Test real phone camera scanning on the actual demo phone and laptop screen.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Rehearse answering viva questions on Sphere norms and non-blocking anomaly triage.
* **Done When:** Smooth phone scan and officer walkthrough in both rehearsals.

#### Member C
* **Tasks:** Present Priority, QRF Forecasting, Admin Dashboard, Leaflet Map, and Demo Reset in Rehearsals #1 and #2.
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Reset demo cleanly before Rehearsal #1 and again before Rehearsal #2; explain QRF ranges (`low / median / high`) and synthetic-vs-pilot labeling clearly.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Rehearse explaining why SAW is deterministic while QRF gives uncertainty intervals.
* **Done When:** Dashboard, map, and reset run smoothly in both rehearsals.

#### Member D
* **Tasks:** Present Offices/Hubs, Perishable Stock Batches, Rule-Based Transfers, Fair Priority-Weighted Allocation, and QR Dispatch in Rehearsals #1 and #2.
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Demonstrate hub receiving surplus + perishable, suggesting & approving transfer, fair split during shortage, and printing/showing QR code for B's phone.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Rehearse explaining Rule 3 own-camp priority, Rule 4 admin emergency override, and Rule 7 rule-based vs PuLP stretch.
* **Done When:** Full hub & allocation walkthrough passes cleanly in both rehearsals.

---

### DAY 32 — Friday, 15 Jan 2027 (FINAL SUBMISSION DAY)

#### Member A
* **Tasks:** Run pre-submission final check (`git status` clean, `origin/main` synced, `python -m unittest discover -s tests` passing, `demo_scenario.py --reset` run cleanly, `cloudflared` tunnel + `localhost` fallback ready); submit repository link, database dump, and project report.
* **Exact Files:** Submission package only.
* **Step-by-step:** Verify laptop battery, hotspot backup, PostgreSQL service running, and pre-reset demo state 30 minutes before evaluation.
* **Dependencies:** Team ready.
* **Branch & Commit:** Final clean `main` already pushed on 14 Jan.
* **Tests & Edge Cases:** Final `unittest` run prints `OK`.
* **Done When:** Project submitted and live demo delivered successfully.

#### Member B
* **Tasks:** Verify phone browser logged in/ready for officer + `jsQR` demo segment and present B's contribution during evaluation.
* **Exact Files:** Submission package only.
* **Step-by-step:** Confirm phone battery, camera permissions granted for HTTPS tunnel URL, and `DEMO_SCRIPT.md` steps ready.
* **Dependencies:** A's running server + tunnel.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Backup manual QR token ready if projector/room lighting interferes with camera.
* **Done When:** Evaluation demo & viva completed.

#### Member C
* **Tasks:** Present ML Forecasting, Admin Dashboard, Leaflet Map, and run `demo_scenario.py --reset` cleanly before/after evaluation if requested.
* **Exact Files:** Submission package only.
* **Step-by-step:** Keep `FORECAST_EVAL.md` metrics and `DEMO_SCRIPT.md` open for examiner questions.
* **Dependencies:** Running server.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Evaluation demo & viva completed.

#### Member D
* **Tasks:** Present Offices, Active Hubs, Perishable Batches, Rule-Based Transfers, Fair Allocation, and QR Dispatch during evaluation.
* **Exact Files:** Submission package only.
* **Step-by-step:** Keep `hub_transfers` and `stock_movements` audit ledger views ready to prove ACID stock reservation.
* **Dependencies:** Running server.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Evaluation demo & viva completed.
