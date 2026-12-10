# DisasterReliefMVP — Phase 2 Team Daily Guide (10 Dec 2026 – 15 Jan 2027)

> **Project Goal:** Turn our normalized Phase 1 database into a working, disaster-scoped decision-support platform that predicts camp demand, automates 6 AM draft requisitions, fairly allocates & transfers relief supplies across temporary government-office hubs, allows donors to pledge to any open camp or active hub (including surplus & perishables with safe expiry), and verifies physical deliveries via phone QR scanning over HTTPS.
>
> **Baseline Completed (10 Dec 2026 Audit & Schema Sync):**
> The Day 1 prerequisite/audit fixes across **all 4 members** (`migrations/003_multi_disaster_and_rules.sql`, updated `schema.sql`, `deps.py`, `config.py`, `allocation_engine.py`, `hubs_router.py`, `stock_router.py`, `allocation_router.py`, `camps_router.py`, `requests_router.py`, `items_router.py`, `priority_router.py`, `seed/load_seed.py`, and **54 passing unit tests**) are **already implemented**.
> - **After `git pull`, every member MUST run once:** `python migrations/run_migration.py` (non-destructive; keeps all 6,377 camps & 222 stock rows).
> - **`DEV_BYPASS_LOGIN` stays `true` by default in `config.py` until Member A merges `auth_router.py` (`/auth/login`) on Day 4** so teammates are not locked out with HTTP `401` while developing.
> - **Timeline Summary:**
> - **10 Dec – 22 Dec 2026 (13 working days):** Multi-disaster schema migration, temporary assignments, auth/OTP, phone-first UI, donor/perishable flows, rule-based transfers, and fair priority-weighted allocation.
> - **23 Dec – 27 Dec 2026 (5 days):** **CHRISTMAS LEAVE — NO TASKS SCHEDULED.**
> - **28 Dec 2026 – 8 Jan 2027 (12 working days):** 6 AM Sphere automation, QRF demand forecasting (`quantile-forest`), anomaly triage, `jsQR` phone delivery + HTTPS tunnel, admin dashboard + Leaflet map, and 1-command Disaster Demo Mode. **All features freeze on 8 Jan 2027.**
> - **9 Jan – 12 Jan 2027 (4 working days):** Full integration testing, edge-case hardening, concurrency/QR/HTTPS phone bug fixing.
> - **13 Jan – 14 Jan 2027 (2 working days):** Final documentation, viva/demo script, and end-to-end laptop + phone rehearsals.
> - **15 Jan 2027:** **Final Submission.**

---

## 0. Feasibility & Scope Check

* **Can all requested features fit in 10 Dec 2026 – 15 Jan 2027?**
  **Yes — 25 feature days + 4 test/fix days + 2 doc/rehearsal days (32 working days total) is realistic**, because Task 1 normalization (`001`, `002`), the 6,377 authentic Kerala shelters, the 196-item catalog, and 47 passing unit tests are already done.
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

### DAY 1 — Thursday, 10 Dec 2026 (Audit Fixes & Multi-Disaster Migration Design)

#### Member A — `a-p2-migration`
* **Tasks:** Draft and verify non-destructive `migrations/003_multi_disaster_and_rules.sql` covering `disasters`, `disaster_camps`, `offices`, `disaster_hubs`, 3 temporary assignment tables, `otp_tokens`, `hub_transfers`, `donations` camp/hub/expiry columns, and `stock_batches`.
* **Exact Files:** `migrations/003_multi_disaster_and_rules.sql`, `schema.sql`
* **Step-by-step:**
  1. Checkout `a-p2-migration` from `main`.
  2. Create `disasters` (`disaster_id`, `name`, `disaster_type`, `status`, `started_at`, `ended_at`).
  3. Create `disaster_camps` (`disaster_id`, `camp_id`, `status`, operational snapshot fields moved/mirrored from `camps`, `last_supply_at`, `UNIQUE(disaster_id, camp_id)`).
  4. Create `offices` and populate from existing `hubs`; rename `hubs` -> `disaster_hubs` preserving `hub_id` 1..3 so all 222 `stock` rows stay intact.
  5. Create `camp_hub_assignments`, `camp_officer_assignments`, `hub_coordinator_assignments` with `assigned_from`, `assigned_to` (`UNIQUE ... WHERE assigned_to IS NULL`).
  6. Backfill `disaster_id = 1` for existing `requests`, `donations`, `priority_runs`, `allocation_runs`, and `camp_daily_updates`, and backfill `officer1`/`hub1` assignments before dropping `users.camp_id` and `users.hub_id`.
  7. Add `donations` (`destination_type`, `assigned_camp_id`, `expires_at`, `received_by`, single-destination `CHECK`), `donation_items.request_item_id`, `donation_items.expiry_date`, `stock_batches`, `hub_transfers`, `stock_movements.transfer_id`, and `otp_tokens`.
* **Dependencies:** None (unblocks everyone).
* **Branch & Commit:** `git checkout -b a-p2-migration` -> `git commit -m "A: add 003 multi-disaster and temporary assignment migration"`
* **Tests & Edge Cases:** Run `python migrations/run_migration.py` twice (idempotency); verify `camps = 6377`, `stock = 222`, `requests = 6`, `allocations = 3`.
* **Done When:** Migration runs twice with zero errors and zero lost rows; `schema.sql` matches `003`.

#### Member B — `b-p2-disaster-camps`
* **Tasks:** Audit and prepare `camps_router.py` and `requests_router.py` updates for `disaster_camps` and temporary `camp_officer_assignments`.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`
* **Step-by-step:**
  1. Checkout `b-p2-disaster-camps` from `main`.
  2. List every query reading `camps.status`, `camps.occupancy`, and `camps.last_supply_at` and map it to `disaster_camps` for the active `disaster_id`.
  3. Design `POST /camps/{id}/open` and `POST /camps/{id}/close` (admin opens/closes a permanent shelter for the active disaster; closing cancels open requests cleanly).
* **Dependencies:** Waits for A's `003` table names.
* **Branch & Commit:** `git checkout -b b-p2-disaster-camps` -> `git commit -m "B: prepare disaster_camps and camp close helper design"`
* **Tests & Edge Cases:** Draft test cases for closing a camp with open requests in `tests/test_camps.py`.
* **Done When:** Query map and helper signatures align 100% with A's `003` schema.

#### Member C — `c-p2-priority-disaster`
* **Tasks:** Update `priority_router.py` and `seed/load_seed.py` design for `disaster_id` and `disaster_camps`.
* **Exact Files:** `routers/priority_router.py`, `seed/load_seed.py`
* **Step-by-step:**
  1. Checkout `c-p2-priority-disaster` from `main`.
  2. Update `priority_router.py` SQL draft to pull operational snapshot fields (`occupancy`, `children_count`, ..., `last_supply_at`) from `disaster_camps` joined to `camps` where `dc.status = 'open'` and `d.status = 'active'`.
  3. Update `load_seed.py` to seed `disaster_id = 1`, `offices`, `disaster_hubs`, and `disaster_camps` (Camps 1–6 open).
* **Dependencies:** Waits for A's `003` migration.
* **Branch & Commit:** `git checkout -b c-p2-priority-disaster` -> `git commit -m "C: align priority SQL and seed loader plan with disaster_camps"`
* **Tests & Edge Cases:** Ensure `engines/priority_engine.py` pure math remains unchanged and all 5 tests in `test_priority.py` pass.
* **Done When:** `python -m unittest tests/test_priority.py` passes and SQL queries match `003`.

#### Member D — `d-p2-offices-hubs`
* **Tasks:** Prepare `hubs_router.py` and `stock_router.py` updates for `offices` + `disaster_hubs` + `stock_batches`.
* **Exact Files:** `routers/hubs_router.py`, `routers/stock_router.py`
* **Step-by-step:**
  1. Checkout `d-p2-offices-hubs` from `main`.
  2. Map `GET /hubs` to query `disaster_hubs JOIN offices JOIN districts` for the active disaster.
  3. Design `POST /offices` (create any government office) and `POST /hubs/activate` (activate an office as a hub for a disaster).
  4. Design `POST /stock/adjust` and `POST /hub/donations/{id}/receive` checks requiring `disaster_hubs.status = 'active'`.
* **Dependencies:** Waits for A's `003` migration.
* **Branch & Commit:** `git checkout -b d-p2-offices-hubs` -> `git commit -m "D: prepare offices and disaster_hubs router refactor"`
* **Tests & Edge Cases:** Inactive hub stock/donation receipt rejection cases listed for `test_allocation.py`.
* **Done When:** Draft routes and SQL match `003` with zero conflict with A/B/C.

---

### DAY 2 — Friday, 11 Dec 2026 (Complete Migration `003` & Merge Schema Foundation)

#### Member A — `a-p2-migration`
* **Tasks:** Refactor `deps.py` to remove `camp_id`/`hub_id` from cookies and resolve active disaster assignments from PostgreSQL; add `tests/test_normalization.py` checks for `003`; merge `a-p2-migration` -> `main`.
* **Exact Files:** `deps.py`, `config.py`, `tests/test_normalization.py`
* **Step-by-step:**
  1. Update `deps.py` so `session_user` stores only `{user_id, username, role}` via `URLSafeTimedSerializer` (expiry `max_age=28800`).
  2. In `get_current_user()`, query `users.active`, active `disaster_id`, `camp_officer_assignments`, and `hub_coordinator_assignments` (`assigned_to IS NULL` and within `[assigned_from, assigned_to]`).
  3. Add `SAW_WEIGHTS`, `TIME_CAP_HOURS`, `PLEDGE_EXPIRY_HOURS = 24`, `INACTIVITY_THRESHOLD_DAYS = 2`, `SAFE_PERISHABLE_MIN_DAYS = 2` to `config.py`.
  4. Update `tests/test_normalization.py` for `disasters`, `offices`, `disaster_hubs`, `disaster_camps`, and `users` without `camp_id`/`hub_id`.
* **Dependencies:** Unblocks B, C, D immediately upon merge to `main`.
* **Branch & Commit:** `git commit -m "A: resolve disaster assignments from DB in deps and update test_normalization"` -> merge `a-p2-migration` into `main` -> `python -m unittest discover -s tests`.
* **Tests & Edge Cases:** Session expiry (`BadSignature`/`SignatureExpired`), deactivated user rejected (`401`), ended temporary assignment yields `camp_id=None`.
* **Done When:** All tests pass on `main` and live DB has `003` applied with 6,377 camps + 222 stock rows intact.

#### Member B — `b-p2-disaster-camps`
* **Tasks:** Pull `main` (`003` + `deps.py`) and update `camps_router.py` and `requests_router.py` to use `disaster_camps`, `camp_hub_assignments` visibility, and `disaster_id`.
* **Exact Files:** `routers/camps_router.py`, `routers/requests_router.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. `git merge main` into `b-p2-disaster-camps`.
  2. Update `camps_router.py` so `GET /camps`, `GET /camps/{id}`, `GET/POST /camps/{id}/update`, and `PUT /camps/{id}` read/write `disaster_camps` for the active disaster and write `camp_daily_updates(disaster_id, camp_id, update_date, ...)`.
  3. Require authenticated user (`Depends(require_role("admin", "camp_officer"))`) instead of bare `get_current_user` so unauthenticated calls return `401` instead of `500`.
  4. Update `requests_router.py` (`_validate_and_save_request`) to check `disaster_camps.status = 'open'` and store `requests.disaster_id`.
