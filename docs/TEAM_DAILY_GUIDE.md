# DisasterReliefMVP — Phase 2 Team Daily Guide (10 Dec 2026 – 15 Jan 2027)

> **Project Goal:** Turn our normalized Phase 1 database into a working, disaster-scoped decision-support platform that predicts camp demand, automates 6 AM draft requisitions, opens camps using 8 factual condition questions, fairly allocates & transfers relief supplies across temporary government-office hubs at state scale, allows donors to pledge to any open camp or active hub (including surplus & perishables with safe expiry), and verifies physical deliveries via phone QR scanning over HTTPS.

---

## 0. Current Progress & Ownership Update (10 Dec 2026)

### A. Completed Work (Do NOT Re-Do)
1. **Audit Foundation & Schema `003` (Commit `77ff76e` on `main`):**
   * Non-destructive [003_multi_disaster_and_rules.sql](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/migrations/003_multi_disaster_and_rules.sql), updated [schema.sql](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/schema.sql), [deps.py](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/deps.py), [config.py](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/config.py), [allocation_engine.py](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/engines/allocation_engine.py), refactored routers, updated [load_seed.py](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/seed/load_seed.py), and 54 baseline tests are done on `main`.
2. **Member B — Day 1 COMPLETED (`b-p2-requests-extra`, Commit `fc027ec`):**
   * `POST /requests/unlisted`, `POST /admin/requests/unlisted/{id}/decide`, and `TestUnlistedItemRequests` (59 tests total passing on `b-p2-requests-extra`).
3. **Member C — Day 1 COMPLETED (`c-p2-norms-synthetic`):**
   * Cited Sphere Handbook 2018 / NDMA India per-person norms table compiled for Member B + labeled synthetic consumption dataset generator (`is_synthetic=True`).

### B. Updated Team Ownership (From Day 2 Onwards)
* **Member A (UI Lead + Auth + Donors Backend):** Owns **ALL custom HTML/Tailwind UI templates** (`28` templates: `base.html`, `error.html`, and `26` role-scoped pages — specified in [UI_ARCHITECTURE_PLAN.md](UI_ARCHITECTURE_PLAN.md)), plus `auth_router.py`, `seed_users.py`, `donors_router.py`, and `docs/HTTPS_DEMO_SETUP.md`.
* **Member B (Camps + 8-Q Assessment + 6 AM Automation + Anomaly + List Pagination):** Owns `migrations/004_scale_and_camp_assessment.sql`, 8-question factual camp-opening assessment (`engines/assessment_engine.py`), `engines/norms_engine.py`, `automation_router.py`, anomaly triage backend in `requests_router.py`, and pagination/search filters on `/camps` & `/requests`.
* **Member C (Priority Batching + QRF Forecast + Dashboard Backend + Demo Mode):** Owns `execute_values` batch inserts in `priority_router.py`, `engines/forecast_engine.py` (`quantile-forest`), `routers/dashboard_router.py` (KPIs + forecast-vs-actual + Leaflet GeoJSON), `seed/demo_scenario.py`, and E2E `tests/test_flow.py`.
* **Member D (Transfers + QR API + Fair Allocation Scale + DB Connection Pool):** Owns `engines/transfer_engine.py`, `/transfers/*` routes, `verify-qr` + QR image APIs, `ThreadedConnectionPool` in `database.py`, `stock_batches` expiry/write-off, and concurrent allocation stress tests.

### C. Timeline & Feasibility Summary
* **10 Dec – 22 Dec 2026 (13 working days):** Auth/OTP, Donors, 8-Q Camp Assessment, 6 AM Automation, QRF Forecasting, Anomaly Triage, Rule-based Transfers, QR Delivery, **Member A's Custom Phone-First UI (all 28 templates)**, and **4 State-Scale Fixes**.
* **23 Dec – 27 Dec 2026 (5 days):** **CHRISTMAS LEAVE — NO TASKS SCHEDULED.**
* **28 Dec 2026 – 8 Jan 2027 (12 working days):** Multi-disaster switching, road reachability blocks (`camp_hub_blocks`), 1-command Disaster Demo Mode (`--reset`), E2E lifecycle tests, optional PuLP stretch gate (Day 21), and **Feature Freeze on 8 Jan 2027**.
* **9 Jan – 12 Jan 2027 (4 working days):** Integration testing, load/concurrency & phone HTTPS bug fixing.
* **13 Jan – 14 Jan 2027 (2 working days):** Documentation & live laptop + phone dress rehearsals.
* **15 Jan 2027:** **Final Submission.**
* **Feasibility Verdict:** Fits comfortably **provided**: (1) B/C/D keep clean backend JSON/context contracts so A builds custom UI templates without rewriting backend SQL, (2) rule-based transfers ship first (`PuLP` stays STRETCH on Day 21), (3) offline PWA remains out of scope, and (4) OTP uses zero-cost free SMTP or in-app banner display.
* **Cut Order if Behind:** (1) PuLP LP optimization, (2) Chart.js dashboard charts (keep numeric Forecast-vs-Actual tables + Leaflet map), (3) minor animation/theme polish (keep mobile-first tabs, status badges, and emergency button).

---

## 1. UI Architecture Reference

The complete page-by-page developer specification (`28` templates: `base.html`, `error.html`, `3` Auth pages, `6` Camp Officer pages incl. the 2-tab `camp_update.html` Opening Checklist & 8 Factual Questions, `2` Hub Coordinator pages, `3` Donor pages, and `12` Admin Control Room & Catalog pages) lives in **[docs/UI_ARCHITECTURE_PLAN.md](UI_ARCHITECTURE_PLAN.md)**.

Every Member A UI task below builds against that specification (`375px` phone-first Tailwind layout, role-scoped navbar, sticky Emergency Request shortcut, unified status pills, and server-side `50/page` pagination).

---

## 2. State-Scale Engineering Fixes (Built for 1,000s of Operations)

Every member fixes their module's scaling bottleneck inside Phase 2:
1. **Default Open View + Server-Side Pagination (`per_page=50`) + Search/District Filters (Member B & D, Days 5–6):**
   * `GET /camps` defaults HTML rendering to `status=open` (with tabs for `Closed` & paginated `All 6,377`) while keeping `?format=json` clean for automated tests.
   * `GET /requests`, `GET /priority/latest`, `GET /allocation`, and `GET /transfers` paginate cleanly (`page`, `per_page=50`).
2. **Batch SQL Operations Removing `O(N)` Loop Inserts (Member C & D, Days 4–6):**
   * `priority_router.py` uses `psycopg2.extras.execute_values` for inserting `priority_scores` in **1 SQL query** instead of 1,000+ loop queries.
   * `allocation_engine.py` pre-loads request items and batches audit updates cleanly.