* **Dependencies:** Needs A's merge on `main`.
* **Branch & Commit:** `git commit -m "B: wire camps and requests routers to disaster_camps and active disaster"`
* **Tests & Edge Cases:** Unauthenticated request returns `401`; closed/unopened camp in current disaster rejects requests; `occupancy > capacity` rejected.
* **Done When:** `test_camps.py` and `test_requests.py` pass with mocked/live DB.

#### Member C — `c-p2-priority-disaster`
* **Tasks:** Pull `main`, update `priority_router.py` and `seed/load_seed.py` for `003` tables, remove dev bypass fallback from `priority_router.py`.
* **Exact Files:** `routers/priority_router.py`, `seed/load_seed.py`, `tests/test_flow.py`
* **Step-by-step:**
  1. `git merge main` into `c-p2-priority-disaster`.
  2. Update `priority_router.py` to import `require_role("admin")` directly from `deps` and save `priority_runs.disaster_id`.
  3. Update `priority_router.py` SQL to join `disaster_camps` (`WHERE dc.disaster_id = %s AND dc.status = 'open'`).
  4. Update `seed/load_seed.py` to seed `disasters`, `offices`, `disaster_hubs`, `disaster_camps`, and `camp_hub_assignments` (Camps 1–6 assigned cleanly).
* **Dependencies:** Needs A's merge on `main`.
* **Branch & Commit:** `git commit -m "C: update priority_router and load_seed for multi-disaster schema"`
* **Tests & Edge Cases:** `POST /priority/run` returns 404 cleanly if zero camps are open in a disaster; `test_flow.py` passes.
* **Done When:** `python seed/load_seed.py --validate` and `test_priority.py` + `test_flow.py` pass.

#### Member D — `d-p2-offices-hubs`
* **Tasks:** Pull `main`, implement `offices` + `disaster_hubs` endpoints in `hubs_router.py`, and enforce active hub checks in `stock_router.py`.
* **Exact Files:** `routers/hubs_router.py`, `routers/stock_router.py`, `templates/office_list.html`, `templates/hub_list.html`
* **Step-by-step:**
  1. `git merge main` into `d-p2-offices-hubs`.
  2. Add `GET /offices` and `POST /offices` (register any government office with `office_type`, `district`, `lat`, `lon`).
  3. Update `GET /hubs` to show `disaster_hubs JOIN offices JOIN districts` for active disaster, plus `POST /hubs/activate` (activate office as hub for disaster) and `POST /hubs/{hub_id}/deactivate`.
  4. Update `stock_router.py` to reject adjustments or donation receipts on `'closed'`/`inactive` hubs (`400 Bad Request`).
* **Dependencies:** Needs A's merge on `main`.
* **Branch & Commit:** `git commit -m "D: implement offices registry, disaster_hubs activation, and active-hub stock guards"`
* **Tests & Edge Cases:** Activating the same office twice in one disaster is prevented (`UNIQUE(disaster_id, office_id)`); adjusting stock on a closed hub returns `400`.
* **Done When:** Admin can create an office, activate it as a hub, and `test_allocation.py` passes.

---

### DAY 3 — Saturday, 12 Dec 2026 (Part 1 Schema Integration & Disasters/Assignments Admin)

#### Member A — `a-p2-auth-otp`
* **Tasks:** Build `POST/GET /disasters` + `/disasters/{id}/activate` and camp-to-hub / officer / coordinator assignment endpoints; create `seed/seed_users.py` with real `bcrypt` hashes.
* **Exact Files:** `routers/auth_router.py`, `seed/seed_users.py`, `templates/admin_disasters.html`, `main.py`
* **Step-by-step:**
  1. Merge B, C, D Day-2 PRs into `main`; create `a-p2-auth-otp`.
  2. Build `seed/seed_users.py` creating `admin1` (with real `passlib`/`bcrypt` password hash) and sample test accounts (`officer1`, `hub1`, `donor1`) + active assignments for `disaster_id = 1`.
  3. Build admin disaster management endpoints (`GET /admin/disasters`, `POST /admin/disasters`, `POST /admin/disasters/{id}/activate`) ensuring at most one `'active'` disaster (or selectable active disaster).
  4. Build admin assignment endpoints (`POST /admin/camp-hub-assign`, `POST /admin/assign-officer`, `POST /admin/assign-hub-coordinator`) closing previous active assignments (`assigned_to = now()`) before inserting the new one inside one transaction.
* **Dependencies:** Integrates with B's `disaster_camps` and D's `disaster_hubs`.
* **Branch & Commit:** `git commit -m "A: add seed_users bcrypt hashes, disaster management, and temporary assignment endpoints"`
* **Tests & Edge Cases:** Reassigning a camp from Hub 1 to Hub 2 closes the old `camp_hub_assignments` row (`assigned_to = now()`) without deleting history.
* **Done When:** Admin can create a disaster, assign camps to hubs, and assign/rotate officers cleanly.

#### Member B — `b-p2-disaster-camps`
* **Tasks:** Implement `POST /camps/{id}/open` & `POST /camps/{id}/close` (cancelling open requests + planned allocations cleanly on close), plus `POST /items` & `PUT /items/{id}` (admin only) and camp `occupancy <= capacity` / `subgroup <= occupancy` checks.
* **Exact Files:** `routers/camps_router.py`, `routers/items_router.py`, `tests/test_camps.py`
* **Step-by-step:**
  1. In `camps_router.py`, add `POST /camps/{id}/close`: inside **one transaction**, set `disaster_camps.status = 'closed'`, cancel `'pending'`/`'partially_allocated'` requests, and cancel `'planned'` allocations (returning reserved hub stock via `stock_movements`).
  2. Add `POST /items` and `PUT /items/{id}` in `items_router.py` guarded by `require_role("admin")` (persisting to PostgreSQL `items` referencing `item_groups`).
  3. Add unit tests for closing a camp with open requests and admin-only item creation.