3. **Database Connection Pooling & Scale Indexes (Member B & D, Days 2 & 5):**
   * `database.py` adds `psycopg2.pool.ThreadedConnectionPool` (wrapping `get_conn()` cleanly via pooled wrapper/close so routers don't need breaking rewrites).
   * `migrations/004_scale_and_camp_assessment.sql` adds composite indexes on `unlisted_item_requests(disaster_id, status)`, `donations(disaster_id, status)`, `allocations(run_id, camp_id)`, and `hub_transfers(disaster_id, status)`.
4. **Open-Only Default Leaflet Map & Indexed KPIs (Member C, Day 5):**
   * `admin_dashboard.html` plots only open `disaster_camps` + active `disaster_hubs` by default (standby shelters loaded on demand).

---

## 3. Shared Daily Git & Testing Rules

* **Git TLS on Windows:** If `git pull` or `git push` gives `schannel: SEC_E_UNTRUSTED_ROOT`, run with `-c http.sslBackend=openssl`.
* **Branch Rule:** Never code directly on `main`. Pull `main` every morning, work on your assigned task branch, run tests, and merge only when green.
* **Database Rule:** **NEVER** run `schema.sql` or `reset_db.py` on a database with the 6,377 Kerala camps. Always use `python migrations/run_migration.py`.
* **Test Command (before every commit):** `python -m unittest discover -s tests`

---

## 4. Working Days Schedule (10 Dec 2026 – 15 Jan 2027)

---

### DAY 1 — Thursday, 10 Dec 2026 (Audit Baseline + Day 1 Status)

* **Member B — COMPLETED (`b-p2-requests-extra`, Commit `fc027ec`):** Built `POST /requests/unlisted`, `POST /admin/requests/unlisted/{id}/decide` (`FOR UPDATE`, `409` on double-decide, `404` unknown ID, `403` non-admin), and `TestUnlistedItemRequests` (`59` tests passing). Ready to merge PR into `main` on Day 2.
* **Member C — COMPLETED (`c-p2-norms-synthetic`):** Compiled cited Sphere Handbook 2018 / NDMA India per-person norms table for consumables and created labeled synthetic demand generator (`is_synthetic=True`) for QRF training.

#### Member A — `a-p2-auth-otp`
* **Tasks:** Pull `main` (`77ff76e`), create `seed/seed_users.py` (`bcrypt` password hashes), and build admin `/admin/disasters` create/activate + temporary assignment endpoints (`/admin/camp-hub-assign`, `/admin/assign-officer`, `/admin/assign-hub-coordinator`).
* **Exact Files:** `seed/seed_users.py`, `routers/auth_router.py`, `main.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> `python migrations/run_migration.py` -> `git checkout -b a-p2-auth-otp`.
  2. Build `seed/seed_users.py` creating `admin1`, `officer1`, `hub1`, `donor1` with real `bcrypt` hashes and seeding active temporary assignments (`disaster_id = 1`).
  3. Build `/admin/disasters` create/activate routes and assignment rotation routes (setting `assigned_to = now()` on old active row before inserting new one inside one transaction).
* **Dependencies:** Schema `003` already on `main`.
* **Branch & Commit:** `git commit -m "A: add seed_users bcrypt hashes, disaster management, and temporary assignment endpoints"`
* **Tests & Edge Cases:** Rotating officer preserves history cleanly; `uq_disasters_single_active` prevents two active disasters.
* **Done When:** Disasters & temporary assignments work via API.

#### Member D — `d-p2-transfers`
* **Tasks:** Pull `main` (`77ff76e`), verify `stock_batches` FEFO on live DB, and build `engines/transfer_engine.py` rule-based transfer state machine (Rules 3, 6, 7).
* **Exact Files:** `engines/transfer_engine.py`, `tests/test_transfers.py`
* **Step-by-step:**
  1. `git -c http.sslBackend=openssl pull origin main` -> `python migrations/run_migration.py` -> `git checkout -b d-p2-transfers`.
  2. Implement `suggest_transfers(conn, disaster_id)` computing each active hub's surplus strictly above assigned camps' open needs and matching nearest deficit active hubs (`hub_req`) in the same disaster -> `'suggested'`.
  3. Implement transactional `approve_transfer` (`FOR UPDATE` stock lock -> `transfer_reserve`), `dispatch_transfer` (`dispatched`), `confirm_transfer` (`completed` + `transfer_in`), `cancel_transfer` (`transfer_cancel_refund`).
* **Dependencies:** Uses `hub_transfers` & `stock_movements` constraints from `003`.
* **Branch & Commit:** `git commit -m "D: implement rule-based hub transfer engine with stock reservation"`
* **Tests & Edge Cases:** Inactive/cross-disaster transfer rejected; cancelling approved transfer restores source stock.
* **Done When:** `tests/test_transfers.py` unit tests pass 100%.

---

### DAY 2 — Friday, 11 Dec 2026 (Auth/OTP Endpoints, 8-Q Camp Assessment & Scale Migration `004`, QRF Forecast & Transfer Routes)

#### Member A — `a-p2-auth-otp`
* **Tasks:** Build `routers/auth_router.py`: `/auth/login`, `/auth/logout`, `/auth/me`, `/admin/users/invite` + OTP, `/auth/accept-invite`, `/auth/register-donor` + OTP, `/auth/verify-otp`, and `tests/test_auth.py` (keep `DEV_BYPASS_LOGIN` `"true"` default until Day 3 smoke test).
* **Exact Files:** `routers/auth_router.py`, `tests/test_auth.py`
* **Step-by-step:**
  1. Generate 6-digit OTP via `secrets.randbelow(900000) + 100000`; store hash in `otp_tokens` (15-min expiry, max 5 attempts).
  2. Deliver via free `smtplib` when `SMTP_HOST` set, or store/display OTP cleanly in invite confirmation / verification response when unset.
  3. `POST /auth/login` sets `HttpOnly`, `SameSite=Lax` cookie (`make_session_payload(user)` -> `{user_id, username, role}` only).
  4. Write `tests/test_auth.py` testing wrong password, expired OTP, >5 attempt lockout, donor OTP, officer invite OTP, inactive user `401`, and RBAC `403`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: implement auth_router bcrypt login, OTP invites, donor OTP, and test_auth"`
* **Tests & Edge Cases:** Wrong OTP >5 times locked; ended assignment yields `camp_id=None`.
* **Done When:** `test_auth.py` passes with `DEV_BYPASS_LOGIN=False`.

#### Member B — `b-p2-camp-assessment`
* **Tasks:** Merge `b-p2-requests-extra` (`fc027ec`) -> `main`; create `migrations/004_scale_and_camp_assessment.sql` + `engines/assessment_engine.py` (**Camp Opening Checklist & 8 Factual Condition Questions** auto-calculating `damage_level` & `access_difficulty` + admin override + state-scale indexes).
* **Exact Files:** `migrations/004_scale_and_camp_assessment.sql`, `schema.sql`, `engines/assessment_engine.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. Merge `b-p2-requests-extra` into `main`; checkout `b-p2-camp-assessment`.
  2. Add non-destructive `004`: add `opening_checklist_json JSONB`, `damage_assessment_json JSONB`, `damage_override BOOLEAN DEFAULT FALSE` to `disaster_camps`, plus state-scale indexes on `unlisted_item_requests(disaster_id, status)`, `donations(disaster_id, status)`, `allocations(run_id, camp_id)`, `hub_transfers(disaster_id, status)`. Mirror in `schema.sql`.
  3. Build `engines/assessment_engine.py` computing Part A (human impact 0–8) + Part B (infrastructure & access 0–8) -> deterministic Minor (`0–5`), Moderate (`6–11`), Severe (`12–16`) tier mapped to `damage_level` (`1–5`) & `access_difficulty` (`1–5`), writing both answers and computed scores inside `disaster_camps` & `camp_daily_updates`.
* **Dependencies:** Run `python migrations/run_migration.py` twice cleanly; unblocks Day 3 `camps_router.py` wiring.
* **Branch & Commit:** `git commit -m "B: add migration 004 scale indexes and 8-question camp assessment engine"` -> merge to `main`.
* **Tests & Edge Cases:** Sum = 0 -> Minor; Sum = 16 -> Severe; admin override preserves manual score when `damage_override = TRUE`.
* **Done When:** `004` runs idempotently keeping 6,377 camps intact and `test_camps.py` passes.

#### Member C — `c-p2-qrf-forecast`
* **Tasks:** Implement `engines/forecast_engine.py` using `quantile-forest` (`RandomForestQuantileRegressor`, `q=[0.1, 0.5, 0.9]`) returning `{low, median, high, source}`, plus `< 3` updates Sphere baseline fallback + MAE / Pinball Loss / 80% Interval Coverage (`tests/test_forecast.py`).
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Pull `main` (`c-p2-norms-synthetic` merged), checkout `c-p2-qrf-forecast`.
  2. Train QRF on features (`occupancy`, `vulnerable_share`, `damage_level`, `access_difficulty`, `item_group`, `day_index`) from Day 1 synthetic + pilot data.
  3. Evaluate QRF vs baseline across synthetic holdouts and write unit assertions (`low <= median <= high`, 0 occupancy -> 0, cold-start -> `baseline_fallback`).
* **Dependencies:** Uses Day 1 synthetic generator.
* **Branch & Commit:** `git commit -m "C: implement QRF quantile forecast engine and evaluation tests"`
* **Tests & Edge Cases:** Zero occupancy never fails or divides by zero; unknown camp falls back cleanly.
* **Done When:** `tests/test_forecast.py` passes 100%.

#### Member D — `d-p2-transfers`
* **Tasks:** Add `/transfers`, `POST /transfers/suggest`, `/{id}/approve`, `/{id}/dispatch`, `/{id}/confirm`, `/{id}/cancel` endpoints + full `tests/test_transfers.py`.
* **Exact Files:** `routers/hubs_router.py` (or `routers/transfers_router.py`), `tests/test_transfers.py`
* **Step-by-step:**
  1. Guard routes strictly (`admin` suggests/approves/cancels; `source hub_coordinator` dispatches; `dest hub_coordinator` confirms).
  2. Write `tests/test_transfers.py` testing concurrent locks, wrong-hub `403`, cross-disaster `400`, double-confirm `400`/`409`, and stock refund on cancel.
* **Dependencies:** Uses Day 1 `transfer_engine.py`.
* **Branch & Commit:** `git commit -m "D: add rule-based transfer routes and test_transfers suite"`
* **Tests & Edge Cases:** Wrong coordinator attempting confirm/dispatch receives `403`.
* **Done When:** `tests/test_transfers.py` passes 100%.

---

### DAY 3 — Saturday, 12 Dec 2026 (Flip Real Login ON, Donors Backend, 8-Q Camp Route & Norms Engine, Forecast API & Transfer Merge)

#### Member A — `a-p2-donors-backend`
* **Tasks:** Flip `DEV_BYPASS_LOGIN` default to `"false"` in `config.py` + add HTML `401` -> `/login?next=<path>&expired=1` handling, merge `a-p2-auth-otp` -> `main`; build `routers/donors_router.py` backend (`GET /donor/requirements` + `POST /donations` + `expire_stale_pledges()` + `GET /donor/history` + `/admin/donations`); update `requirements.txt` & mount all routers in `main.py`.
* **Exact Files:** `config.py`, `deps.py`, `routers/donors_router.py`, `main.py`, `requirements.txt`
* **Step-by-step:**
  1. Merge `a-p2-auth-otp` -> `main`, create `a-p2-donors-backend`.
  2. Build `expire_stale_pledges(cur, disaster_id)` and call it before rendering `/donor/requirements`.
  3. `POST /donations` accepts `destination_type='camp'` OR `'hub'` (allowing surplus items at active hubs) and requires `expiry_date >= CURRENT_DATE + SAFE_PERISHABLE_MIN_DAYS` for `perishable IN ('Yes','Semi')`.
  4. Add free packages (`quantile-forest`, `scikit-learn`, `apscheduler`, `qrcode`/`segno`, `passlib`/`bcrypt`) to `requirements.txt`.
* **Dependencies:** Merges `004`-safe `main` so B, C, D get real auth & router mounts.
* **Branch & Commit:** `git commit -m "A: enable real login, build donors_router backend, and update main/requirements"` -> merge to `main`.
* **Tests & Edge Cases:** Campaign donation cannot target closed camp unless active hub surplus; near-expiry perishable rejected.
* **Done When:** Donors backend returns valid JSON/context and all auth tests pass with `DEV_BYPASS_LOGIN=false`.

#### Member B — `b-p2-camp-assessment`
* **Tasks:** Wire `POST /camps/{id}/setup` & `POST /camps/{id}/update` in `camps_router.py` to accept the 8 factual assessment questions + opening checklist (calling `assessment_engine.py`), and build `engines/norms_engine.py` (Sphere Handbook 2018 consumables only, idempotent drafts) + `tests/test_automation.py`.
* **Exact Files:** `routers/camps_router.py`, `engines/norms_engine.py`, `tests/test_camps.py`, `tests/test_automation.py`
* **Step-by-step:**
  1. In `_validate_and_save_camp_update`, support Part A + Part B 8 factual answers when submitted, auto-computing `damage_level` & `access_difficulty` (while letting admins override if `damage_override=True`), storing `opening_checklist_json` & `damage_assessment_json`.
  2. Implement `compute_daily_draft_items(camp_snapshot, catalog_items)` in `norms_engine.py` excluding durable/reusable items (`item_type != 'Consumable'`).
* **Dependencies:** Uses `004` columns from Day 2 + Sphere norms table from C.
* **Branch & Commit:** `git commit -m "B: wire 8-question assessment into camps_router and build norms_engine.py"` -> merge to `main`.
* **Tests & Edge Cases:** Officers cannot set `damage_override`; reusable items excluded from auto-drafts.
* **Done When:** `test_camps.py` and `test_automation.py` unit tests pass.

#### Member C — `c-p2-qrf-forecast`
* **Tasks:** Expose `/forecast/camp/{camp_id}` JSON endpoint + `forecast_camp_item(conn, disaster_id, camp_id, item_id)` helper + `load_training_data(conn)` synthetic/pilot blending -> merge to `main`.
* **Exact Files:** `routers/priority_router.py` (or `routers/forecast_router.py`), `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Blend labeled synthetic + real pilot updates cleanly; ensure `is_synthetic` metadata returned.
  2. Merge `c-p2-qrf-forecast` -> `main`.
* **Dependencies:** Unlocks B's anomaly triage check on Day 5.
* **Branch & Commit:** `git commit -m "C: expose forecast_camp_item API and pilot+synthetic blending"` -> merge to `main`.
* **Tests & Edge Cases:** Works cleanly when 0 real updates exist.
* **Done When:** Endpoint returns valid `[low, median, high]` JSON and `test_forecast.py` passes on `main`.

#### Member D — `d-p2-transfers`
* **Tasks:** Verify live PostgreSQL `run_allocation()` + `stock_batches` + `hub_transfers` under `DEV_BYPASS_LOGIN=false` -> merge `d-p2-transfers` -> `main`.
* **Exact Files:** `tests/test_transfers.py`, `tests/test_allocation.py`
* **Step-by-step:** Pull `main` (`auth_router` + `seed_users`), run full transfer + allocation cycle cleanly, merge to `main`.
* **Dependencies:** Uses A's real login & D's Day 2 routes.
* **Branch & Commit:** `git commit -m "D: verify live DB transfers with allocation under real auth and merge"` -> merge to `main`.
* **Tests & Edge Cases:** Reserved transfer stock excluded from allocation.
* **Done When:** `test_transfers.py` and `test_allocation.py` pass 100% on `main`.

---

### DAY 4 — Sunday, 13 Dec 2026 (Custom UI Shell & Auth Pages, 6 AM Scheduler, Priority Batch Scale & QR Backend)

#### Member A — `a-p2-ui-shell`
* **Tasks:** Design and build unified phone-first Tailwind CDN `templates/base.html` (role-based navbar, mobile drawer, disaster badge, status badges in `static/style.css`, sticky Emergency button), `templates/error.html` (`403`/`404`), and **Auth UI** (`login.html`, `accept_invite.html`, `register_donor.html`).
* **Exact Files:** `templates/base.html`, `static/style.css`, `templates/error.html`, `templates/login.html`, `templates/accept_invite.html`, `templates/register_donor.html`, `main.py`
* **Step-by-step:**
  1. Pull `main`, checkout `a-p2-ui-shell`.
  2. Build `base.html`, `style.css` status badges, and `error.html` + HTML `403`/`404` handlers in `main.py`.
  3. Build Auth templates following `docs/UI_ARCHITECTURE_PLAN.md` (`login`, `accept_invite` with OTP resend cooldown, `register_donor` 2-step OTP).
  4. Merge `a-p2-ui-shell` -> `main` immediately so `base.html` is live!
* **Dependencies:** Unblocks rest of Member A's UI pages on Days 5–9.
* **Branch & Commit:** `git commit -m "A: build phone-first base.html shell, error page, and Auth UI templates"` -> merge to `main`.
* **Tests & Edge Cases:** All 4 role menus have zero horizontal scroll at `375px` width.
* **Done When:** Users log in, accept OTP invites, and register as donors through clean custom mobile UI.

#### Member B — `b-p2-automation`
* **Tasks:** Build `routers/automation_router.py`: APScheduler 6 AM daily cron + `POST /automation/run-now` + 2-day inactivity carry-forward (`inactive_flagged = TRUE`) + `POST /requests/{id}/confirm-draft` + negative RBAC tests (`tests/test_automation.py`, `tests/test_requests.py`).
* **Exact Files:** `routers/automation_router.py`, `routers/requests_router.py`, `tests/test_automation.py`, `tests/test_requests.py`
* **Step-by-step:**
  1. `run_daily_draft_job`: transactional draft insert per open camp (`occupancy > 0`), carry forward yesterday's unconfirmed draft (`auto_generated = TRUE`), flag `inactive_flagged = TRUE` after `>= 2` days (`INACTIVITY_THRESHOLD_DAYS`).
  2. Add APScheduler singleton startup guard cleanly so `uvicorn --reload` never schedules duplicate jobs.
  3. Add negative RBAC `TestClient` tests confirming `camp_officer` receives `403` on `/automation/run-now`, `/admin/requests/{id}/approve-override`, and `/admin/requests/approve-item/{id}`.
* **Dependencies:** Uses `norms_engine.py`.
* **Branch & Commit:** `git commit -m "B: add 6 AM scheduler router, inactivity carry-forward, and RBAC tests"` -> merge to `main`.
* **Tests & Edge Cases:** Running job twice creates 0 duplicates; failure mid-camp rolls back cleanly.
* **Done When:** `tests/test_automation.py` passes 100%.

#### Member C — `c-p2-priority-scale`
* **Tasks:** Upgrade `priority_router.py` to use **batch `psycopg2.extras.execute_values` inserts** for `priority_scores` (fixing N+1 round-trip bottleneck for 1,000+ open camps!), add district filter + pagination (`page`, `per_page=50`) on `/priority/latest`, and include `damage_override` / assessment tier in context.
* **Exact Files:** `routers/priority_router.py`, `tests/test_priority.py`
* **Step-by-step:**
  1. Replace `for item in ranked: cur.execute(...)` with single `execute_values` batch insert.
  2. Add optional `district` & `page`/`per_page` filters on `GET /priority/latest` cleanly (keeping JSON response structured cleanly).
* **Dependencies:** Uses `004` columns from B.
* **Branch & Commit:** `git commit -m "C: batch priority_scores inserts with execute_values and add pagination/district filter"` -> merge to `main`.
* **Tests & Edge Cases:** Simulate 1,000 camps ranking + verify pagination page bounds cleanly.
* **Done When:** `test_priority.py` passes and bulk insert benchmark executes in `< 100ms`.

#### Member D — `d-p2-qr-backend`
* **Tasks:** Add dispatch HMAC `qr_token` generation (`itsdangerous` `{allocation_id, camp_id, disaster_id}`), `GET /allocation/{id}/qr.png`, and `POST /allocation/verify-qr` + `POST /allocation/{id}/deliver` (`FOR UPDATE` row locks) + `tests/test_qr.py`.
* **Exact Files:** `routers/allocation_router.py`, `tests/test_qr.py`
* **Step-by-step:**
  1. Generate and store `qr_token` on dispatch; add QR image endpoint restricted to `admin` and owning `hub_coordinator`.
  2. Implement `/verify-qr`: verify HMAC signature, verify owning `camp_officer` (or `admin`, rejecting wrong camp `403`), lock allocation `FOR UPDATE`, reject `'delivered'` (`409`)/`'cancelled'`/`'planned'` (`400`), flip `'dispatched'` -> `'delivered'`.
* **Dependencies:** Uses `qrcode`/`segno` in `requirements.txt`.
* **Branch & Commit:** `git commit -m "D: implement signed QR generation, QR image endpoint, and verify-qr API"` -> merge to `main`.
* **Tests & Edge Cases:** All 6 QR edge cases (valid, double-scan, wrong camp, cancelled, planned, tampered) pass.
* **Done When:** `tests/test_qr.py` passes 100% on `main`.

---

### DAY 5 — Monday, 14 Dec 2026 (Donor/Admin UI Pages, Anomaly Triage & Camp Pagination, Dashboard Backend & DB Connection Pool)

#### Member A — `a-p2-ui-donors-admin`
* **Tasks:** Build **Donor UI** (`donor_requirements.html` ranked camps + hub surplus tabs + filters, `donor_form.html` single destination toggle + dynamic perishable expiry, `donor_history.html` countdown tabs) and **Admin Control UI** (`admin_disasters.html`, `admin_users.html`, `admin_donations.html`) + `tests/test_donations.py`.
* **Exact Files:** `templates/donor_requirements.html`, `templates/donor_form.html`, `templates/donor_history.html`, `templates/admin_disasters.html`, `templates/admin_users.html`, `templates/admin_donations.html`, `tests/test_donations.py`
* **Step-by-step:** Follow `docs/UI_ARCHITECTURE_PLAN.md` cleanly; write `test_donations.py` (camp vs hub, surplus, expiry, perishable min days, single-destination `CHECK`); merge to `main`.
* **Dependencies:** Uses `base.html`, `donors_router.py`, `auth_router.py`.
* **Branch & Commit:** `git commit -m "A: build Donor and Admin Disaster/User/Donation UI templates + test_donations"` -> merge to `main`.
* **Tests & Edge Cases:** Expired pledge releases unmet need; near-expiry perishable rejected cleanly.
* **Done When:** Donor & Admin User/Disaster pages work end-to-end and `test_donations.py` passes.

#### Member B — `b-p2-anomaly-scale`
* **Tasks:** Add **Anomaly-Aware Triage** check to `requests_router.py` (calling C's `forecast_camp_item()` `[low, high]`, prompting calmly when outside range without blocking, saving `is_anomaly=TRUE` + `anomaly_reason`), AND add **State-Scale Open-Default + Pagination (`page=1, per_page=50`) + District/Search Filter** on `GET /camps` & `GET /requests`!
* **Exact Files:** `routers/requests_router.py`, `routers/camps_router.py`, `tests/test_requests.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. In `GET /camps`: default HTML list view to `status=open` (`?status=all` / `?page=1&per_page=50` + district & search filters, passing `total_count`, `total_pages`, `page` to template!), while preserving `?format=json` full behavior cleanly for `test_normalization.py`.
  2. Add `page`/`per_page=50` pagination to `GET /requests`.
  3. Add non-blocking anomaly triage prompt & save logic in `_validate_and_save_request` / `create_request`.
* **Dependencies:** Calls C's `forecast_camp_item()`.
* **Branch & Commit:** `git commit -m "B: add non-blocking anomaly triage and paginated/filtered camp & request queries"` -> merge to `main`.
* **Tests & Edge Cases:** Request outside `[low, high]` without reason returns prompt; with reason saves cleanly with `is_anomaly=TRUE`.
* **Done When:** `test_camps.py` & `test_requests.py` pass with pagination & anomaly tests.

#### Member C — `c-p2-dashboard-backend`
* **Tasks:** Build `routers/dashboard_router.py` (`GET /dashboard`, `/dashboard?format=json`) with disaster KPIs, `get_forecast_vs_actual()`, triage summary (`anomalies`, `inactive >= 2 days`, `unlisted`), and GeoJSON coordinates (open camps + active hubs default, optional standby toggle) + `tests/test_dashboard.py`.
* **Exact Files:** `routers/dashboard_router.py`, `engines/forecast_engine.py`, `tests/test_dashboard.py`
* **Step-by-step:** Guard `/dashboard` with `require_role("admin")`; keep map query restricted to open `disaster_camps` unless `include_standby=true` so browser stays fast across 6,377 camps.
* **Dependencies:** Unlocks A's Day 9 `admin_dashboard.html`.
* **Branch & Commit:** `git commit -m "C: build dashboard_router KPIs, forecast_vs_actual, and open-camp GeoJSON API"` -> merge to `main`.
* **Tests & Edge Cases:** Empty disaster returns zero KPIs without errors.
* **Done When:** `/dashboard?format=json` and `tests/test_dashboard.py` pass.

#### Member D — `d-p2-scale-pool`
* **Tasks:** Upgrade `database.py` with **`psycopg2.pool.ThreadedConnectionPool`** (keeping `get_conn()` returning a pooled connection whose `.close()` returns to pool cleanly!), add **pagination (`per_page=50`)** on `GET /allocation` & `GET /transfers`, and add `POST /stock/batches/{batch_id}/writeoff` for expired perishables in `stock_router.py`.
* **Exact Files:** `database.py`, `routers/allocation_router.py`, `routers/hubs_router.py`, `routers/stock_router.py`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Wrap pooled psycopg2 connections transparently in `database.py` (with graceful direct fallback if pool unavailable in scripts).
  2. Add expired-batch write-off updating `stock_batches.qty_remaining = 0`, decrementing `stock.qty_available`, and logging `stock_movements`.
* **Dependencies:** Improves multi-user concurrency across all routers cleanly.
* **Branch & Commit:** `git commit -m "D: add psycopg2 ThreadedConnectionPool, paginated lists, and expired batch write-off"` -> merge to `main`.
* **Tests & Edge Cases:** Pooled `.close()` does not leak connections across 50+ rapid requests.
* **Done When:** All 59+ tests pass cleanly on the pooled `database.py`.

---

### DAY 6 — Tuesday, 15 Dec 2026 (Custom Camp/8-Q/Catalog UI, Batch Allocation Optimization & Scale Tests)

#### Member A — `a-p2-ui-camps-items`
* **Tasks:** Build **Camp Directory (`camp_list.html` — Open/Closed/All 6,377 tabs + district filter + pagination), Camp Master Form (`camp_form.html`), Camp Daily Update & 8-Question Opening Assessment (`camp_update.html` — 2 clean tabs with live 0–16 tier calculator & hub-route block toggle), and Catalog (`items.html`)** following `docs/UI_ARCHITECTURE_PLAN.md`.
* **Exact Files:** `templates/camp_list.html`, `templates/camp_form.html`, `templates/camp_update.html`, `templates/items.html`
* **Step-by-step:** Pull `main` (`b-p2-camp-assessment` + pagination), implement all 4 templates extending `base.html`, test responsive forms on `375px` & `1280px` -> merge to `main`.
* **Dependencies:** Uses B's 8-Q backend & pagination context.
* **Branch & Commit:** `git commit -m "A: build custom mobile-first camp_list, camp_form, 8-Q camp_update, and items templates"` -> merge to `main`.
* **Tests & Edge Cases:** Live 8-Q JS score preview matches B's backend `assessment_engine.py` tier boundaries (`0–5` Minor, `6–11` Moderate, `12–16` Severe) 100%.
* **Done When:** Officer completes 8-Q camp opening & admin browses paginated camps smoothly on mobile & desktop.

#### Member B — `b-p2-edge-tests`
* **Tasks:** Add unit tests covering 8-Q scoring rules, admin tier override, `GET /camps` pagination & district filtering, non-blocking anomaly triage, and `camp_hub_blocks` reachability flagging in `camps_router.py` (`POST /camps/{id}/block-hub`, `/unblock-hub`).
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`, `tests/test_requests.py`
* **Step-by-step:** Add route to toggle Flood Road Block (`camp_hub_blocks`) for `(disaster_id, camp_id, hub_id)` and test `test_camps.py` + `test_requests.py`.
* **Dependencies:** Prepares road-block API ahead of break.
* **Branch & Commit:** `git commit -m "B: add road-block toggle API and 8-Q/pagination/anomaly tests"` -> merge to `main`.
* **Tests & Edge Cases:** Marking Hub 1 unreachable from Camp 1 never blocks Hub 1 from serving Camp 2.
* **Done When:** All B suites pass 100%.

#### Member C — `c-p2-eval-bench`
* **Tasks:** Add batch-scale priority timing test (1,000 open camps) + record verified QRF MAE / Pinball Loss / 80% coverage numbers into `docs/FORECAST_EVAL.md`.
* **Exact Files:** `docs/FORECAST_EVAL.md`, `tests/test_priority.py`, `tests/test_forecast.py`
* **Step-by-step:** Run benchmark & evaluation scripts; save observed figures only.
* **Dependencies:** Uses Day 4 `execute_values` upgrade.
* **Branch & Commit:** `git commit -m "C: benchmark 1000-camp batch priority and save FORECAST_EVAL metrics"` -> merge to `main`.
* **Tests & Edge Cases:** Zero division-by-zero across zero-occupancy edge cases.
* **Done When:** All C suites pass 100%.

#### Member D — `d-p2-alloc-concurrency`
* **Tasks:** Add multi-threaded concurrent `run_allocation()` lock stress test & full `stock_movements` parity check in `tests/test_allocation.py`; skip blocked pairs (`camp_hub_blocks`) in `transfer_engine.py` where applicable.
* **Exact Files:** `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:** Launch 2 concurrent threads running `run_allocation()` on scarce stock; assert zero negative stock, zero oversell, zero unhandled `500`s.
* **Dependencies:** Uses Day 5 connection pool.
* **Branch & Commit:** `git commit -m "D: add concurrent run_allocation lock stress test"` -> merge to `main`.
* **Tests & Edge Cases:** Simultaneous allocation requests serialize safely via `FOR UPDATE`.
* **Done When:** All D suites pass 100%.

---

### DAY 7 — Wednesday, 16 Dec 2026 (Custom Request/Approval UI + Live Form Contract Verification)

#### Member A — `a-p2-ui-requests`
* **Tasks:** Build **Requests, Unlisted Tab, Camp Supplies & Admin Approvals UI** (`request_form.html`, `request_list.html`, `request_detail.html`, `camp_allocations.html`, `admin_approvals.html`) matching `docs/UI_ARCHITECTURE_PLAN.md`.
* **Exact Files:** `templates/request_form.html`, `templates/request_list.html`, `templates/request_detail.html`, `templates/camp_allocations.html`, `templates/admin_approvals.html`
* **Step-by-step:**
  1. Pull `main`, extend `base.html` across all 5 templates.
  2. Wire `request_form.html` Tab 1 (Catalog + QRF Anomaly non-blocking modal) & Tab 2 (Unlisted `POST /requests/unlisted`).
  3. Wire `request_list.html` filter tabs + `"Confirm Draft"`, `camp_allocations.html` direct donor confirm button, and `admin_approvals.html` 3 tabs -> merge to `main`.
* **Dependencies:** Uses B's Day 4–6 backend routes.
* **Branch & Commit:** `git commit -m "A: build custom Request, Unlisted, Camp Supplies, and Admin Approvals UI"` -> merge to `main`.
* **Tests & Edge Cases:** Direct camp pledge confirm & anomaly prompt work smoothly on phone width (`375px`).
* **Done When:** Every request & approval UI workflow runs without dead forms on `main`.

#### Member B — `b-p2-form-verify`
* **Tasks:** Test every A-built Camp/Request/Automation/Approval form live with `DEV_BYPASS_LOGIN=false`; fix any HTML field-name or redirect mismatches in B routers.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`
* **Step-by-step:** Click through 8-Q opening assessment, daily update, 6 AM Run Now, confirm draft, anomaly submission, unlisted item, and camp direct donation receipt.
* **Dependencies:** Pairs directly with A's Day 6–7 templates.
* **Branch & Commit:** `git commit -m "B: align router form redirects and edge responses with custom UI"` -> merge to `main`.
* **Tests & Edge Cases:** All B tests pass cleanly.
* **Done When:** Zero form/backend mismatches across B's routes.

#### Member C — `c-p2-dashboard-prep-ui`
* **Tasks:** Verify `/priority/latest`, `/dashboard?format=json`, and GeoJSON coordinate payloads handle empty states & district filters cleanly for A's upcoming Day 8–9 Admin templates.
* **Exact Files:** `routers/priority_router.py`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Add any missing template context keys (`weights`, `district`, `triage_alerts`, `map_geojson`) cleanly so A needs zero SQL changes when building `admin_priority.html` & `admin_dashboard.html`.
* **Dependencies:** Supports A's Day 8–9 UI sprint.
* **Branch & Commit:** `git commit -m "C: finalize template context payloads for admin_priority and admin_dashboard"` -> merge to `main`.
* **Tests & Edge Cases:** `test_priority.py` & `test_dashboard.py` pass 100%.
* **Done When:** C router context contracts ready for A.

#### Member D — `d-p2-hub-verify`
* **Tasks:** Verify all D backend endpoints (`offices`, `hubs`, `stock`, `transfers`, `allocation`, `qr.png`, `verify-qr`) return clean context dictionaries for A's Day 8 Hub/Transfer/Allocation UI templates.
* **Exact Files:** `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`
* **Step-by-step:** Verify `hub_dashboard` context keys (`hub_requirements`, `expiring_batches`, `incoming_donations`, `planned_allocations`, `recent_movements`) & paginated `/transfers` / `/allocation` context keys.
* **Dependencies:** Supports A's Day 8 UI sprint.
* **Branch & Commit:** `git commit -m "D: finalize template context payloads for hub_dashboard, transfers, and allocation"` -> merge to `main`.
* **Tests & Edge Cases:** All D suites pass cleanly.
* **Done When:** D router context contracts ready for A.

---

### DAY 8 — Thursday, 17 Dec 2026 (Custom Hub, Transfer, Priority & Allocation UI + Cross-Module Integration)

#### Member A — `a-p2-ui-hubs`
* **Tasks:** Build **Offices, Active Hubs, Hub Cockpit (5 Tabs + QR Slip Modal), Transfers Pipeline (4-Step), Priority Ranking, and Allocation Results UI** (`office_list.html`, `hub_list.html`, `hub_dashboard.html`, `hub_transfers.html`, `admin_priority.html`, `allocation_results.html`).
* **Exact Files:** `templates/office_list.html`, `templates/hub_list.html`, `templates/hub_dashboard.html`, `templates/hub_transfers.html`, `templates/admin_priority.html`, `templates/allocation_results.html`
* **Step-by-step:** Pull `main`, build all 6 templates extending `base.html` per `docs/UI_ARCHITECTURE_PLAN.md` -> merge `a-p2-ui-hubs` -> `main`.
* **Dependencies:** Uses C & D Day 7 context contracts.
* **Branch & Commit:** `git commit -m "A: build custom Hub Cockpit, Transfers, Offices, Priority, and Allocation UI"` -> merge to `main`.
* **Tests & Edge Cases:** Role-scoped transfer buttons match API permissions (`403` never exposed accidentally).
* **Done When:** Hub coordinators & admins run full stock/transfer/allocation flows cleanly in the UI.

#### Member B — `b-p2-audit-check`
* **Tasks:** Verify combined edge case (`requires_approval` + `is_anomaly`, camp close cancelling pending direct pledges + refunding planned allocations, 2-day inactivity carry-forward) end-to-end.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Run all B tests after pulling latest `main`.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "B: expand combined camp-close and approval+anomaly tests"` -> merge to `main`.
* **Tests & Edge Cases:** All B suites green 100%.
* **Done When:** Zero failing B edge cases.

#### Member C — `c-p2-eval-check`
* **Tasks:** Verify deterministic `random_state=42` in QRF forecasting and confirm A's `admin_priority.html` displays district filters, pagination, and team-assumption / sourced norms & weights disclosure clearly (the team is not consulting DDMA).
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:** Add repeat-prediction invariance test and click-verify `admin_priority.html`.
* **Dependencies:** Pairs with A on `admin_priority.html`.
* **Branch & Commit:** `git commit -m "C: verify deterministic QRF intervals and admin_priority UI integration"` -> merge to `main`.
* **Tests & Edge Cases:** Same input yields identical `[low, median, high]` twice.
* **Done When:** `test_forecast.py` & `test_priority.py` pass 100%.

#### Member D — `d-p2-qr-slip-test`
* **Tasks:** Test printable QR modal in `hub_dashboard.html` (`GET /allocation/{id}/qr.png`), hub-to-hub transfer role guards, and FEFO expired batch write-off live in browser.
* **Exact Files:** `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify Hub 1 -> Hub 2 transfer UI -> dispatch allocation -> view QR slip cleanly.
* **Dependencies:** Pairs with A on `hub_dashboard.html` & `hub_transfers.html`.
* **Branch & Commit:** `git commit -m "D: verify hub_dashboard QR slips and hub_transfers pipeline integration"` -> merge to `main`.
* **Tests & Edge Cases:** Expired batch excluded from allocation and written off cleanly.
* **Done When:** All D suites pass 100%.

---

### DAY 9 — Friday, 18 Dec 2026 (Admin Dashboard + Leaflet Map UI, Phone `jsQR` Scanner UI & HTTPS Setup Guide)

#### Member A — `a-p2-ui-dash-qr`
* **Tasks:** Build **`templates/admin_dashboard.html` (KPIs + Leaflet Map + 4 Tabs)** and **`templates/camp_qr_scan.html` (`jsQR` rear camera + `static/jsQR.js` + manual QR fallback)** + write `docs/HTTPS_DEMO_SETUP.md` (`cloudflared` quick tunnel + `localhost` fallback).
* **Exact Files:** `templates/admin_dashboard.html`, `templates/camp_qr_scan.html`, `static/jsQR.js`, `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Pull `main`, build Leaflet map UI (`Open Camps + Active Hubs` default, standby toggle) + `camp_qr_scan.html` calling D's `/allocation/verify-qr` + `HTTPS_DEMO_SETUP.md` -> merge to `main`.
* **Dependencies:** Uses C's dashboard GeoJSON & D's `/verify-qr` API.
* **Branch & Commit:** `git commit -m "A: build admin_dashboard with Leaflet map, jsQR phone scanner UI, and HTTPS guide"` -> merge to `main`.
* **Tests & Edge Cases:** Empty dashboard (`0` markers) renders cleanly; camera permission denied shows clear manual token input.
* **Done When:** **All 28 custom UI templates are complete on `main`!**

#### Member B — `b-p2-officer-flow-test`
* **Tasks:** Verify Camp Officer flow end-to-end with `DEV_BYPASS_LOGIN=false` (OTP invite -> 8-Q opening assessment -> 6 AM Run Now -> confirm draft -> anomaly reason -> emergency -> `camp_qr_scan.html` phone test prep).
* **Exact Files:** `tests/test_requests.py`, `tests/test_camps.py`
* **Step-by-step:** Test every B route with A's final templates cleanly.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "B: verify end-to-end officer flow across all custom UI templates"` -> merge to `main`.
* **Tests & Edge Cases:** Zero `500` errors on invalid inputs or closed camps.
* **Done When:** All B flows pass cleanly.

#### Member C — `c-p2-map-verify`
* **Tasks:** Verify Leaflet map in `admin_dashboard.html` plots open `disaster_camps`, active `disaster_hubs`, camp-to-hub polylines, and district filters accurately on both desktop and phone screens.
* **Exact Files:** `tests/test_dashboard.py`, `routers/dashboard_router.py`
* **Step-by-step:** Check marker popups (Camp Name, Occupancy/Capacity, SAW Score, Assigned Hub, Emergency Badge) match DB ground truth.
* **Dependencies:** Pairs with A on `admin_dashboard.html`.
* **Branch & Commit:** `git commit -m "C: verify Leaflet map GeoJSON markers and dashboard popups"` -> merge to `main`.
* **Tests & Edge Cases:** Malformed/missing coords handled gracefully.
* **Done When:** `test_dashboard.py` passes 100%.

#### Member D — `d-p2-ledger-audit`
* **Tasks:** Verify `stock_movements` 1:1 audit parity across every supply operation (`donation_received`, `allocation`, `manual_adjustment`, `transfer_reserve`, `transfer_in`, `transfer_cancel_refund`, `allocation_cancel_refund`, batch write-off).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`
* **Step-by-step:** Assert `SUM(stock_movements.change_qty) == stock.qty_available` after complex mixed sequences.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "D: verify 1:1 stock_movements ledger consistency"` -> merge to `main`.
* **Tests & Edge Cases:** Transfer cancellation + allocation cancellation match audit ledger exactly.
* **Done When:** All D suites pass 100%.

---

### DAY 10 — Saturday, 19 Dec 2026 (Live Laptop + Phone HTTPS & `jsQR` Verification)

#### Member A — `a-p2-https-test`
* **Tasks:** Start `uvicorn` + `cloudflared` HTTPS tunnel on laptop; verify login, OTP, donor camp/hub pledges, and mobile nav across all 28 templates on a real phone browser (`375px`); fix any responsive CSS glitches.
* **Exact Files:** `templates/base.html`, `static/style.css`
* **Step-by-step:** Follow `docs/HTTPS_DEMO_SETUP.md`, log in across all 4 roles on phone + laptop, fix spacing/overflow -> merge to `main`.
* **Dependencies:** Pairs with B, C, D live check.
* **Branch & Commit:** `git commit -m "A: fix mobile responsive layout tweaks from live HTTPS phone test"` -> merge to `main`.
* **Tests & Edge Cases:** Cookie `SameSite=Lax` works seamlessly over HTTPS tunnel.
* **Done When:** Every template fits `375px` mobile width cleanly with zero horizontal scroll.

#### Member B — `b-p2-qr-live`
* **Tasks:** Perform live phone `jsQR` camera scan over HTTPS of D's dispatched allocation QR slip; confirm `'delivered'` update, double-scan `409` banner, wrong-camp `403`, and manual token paste fallback.
* **Exact Files:** `tests/test_automation.py`, `tests/test_requests.py`
* **Step-by-step:** Log in as `officer1` on phone -> scan Hub 1 QR on laptop screen -> verify status flips in DB immediately.
* **Dependencies:** Pairs with A (HTTPS) and D (QR dispatch).
* **Branch & Commit:** `git commit -m "B: verify live phone jsQR delivery scan and manual token fallback"` -> merge to `main`.
* **Tests & Edge Cases:** Camera denied fallback submits manual token cleanly.
* **Done When:** Physical phone scan updates PostgreSQL allocation to `'delivered'`.

#### Member C — `c-p2-dash-live`
* **Tasks:** Verify live dashboard KPIs, Forecast-vs-Actual table, and Leaflet map update immediately after B's live QR scan and A's live donor pledge.
* **Exact Files:** `tests/test_dashboard.py`
* **Step-by-step:** Reload `/dashboard` on phone & laptop; confirm pending -> dispatched -> delivered counts update in real time.
* **Dependencies:** Live test with B & A.
* **Branch & Commit:** `git commit -m "C: verify real-time dashboard counts after live QR delivery"` -> merge to `main`.
* **Tests & Edge Cases:** Dashboard renders `< 1s` under realistic multi-camp load.
* **Done When:** Dashboard numbers match DB 100%.

#### Member D — `d-p2-hub-live`
* **Tasks:** Test Hub Coordinator workflow live on phone/laptop: receive urgent + surplus donor gifts with expiry dates, suggest/approve/dispatch/confirm transfer, run fair allocation, display QR modal for B's phone scan.
* **Exact Files:** `tests/test_qr.py`, `tests/test_transfers.py`
* **Step-by-step:** Walk full hub flow with A & B; fix any small dispatch/redirect UX snags.
* **Dependencies:** Live test with B & A.
* **Branch & Commit:** `git commit -m "D: verify live hub dispatch and transfer pipeline on mobile & laptop"` -> merge to `main`.
* **Tests & Edge Cases:** Double-scan and wrong-hub alerts display cleanly.
* **Done When:** Live laptop-to-phone delivery loop works smoothly.

---

### DAY 11 — Sunday, 20 Dec 2026 (Session Expiry, Buddy Checks & Schema Parity)

#### Member A
* **Tasks:** Test expired-session mid-form behavior across all POST forms (`/requests`, `/requests/unlisted`, `/camps/{id}/update`, `/donations`, `/transfers/*`), verify `schema.sql` matches `001–004` column-for-column, verify `.env.example`.
* **Exact Files:** `tests/test_auth.py`, `tests/test_normalization.py`, `.env.example`
* **Step-by-step:** Submit expired-session POST requests and verify `/login?next=...&expired=1` redirect with zero `500` crashes; diff `schema.sql` vs migrated DB.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: verify mid-form session expiry and schema.sql vs 001-004 parity"` -> merge to `main`.
* **Tests & Edge Cases:** Fresh DB == Migrated DB schema 100%.
* **Done When:** `test_auth.py` & `test_normalization.py` pass 100%.

#### Member B
* **Tasks:** Buddy-check Member C's priority/QRF/dashboard views & verify all B edge cases (8-Q tier auto-calc, closed camp cleanup, same-day duplicate, restricted+anomaly, 2-day inactivity, paginated `/camps` across 6,377 rows).
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Run all B suites; verify paginated `/camps?page=2&status=all` loads in `< 200ms`.
* **Dependencies:** Cross-check with C.
* **Branch & Commit:** `git commit -m "B: verify 6377-camp pagination speed and all B edge-case suites"` -> merge to `main`.
* **Tests & Edge Cases:** All B suites 100% green.
* **Done When:** B modules verified and signed off.

#### Member C
* **Tasks:** Buddy-check Member D's transfer/allocation/QR flows & verify all C edge cases (priority tie-break, 1,000-camp batch insert latency, QRF cold-start fallback, Leaflet empty map state).
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`
* **Step-by-step:** Run all C suites; review `FORECAST_EVAL.md` accuracy.
* **Dependencies:** Cross-check with D.
* **Branch & Commit:** `git commit -m "C: verify batch priority latency and all C edge-case suites"` -> merge to `main`.
* **Tests & Edge Cases:** All C suites 100% green.
* **Done When:** C modules verified and signed off.

#### Member D
* **Tasks:** Buddy-check Member A's custom UI + auth + donor routes & verify all D edge cases (connection pool stress, simultaneous allocation locks, own-camp protection vs override, unreachable hub skip, QR double-scan, expired perishable batch).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Run all D suites under load & concurrency.
* **Dependencies:** Cross-check with A.
* **Branch & Commit:** `git commit -m "D: verify connection pool and concurrent allocation suites"` -> merge to `main`.
* **Tests & Edge Cases:** All D suites 100% green.
* **Done When:** D modules verified and signed off.

---

### DAY 12 — Monday, 21 Dec 2026 (Pre-Break Code Cleanup & Regression Lock)

#### Member A
* **Tasks:** Clean unused CSS/templates/imports across A files, run `python -m compileall .`, and merge all buddy fixes into `main`.
* **Exact Files:** `main.py`, `deps.py`, `routers/auth_router.py`, `routers/donors_router.py`, `templates/*`
* **Step-by-step:** Pull all branches, verify full `unittest discover -s tests`, push clean `main`.
* **Dependencies:** Synced with B, C, D.
* **Branch & Commit:** `git commit -m "A: pre-break code & UI cleanup"` -> push `main`.
* **Tests & Edge Cases:** 0 failing tests.
* **Done When:** `origin/main` clean & green.

#### Member B
* **Tasks:** Clean B routers/engines (`camps`, `requests`, `items`, `automation`, `assessment_engine`, `norms_engine`) and verify full test suite pass on `main`.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`, `engines/assessment_engine.py`, `engines/norms_engine.py`
* **Step-by-step:** Remove debug logs, pull `main`, re-run `unittest discover -s tests`.
* **Dependencies:** Synced `main`.
* **Branch & Commit:** `git commit -m "B: pre-break cleanup and regression check"` -> merge to `main`.
* **Tests & Edge Cases:** 0 failing tests.
* **Done When:** Clean working tree before break.

#### Member C
* **Tasks:** Clean C modules (`priority_router`, `forecast_engine`, `dashboard_router`) and pick the 6–8 high-capacity Kerala camp IDs from `seed_camps.csv` for Day 15 Demo Mode.
* **Exact Files:** `routers/priority_router.py`, `engines/forecast_engine.py`, `routers/dashboard_router.py`
* **Step-by-step:** Pull `main`, remove debug logs, run full suite.
* **Dependencies:** Synced `main`.
* **Branch & Commit:** `git commit -m "C: pre-break cleanup and prepare demo shelter list"` -> merge to `main`.
* **Tests & Edge Cases:** 0 failing tests.
* **Done When:** Clean working tree before break.

#### Member D
* **Tasks:** Clean D modules (`database.py`, `hubs_router`, `stock_router`, `allocation_router`, `transfer_engine`, `allocation_engine`) and verify full suite pass on `main`.
* **Exact Files:** `database.py`, `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`, `engines/transfer_engine.py`, `engines/allocation_engine.py`
* **Step-by-step:** Pull `main`, run full suite.
* **Dependencies:** Synced `main`.
* **Branch & Commit:** `git commit -m "D: pre-break cleanup and regression check"` -> merge to `main`.
* **Tests & Edge Cases:** 0 failing tests.
* **Done When:** Clean working tree before break.

---

### DAY 13 — Tuesday, 22 Dec 2026 (Pre-Break Checkpoint & DB Backup)

#### Member A
* **Tasks:** Run fresh `pg_dump` backup, confirm all 4 teammate laptops pull `origin/main`, run `python migrations/run_migration.py`, and confirm `unittest discover -s tests` passes 100%.
* **Exact Files:** `migrations/*`, `.env.example`
* **Step-by-step:** Verify `6,377` camps preserved cleanly on every laptop.
* **Dependencies:** All 4 members synced.
* **Branch & Commit:** Clean `main` pushed to GitHub.
* **Tests & Edge Cases:** Full test suite `OK`.
* **Done When:** Pre-Christmas checkpoint verified.

#### Member B
* **Tasks:** Verify full test pass on latest `main` and review Day 14 reachability & multi-officer UI notes.
* **Exact Files:** `tests/test_camps.py`
* **Step-by-step:** `git pull` -> `python -m unittest discover -s tests`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All B tests pass.
* **Done When:** Ready for Christmas leave.

#### Member C
* **Tasks:** Verify full test pass on latest `main` and confirm authentic high-capacity Kerala shelter IDs ready for Day 15 `seed/demo_scenario.py`.
* **Exact Files:** `seed/seed_camps.csv` (read-only verify)
* **Step-by-step:** `git pull` -> `python -m unittest discover -s tests`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All C tests pass.
* **Done When:** Ready for Christmas leave.

#### Member D
* **Tasks:** Verify full test pass on latest `main` and confirm Day 14 `camp_hub_blocks` & transfer checks queued cleanly.
* **Exact Files:** `tests/test_allocation.py`
* **Step-by-step:** `git pull` -> `python -m unittest discover -s tests`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All D tests pass.
* **Done When:** Ready for Christmas leave!

---

### CHRISTMAS LEAVE — 23 Dec to 27 Dec 2026 (5 Days)
* **23 Dec (Wed) – 27 Dec (Sun):** **No tasks scheduled.**

---

### DAY 14 — Monday, 28 Dec 2026 (Post-Break Sync: Multi-Disaster Switcher, Road Blocks & Live QRF Retrain)

#### Member A — `a-p2-multi-disaster`
* **Tasks:** Add active-disaster switcher + `POST /admin/disasters/{id}/close` in `auth_router.py` & `admin_disasters.html`, plus `camp_update.html` unreachable hub block toggle UI (using B's API).
* **Exact Files:** `routers/auth_router.py`, `templates/admin_disasters.html`, `templates/camp_update.html`, `tests/test_donations.py`
* **Step-by-step:** Pull `main`, add disaster close/switch UI controls, confirm `expire_stale_pledges()` runs cleanly on active disaster.
* **Dependencies:** Pairs with B for road-block toggle button.
* **Branch & Commit:** `git commit -m "A: add multi-disaster switcher/close UI and hub-block UI toggle"` -> merge to `main`.
* **Tests & Edge Cases:** Closing Disaster #1 and activating Disaster #2 cleanly isolates camps, hubs, officers, requests, and stock.
* **Done When:** Multi-disaster UI switching works smoothly.

#### Member B — `b-p2-reachability`
* **Tasks:** Add unit/integration tests for `POST /camps/{id}/block-hub` & `/unblock-hub` (`camp_hub_blocks`), emergency sticky shortcut (`/requests/new?emergency=1`), and verify 8-Q opening assessment persists per disaster cleanly.
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`
* **Step-by-step:** Assert Disaster #2 shelter activation starts cleanly at `occupancy = 0` with empty `damage_assessment_json`.
* **Dependencies:** Uses A's disaster switcher.
* **Branch & Commit:** `git commit -m "B: verify per-disaster assessment isolation and camp_hub_blocks"` -> merge to `main`.
* **Tests & Edge Cases:** Hub 1 blocked for Camp 1 does not affect Camp 2.
* **Done When:** `test_camps.py` passes 100%.

#### Member C — `c-p2-forecast-real`
* **Tasks:** Wire `/admin/forecast/retrain` (`admin` only) endpoint in `dashboard_router.py`/`forecast_engine.py` blending live `camp_daily_updates` + `requests` alongside labeled synthetic rows, showing explicit `QRF (Synthetic + Pilot)` vs `Sphere Baseline` counts.
* **Exact Files:** `engines/forecast_engine.py`, `routers/dashboard_router.py`, `tests/test_forecast.py`
* **Step-by-step:** Test retrain endpoint returns MAE & 80% coverage JSON without NaN when real rows = 0.
* **Dependencies:** Pairs with A for retrain button on `admin_dashboard.html`.
* **Branch & Commit:** `git commit -m "C: wire live camp_daily_updates into QRF retrain endpoint"` -> merge to `main`.
* **Tests & Edge Cases:** Works cleanly with `0` real pilot updates.
* **Done When:** `test_forecast.py` & `test_dashboard.py` pass.

#### Member D — `d-p2-reachability`
* **Tasks:** Verify `allocation_engine.py` & `transfer_engine.py` enforce `same disaster_id`, `active` hub status, and skip blocked `(camp_id, hub_id)` pairs cleanly; display calculated `hub_req` accurately on `hub_dashboard`.
* **Exact Files:** `engines/allocation_engine.py`, `engines/transfer_engine.py`, `tests/test_transfers.py`, `tests/test_allocation.py`
* **Step-by-step:** Write cross-disaster transfer rejection test (`400`) and blocked assigned-hub fallback test.
* **Dependencies:** Uses A's multi-disaster & B's `camp_hub_blocks`.
* **Branch & Commit:** `git commit -m "D: verify reachability fallback and cross-disaster transfer isolation"` -> merge to `main`.
* **Tests & Edge Cases:** Flood-blocked assigned hub falls back to next nearest reachable active hub cleanly.
* **Done When:** `test_allocation.py` & `test_transfers.py` pass 100%.

---

### DAY 15 — Tuesday, 29 Dec 2026 (Disaster Demo Mode Architecture & Seed Script)

#### Member A — `a-p2-demo-auth`
* **Tasks:** Verify `seed/seed_users.py` creates clean deterministic demo accounts (`admin1`, `officer1`, `officer2`, `hub1`, `hub2`, `donor1`) with real `bcrypt` hashes and active disaster assignments for Demo Mode.
* **Exact Files:** `seed/seed_users.py`, `tests/test_auth.py`
* **Step-by-step:** Make `seed_users.py` idempotent on repeated resets -> merge to `main`.
* **Dependencies:** Unlocks C's `seed/demo_scenario.py`.
* **Branch & Commit:** `git commit -m "A: finalize idempotent demo user accounts for Disaster Demo Mode"` -> merge to `main`.
* **Tests & Edge Cases:** Multi-officer camp isolation verified (`officer1` cannot access `officer2`'s camp -> `403`).
* **Done When:** All 6 demo accounts log in cleanly with `DEV_BYPASS_LOGIN=false`.

#### Member B — `b-p2-demo-prep`
* **Tasks:** Verify multi-officer workflow across multiple open camps (`officer1` Camp A vs `officer2` Camp B with 8-Q factual condition assessments, daily updates, 6 AM drafts, and anomaly reasons).
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`
* **Step-by-step:** Test cross-officer `403` isolation on updates, requests, unlisted items, direct donations, and QR scans.
* **Dependencies:** Uses A's multi-officer accounts.
* **Branch & Commit:** `git commit -m "B: verify multi-officer isolation across camps and requests"` -> merge to `main`.
* **Tests & Edge Cases:** Officer 1 gets `403` when accessing Officer 2's camp ID.
* **Done When:** All B suites pass 100%.

#### Member C — `c-p2-demo-mode`
* **Tasks:** Build `seed/demo_scenario.py --reset` (1-command non-destructive seed/reset activating 6–8 **real high-capacity Kerala camps** from `camps`, 3 real government offices in `disaster_hubs`, camp-to-hub assignments, temporary staff assignments, realistic 8-Q assessments, limited stock, perishable batch, and 3 days of `camp_daily_updates`).
* **Exact Files:** `seed/demo_scenario.py`, `docs/DEMO_SCRIPT.md`
* **Step-by-step:**
  1. Never truncate `camps` (6,377) or `items` (196); reset only demo disaster operational rows.
  2. Activate authentic high-capacity Kerala shelters (`Govt College, Ambalapuzha` cap 500, `Govt Model HSS Ambalapuzha` cap 400, `NSS GIRLS HS Pandalam` cap 300, `Govt VHSS Vellanad` cap 500, `GLPS Kaithakkal Kappamchal` cap 500, `Govt Tribal HSS Peringasherri` cap 400).
* **Dependencies:** Uses `seed_users.py` (A) & `003`/`004` schema.
* **Branch & Commit:** `git commit -m "C: implement non-destructive 1-command Disaster Demo Mode reset script"` -> merge to `main`.
* **Tests & Edge Cases:** Running `--reset` twice back-to-back produces identical state and keeps 6,377 camps intact.
* **Done When:** `python seed/demo_scenario.py --reset` completes in `< 3s`.

#### Member D — `d-p2-demo-verify`
* **Tasks:** Verify Demo Mode hub stock, expiring perishable batch, surplus Hub 1 -> deficit Hub 2 transfer cycle, and fair proportional shortage split cleanly on seeded demo scenario.
* **Exact Files:** `tests/test_transfers.py`, `tests/test_allocation.py`
* **Step-by-step:** Run `demo_scenario.py --reset` and verify Hub 1 -> Hub 2 transfer + allocation execute cleanly.
* **Dependencies:** Uses C's `demo_scenario.py`.
* **Branch & Commit:** `git commit -m "D: verify allocation and transfers on seeded Disaster Demo Mode"` -> merge to `main`.
* **Tests & Edge Cases:** Reserved stock protected from double allocation.
* **Done When:** All D tests pass cleanly on `main`.

---

### DAY 16 — Wednesday, 30 Dec 2026 (Expanded E2E Lifecycle Suite & Full Scripted Demo Walkthrough)

#### Member A — `a-p2-demo-ui-polish`
* **Tasks:** Run scripted walkthrough from donor + admin disaster/OTP UI side in `demo_scenario.py --reset`, polishing any small mobile banner/countdown copy on `donor_*.html` & `admin_disasters.html`.
* **Exact Files:** `templates/donor_requirements.html`, `templates/donor_form.html`, `templates/admin_disasters.html`
* **Step-by-step:** Verify OTP expiry countdown, resend button, and donor perishable min-date validation live.
* **Dependencies:** Uses C's `demo_scenario.py`.
* **Branch & Commit:** `git commit -m "A: polish donor & OTP countdown UX from scripted demo walkthrough"` -> merge to `main`.
* **Tests & Edge Cases:** Expired pledge immediately restores camp open need on `/donor/requirements`.
* **Done When:** Donor & Admin flows run cleanly end-to-end.

#### Member B — `b-p2-demo-verify`
* **Tasks:** Walk Steps 1–4 of scripted demo on `demo_scenario.py --reset` (flood begins -> 8-Q opening assessment -> headcount rises -> 6 AM Run Now -> confirm draft -> anomaly reason -> emergency submit) -> fix any edge snags.
* **Exact Files:** `routers/automation_router.py`, `routers/requests_router.py`, `tests/test_automation.py`
* **Step-by-step:** Verify 2-day inactive camp flag shows cleanly in Demo Mode.
* **Dependencies:** Uses C's `demo_scenario.py`.
* **Branch & Commit:** `git commit -m "B: fix automation and 8-Q UX edges found in demo walkthrough"` -> merge to `main`.
* **Tests & Edge Cases:** Inactive camp draft carried forward properly.
* **Done When:** Officer walkthrough runs smoothly end-to-end.

#### Member C — `c-p2-demo-e2e`
* **Tasks:** Expand `tests/test_flow.py` to test the full Phase 2 operational lifecycle via `TestClient` (OTP invite/donor register -> disaster/office/hub -> 8-Q camp opening -> 6 AM draft -> QRF + anomaly -> camp/hub donor pledge + expiry -> rule-based transfer -> fair allocation -> QR verify -> dashboard counts) and complete `docs/DEMO_SCRIPT.md`.
* **Exact Files:** `tests/test_flow.py`, `docs/DEMO_SCRIPT.md`
* **Step-by-step:** Write automated E2E suite in `test_flow.py` and step-by-step clicks in `DEMO_SCRIPT.md`.
* **Dependencies:** Integrates all A, B, C, D modules.
* **Branch & Commit:** `git commit -m "C: expand test_flow.py for full Phase 2 E2E lifecycle and finalize DEMO_SCRIPT.md"` -> merge to `main`.
* **Tests & Edge Cases:** Full Phase 2 lifecycle passes in `< 3s`.
* **Done When:** `python -m unittest tests/test_flow.py` passes completely.

#### Member D — `d-p2-demo-verify`
* **Tasks:** Verify Steps 5–7 of scripted demo (donor surplus/perishable receipt -> Hub transfer -> fair split with Rule 3/4/5 -> printable QR dispatch -> officer `jsQR` scan -> dashboard update).
* **Exact Files:** `routers/stock_router.py`, `routers/allocation_router.py`, `tests/test_qr.py`
* **Step-by-step:** Confirm direct camp donation vs hub allocation never double-allocate the same request item.
* **Dependencies:** Uses C's `demo_scenario.py`.
* **Branch & Commit:** `git commit -m "D: verify shortage split, transfers, and QR loop in demo scenario"` -> merge to `main`.
* **Tests & Edge Cases:** Direct camp pledge expires -> next allocation covers unmet need cleanly.
* **Done When:** All D tests pass cleanly on `main`.

---

### DAY 17 — Thursday, 31 Dec 2026 (Custom UI Consistency, Mobile Audit & Pagination Stress Check)

#### Member A
* **Tasks:** Audit all **28 templates** on mobile (`375x667`) and desktop (`1280x800`) inside `demo_scenario.py` (especially `camp_update.html` 8-Q tabs, `hub_dashboard.html` 5 tabs, `admin_dashboard.html` map + tabs, and `camp_qr_scan.html`), fixing any overflow or tiny buttons (`< 44px`).
* **Exact Files:** `templates/*`, `static/style.css`
* **Step-by-step:** Resize and test every tab and modal on real phone over HTTPS.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: mobile responsiveness and tap-target polish across all 21 UI templates"` -> merge to `main`.
* **Tests & Edge Cases:** 0 horizontal overflow across all screens at `375px`.
* **Done When:** Entire custom UI feels native & responsive on phone and laptop.

#### Member B
* **Tasks:** Verify paginated `/camps` & `/requests` endpoints with synthetic 1,000+ row filter queries and confirm zero broken links/validation alerts on A's restyled `camp_*` & `request_*` pages.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`
* **Step-by-step:** Query `/camps?status=all&page=10&per_page=50` and check SQL latency & page bounds.
* **Dependencies:** Uses A's templates.
* **Branch & Commit:** `git commit -m "B: verify state-scale pagination across 6377 camps and request pages"` -> merge to `main`.
* **Tests & Edge Cases:** Out-of-range page numbers clamp/handle gracefully without `500`.
* **Done When:** `test_camps.py` & `test_requests.py` pass 100%.

#### Member C
* **Tasks:** Verify `admin_dashboard.html` & `admin_priority.html` district filters, synthetic vs real metrics display, and Leaflet map response time with `6,377` shelters present (`< 1s` load).
* **Exact Files:** `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Measure `/dashboard` & `/priority/run` speed with 500+ simulated open camps.
* **Dependencies:** Uses A's templates.
* **Branch & Commit:** `git commit -m "C: verify dashboard/map load speed and district filters"` -> merge to `main`.
* **Tests & Edge Cases:** Standby toggle renders cleanly without hanging browser.
* **Done When:** `test_dashboard.py` & `test_priority.py` pass 100%.

#### Member D
* **Tasks:** Verify paginated `/transfers` & `/allocation` views, `stock_movements` reference labels (`Donation #`, `Alloc #`, `Transfer #`, `Manual`), and connection pool stability under rapid requests.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`
* **Step-by-step:** Test phone hub workflow (receive donation, dispatch QR, confirm transfer) on real phone browser.
* **Dependencies:** Uses A's templates.
* **Branch & Commit:** `git commit -m "D: verify hub mobile pagination, audit labels, and pool stability"` -> merge to `main`.
* **Tests & Edge Cases:** Zero pool exhaustion across 100 rapid sequential calls.
* **Done When:** All D suites pass 100%.

---

### DAY 18 — Friday, 1 Jan 2027 (Multi-Disaster Switching & Historical Isolation Verification)

#### Member A
* **Tasks:** Test creating **Disaster #2** via `admin_disasters.html`, activating different offices as hubs, rotating officers/camp-hub links, and writing automated officer-rotation isolation test (`test_auth.py`).
* **Exact Files:** `routers/auth_router.py`, `tests/test_auth.py`
* **Step-by-step:** Assert officer reassigned in Disaster #2 loses write access to Disaster #1's camp immediately (`403`).
* **Dependencies:** Integrates B, C, D.
* **Branch & Commit:** `git commit -m "A: add multi-disaster officer rotation isolation test"` -> merge to `main`.
* **Tests & Edge Cases:** Ended assignment blocked immediately.
* **Done When:** `test_auth.py` passes.

#### Member B
* **Tasks:** Verify `camp_daily_updates` tracks separate history per `(disaster_id, camp_id, update_date)` and opening a shelter in Disaster #2 starts cleanly at `occupancy = 0` with empty 8-Q opening assessment.
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`
* **Step-by-step:** Add test confirming Disaster #2 does not leak Disaster #1 occupancy, assessments, or requests.
* **Dependencies:** Uses A's switcher.
* **Branch & Commit:** `git commit -m "B: verify per-disaster camp snapshot and 8-Q assessment isolation"` -> merge to `main`.
* **Tests & Edge Cases:** Re-opening previously closed shelter in Disaster #2 works cleanly.
* **Done When:** `test_camps.py` passes.

#### Member C
* **Tasks:** Verify `priority_router.py` & `dashboard_router.py` strictly isolate priority scores, QRF predictions, and Leaflet markers to the active `disaster_id`.
* **Exact Files:** `routers/priority_router.py`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Switch active disaster in test and assert KPIs & map reflect only active disaster.
* **Dependencies:** Uses A's switcher.
* **Branch & Commit:** `git commit -m "C: verify multi-disaster scoping in priority and dashboard routers"` -> merge to `main`.
* **Tests & Edge Cases:** Fresh disaster with 0 priority runs renders clean empty state.
* **Done When:** `test_dashboard.py` passes.

#### Member D
* **Tasks:** Verify `hubs_router`, `stock_router`, `transfer_engine`, and `allocation_engine` enforce `same disaster_id` & `active` hub status across all operations.
* **Exact Files:** `engines/transfer_engine.py`, `engines/allocation_engine.py`, `tests/test_transfers.py`
* **Step-by-step:** Test transfer attempt between Disaster #1 hub and Disaster #2 hub -> rejected (`400`).
* **Dependencies:** Uses A's switcher.
* **Branch & Commit:** `git commit -m "D: add cross-disaster transfer & allocation isolation tests"` -> merge to `main`.
* **Tests & Edge Cases:** Cross-disaster & inactive-hub ops blocked 100%.
* **Done When:** `test_transfers.py` & `test_allocation.py` pass.

---

### DAY 19 — Saturday, 2 Jan 2027 (Donor Experience & Perishable Batch Hardening)

#### Member A
* **Tasks:** Polish `donor_requirements.html` district/item/urgency filters & verify donor priority visibility + hub surplus messaging + automatic stale-pledge expiration.
* **Exact Files:** `routers/donors_router.py`, `templates/donor_requirements.html`, `tests/test_donations.py`
* **Step-by-step:** Verify expired pledges release camp needs immediately on `/donor/requirements`.
* **Dependencies:** Coordinates with B & D.
* **Branch & Commit:** `git commit -m "A: polish donor filters, hub surplus messaging, and pledge expiry"` -> merge to `main`.
* **Tests & Edge Cases:** Perishable without safe expiry rejected clearly.
* **Done When:** `test_donations.py` passes.

#### Member B
* **Tasks:** Verify camp officer direct-donation receipt updates `request_items.qty_allocated`, `requests.status`, and `disaster_camps.last_supply_at`, and cancels open camp pledges cleanly on camp close.
* **Exact Files:** `routers/camps_router.py`, `tests/test_camps.py`
* **Step-by-step:** Verify closing camp with open `'pledged'` donation cancels cleanly without breaking donor history.
* **Dependencies:** Uses A's `donations`.
* **Branch & Commit:** `git commit -m "B: verify direct camp donation lifecycle and close cleanup"` -> merge to `main`.
* **Tests & Edge Cases:** Double-receive rejected idempotently.
* **Done When:** `test_camps.py` passes.

#### Member C
* **Tasks:** Ensure `admin_dashboard.html` clearly surfaces `Synthetic rows: N | Real pilot rows: M | QRF MAE vs Baseline MAE | 80% Coverage` for viva evaluators.
* **Exact Files:** `routers/dashboard_router.py`, `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:** Verify zero NaN values when `M = 0`.
* **Dependencies:** Pairs tiny UI tweak with A if needed.
* **Branch & Commit:** `git commit -m "C: verify synthetic-vs-pilot forecast stats on dashboard"` -> merge to `main`.
* **Tests & Edge Cases:** `test_forecast.py` & `test_dashboard.py` pass.
* **Done When:** Metrics card verified accurate.

#### Member D
* **Tasks:** Harden FEFO (`expiry_date ASC NULLS LAST`) perishable batch selection, `<48h` expiry alerts in `/stock`, and expired batch write-off audit logging.
* **Exact Files:** `routers/stock_router.py`, `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:** Verify earliest-expiring valid batch is deducted first and expired batches are skipped even before manual write-off.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: harden FEFO perishable batch deduction and expiry alerts"` -> merge to `main`.
* **Tests & Edge Cases:** Expired batch excluded 100%.
* **Done When:** `test_allocation.py` passes.

---

### DAY 20 — Sunday, 3 Jan 2027 (Emergency Override, 4-Step Transfer & Audit Completeness Polish)

#### Member A
* **Tasks:** Review `hub_transfers.html` (4-step clarity: `suggested -> approved (reserved) -> dispatched -> completed`), `admin_approvals.html` (emergency override banner), and verify `stock_movements` audit CHECK constraint covers all 8 reasons cleanly.
* **Exact Files:** `templates/hub_transfers.html`, `templates/admin_approvals.html`, `tests/test_normalization.py`
* **Step-by-step:** Add test asserting invalid `stock_movements` reason/FK fails `IntegrityError`.
* **Dependencies:** Coordinates with D & B.
* **Branch & Commit:** `git commit -m "A: polish transfer/override UI clarity and verify stock_movements constraints"` -> merge to `main`.
* **Tests & Edge Cases:** `test_normalization.py` passes.
* **Done When:** UI & constraint checks clean.

#### Member B
* **Tasks:** Test officer submission triggering **both** `requires_approval` & `is_anomaly`, and test `escalate` + `cancel` boundaries under DB-backed temporary assignments.
* **Exact Files:** `routers/requests_router.py`, `tests/test_requests.py`
* **Step-by-step:** Add combined edge test in `test_requests.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: test combined approval + anomaly request boundaries"` -> merge to `main`.
* **Tests & Edge Cases:** Cancelled request cannot be escalated (`400`).
* **Done When:** `test_requests.py` passes.

#### Member C
* **Tasks:** Verify 1-click dashboard triggers (`Suggest Rebalancing Transfers`, `Run Priority`, `Run 6 AM Drafts`, `Approvals Alert Badge`) work cleanly without full-page errors.
* **Exact Files:** `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:** Test dashboard redirect/JSON actions end-to-end.
* **Dependencies:** Uses D's `/transfers/suggest` & B's `/admin/approvals`.
* **Branch & Commit:** `git commit -m "C: verify dashboard operational action triggers"` -> merge to `main`.
* **Tests & Edge Cases:** `test_dashboard.py` passes.
* **Done When:** Dashboard shortcuts work seamlessly.

#### Member D
* **Tasks:** Verify transfer coordinator boundary tests (source coordinator cannot confirm destination receipt `403`, destination coordinator cannot dispatch `403`, inactive hub blocked `400`).
* **Exact Files:** `routers/hubs_router.py` (or `transfers_router.py`), `tests/test_transfers.py`
* **Step-by-step:** Run all transfer state-machine negative tests.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: lock transfer coordinator boundary tests"` -> merge to `main`.
* **Tests & Edge Cases:** `test_transfers.py` passes 100%.
* **Done When:** All transfer guards verified.

---

### DAY 21 — Monday, 4 Jan 2027 (Optional PuLP Stretch Gate OR Final Hardening)

* **Decision Gate on Day 21:** Check progress across all MUST/SHOULD features & UI:
  * **If ahead of schedule (all tests green):** Member D + Member C may optionally add `engines/rebalance_engine.py` (PuLP Transportation Problem stretch prototype generating `suggested` transfers alongside rule-based transfers).
  * **If on schedule or tight:** **Keep rule-based transfers only (skip PuLP)** and run the hardening tasks below:

#### Member A
* **Tasks:** Finalize `schema.sql` parity with `migrations/001–004` (`003` + `004` scale/assessment columns & indexes) and verify clean bootstrap on an empty test DB.
* **Exact Files:** `schema.sql`, `migrations/*`, `tests/test_normalization.py`
* **Step-by-step:** Diff fresh DB schema vs migrated DB column-for-column.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: align schema.sql 100% with migrations 001-004"` -> merge to `main`.
* **Tests & Edge Cases:** `test_normalization.py` passes.
* **Done When:** Fresh & migrated DBs match 100%.

#### Member B
* **Tasks:** Verify 6 AM APScheduler runs safely under `--reload` / multi-worker without duplicate drafts, and run 1,000-row paginated `/camps` & `/requests` load check.
* **Exact Files:** `routers/automation_router.py`, `tests/test_automation.py`
* **Step-by-step:** Invoke `run_daily_draft_job` concurrently/twice; verify 1 draft only per open camp per day.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: stress test APScheduler draft idempotency and pagination"` -> merge to `main`.
* **Tests & Edge Cases:** `test_automation.py` passes.
* **Done When:** Scheduler idempotency bulletproof.

#### Member C
* **Tasks:** Benchmark 1,000-camp SAW `execute_values` priority run + QRF prediction batch latency and lock final `FORECAST_EVAL.md` figures.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`, `docs/FORECAST_EVAL.md`
* **Step-by-step:** Run full synthetic + demo pilot benchmark cleanly.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: lock QRF evaluation benchmark and 1000-camp SAW latency"` -> merge to `main`.
* **Tests & Edge Cases:** Zero non-deterministic drift.
* **Done When:** `test_forecast.py` passes 100%.

#### Member D
* **Tasks:** Stress-test `ThreadedConnectionPool` + simultaneous `run_allocation()` + concurrent `approve_transfer()` threads *(or PuLP stretch prototype if ahead)*.
* **Exact Files:** `database.py`, `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:** Run multi-threaded stock lock & pool stress tests.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: stress test ThreadedConnectionPool and concurrent locks"` -> merge to `main`.
* **Tests & Edge Cases:** Zero pool leaks, zero negative stock.
* **Done When:** `test_allocation.py` passes 100%.

---

### DAY 22 — Tuesday, 5 Jan 2027 (Phone + Laptop End-to-End Integration)

#### Member A
* **Tasks:** Run full laptop + phone HTTPS workflow (`docs/HTTPS_DEMO_SETUP.md` `cloudflared` tunnel) and plain `http://localhost:8000` fallback across all custom UI pages (`login`, `donor`, `admin_disasters`, `camp_update` 8-Q, `camp_qr_scan`, `hub_dashboard`, `admin_dashboard`).
* **Exact Files:** `docs/HTTPS_DEMO_SETUP.md`, `templates/base.html`
* **Step-by-step:** Walk entire flow cold on phone & laptop; polish any tiny UX edge.
* **Dependencies:** All modules integrated.
* **Branch & Commit:** `git commit -m "A: refine HTTPS_DEMO_SETUP and UI polish from phone+laptop E2E test"` -> merge to `main`.
* **Tests & Edge Cases:** Works both over HTTPS tunnel and `localhost` fallback.
* **Done When:** Cold start -> phone E2E flow succeeds cleanly.

#### Member B
* **Tasks:** Run full phone test of Camp Officer flow (OTP invite -> 8-Q opening assessment -> daily headcount -> 6 AM Run Now -> anomaly explanation -> emergency -> phone `jsQR` scan -> direct camp donation receipt).
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`
* **Step-by-step:** Fix any validation/UX snag discovered during real phone entry.
* **Dependencies:** Uses A's HTTPS tunnel & UI.
* **Branch & Commit:** `git commit -m "B: fix camp/request UX details from phone E2E run"` -> merge to `main`.
* **Tests & Edge Cases:** All B suites pass.
* **Done When:** Officer workflow flawless on phone.

#### Member C
* **Tasks:** Run full Admin Dashboard + Leaflet Map + Forecast vs Actual + `demo_scenario.py --reset` walkthrough across 3 simulated flood days on laptop and phone.
* **Exact Files:** `seed/demo_scenario.py`, `routers/dashboard_router.py`
* **Step-by-step:** Reset demo -> progress 3 days -> confirm map markers, SAW ranks, and KPIs match DB truth.
* **Dependencies:** Integrates A, B, D.
* **Branch & Commit:** `git commit -m "C: refine demo_scenario progression and dashboard accuracy"` -> merge to `main`.
* **Tests & Edge Cases:** Repeated resets idempotent.
* **Done When:** Demo scenario & dashboard verified cleanly.

#### Member D
* **Tasks:** Run full Hub Coordinator + Donor lifecycle (`donor` registers OTP -> donates surplus + perishable to Hub 1 & urgent to Camp 2 -> Hub 1 receives -> suggests/approves/dispatches/confirms transfer -> fair allocation -> printable QR -> officer QR scan) and verify `stock_movements` parity.
* **Exact Files:** `routers/stock_router.py`, `routers/allocation_router.py`
* **Step-by-step:** Check `stock.qty_available == SUM(stock_movements.change_qty)` at every step.
* **Dependencies:** Integrates A, B, C.
* **Branch & Commit:** `git commit -m "D: verify stock ledger parity after full E2E scenario"` -> merge to `main`.
* **Tests & Edge Cases:** All D suites pass.
* **Done When:** Supply & transfer chain verified end-to-end.

---

### DAY 23 — Wednesday, 6 Jan 2027 (Code Cleanup & Edge-Case Gap Fill)

#### Member A
* **Tasks:** Clean dead UI/auth/donor code, verify `.env.example` keys, run `python -m compileall .` and full `unittest discover -s tests`.
* **Exact Files:** `main.py`, `deps.py`, `.env.example`, `routers/auth_router.py`, `routers/donors_router.py`
* **Step-by-step:** Verify 0 unused templates or missing env vars.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "A: final cleanup of auth/donor routes, templates, and .env.example"` -> merge to `main`.
* **Tests & Edge Cases:** `test_auth.py`, `test_donations.py`, `test_normalization.py` pass.
* **Done When:** Clean codebase.

#### Member B
* **Tasks:** Audit every B edge case (8-Q score & override, closed camp cleanup, same-day duplicate, `subgroups <= occupancy <= capacity`, negative/zero/absurd qty, restricted+unlisted queues, 2-day inactivity carry-forward, scheduler duplicate safety).
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Confirm each edge case has an explicit named test & friendly HTML error message.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "B: verify all B edge-case tests and error messages"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on B suites.
* **Done When:** All B edge cases verified.

#### Member C
* **Tasks:** Audit every C edge case (priority tie-break, 1,000-camp batch insert, QRF cold-start fallback, zero active camps, synthetic disclosure, 1-command demo reset idempotency).
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`, `seed/demo_scenario.py`
* **Step-by-step:** Run `demo_scenario.py --reset` twice back-to-back verifying 6,377 camps intact.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: verify all C edge-case tests and demo reset idempotency"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on C suites.
* **Done When:** All C edge cases verified.

#### Member D
* **Tasks:** Audit every D edge case (QR double-scan/wrong camp/cancelled, simultaneous allocation locks, zero stock at all hubs, unreachable hub skip, inactive/cross-disaster transfer rejected, expired perishable FEFO exclusion).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify clean `400`/`403`/`409` responses across all negative tests.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: verify all D edge-case tests and HTTP error codes"` -> merge to `main`.
* **Tests & Edge Cases:** 100% pass rate on D suites.
* **Done When:** All D edge cases verified.

---

### DAY 24 — Thursday, 7 Jan 2027 (Final Pre-Freeze Integration Sign-Off)

#### Member A
* **Tasks:** Full sign-off test across all **28 custom UI templates**, auth/OTP, and donor flows after B/C/D merges; resolve any UI/HTML feedback from buddy checks.
* **Exact Files:** `templates/*`, `tests/test_auth.py`, `tests/test_donations.py`
* **Step-by-step:** Verify every link across all 4 roles returns `200` with clean mobile layout.
* **Dependencies:** All PRs merged.
* **Branch & Commit:** `git commit -m "A: final UI integration fixes ahead of feature freeze"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** All 4 role UIs signed off.

#### Member B
* **Tasks:** Cross-verify C's dashboard/priority/forecast integration against B's 8-Q camp assessments, requests, anomalies, and 6 AM drafts; resolve any B bugs.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`
* **Step-by-step:** Verify numbers match 1:1 between officer submissions and admin views.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** `git commit -m "B: resolve final pre-freeze integration findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** B modules signed off.

#### Member C
* **Tasks:** Cross-verify D's hubs, transfers, fair allocations, and QR verify updates against C's dashboard & `test_flow.py`; resolve any C bugs.
* **Exact Files:** `tests/test_flow.py`, `tests/test_dashboard.py`
* **Step-by-step:** Run `test_flow.py` and confirm all metrics & map popups stay synced.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** `git commit -m "C: resolve final pre-freeze integration findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** C modules signed off.

#### Member D
* **Tasks:** Cross-verify A's custom Hub/Transfer/Allocation/QR UIs & donor pledges against D's backend state transitions; resolve any D bugs.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Verify UI actions trigger exact DB locks & movement rows.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** `git commit -m "D: resolve final pre-freeze integration findings"` -> merge to `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** D modules signed off.

---

### DAY 25 — Friday, 8 Jan 2027 (FEATURE FREEZE GATE — Finish All Features)

#### Member A
* **Tasks:** Merge final PRs into `main`, confirm `DEV_BYPASS_LOGIN=false` default in `config.py` & `.env.example`, verify fresh `venv` + `pip install -r requirements.txt` + `migrations/run_migration.py`, tag `phase2-feature-freeze`.
* **Exact Files:** `main.py`, `config.py`, `requirements.txt`
* **Step-by-step:** Run full `python -m unittest discover -s tests -v`; push `main` + tag.
* **Dependencies:** All 4 members merged.
* **Branch & Commit:** `git commit -m "A: finalize feature freeze configuration"` -> merge & push `main`.
* **Tests & Edge Cases:** 100% tests pass.
* **Done When:** **Feature Freeze complete on 8 Jan 2027.**

#### Member B
* **Tasks:** Freeze check on all B backend modules (`items`, `camps`, `requests`, `automation`, `assessment_engine`, `norms_engine`); verify 0 TODOs/debug prints.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`, `engines/assessment_engine.py`, `engines/norms_engine.py`
* **Step-by-step:** Pull `main`, run full suite.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean verification if needed.
* **Tests & Edge Cases:** All B suites green.
* **Done When:** B features frozen.

#### Member C
* **Tasks:** Freeze check on `priority_router`, `forecast_engine`, `dashboard_router`, `demo_scenario.py`, and `test_flow.py`.
* **Exact Files:** `routers/priority_router.py`, `engines/forecast_engine.py`, `routers/dashboard_router.py`, `seed/demo_scenario.py`, `tests/test_flow.py`
* **Step-by-step:** Pull `main`, run `demo_scenario.py --reset`, run full suite.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean verification if needed.
* **Tests & Edge Cases:** All C suites green.
* **Done When:** C features frozen.

#### Member D
* **Tasks:** Freeze check on `database.py`, `hubs_router`, `stock_router`, `allocation_router`, `transfer_engine`, `allocation_engine`.
* **Exact Files:** `database.py`, `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`, `engines/transfer_engine.py`, `engines/allocation_engine.py`
* **Step-by-step:** Pull `main`, run full suite.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Push clean verification if needed.
* **Tests & Edge Cases:** All D suites green.
* **Done When:** D features frozen.

---

### DAY 26 — Saturday, 9 Jan 2027 (Testing & Bug Fixing Day 1: Fresh Install & Scale Stress)

#### Member A
* **Tasks:** Test clean laptop install (`git clone` -> `venv` -> `pip install` -> `schema.sql` -> `load_seed.py` -> `demo_scenario.py`) + fix any UI/auth/OTP bugs on branch `fix-jan9-a`.
* **Exact Files:** `requirements.txt`, `seed/seed_users.py`, `routers/auth_router.py`, `routers/donors_router.py`, `templates/*`
* **Step-by-step:** Log any fresh-setup issue and patch cleanly.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "fix(A): resolve fresh-setup, UI, and OTP/donor bugs"` -> merge to `main`.
* **Tests & Edge Cases:** Brand-new DB boots cleanly without errors.
* **Done When:** Fresh clone & UI boot with 0 errors.

#### Member B
* **Tasks:** Regression-test 8-Q opening assessment, capacity bounds, camp close cleanup, same-day duplicate, restricted/unlisted queues, 2-day inactivity, and 6,377-row pagination against live PostgreSQL.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `routers/automation_router.py`
* **Step-by-step:** Fix any browser/API edge bug on `fix-jan9-b`.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(B): patch camp/assessment/pagination/automation bugs"` -> merge to `main`.
* **Tests & Edge Cases:** All B unit & browser checks pass.
* **Done When:** Zero open B bugs.

#### Member C
* **Tasks:** Stress-test `/priority/run` (`execute_values`), QRF retraining, Forecast vs Actual, and Leaflet map response times across `6,377` shelters (confirming open-camp default stays `< 1s` on mobile).
* **Exact Files:** `routers/dashboard_router.py`, `routers/priority_router.py`, `engines/forecast_engine.py`
* **Step-by-step:** Profile queries and fix any slow query.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(C): optimize dashboard/priority queries at state scale"` -> merge to `main`.
* **Tests & Edge Cases:** Dashboard & priority pages render in `< 1s`.
* **Done When:** Zero open C bugs.

#### Member D
* **Tasks:** Stress-test `ThreadedConnectionPool`, concurrent `run_allocation()`, expired perishable FEFO batches, rule-based transfers, and `stock_movements` audit parity.
* **Exact Files:** `database.py`, `engines/allocation_engine.py`, `engines/transfer_engine.py`, `routers/stock_router.py`
* **Step-by-step:** Fix any lock/pool edge case on `fix-jan9-d`.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(D): resolve pool/transfer/allocation concurrency bugs"` -> merge to `main`.
* **Tests & Edge Cases:** `SUM(stock_movements) == stock.qty_available` 100%.
* **Done When:** Zero open D bugs.

---

### DAY 27 — Sunday, 10 Jan 2027 (Testing & Bug Fixing Day 2: Multi-Device Phone HTTPS & QR Stress Test)

#### Member A
* **Tasks:** Test `cloudflared` HTTPS tunnel + session expiry + all 4 roles logged in across 2 phones and 1 laptop simultaneously; fix any cookie/CSS/UI bug across the 28 templates.
* **Exact Files:** `deps.py`, `routers/auth_router.py`, `templates/*`, `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Verify multi-device HTTPS navigation and mobile camera access.
* **Dependencies:** Coordinated test with B, C, D.
* **Branch & Commit:** `git commit -m "fix(A): harden multi-device HTTPS cookie and mobile UI"` -> merge to `main`.
* **Tests & Edge Cases:** Zero session clashes or mid-form `500`s.
* **Done When:** Multi-device HTTPS test smooth.

#### Member B
* **Tasks:** Stress-test officer workflow & `camp_qr_scan.html` under Android Chrome / iOS Safari + low-light conditions + manual fallback.
* **Exact Files:** `templates/camp_qr_scan.html` (coord with A), `tests/test_requests.py`
* **Step-by-step:** Verify wrong-camp `403`, double-scan `409`, and cancelled allocation `400` banners read clearly on mobile.
* **Dependencies:** Pairs with A & D.
* **Branch & Commit:** `git commit -m "fix(B): refine phone scanner alerts and officer form feedback"` -> merge to `main`.
* **Tests & Edge Cases:** Rear camera scan completes in `< 3s`.
* **Done When:** Reliable mobile QR delivery confirmation.

#### Member C
* **Tasks:** Test `demo_scenario.py --reset` after messy multi-device testing to verify exact clean restoration with 6,377 camps intact.
* **Exact Files:** `seed/demo_scenario.py`, `tests/test_flow.py`
* **Step-by-step:** Dirty DB -> `--reset` -> `test_flow.py` -> assert exact counts.
* **Dependencies:** Uses `main`.
* **Branch & Commit:** `git commit -m "fix(C): ensure demo_scenario reset clears all transient artifacts"` -> merge to `main`.
* **Tests & Edge Cases:** Repeated resets 100% deterministic.
* **Done When:** Demo reset bulletproof.

#### Member D
* **Tasks:** Verify printable QR slips, FEFO perishables, and hub transfer updates reflect live across Hub Cockpit & Camp Supplies Coming during multi-device run.
* **Exact Files:** `routers/allocation_router.py`, `routers/stock_router.py`
* **Step-by-step:** Confirm live QR scan immediately updates Hub Dispatch & Camp Supplies tabs.
* **Dependencies:** Pairs with B & A.
* **Branch & Commit:** `git commit -m "fix(D): sync live dispatch and delivery states across hub and camp APIs"` -> merge to `main`.
* **Tests & Edge Cases:** `test_qr.py` passes 100%.
* **Done When:** Live laptop-to-phone supply loop 100% verified.

---

### DAY 28 — Monday, 11 Jan 2027 (Testing & Bug Fixing Day 3: Full Edge-Case Matrix Verification)

#### Member A
* **Tasks:** Run and verify all A edge-case tests (`test_auth.py`, `test_donations.py`, `test_normalization.py`) and fix any failure.
* **Exact Files:** `tests/test_auth.py`, `tests/test_donations.py`, `tests/test_normalization.py`
* **Step-by-step:** `python -m unittest -v tests/test_auth.py tests/test_donations.py tests/test_normalization.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(A): verify all auth, donor, and normalization edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Expired OTP, stale assignment, perishable expiry, single-destination `CHECK`.
* **Done When:** 0 failures/skips.

#### Member B
* **Tasks:** Run and verify all B edge-case tests (`test_camps.py`, `test_requests.py`, `test_automation.py`) and fix any failure.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** `python -m unittest -v tests/test_camps.py tests/test_requests.py tests/test_automation.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(B): verify all camp, 8-Q, request, automation, and anomaly edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Scheduler twice, 2-day inactivity, closed camp cleanup, same-day duplicate, capacity bounds.
* **Done When:** 0 failures/skips.

#### Member C
* **Tasks:** Run and verify all C edge-case tests (`test_priority.py`, `test_forecast.py`, `test_dashboard.py`, `test_flow.py`) and fix any failure.
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`, `tests/test_flow.py`
* **Step-by-step:** `python -m unittest -v tests/test_priority.py tests/test_forecast.py tests/test_dashboard.py tests/test_flow.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(C): verify all priority, forecast, dashboard, and E2E edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Tie-break, 1,000-camp batch, cold-start fallback, empty disaster.
* **Done When:** 0 failures/skips.

#### Member D
* **Tasks:** Run and verify all D edge-case tests (`test_allocation.py`, `test_transfers.py`, `test_qr.py`) and fix any failure.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** `python -m unittest -v tests/test_allocation.py tests/test_transfers.py tests/test_qr.py`.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "test(D): verify all allocation, transfer, pool, and QR edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Concurrency locks, own-camp protection vs override, inactive transfer, QR double-scan.
* **Done When:** 0 failures/skips.

---

### DAY 29 — Tuesday, 12 Jan 2027 (Testing & Bug Fixing Day 4: Final Bug Closure & Test Lock)

#### Member A
* **Tasks:** Final security & repo hygiene check (0 secrets tracked, `DEV_BYPASS_LOGIN=false`, all migrations clean, full `unittest discover -s tests` green) -> push `main`.
* **Exact Files:** `.gitignore`, `.env.example`, `config.py`
* **Step-by-step:** Inspect `git status` & merge final lock commit.
* **Dependencies:** All PRs merged.
* **Branch & Commit:** `git commit -m "chore(A): final pre-doc security and config lock"` -> push `main`.
* **Tests & Edge Cases:** Full suite passes 100%.
* **Done When:** **0 known bugs** across codebase.

#### Member B
* **Tasks:** Final check of camp, 8-Q opening, request, automation, and pagination tests on locked `main`.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Pull `main` and run `unittest discover -s tests`.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Minor test polish only if needed.
* **Tests & Edge Cases:** Full suite passes.
* **Done When:** Clean tree.

#### Member C
* **Tasks:** Final `demo_scenario.py --reset` + full `unittest discover -s tests -v` run; capture exact final test count & QRF metrics for Day 30 docs.
* **Exact Files:** `tests/test_flow.py`, `seed/demo_scenario.py`
* **Step-by-step:** Run reset + full verbose test run and save observed counts.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Minor demo polish only if needed.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Final numbers verified.

#### Member D
* **Tasks:** Final check of `database.py` pool, `hubs`, `stock`, `transfers`, `allocation`, and `qr` routes on locked `main` (`localhost` + HTTPS).
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Pull `main` and run full suite.
* **Dependencies:** Merged `main`.
* **Branch & Commit:** Minor polish only if needed.
* **Tests & Edge Cases:** Full suite passes.
* **Done When:** Codebase locked for Docs & Rehearsals (13–14 Jan).

---

### DAY 30 — Wednesday, 13 Jan 2027 (Documentation Day)

#### Member A
* **Tasks:** Update `README.md`, `docs/NORMALIZATION_NOTES.md` (`001–004`), `docs/HTTPS_DEMO_SETUP.md`, and finalize `docs/UI_ARCHITECTURE_PLAN.md` (`28` templates) & placeholder disclosures (`SAW_WEIGHTS`, Sphere norms, synthetic QRF data).
* **Exact Files:** `README.md`, `docs/NORMALIZATION_NOTES.md`, `docs/HTTPS_DEMO_SETUP.md`
* **Step-by-step:** Confirm every link and setup command matches locked code; re-run full `unittest` afterwards.
* **Dependencies:** Code locked Day 29.
* **Branch & Commit:** `git commit -m "docs(A): finalize README, normalization report, and HTTPS setup guide"` -> merge & push `main`.
* **Tests & Edge Cases:** Docs commit leaves tests 100% green.
* **Done When:** Teammate verifies setup steps cleanly.

#### Member B
* **Tasks:** Update [docs/DisasterRelief_Team_Guide.md](file:///c:/Users/alina/OneDrive/Desktop/Main/relief-coordination-system/docs/DisasterRelief_Team_Guide.md) Change Log + document Camp Opening 8-Question Factual Assessment, cited Sphere Handbook 2018 norms, 6 AM Automation, and Anomaly-Aware Triage for report/viva.
* **Exact Files:** `docs/DisasterRelief_Team_Guide.md`, `VIVA_PREP.md` (or viva notes)
* **Step-by-step:** Check all documented routes match `/docs` OpenAPI schema.
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(B): update Team Guide contracts and Member B viva documentation"` -> merge & push `main`.
* **Tests & Edge Cases:** Route table 100% accurate.
* **Done When:** B docs complete.

#### Member C
* **Tasks:** Finalize `docs/DEMO_SCRIPT.md`, `docs/FORECAST_EVAL.md` (exact synthetic vs pilot MAE, pinball loss, 80% coverage + 1,000-camp batch latency), and Admin Dashboard / Leaflet Map documentation.
* **Exact Files:** `docs/DEMO_SCRIPT.md`, `docs/FORECAST_EVAL.md`
* **Step-by-step:** Run `demo_scenario.py --reset` and walk `DEMO_SCRIPT.md` line-by-line.
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(C): finalize DEMO_SCRIPT.md and FORECAST_EVAL.md"` -> merge & push `main`.
* **Tests & Edge Cases:** All metrics match `forecast_engine.py` output.
* **Done When:** Any teammate can run full demo from `DEMO_SCRIPT.md`.

#### Member D
* **Tasks:** Document Fair Priority-Weighted Allocation, Own-Camp Protection (Rule 3) vs Emergency Override (Rule 4), Nearest Reachable Hub (Rule 5), Perishable FEFO Batches, Connection Pooling, and Rule-Based Transfers (`suggested -> approved -> dispatched -> completed`) with a worked numeric example matching `test_allocation.py`.
* **Exact Files:** `docs/ALLOCATION_AND_TRANSFERS.md`
* **Step-by-step:** Verify worked numeric example matches unit test assertions 1:1.
* **Dependencies:** Code locked.
* **Branch & Commit:** `git commit -m "docs(D): document fair allocation, FEFO, pooling, and rule-based transfers"` -> merge & push `main`.
* **Tests & Edge Cases:** Full test suite passes.
* **Done When:** D documentation pushed cleanly.

---

### DAY 31 — Thursday, 14 Jan 2027 (Full Dress Rehearsal & Backup Packaging)

#### Member A
* **Tasks:** Lead **Rehearsal #1** (HTTPS phone + laptop) and **Rehearsal #2** (`localhost` fallback), acting as Admin + Donor; package offline USB/zip backup + `pg_dump` database dump.
* **Exact Files:** `docs/DEMO_SCRIPT.md` (timing notes only if needed)
* **Step-by-step:** Run `python seed/demo_scenario.py --reset`, run 10-minute timed rehearsal twice, verify USB backup & `pg_dump`.
* **Dependencies:** All 4 members together.
* **Branch & Commit:** Push tiny doc timing tweaks if needed.
* **Tests & Edge Cases:** Practice switching cleanly to `localhost` manual QR fallback if tunnel drops.
* **Done When:** Both rehearsals finish under time limit with 0 errors.

#### Member B
* **Tasks:** Present Officer & Automation segment in Rehearsals #1 and #2 (OTP invite -> 8-Q camp opening -> headcount rise -> 6 AM Run Now -> anomaly explanation -> emergency -> phone `jsQR` scan -> direct camp donation receipt).
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Test actual demo phone camera + prepare viva answers on 8-Q factual assessment, Sphere norms, and non-blocking anomaly triage.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Rehearse manual QR fallback.
* **Done When:** Officer walkthrough smooth in both rehearsals.

#### Member C
* **Tasks:** Present Priority, QRF Forecasting, Admin Dashboard, Leaflet Map, and Demo Reset in Rehearsals #1 and #2.
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Run `demo_scenario.py --reset` cleanly before Rehearsal #1 and #2; explain QRF ranges (`low / median / high`) & synthetic-vs-pilot labeling.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Explain SAW deterministic ranking vs QRF prediction intervals cleanly.
* **Done When:** Dashboard, map, and reset run smoothly in both rehearsals.

#### Member D
* **Tasks:** Present Offices/Hubs, Perishable Stock Batches, Rule-Based Transfers, Fair Priority-Weighted Allocation, and QR Dispatch in Rehearsals #1 and #2.
* **Exact Files:** None (rehearsal only).
* **Step-by-step:** Demonstrate hub surplus receipt, transfer lifecycle, fair shortage split, and printing QR slip for B's phone.
* **Dependencies:** Coordinated rehearsal.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Rehearse viva answers on Rule 3 own-camp priority, Rule 4 emergency override, Rule 7 PuLP stretch, and `ThreadedConnectionPool`.
* **Done When:** Full hub & allocation walkthrough passes cleanly in both rehearsals.

---

### DAY 32 — Friday, 15 Jan 2027 (FINAL SUBMISSION DAY)

#### Member A
* **Tasks:** Run pre-submission verification (`git status` clean, `origin/main` synced, `python -m unittest discover -s tests` passing, `demo_scenario.py --reset` run cleanly, `cloudflared` HTTPS tunnel + `localhost` fallback ready); submit repository link, `pg_dump`, and project report.
* **Exact Files:** Submission package only.
* **Step-by-step:** Verify laptop battery, hotspot backup, PostgreSQL running, and clean demo state 30 minutes before evaluation.
* **Dependencies:** Team ready.
* **Branch & Commit:** Final clean `main` already pushed on 14 Jan.
* **Tests & Edge Cases:** Final `unittest` prints `OK`.
* **Done When:** Project submitted and live demo delivered successfully.

#### Member B
* **Tasks:** Prepare phone browser logged in for Camp Officer + `jsQR` scan segment and present Member B modules (Catalog, 8-Q Camp Assessment, Automation, Anomaly Triage, Phone QR UI) during evaluation.
* **Exact Files:** Submission package only.
* **Step-by-step:** Confirm phone battery, HTTPS camera permissions, and backup manual QR token ready.
* **Dependencies:** A's server & tunnel running.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** Backup fallback ready.
* **Done When:** Evaluation demo & viva completed.

#### Member C
* **Tasks:** Present SAW Priority, QRF Demand Forecasting, Admin Dashboard, Leaflet Map, and live `demo_scenario.py --reset` if requested by evaluators.
* **Exact Files:** Submission package only.
* **Step-by-step:** Keep `FORECAST_EVAL.md` & `DEMO_SCRIPT.md` open for viva questions.
* **Dependencies:** Server running.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Evaluation demo & viva completed.

#### Member D
* **Tasks:** Present Permanent Offices, Active Disaster Hubs, Perishable Batches, Rule-Based Transfers, Fair Allocation, Pooling/Concurrency, and QR Dispatch during evaluation.
* **Exact Files:** Submission package only.
* **Step-by-step:** Keep `hub_transfers` & `stock_movements` audit ledger views open to demonstrate ACID stock reservation.
* **Dependencies:** Server running.
* **Branch & Commit:** None.
* **Tests & Edge Cases:** All tests green.
* **Done When:** Evaluation demo & viva completed.