* **Dependencies:** Coordinated with D for planned-allocation stock return on camp close.
* **Branch & Commit:** `git commit -m "B: add camp open/close cleanup and admin DB item endpoints"`
* **Tests & Edge Cases:** Closing a camp cancels open requests and returns planned stock; non-admin `POST /items` returns `403`.
* **Done When:** All `test_camps.py` and `items_router` tests pass.

#### Member C — `c-p2-priority-disaster`
* **Tasks:** Audit and collect authentic published per-person quantities (Sphere Handbook 2018 / NDMA India) with exact source citations, plus synthetic history generator spec for QRF.
* **Exact Files:** `tests/test_priority.py`, `tests/test_flow.py`
* **Step-by-step:**
  1. Add unit tests to `test_priority.py` verifying closed/unopened camps in a disaster are excluded, and tie-breaking (`-score, oldest_open_request_at, camp_id`) works identically.
  2. Verify `seed/load_seed.py` populates `seed/seed_users.py` cleanly on a fresh run.
  3. Compile verified Sphere Handbook 2018 WASH/Food standards table (drinking water 2.5–3 L/person/day, basic hygiene 2–6 L, cooking 3–6 L, 1 toilet per 50 persons short-term, etc.) and mark items without published per-person norms as `PLACEHOLDER_PENDING_DDMA` or `officer_requested`.
* **Dependencies:** Coordinates norms table with Member B.
* **Branch & Commit:** `git commit -m "C: add disaster-scoped priority tests and verify load_seed with seed_users"`
* **Tests & Edge Cases:** Zero open camps in disaster; tied priority scores.
* **Done When:** `test_priority.py` and `test_flow.py` pass; cited Sphere norms ready for Member B.

#### Member D — `d-p2-offices-hubs`
* **Tasks:** Update `engines/allocation_engine.py` (`run_allocation`) to use `disaster_camps`, `disaster_hubs`, `camp_hub_assignments`, deterministic `SELECT ... FOR UPDATE` row locks, and exclude expired/non-expired camp donor pledges.
* **Exact Files:** `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Read `camp_hub_assignments` (`assigned_to IS NULL`) for the active disaster.
  2. Compute `net_needed = max(0, qty_requested - qty_allocated - active_pledged)` (where `active_pledged` comes from unexpired `'pledged'` camp donations).
  3. Add deterministic row locks (`ORDER BY hub_id, item_id FOR UPDATE` on `stock`, and `FOR UPDATE` on `request_items`) inside `run_allocation()`.
* **Dependencies:** Uses `camp_hub_assignments` and `donations` columns from A's `003`.
* **Branch & Commit:** `git commit -m "D: add disaster scope, assigned-hub preference, and row locks in allocation_engine"`
* **Tests & Edge Cases:** Simultaneous allocation test (no negative stock, no double allocation); pledged quantities skipped.
* **Done When:** `test_allocation.py` passes with concurrency & pledge-exclusion tests.

---

### DAY 4 — Sunday, 13 Dec 2026 (Auth, OTP Invite & Donor Self-Registration)

#### Member A — `a-p2-auth-otp`
* **Tasks:** Implement `routers/auth_router.py`: `/auth/login`, `/auth/logout`, `/auth/me`, admin invite with OTP (`/admin/users/invite`, `/auth/accept-invite`), donor self-registration with OTP (`/auth/register-donor`, `/auth/verify-otp`). Turn `DEV_BYPASS_LOGIN=false` in `.env.example` and `config.py` default.
* **Exact Files:** `routers/auth_router.py`, `config.py`, `templates/login.html`, `templates/accept_invite.html`, `templates/register_donor.html`, `templates/admin_users.html`, `tests/test_auth.py`
* **Step-by-step:**
  1. Generate 6-digit OTP using `secrets.randbelow(900000) + 100000`; store `bcrypt`/SHA-256 hash in `otp_tokens` (15-min expiry, max 5 attempts).
  2. Deliver OTP via free `smtplib` if `SMTP_HOST` is set in `.env`, **and** display it on the admin invite confirmation card / verification banner when `SMTP_HOST` is unset (zero-cost demo guarantee).
  3. On `POST /auth/login`: verify `bcrypt` hash, check `users.active = TRUE`, set `HttpOnly`, `SameSite=Lax` signed cookie (`{user_id, username, role}`).
  4. On `401` for HTML browsers, redirect to `/login?next=<path>&expired=1`; for JSON/API, return `HTTP 401`.
  5. Write `tests/test_auth.py` covering wrong password, expired OTP, max OTP attempts, donor registration OTP, officer invite OTP, RBAC `403`, and deactivated/unassigned user rejection.
* **Dependencies:** Unblocks real-login testing for B, C, D.
* **Branch & Commit:** `git commit -m "A: implement real bcrypt login, OTP invites, donor OTP registration, and test_auth"` -> merge to `main`.
* **Tests & Edge Cases:** Session expiry mid-form redirect; wrong OTP >5 times locked; user opens forbidden role page (`403`).
* **Done When:** All 4 roles log in via real passwords/OTP; `test_auth.py` passes with `DEV_BYPASS_LOGIN=false`.

#### Member B — `b-p2-camps-reqs`
* **Tasks:** Pull `main`; enforce same-day duplicate request prevention, `requires_approval` item status (`awaiting_approval`), unlisted item queue table/form, and `qty > 0` / absurd-quantity sanity caps.
* **Exact Files:** `routers/requests_router.py`, `migrations/004_approval_unlisted.sql` (coordinate with A to place in `migrations/`), `tests/test_requests.py`
* **Step-by-step:**
  1. Check open/same-day requests for `(disaster_id, camp_id, item_id, CURRENT_DATE)` in `_validate_and_save_request`; reject duplicates with a link to edit/view the existing request.
  2. Split items with `requires_approval = 'Yes'` into `request_items.approval_status = 'pending_approval'` (excluded from allocation until admin approves).
  3. Add unlisted item submission (`unlisted_item_requests`) routed to the admin approval queue.
  4. Reject negative, zero, and absurd quantities (e.g., `> max(10000, occupancy * 50)`).
* **Dependencies:** Coordinates `004` migration columns with A; hands approval-filter contract to D.
* **Branch & Commit:** `git commit -m "B: add same-day duplicate guard, approval flags, and unlisted item requests"`
* **Tests & Edge Cases:** Duplicate same-day request rejected; negative/zero/absurd qty rejected; approval item stays unallocated until approved.
* **Done When:** `test_requests.py` passes all new edge-case tests.

#### Member C — `c-p2-fair-tests`
* **Tasks:** Prepare synthetic training dataset generator script for `quantile-forest` (labeled `is_synthetic=True`), verify `load_seed.py` works cleanly with `DEV_BYPASS_LOGIN=false` and `seed_users.py`.
* **Exact Files:** `engines/forecast_engine.py` (data generator module), `seed/load_seed.py`
* **Step-by-step:**
  1. Generate realistic multi-day synthetic camp consumption history (`14+` days x `50+` camps x core items) from Sphere norms + occupancy + vulnerable share + damage + access + Gaussian noise, explicitly tagged `is_synthetic=True`.
  2. Verify `load_seed.py` seeds real bcrypt users via `seed_users.py`.
* **Dependencies:** None (uses Sphere norms compiled on Day 3).
* **Branch & Commit:** `git commit -m "C: add labeled synthetic demand dataset generator for QRF training"`
* **Tests & Edge Cases:** Verify zero negative demands generated and synthetic label flag present.
* **Done When:** Synthetic dataset generates reproducibly in `< 1s`.

#### Member D — `d-p2-fair-alloc`
* **Tasks:** Replace greedy `plan_allocation` with **emergencies-first, rule-3-respecting, capped fair priority-weighted proportional split** + admin emergency cross-hub override.
* **Exact Files:** `engines/allocation_engine.py`, `routers/allocation_router.py`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Implement two-tier split per item: **Tier 1 (emergency/escalated requests)** first, then **Tier 2 (standard requests)**.
  2. Within each tier, respect **Rule 3**: a hub serves its own `camp_hub_assignments` camps first; other hubs' camps can only draw from its **surplus** unless `emergency_override_approved = TRUE` by admin (**Rule 4**).
  3. Prefer nearest **reachable** hub (respecting `is_reachable` / blocked-hub flags); when total stock across allowed hubs < demand, split via capped Hamilton largest-remainder weighted by SAW `score` (**Rule 5**).
  4. Rewrite/expand `tests/test_allocation.py` for: (a) own-camp priority over outside camp, (b) emergency override with vs without admin approval, (c) fair priority-weighted split on shortage, (d) unreachable hub skipped, (e) zero stock across all hubs.
* **Dependencies:** Coordinates `emergency_override_approved` flag on `requests` with B/A.
* **Branch & Commit:** `git commit -m "D: implement emergencies-first fair proportional allocation and own-camp protection"`
* **Tests & Edge Cases:** All 5 scenarios above + immutability + concurrency tests pass.
* **Done When:** `python -m unittest tests/test_allocation.py` is 100% green.

---

### DAY 5 — Monday, 14 Dec 2026 (Rule-Based Transfers & Phone-First Base UI)

#### Member A — `a-p2-base-ui`
* **Tasks:** Build unified phone-first Tailwind CDN `templates/base.html` with role-based navbar, clear status badges, and visible emergency button; merge `auth` + `004` migrations cleanly.
* **Exact Files:** `templates/base.html`, `static/style.css`, `migrations/004_phase2_workflow_cols.sql`, `main.py`
* **Step-by-step:**
  1. Build `templates/base.html` using Tailwind CSS CDN (`https://cdn.tailwindcss.com`), responsive mobile hamburger drawer, active disaster badge in header, role-specific nav links (`admin`, `camp_officer`, `hub_coordinator`, `donor`), user/assignment pill, and sticky red **Emergency Request** button for camp officers.
  2. Define reusable status badge utility classes in `static/style.css` (`pending`, `partially_allocated`, `fulfilled`, `cancelled`, `planned`, `dispatched`, `delivered`, `pledged`, `expired`, `suggested`, `approved`).
  3. Include `004_phase2_workflow_cols.sql` (`approval_status`, `emergency_override_approved`, `is_draft`, `auto_generated`, `draft_date`, `is_anomaly`, `anomaly_reason`, `unlisted_item_requests`, `qr_token`, `delivered_at`, `delivered_by`, `is_reachable` / `camp_hub_blocks`) so B/C/D have every column ready on `main`.
* **Dependencies:** Merge `a-p2-base-ui` -> `main` by end of Day 5 so B/C/D can restyle templates cleanly on Day 6.
* **Branch & Commit:** `git commit -m "A: build phone-first Tailwind base.html and workflow columns migration 004"` -> merge to `main`.
* **Tests & Edge Cases:** All 4 roles see only their permitted navbar links; mobile viewport (`375px`) has no horizontal overflow.
* **Done When:** `base.html` and `004` are merged into `main` and all existing tests pass.

#### Member B — `b-p2-camps-reqs`
* **Tasks:** Integrate `requests_router.py` with `004` approval/emergency-override fields and add `POST /requests/unlisted` + admin approval endpoints (`POST /admin/requests/approve-item/{id}`, `POST /admin/requests/{id}/approve-override`).
* **Exact Files:** `routers/requests_router.py`, `tests/test_requests.py`
* **Step-by-step:**
  1. Ensure `emergency_override_approved` can only be set by `admin`, never by `camp_officer`.
  2. Add admin queue endpoints to approve/reject `requires_approval` request items and `unlisted_item_requests`.
  3. Test with `TestClient` under `DEV_BYPASS_LOGIN=false`.
* **Dependencies:** Pulls A's `004` migration once merged.
* **Branch & Commit:** `git commit -m "B: add admin approval and emergency override request endpoints"`
* **Tests & Edge Cases:** Officer attempting to approve own `requires_approval` item or emergency override receives `403`.
* **Done When:** `test_requests.py` passes completely.

#### Member C — `c-p2-qrf-forecast`
* **Tasks:** Implement `engines/forecast_engine.py` using `quantile-forest` (`RandomForestQuantileRegressor`) returning `{low, median, high, source}` (`q=[0.1, 0.5, 0.9]`), plus Sphere rule-based baseline fallback for cold-start camps.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Train QRF on features: `occupancy`, `vulnerable_share`, `damage_level`, `access_difficulty`, `item_group`, `day_index` on synthetic + pilot `camp_daily_updates`/`requests` data.
  2. When a camp has `< 3` historical updates (`cold_start`), return the Sphere rule-based baseline range (`[0.8*base, base, 1.3*base]`) labeled `source="baseline_fallback"`.
  3. Compute evaluation report: MAE, Pinball Loss (`0.1`, `0.5`, `0.9`), and 80% Interval Coverage (`%` of actuals inside `[low, high]`) vs baseline.
* **Dependencies:** None (pure Python + `quantile-forest`).
* **Branch & Commit:** `git commit -m "C: implement QRF forecast engine with baseline fallback and evaluation metrics"`
* **Tests & Edge Cases:** `low <= median <= high` always holds; zero-occupancy returns `0`; unknown camp triggers baseline fallback cleanly.
* **Done When:** `tests/test_forecast.py` passes and evaluation script prints MAE & interval coverage.

#### Member D — `d-p2-transfers`
* **Tasks:** Build rule-based hub-to-hub transfer engine (`engines/transfer_engine.py`) and endpoints (`POST /transfers/suggest`, `POST /transfers/{id}/approve`, `POST /transfers/{id}/dispatch`, `POST /transfers/{id}/confirm`, `POST /transfers/{id}/cancel`).
* **Exact Files:** `engines/transfer_engine.py`, `routers/hubs_router.py` (or `routers/transfers_router.py` registered by A), `tests/test_transfers.py`
* **Step-by-step:**
  1. In `suggest_transfers(disaster_id)`: compute each active hub's surplus (strictly above own assigned camps' unmet needs) and deficit (`hub_req`), match nearest active surplus hubs in the **same disaster**, and create `hub_transfers(..., status='suggested')`.
  2. `approve` (admin): lock `stock` `FOR UPDATE`, verify `from_hub` & `to_hub` are active in same disaster and stock >= qty, deduct `stock.qty_available` immediately (**reserving stock**), log `stock_movements(reason='transfer_reserve', transfer_id=...)`, set status `'approved'`.
  3. `dispatch` (source coordinator): `'approved'` -> `'dispatched'`.
  4. `confirm` (dest coordinator): `'dispatched'` -> `'completed'`, add `stock.qty_available` at `to_hub_id`, log `stock_movements(reason='transfer_in', transfer_id=...)`.
  5. `cancel` (admin): if `'approved'`, return stock to `from_hub_id` (`transfer_cancel_refund`).
* **Dependencies:** Uses `hub_transfers` from A's `003`; ask A to mount router in `main.py`.
* **Branch & Commit:** `git commit -m "D: implement rule-based hub-to-hub transfers with stock reservation"`
* **Tests & Edge Cases:** Transfer between inactive hubs rejected; transfer across different disasters rejected; double-confirm idempotent; cancelling approved transfer restores stock.
* **Done When:** `tests/test_transfers.py` passes all state-transition and lock tests.

---

### DAY 6 — Tuesday, 15 Dec 2026 (Donor Flows, Perishables & Template Restyling Part 1)

#### Member A — `a-p2-donors`
* **Tasks:** Build `routers/donors_router.py` and donor templates (`donor_requirements.html`, `donor_form.html`, `donor_history.html`, `admin_donations.html`) supporting **any open camp OR any active hub** (including surplus items and mandatory future expiry dates for perishables).
* **Exact Files:** `routers/donors_router.py`, `templates/donor_requirements.html`, `templates/donor_form.html`, `templates/donor_history.html`, `templates/admin_donations.html`
* **Step-by-step:**
  1. `GET /donor/requirements`: call `expire_stale_pledges()`, list (a) active disaster priority ranking & open camp needs (`qty_requested - qty_allocated - active_pledged > 0`), and (b) all **active hubs** in the disaster with their calculated `hub_req` (plus note that active hubs also accept **surplus items** into stock).
  2. `POST /donations`: accept `destination_type = 'camp'` (with `assigned_camp_id`, optional `request_item_id`, `expires_at` default `+24h`) OR `destination_type = 'hub'` (with `assigned_hub_id`).
  3. Enforce perishable rule: if `item.perishable IN ('Yes', 'Semi')`, require `expiry_date >= CURRENT_DATE + SAFE_PERISHABLE_MIN_DAYS`; reject expired/too-soon dates with a clear message.
  4. Enforce `qty > 0`, active items only, no duplicate item lines.
* **Dependencies:** Unlocks D's `stock_batches` hub receipt test and B's camp direct donation receipt.
* **Branch & Commit:** `git commit -m "A: build donor requirements view, camp/hub pledges, expiry, and perishable checks"`
* **Tests & Edge Cases:** Camp without open needs cannot be selected unless hub surplus; perishable without safe expiry rejected; donation cannot target both camp and hub.
* **Done When:** Donors can view priorities, pick an open camp or active hub, and pledge items cleanly.

#### Member B — `b-p2-ui-and-receipt`
* **Tasks:** Pull `main` (`base.html`); build `POST /camps/{camp_id}/donations/{donation_id}/receive` (camp officer confirms direct donation) and restyle `items.html`, `camp_list.html`, `camp_form.html`, `camp_update.html` using phone-first Tailwind classes (without changing backend logic while restyling).
* **Exact Files:** `routers/camps_router.py`, `templates/items.html`, `templates/camp_list.html`, `templates/camp_form.html`, `templates/camp_update.html`
* **Step-by-step:**
  1. Add `POST /camps/{camp_id}/donations/{donation_id}/receive` in `camps_router.py`: lock donation `FOR UPDATE`, verify camp officer assignment, reject `'expired'`/`'cancelled'`, mark `'received'`, increment `request_items.qty_allocated`, update `requests.status` and `disaster_camps.last_supply_at` inside one transaction.
  2. Restyle `items.html`, `camp_list.html`, `camp_form.html`, `camp_update.html` using Tailwind responsive cards/tables and `>= 44px` touch buttons.
* **Dependencies:** Uses `base.html` from A.
* **Branch & Commit:** `git commit -m "B: add direct camp donation receipt and restyle items/camp templates"`
* **Tests & Edge Cases:** Double-clicking receive on direct camp donation is idempotent; expired pledge cannot be received (`400`).
* **Done When:** `test_camps.py` passes and camp pages render cleanly on `375px` mobile width.

#### Member C — `c-p2-ui-and-eval`
* **Tasks:** Restyle `admin_priority.html` to extend `base.html` (preserving all SAW bars & metadata), and build forecast evaluation script comparing QRF vs baseline across synthetic + holdout data.
* **Exact Files:** `templates/admin_priority.html`, `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Convert `admin_priority.html` from standalone dark CSS to extend `base.html` with Tailwind responsive layout (keep criteria breakdown bars and weights visible).
  2. Run `forecast_engine.py` evaluation and record exact MAE, pinball loss, and 80% coverage metrics.
* **Dependencies:** Uses `base.html` from A.
* **Branch & Commit:** `git commit -m "C: extend base.html in admin_priority and add QRF evaluation metrics"`
* **Tests & Edge Cases:** Verify `/priority/latest` renders cleanly when no run exists yet and after a run.
* **Done When:** `admin_priority.html` extends `base.html` and `test_forecast.py` + `test_priority.py` pass.

#### Member D — `d-p2-ui-and-batches`
* **Tasks:** Update `POST /hub/donations/{id}/receive` in `stock_router.py` to record `stock_batches` (storing `expiry_date` for perishables and rejecting expired arrivals) and restyle `hub_list.html`, `office_list.html`, `hub_transfers.html`.
* **Exact Files:** `routers/stock_router.py`, `templates/hub_list.html`, `templates/office_list.html`, `templates/hub_transfers.html`
* **Step-by-step:**
  1. In `receive_donation`: support `destination_type = 'hub'` (`status IN ('pledged', 'hub_assigned')`), insert `stock_batches` rows when `expiry_date` is set (or non-perishable batch), increment `stock.qty_available`, and write `stock_movements(donation_id=...)`.
  2. Reject receiving an already-expired perishable item at hub (`400` with spoilage message).
  3. Restyle `hub_list.html`, `office_list.html`, `hub_transfers.html` with Tailwind extending `base.html`.
* **Dependencies:** Uses `base.html` from A.
* **Branch & Commit:** `git commit -m "D: track perishable stock_batches on hub receipt and restyle hub/transfer pages"`
* **Tests & Edge Cases:** Perishable batch with expired date rejected; double-receive idempotent.
* **Done When:** Hub receipt works for both urgent and surplus items with expiry tracking.

---

### DAY 7 — Wednesday, 16 Dec 2026 (Part 1 Integration & Donor/Fair/Transfer Tests)

#### Member A — `a-p2-donors`
* **Tasks:** Write `tests/test_donations.py` covering camp destination, hub destination (including surplus items), pledge expiry, single-destination constraint, and perishable expiry rejection; merge `a-p2-donors` -> `main`.
* **Exact Files:** `tests/test_donations.py`, `routers/donors_router.py`
* **Step-by-step:**
  1. Write unit & `TestClient` tests for all donor rules and edge cases.
  2. Fix any integration issues with B's camp receipt and D's hub receipt.
  3. Merge `a-p2-donors` into `main` after full test run.
* **Dependencies:** Integrates with B and D.
* **Branch & Commit:** `git commit -m "A: add test_donations suite for camp/hub routing, expiry, and perishables"` -> merge to `main`.
* **Tests & Edge Cases:** Expired pledge no longer reserves camp need; negative/zero qty rejected.
* **Done When:** `test_donations.py` and full suite pass on `main`.

#### Member B — `b-p2-ui-and-receipt`
* **Tasks:** Restyle `request_form.html`, `request_list.html`, `request_detail.html`, `camp_allocations.html` (showing direct camp donations + incoming hub allocations) and merge Part 1 branch -> `main`.
* **Exact Files:** `templates/request_form.html`, `templates/request_list.html`, `templates/request_detail.html`, `templates/camp_allocations.html`
* **Step-by-step:**
  1. Restyle all 4 templates to mobile-first Tailwind extending `base.html` (do not change backend logic).
  2. Display pending direct-to-camp donor pledges on `camp_allocations.html` with a **"Confirm Direct Donation Received"** button.
  3. Pull `main`, run all tests, merge `b-p2-ui-and-receipt` into `main`.
* **Dependencies:** Uses `base.html` and `donors_router.py` from A.
* **Branch & Commit:** `git commit -m "B: restyle request/allocation templates and add camp direct donation UI"` -> merge to `main`.
* **Tests & Edge Cases:** Officer only sees own camp's direct donations (`403` otherwise).
* **Done When:** All B templates extend `base.html` and full suite passes on `main`.

#### Member C — `c-p2-ui-and-eval`
* **Tasks:** Add `/forecast/camp/{camp_id}` JSON endpoint and `forecast_camp_item()` helper; merge `c-p2-ui-and-eval` -> `main`.
* **Exact Files:** `routers/priority_router.py` (or `routers/forecast_router.py`), `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Expose `forecast_camp_item(conn, disaster_id, camp_id, item_id)` returning `{low, median, high, source, model_version}`.
  2. Ensure `is_synthetic` labeling is returned cleanly so UI/admins know whether prediction comes from synthetic-trained QRF or baseline fallback.
  3. Merge into `main`.
* **Dependencies:** Unlocks Member B's anomaly check on Day 9.
* **Branch & Commit:** `git commit -m "C: expose forecast_camp_item API for anomaly triage integration"` -> merge to `main`.
* **Tests & Edge Cases:** Missing camp history falls back to Sphere baseline without raising errors.
* **Done When:** Endpoint returns valid `[low, median, high]` JSON and `test_forecast.py` passes.

#### Member D — `d-p2-transfers`
* **Tasks:** Restyle `hub_dashboard.html` and `allocation_results.html` (showing active emergency overrides, fair proportional shares, and shortages); merge `d-p2-transfers` -> `main`.
* **Exact Files:** `templates/hub_dashboard.html`, `templates/allocation_results.html`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Restyle both templates to phone-first Tailwind extending `base.html`.
  2. Add FEFO (`ORDER BY expiry_date ASC NULLS LAST`) batch deduction inside `run_allocation()` when `stock_batches` exist (skipping expired batches).
  3. Pull `main`, run full suite, merge into `main`.
* **Dependencies:** Uses `base.html` from A.
* **Branch & Commit:** `git commit -m "D: restyle hub_dashboard and allocation_results, add FEFO batch deduction"` -> merge to `main`.
* **Tests & Edge Cases:** Expired batch in `stock_batches` is excluded from allocatable stock.
* **Done When:** Full test suite passes on `main` (Part 1 Gate achieved!).

---

### DAY 8 — Thursday, 17 Dec 2026 (Daily 6 AM Automation & Norms Engine)

#### Member A — `a-p2-part2-support`
* **Tasks:** Register `automation_router` and `transfers_router` (if separate) and `dashboard_router` in `main.py`; verify `requirements.txt` includes `quantile-forest`, `scikit-learn`, `apscheduler`, `qrcode` (or `segno`), all free.
* **Exact Files:** `main.py`, `requirements.txt`
* **Step-by-step:**
  1. Create branch `a-p2-part2-support` from `main`.
  2. Add clean router mounts in `main.py` and verify `uvicorn main:app` starts cleanly.
  3. Update `requirements.txt` and verify `pip check` reports zero broken dependencies.
* **Dependencies:** Unblocks B & C router endpoints.
* **Branch & Commit:** `git commit -m "A: register Phase 2 routers in main.py and update requirements.txt"` -> merge to `main`.
* **Tests & Edge Cases:** `/health` returns 200; `/docs` lists all routes cleanly.
* **Done When:** App boots cleanly with all new dependencies installed.

#### Member B — `b-p2-automation`
* **Tasks:** Build `engines/norms_engine.py` using cited Sphere Handbook 2018 / NDMA India per-person figures (clearly labeling unstandardized items as officer-requested/placeholder) and idempotent draft generator.
* **Exact Files:** `engines/norms_engine.py`, `tests/test_automation.py`
* **Step-by-step:**
  1. Create `b-p2-automation` from `main`.
  2. Implement `compute_daily_draft_items(camp_snapshot, catalog_items)` for common daily consumables (`FW01` drinking water, `FW02` rice/staples, hygiene consumables) using cited Sphere Handbook 2018 norms; exclude durable/reusable items (`item_type != 'Consumable'`).
  3. Enforce idempotent key `(disaster_id, camp_id, draft_date)` so running the generator multiple times on the same date never creates duplicate drafts.
* **Dependencies:** Uses norms table verified with C.
* **Branch & Commit:** `git commit -m "B: implement Sphere-norm daily draft generator in norms_engine.py"`
* **Tests & Edge Cases:** Zero-occupancy camp generates no draft; running twice produces 1 draft only; reusable items excluded.
* **Done When:** `tests/test_automation.py` unit tests for `norms_engine` pass.

#### Member C — `c-p2-qrf-refine`
* **Tasks:** Persist trained QRF model artifact (`models/qrf_demand.joblib` or train-on-startup helper) and add pilot-data blending logic (weighting real `camp_daily_updates` + `requests` higher as pilot grows).
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Create `c-p2-qrf-refine` from `main`.
  2. Add `load_training_data(conn)` combining labeled synthetic rows (`is_synthetic=True`) with real historical rows (`is_synthetic=False`).
  3. Add unit test checking model retrains cleanly when real pilot rows are added.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "C: support synthetic + real pilot data blending in forecast_engine"`
* **Tests & Edge Cases:** Works cleanly when 0 real rows exist (pure synthetic + baseline fallback).
* **Done When:** `test_forecast.py` passes.

#### Member D — `d-p2-qr-backend`
* **Tasks:** Add signed QR payload generator (`itsdangerous` HMAC `{allocation_id, camp_id, disaster_id}`) + printable QR label view on `hub_dashboard.html` for dispatched allocations.
* **Exact Files:** `routers/allocation_router.py`, `templates/hub_dashboard.html`, `tests/test_qr.py`
* **Step-by-step:**
  1. Create `d-p2-qr-backend` from `main`.
  2. When `POST /allocation/{id}/dispatch` succeeds, generate and store `qr_token` on `allocations`, and add `GET /allocation/{id}/qr.png` (or inline SVG using `qrcode`/`segno`) so hub coordinators can print/display QR slips.
  3. Add `GET /allocation/{id}/qr` restricted to `admin` and owning `hub_coordinator`.
* **Dependencies:** Uses `qrcode`/`segno` added by A.
* **Branch & Commit:** `git commit -m "D: generate signed QR tokens and printable QR slips on dispatch"`
* **Tests & Edge Cases:** Re-dispatching does not overwrite/break existing valid QR token; unauthorized hub returns `403`.
* **Done When:** Dispatched allocation shows a scannable QR image on `hub_dashboard.html`.

---

### DAY 9 — Friday, 18 Dec 2026 (6 AM Scheduler, Carry-Forward & QR Verify API)

#### Member A — `a-p2-https-guide`
* **Tasks:** Write `docs/HTTPS_DEMO_SETUP.md` (free `cloudflared` quick tunnel + plain `localhost` fallback) and add `POST /auth/logout` + `GET /auth/me` tests and session-expiry edge tests.
* **Exact Files:** `docs/HTTPS_DEMO_SETUP.md`, `tests/test_auth.py`
* **Step-by-step:**
  1. Document exact Windows steps to run `uvicorn main:app --host 127.0.0.1 --port 8000` + `cloudflared tunnel --url http://127.0.0.1:8000` (zero account, free HTTPS for phone camera & QR testing) plus manual token entry fallback if internet/tunnel is down.
  2. Verify `test_auth.py` covers `GET /auth/me` without `camp_id`/`hub_id` in cookie (read fresh from DB).
* **Dependencies:** Unblocks phone QR testing on Day 11.
* **Branch & Commit:** `git commit -m "A: add free cloudflared HTTPS demo guide and verify DB-resolved /auth/me"` -> merge to `main`.
* **Tests & Edge Cases:** Stale cookie after officer reassignment immediately reflects new camp or `None`.
* **Done When:** `docs/HTTPS_DEMO_SETUP.md` is clear and `test_auth.py` passes.

#### Member B — `b-p2-automation`
* **Tasks:** Build `routers/automation_router.py`: 6 AM daily APScheduler background job + **"Run 6 AM Job Now"** admin button + 2-day inactivity carry-forward + officer **"Confirm / Edit Draft"** UI.
* **Exact Files:** `routers/automation_router.py`, `routers/requests_router.py`, `templates/request_list.html`, `tests/test_automation.py`
* **Step-by-step:**
  1. Implement `run_daily_draft_job(now=None)` inside one ACID transaction per camp:
     - For each open camp in the active disaster (`disaster_camps.status = 'open'` and `occupancy > 0`), generate draft if `(disaster_id, camp_id, today)` doesn't exist yet.
     - If yesterday's draft was never confirmed (`is_draft = TRUE`), carry forward needs and mark `auto_generated = TRUE`; if officer has had no update/confirmation for `>= 2` days (`INACTIVITY_THRESHOLD_DAYS`), set `inactive_flagged = TRUE`.
  2. Expose `POST /automation/run-now` (`admin` only) and officer `POST /requests/{id}/confirm-draft` (switches `is_draft = FALSE`, making it eligible for SAW & Allocation).
  3. Register APScheduler cron (`hour=6, minute=0`) in app lifespan/startup safely (only once).
* **Dependencies:** `allocation_engine.py` skips `is_draft = TRUE` until confirmed or carried forward (`auto_generated = TRUE` active).
* **Branch & Commit:** `git commit -m "B: add 6 AM scheduler, Run Now endpoint, draft confirmation, and inactivity carry-forward"` -> merge to `main`.
* **Tests & Edge Cases:** Running scheduler twice creates 0 duplicate drafts; 2-day inactive officer flags camp and carries draft forward.
* **Done When:** `tests/test_automation.py` passes all idempotency & inactivity tests.

#### Member C — `c-p2-qrf-refine`
* **Tasks:** Add admin forecast-vs-actual comparison helper and anomalous/inactive-officer query helpers for the upcoming dashboard.
* **Exact Files:** `engines/forecast_engine.py`, `tests/test_forecast.py`
* **Step-by-step:**
  1. Implement `get_forecast_vs_actual(conn, disaster_id)` returning camp/item predicted `[low, median, high]` vs actual `qty_requested`.
  2. Add unit test verifying forecast vs actual calculation handles zero-request items cleanly.
* **Dependencies:** Integrates with B's `is_anomaly` / `anomaly_reason` once B finishes Day 10.
* **Branch & Commit:** `git commit -m "C: add forecast_vs_actual comparison helper"` -> merge to `main`.
* **Tests & Edge Cases:** Unrequested items don't cause division by zero in percentage error calculations.
* **Done When:** `test_forecast.py` passes cleanly.

#### Member D — `d-p2-qr-backend`
* **Tasks:** Implement `POST /allocation/verify-qr` and `POST /allocation/{id}/deliver` in `allocation_router.py` with strict `FOR UPDATE` locking and `tests/test_qr.py`.
* **Exact Files:** `routers/allocation_router.py`, `tests/test_qr.py`
* **Step-by-step:**
  1. Decode and verify `qr_token` signature via `itsdangerous` (using `config.SECRET_KEY`), extracting `allocation_id` and `camp_id`.
  2. Verify currently assigned `camp_officer` belongs to `camp_id` (or user is `admin`); reject wrong camp with `403 Forbidden`.
  3. Lock `allocations` row `FOR UPDATE`:
     - If `status == 'delivered'` -> reject (`409` / clear "Already delivered" error).
     - If `status == 'cancelled'` or `'planned'` -> reject (`400` / clear message).
     - Only if `status == 'dispatched'`: set `status = 'delivered'`, `delivered_at = now()`, `delivered_by = user_id` inside one transaction!
  4. Write `tests/test_qr.py` covering valid scan, double-scan, wrong camp, cancelled allocation, planned-not-dispatched allocation, and tampered QR token.
* **Dependencies:** None.
* **Branch & Commit:** `git commit -m "D: implement QR delivery verification API and test_qr edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** All 6 QR edge cases in `tests/test_qr.py` pass.
* **Done When:** `python -m unittest tests/test_qr.py` is 100% green.

---

### DAY 10 — Saturday, 19 Dec 2026 (Anomaly-Aware Triage & QR Phone Scanner UI)

#### Member A — `a-p2-security-check`
* **Tasks:** Audit all new endpoints (`automation`, `transfers`, `donors`, `qr`) for strict `require_role` guards, CSRF/SameSite cookies, and input bounds; add RBAC negative tests.
* **Exact Files:** `tests/test_auth.py`
* **Step-by-step:**
  1. Pull `main`.
  2. Test every role against forbidden endpoints (`donor` -> `/camps`, `camp_officer` -> `/hubs` or `/transfers`, `hub_coordinator` -> `/priority/run`).
* **Dependencies:** Runs against B & D merged routes.
* **Branch & Commit:** `git commit -m "A: expand RBAC negative tests across all Phase 2 routes"` -> merge to `main`.
* **Tests & Edge Cases:** Zero `500` errors on unauthenticated or forbidden requests.
* **Done When:** Full auth/RBAC matrix passes in `test_auth.py`.

#### Member B — `b-p2-anomaly-qr-ui`
* **Tasks:** Add **Anomaly-Aware Triage** to `request_form.html` & `requests_router.py` + build `templates/camp_qr_scan.html` (`jsQR` camera scanner + manual token fallback).
* **Exact Files:** `routers/requests_router.py`, `templates/request_form.html`, `templates/camp_qr_scan.html`, `tests/test_requests.py`
* **Step-by-step:**
  1. Create `b-p2-anomaly-qr-ui` from `main`.
  2. On `POST /requests` (or AJAX pre-check): compare each requested quantity against C's `forecast_camp_item()` `[low, high]`. If outside `[low, high]` and `anomaly_reason` is empty, return a gentle non-blocking warning prompt (*"Your quantity (X) is outside the expected range [low–high]. Please add a short reason so the admin understands your situation."*), never blocking or accusing! Once submitted with reason (or flagged), save `is_anomaly = TRUE` and `anomaly_reason` for admin review.
  3. Build `templates/camp_qr_scan.html` loading `jsQR` (CDN + local static fallback copy in `static/jsQR.js` for reliability!), opening rear phone camera via `navigator.mediaDevices.getUserMedia`, scanning QR, and calling `POST /allocation/verify-qr`—plus a manual QR code paste box fallback.
* **Dependencies:** Calls C's `forecast_camp_item()` and D's `POST /allocation/verify-qr`.
* **Branch & Commit:** `git commit -m "B: add non-blocking anomaly triage and jsQR phone scanner UI"`
* **Tests & Edge Cases:** Out-of-range request without reason prompts once; with reason saves cleanly with `is_anomaly = TRUE`.
* **Done When:** `test_requests.py` passes and `camp_qr_scan.html` loads cleanly.

#### Member C — `c-p2-dashboard-prep`
* **Tasks:** Start `routers/dashboard_router.py` data queries (disaster KPIs, priority rank top-N, stock per hub, hub requirements, pending/delivered counts, active transfers).
* **Exact Files:** `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:**
  1. Create `c-p2-dashboard-prep` from `main`.
  2. Write SQL queries in `dashboard_router.py` scoped to active `disaster_id`: open camps count, total evacuees, active hubs count, stock per hub, pending/dispatched/delivered allocations, active donor pledges, suggested/in-transit hub transfers.
  3. Guard `/dashboard` with `require_role("admin")`.
* **Dependencies:** None (queries merged tables).
* **Branch & Commit:** `git commit -m "C: build admin dashboard backend queries and KPI aggregations"`
* **Tests & Edge Cases:** Empty disaster (`0` requests/allocations) renders `0` counts without crashes.
* **Done When:** `/dashboard?format=json` returns accurate counts for the active disaster.

#### Member D — `d-p2-alloc-polish`
* **Tasks:** Verify `allocation_engine.py` handles `is_draft = TRUE`, `approval_status = 'pending_approval'`, `expired` donor pledges, and `emergency_override_approved` end-to-end; add unit tests.
* **Exact Files:** `engines/allocation_engine.py`, `tests/test_allocation.py`
* **Step-by-step:**
  1. Pull `main`.
  2. Add end-to-end unit tests verifying unconfirmed drafts and unapproved items are skipped, while `auto_generated` carry-forward drafts are allocated.
* **Dependencies:** Integrates with B's draft & approval fields.
* **Branch & Commit:** `git commit -m "D: verify draft, approval, and override filters in allocation_engine"` -> merge to `main`.
* **Tests & Edge Cases:** Draft confirmed -> allocated; draft unconfirmed -> skipped; approval rejected -> skipped.
* **Done When:** `test_allocation.py` passes 100%.

---

### DAY 11 — Sunday, 20 Dec 2026 (Live HTTPS Phone Test & Part 2 Integration)

#### Member A — `a-p2-https-test`
* **Tasks:** Run Uvicorn + `cloudflared` HTTPS tunnel on laptop; verify login, camp update, and donor pledge on a real phone browser; fix any mobile CSS/redirect glitches.
* **Exact Files:** `templates/base.html`, `static/style.css`
* **Step-by-step:**
  1. Start PostgreSQL + `uvicorn main:app --host 127.0.0.1 --port 8000` + `cloudflared tunnel --url http://127.0.0.1:8000`.
  2. Test login and navigation on phone screen (`375px` width).
* **Dependencies:** Coordinates live phone QR test with B and D.
* **Branch & Commit:** `git commit -m "A: fix mobile navbar and form spacing from live phone test"` -> merge to `main`.
* **Tests & Edge Cases:** Cookie works over HTTPS tunnel (`SameSite=Lax`).
* **Done When:** Phone browser logs in and navigates all role menus smoothly.

#### Member B — `b-p2-anomaly-qr-ui`
* **Tasks:** Test live `jsQR` phone camera scan on physical/screen QR code generated by D's hub page over HTTPS; merge `b-p2-anomaly-qr-ui` -> `main`.
* **Exact Files:** `templates/camp_qr_scan.html`, `tests/test_requests.py`
* **Step-by-step:**
  1. Log in as `officer1` on phone over HTTPS.
  2. Scan Hub 1's dispatched allocation QR code on laptop screen.
  3. Confirm status flips to `delivered` and double-scan shows friendly error.
  4. Merge into `main`.
* **Dependencies:** Pairs with A (HTTPS tunnel) and D (QR generation + verify API).
* **Branch & Commit:** `git commit -m "B: verify live phone jsQR delivery scan and merge anomaly/QR UI"` -> merge to `main`.
* **Tests & Edge Cases:** Camera permission denied falls back cleanly to manual QR paste box.
* **Done When:** Real phone scan updates DB allocation to `delivered`.

#### Member C — `c-p2-dashboard-prep`
* **Tasks:** Build `templates/admin_dashboard.html` extending `base.html`: ranked priority table, stock per hub, hub requirements, pending vs delivered counts, forecast vs actual table, and flagged anomalies / inactive officers / unlisted queue panels.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`
* **Step-by-step:**
  1. Create clean Tailwind card grid + tabs/sections on `admin_dashboard.html`.
  2. Wire links to approve unlisted items, approve emergency overrides, approve suggested `hub_transfers`, and inspect inactive officers (`>= 2` days).
* **Dependencies:** Uses `base.html` from A and queries from Day 10.
* **Branch & Commit:** `git commit -m "C: build admin_dashboard.html with KPIs, forecast vs actual, and triage flags"`
* **Tests & Edge Cases:** Flagged anomalies show officer's plain explanation clearly without accusing language.
* **Done When:** `/dashboard` renders cleanly for `admin1`.

#### Member D — `d-p2-qr-live`
* **Tasks:** Verify Hub Coordinator workflow (`hub1` on laptop/phone): receive urgent & surplus donations (with expiry dates), run rule-based transfer suggestion -> admin approve -> dispatch -> confirm, and dispatch allocation for B's phone QR scan.
* **Exact Files:** `templates/hub_dashboard.html`, `templates/hub_transfers.html`
* **Step-by-step:**
  1. Test Hub 1 -> Hub 2 rule-based transfer lifecycle end-to-end.
  2. Verify QR card prints/displays legibly for phone scanning.
* **Dependencies:** Pairs with B on QR scan test.
* **Branch & Commit:** `git commit -m "D: polish hub_dashboard QR cards and transfer action buttons"` -> merge to `main`.
* **Tests & Edge Cases:** Transfer cannot be confirmed twice; closed hub blocked.
* **Done When:** Hub transfer + QR dispatch flow verified end-to-end.

---

### DAY 12 — Monday, 21 Dec 2026 (Leaflet Map & Admin Triage Panels)

#### Member A — `a-p2-polish`
* **Tasks:** Update `base.html` navbar with final links (`/dashboard`, `/admin/disasters`, `/offices`, `/hubs`, `/transfers`, `/automation`, `/donor/requirements`, `/camps/qr-scan`) scoped strictly by role; verify `403` error template rendering.
* **Exact Files:** `templates/base.html`, `templates/error.html`, `main.py`
* **Step-by-step:**
  1. Add clean custom HTML error handler for `403`/`404` for browser requests while keeping JSON errors for API clients.
  2. Verify every navbar link matches the exact role permissions.
* **Dependencies:** Coordinates route URLs with B, C, D.
* **Branch & Commit:** `git commit -m "A: finalize role navbar links and friendly 403/404 error page"` -> merge to `main`.
* **Tests & Edge Cases:** `donor` sees donor links only; `officer` sees own camp, requests, incoming supplies, QR scan, and emergency button.
* **Done When:** All 4 role menus have zero dead links and friendly `403` page.

#### Member B — `b-p2-admin-queues`
* **Tasks:** Build admin UI pages/modals for approving `requires_approval` items, `unlisted_item_requests`, and cross-hub **emergency overrides** (`Rule 4`).
* **Exact Files:** `templates/admin_approvals.html`, `routers/requests_router.py`, `tests/test_requests.py`
* **Step-by-step:**
  1. Create `/admin/approvals` (`admin` only) listing pending approval items, unlisted item requests, and emergency override requests.
  2. Wire Approve / Reject POST actions inside transactions.
* **Dependencies:** Linked from C's dashboard and A's navbar.
* **Branch & Commit:** `git commit -m "B: add admin approvals UI for restricted items, unlisted items, and emergency overrides"` -> merge to `main`.
* **Tests & Edge Cases:** Rejecting an approval item updates status cleanly without affecting other items in the same request.
* **Done When:** Admin can approve/reject all 3 queue types from UI and `test_requests.py` passes.

#### Member C — `c-p2-dashboard-map`
* **Tasks:** Add interactive **Leaflet map** (free OpenStreetMap tiles via CDN) to `admin_dashboard.html` showing active disaster camps (colored by priority tier/emergency) and active disaster hubs + camp-to-hub assignment lines.
* **Exact Files:** `templates/admin_dashboard.html`, `routers/dashboard_router.py`, `tests/test_dashboard.py`
* **Step-by-step:**
  1. Pass GeoJSON/JSON coordinates for open `disaster_camps` (plus optional toggle for standby shelters), active `disaster_hubs`, and `camp_hub_assignments` lines to `admin_dashboard.html`.
  2. Render Leaflet map (`L.map`, marker cluster or color-coded circle markers, popup showing camp name, occupancy/capacity, SAW score, assigned hub, emergency badge).
  3. Write `tests/test_dashboard.py`.
* **Dependencies:** Uses `base.html` from A.
* **Branch & Commit:** `git commit -m "C: add interactive Leaflet map to admin_dashboard and test_dashboard suite"` -> merge to `main`.
* **Tests & Edge Cases:** Map handles empty active camps (`0` markers) and malformed coordinates safely.
* **Done When:** Leaflet map renders Kerala camps & hubs cleanly on laptop and phone; `test_dashboard.py` passes.

#### Member D — `d-p2-stock-tests`
* **Tasks:** Add comprehensive tests in `tests/test_allocation.py` and `tests/test_transfers.py` covering multi-hub fair split, own-camp protection vs admin emergency override, and perishable FEFO expiration.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`
* **Step-by-step:**
  1. Pull `main` and write targeted tests for Rules 1–7.
  2. Verify zero regression across all Phase 1 + Phase 2 tests.
* **Dependencies:** Integrates with B's emergency override approval.
* **Branch & Commit:** `git commit -m "D: add allocation rule 3/4/5 and FEFO batch edge-case tests"` -> merge to `main`.
* **Tests & Edge Cases:** Own-camp stock protected when outside camp is not emergency-approved; released when admin approves override.
* **Done When:** `test_allocation.py` and `test_transfers.py` are 100% green.

---

### DAY 13 — Tuesday, 22 Dec 2026 (Pre-Break Integration Gate & Full Regression Check)

#### Member A
* **Tasks:** Pull all branches into `main`, test fresh migration `001 -> 002 -> 003 -> 004` on a copy of the database, verify `.env.example` and `DEV_BYPASS_LOGIN=false` behavior.
* **Exact Files:** `migrations/*`, `.env.example`
* **Step-by-step:** Run `python migrations/run_migration.py`, verify `6,377` camps preserved, run `python -m unittest discover -s tests`.
* **Dependencies:** Coordinates with B, C, D before Christmas break.
* **Branch & Commit:** `git commit -m "A: verify clean pre-break main merge and migration idempotency"` -> push `main`.
* **Tests & Edge Cases:** All auth, donor, and normalization tests pass.
* **Done When:** Clean `main` pushed to GitHub (`origin/main`) with 0 failing tests.

#### Member B
* **Tasks:** Test complete officer lifecycle before break: OTP invite activation -> daily update -> 6 AM Run Now -> confirm draft -> anomaly prompt -> emergency request -> direct camp donation receipt -> QR scan.
* **Exact Files:** `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py`
* **Step-by-step:** Execute every officer workflow manually and via `unittest`; fix any small UI/validation glitches found.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "B: fix pre-break officer workflow edge cases"` -> merge to `main`.
* **Tests & Edge Cases:** Same-day duplicate, capacity check, 2-day inactivity flag.
* **Done When:** All B tests pass 100%.

#### Member C
* **Tasks:** Verify QRF forecast accuracy report, priority run per disaster, and Leaflet map across all 14 districts before break.
* **Exact Files:** `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`
* **Step-by-step:** Run all C suites; document baseline vs QRF MAE & coverage numbers in `docs/FORECAST_EVAL.md` (or section for report).
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "C: verify pre-break forecast, priority, and dashboard suites"` -> merge to `main`.
* **Tests & Edge Cases:** Cold-start baseline fallback verified.
* **Done When:** All C tests pass 100%.

#### Member D
* **Tasks:** Verify full supply-side lifecycle before break: activate government office as hub -> receive donor surplus + perishable -> rule-based transfer suggest/approve/dispatch/confirm -> fair allocation -> dispatch QR -> deliver.
* **Exact Files:** `tests/test_allocation.py`, `tests/test_transfers.py`, `tests/test_qr.py`
* **Step-by-step:** Run all D tests and check `stock_movements` audit ledger matches `stock.qty_available` 1:1.
* **Dependencies:** Uses merged `main`.
* **Branch & Commit:** `git commit -m "D: verify pre-break allocation, transfer, and QR test suites"` -> merge to `main`.
* **Tests & Edge Cases:** Zero negative stock, zero double allocations.
* **Done When:** All D tests pass 100% and `main` is pushed to GitHub cleanly before break.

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
* **Dependencies:** Uses `seed_users.py` (A) and `003`/`004` schema.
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
* **Exact Files:** `migrations/004_phase2_workflow_cols.sql` (verify constraint covers all movement reasons), `tests/test_normalization.py`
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
* **Branch & Commit:** `git commit -m "A: align schema.sql 100% with migrations 001-004"` -> merge to `main`.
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
* **Tasks:** Update `README.md`, `docs/NORMALIZATION_NOTES.md` (with `003` & `004` multi-disaster/assignment/batch schema), and `docs/HTTPS_DEMO_SETUP.md`.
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
