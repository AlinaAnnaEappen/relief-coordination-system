# Phase 2 Team Working Plan (8 Dec 2026 – 1 Jan 2027)

> **Starting Point (as of 7 Dec 2026):** **Task 1 (Database Normalization + Authentic 6,377 Kerala Camps)** is **DONE** and merged into `main` (`f2a9c6b`). Offline PWA Sync has been **removed** from scope. **Fair priority-weighted allocation** replaces greedy allocation.
> **Timeline:** **25 days total** (**8 Dec – 1 Jan**), split into **3 Parts (Targets)** plus a **3-day final buffer (30 Dec – 1 Jan)**.

---

## 1. The 3-Part Target Structure

| Part | Dates | Days | Target ("Done When...") |
|---|---|---|---|
| **PART 1: Auth, UI & Fair Core** | **8 Dec – 14 Dec** | Days 1–7 | Real login ON (`DEV_BYPASS_LOGIN=false`), all pages share phone-first Tailwind `base.html`, Donor -> Hub -> Stock flow works end-to-end, Fair priority-weighted allocation + concurrency locks pass tests, and item approval / unlisted item prep is complete. |
| **PART 2: Automation, ML Forecasting & QR Delivery** | **15 Dec – 22 Dec** | Days 8–15 | 6 AM Sphere-norm draft automation + "Run Now" + 2-day inactivity carry-forward work; QRF demand forecasting (`quantile-forest`) trained on labeled synthetic data + baseline fallback + evaluation metrics; non-blocking anomaly triage prompt works; phone QR scanning (`jsQR` over HTTPS) verifies delivery to `delivered`. |
| **PART 3: Dashboard, Map, Demo Mode & Buffer** | **23 Dec – 1 Jan** | Days 16–25 | **23–29 Dec:** Admin dashboard (priority, stock, pending/delivered, forecast vs actual, flags, Leaflet map), all 15 edge cases tested, 1-command Disaster Demo Mode (`seed/demo_scenario.py`), expanded E2E `test_flow.py`.<br>**30 Dec – 1 Jan (Buffer):** Bug fixes, code freeze, laptop + phone HTTPS dry runs. |

---

## 2. Individual Member Ownership (Zero Merge-Conflict Rules)

To let all 4 members work in parallel on the same timeline without overwriting each other's files:
* **Only Member A** edits `main.py`, `config.py`, `deps.py`, `schema.sql`, `migrations/*`, `requirements.txt`, and `templates/base.html`.
* Each member works on their own branch per task/part, commits small verified changes, and runs `python -m unittest discover -s tests` after every commit.

| Member | Core Focus | Exclusive Files Owned |
|---|---|---|
| **Member A** | Auth, Roles, Session Security, Donors, Base Layout, HTTPS Setup | `main.py`, `config.py`, `deps.py`, `requirements.txt`, `migrations/*`, `routers/auth_router.py`, `routers/donors_router.py`, `seed/seed_users.py`, `templates/base.html`, `login.html`, `admin_users.html`, `donor_form.html`, `donor_history.html`, `admin_donations.html`, `static/style.css`, `tests/test_auth.py`, `tests/test_donations.py`, `docs/HTTPS_DEMO_SETUP.md` |
| **Member B** | Catalog Admin, Camp/Request Edge Rules, 6 AM Automation, Anomaly UI, Phone QR Scan UI | `routers/items_router.py`, `routers/camps_router.py`, `routers/requests_router.py`, `engines/norms_engine.py`, `routers/automation_router.py`, `templates/items.html`, `camp_*.html`, `request_*.html`, `camp_qr_scan.html`, `tests/test_camps.py`, `tests/test_requests.py`, `tests/test_automation.py` |
| **Member C** | QRF Demand Forecasting, Admin Dashboard & Leaflet Map, Demo Mode, E2E Tests | `engines/priority_engine.py`, `engines/forecast_engine.py`, `routers/priority_router.py`, `routers/dashboard_router.py`, `templates/admin_priority.html`, `admin_dashboard.html`, `seed/demo_scenario.py`, `tests/test_priority.py`, `tests/test_forecast.py`, `tests/test_dashboard.py`, `tests/test_flow.py`, `docs/DEMO_SCRIPT.md` |
| **Member D** | Fair Allocation, Row Locks, Closed-Camp Cleanup, QR Token & Delivery Verification API, Hub Stock | `engines/allocation_engine.py`, `routers/hubs_router.py`, `routers/stock_router.py`, `routers/allocation_router.py`, `templates/hub_list.html`, `hub_dashboard.html`, `allocation_results.html`, `tests/test_allocation.py`, `tests/test_qr.py` |

---

## 3. Dependencies & Overlaps ("Who Must Finish Before Whom")

This table tells each member when they can work completely independently (**Parallel**) and when one person must finish a contract before another person integrates (**Handoff**).

| # | Blocker / Producer | Unlocks / Consumer | Deadline | How They Work Without Blocking Before Deadline |
|---|---|---|---|---|
| **D1** | **Member A:** `auth_router.py`, `seed_users.py` (real bcrypt), `deps.py` session expiry | **B, C, D:** Real role testing with `DEV_BYPASS_LOGIN=false` | **End of Day 2 (9 Dec)** | On Days 1–2, B/C/D keep `DEV_BYPASS_LOGIN=true` or `TestClient` session cookies while building their logic. |
| **D2** | **Member A:** `templates/base.html` (Tailwind CDN, role navbar, `{% block content %}`, status badge & emergency button classes) | **B, C, D:** Restyle all 12 role templates to match `base.html` | **End of Day 3 (10 Dec)** | On Days 1–3, B/C/D build backend Python logic. Once `base.html` merges on Day 3, all 3 restyle their templates in parallel on Days 4–6. |
| **D3** | **Member A:** `main.py` router mounts (`auth`, `donors`, `automation`, `dashboard`) + migration `003` for new Phase 2 columns | **B & C:** Live routes for automation & dashboard | **Day 1 (8 Dec)** / **Day 8 (15 Dec)** | A pre-registers router stubs in `main.py` early or adds 1 line when B/C create the router file—nobody else touches `main.py`. |
| **D4** | **Member A:** `POST /donations` (donor offers items -> `hub_assigned`) | **Member D:** Full Donor -> Hub Receive -> `stock_movements` test | **End of Day 6 (13 Dec)** | D's `receive_donation` is already built; D writes unit tests with sample rows first, then integrates with A on Day 7. |
| **D5** | **Member B:** Draft & approval schema contract (`is_draft`, `auto_generated`, `requires_approval`, `unlisted_item_requests`) | **Member D:** Allocation must skip unconfirmed drafts and unapproved items | **End of Day 8 (15 Dec)** | D builds fair proportional allocation + row locks on Days 1–5; adds the 2-line filter for confirmed/approved items on Day 9. |
| **D6** | **Member C:** Pure `forecast_camp_item(camp, item_id, history) -> {low, median, high, source}` API/function | **Member B:** Anomaly triage check & non-blocking reason modal on `request_form.html` | **End of Day 11 (18 Dec)** | B builds the draft UI and norms engine on Days 8–10; plugs into C's forecast function on Days 12–13. |
| **D7** | **Member D:** Signed QR token + `POST /allocation/{id}/deliver` + **Member A:** `cloudflared` HTTPS setup doc | **Member B:** Phone `jsQR` camera scan page (`camp_qr_scan.html`) live test | **End of Day 13 (20 Dec)** | B designs `camp_qr_scan.html` layout on Day 13 using a mock token; tests real phone camera scan over HTTPS on Days 14–15. |
| **D8** | **A, B, D:** All flags & metrics ready (donations, anomaly flags, inactive officer flags, unlisted queue, QR delivered status) | **Member C:** Admin Dashboard + Leaflet Map + 1-Command Demo Mode (`seed/demo_scenario.py`) | **End of Day 15 (22 Dec)** | C builds dashboard skeleton & Leaflet map from existing tables on Days 16–17, then wires B's anomaly/inactivity panels on Day 18. |

---

## 4. Detailed Schedule by Part (8 Dec 2026 – 1 Jan 2027)

### PART 1: Foundation, Auth, Base UI & Fair Core (8 Dec – 14 Dec)

| Day / Date | Member A (Auth, Donors, Base UI) | Member B (Catalog, Camps, Requests) | Member C (Priority, Forecast Prep) | Member D (Fair Allocation, Stock, Locks) |
|---|---|---|---|---|
| **Day 1 (8 Dec)** | Build `routers/auth_router.py` (`/login`, `/logout`, `/me`, `/register-donor`, `/admin/users`) + `seed/seed_users.py` (real bcrypt hashes). | Add DB `POST /items`, `PUT /items/{id}` (admin only) in `items_router.py` + `requires_approval` / unlisted item flags design. | Verify `priority_router.py` uses `deps.require_role` cleanly; add tie-break & closed-camp unit tests to `test_priority.py`. | Design priority-weighted proportional allocation (`plan_allocation_fair`) in `engines/allocation_engine.py` (Hamilton largest-remainder by SAW score). |
| **Day 2 (9 Dec)** | Build `login.html`, `admin_users.html`, session-expiry handling in `deps.py`, and `tests/test_auth.py`. Turn `DEV_BYPASS_LOGIN=false` in `.env.example`. **-> Unlocks D1.** | Add `POST /camps/{id}/close` (or status='closed' handler) + duplicate same-day request check in `requests_router.py`. | Collect published Sphere Handbook 2018 / NDMA norms with citations (with B) for synthetic training generator. | Implement fair proportional allocation + update `tests/test_allocation.py` for fair split, partial allocation, and zero-stock cases. |
| **Day 3 (10 Dec)** | Build Tailwind CDN `templates/base.html` (phone-first navbar per role, large buttons, status badges, emergency button) + `static/style.css`. **-> Unlocks D2.** | Test `camp_officer` real login & 403 cross-camp boundaries; finish unlisted item request queue backend (`unlisted_item_requests`). | Test `admin` real login on `/priority/latest`; build synthetic dataset generator script (labeled `is_synthetic=True`). | Add deterministic `SELECT ... FOR UPDATE` row locks in `run_allocation()` (no double-allocation under concurrent admins) + closed-camp cleanup. |
| **Day 4 (11 Dec)** | Build `routers/donors_router.py` (`POST /donations` auto-assigning district hub, `GET /donations`, `POST /donations/{id}/assign-hub`). | Restyle `items.html`, `camp_list.html`, `camp_form.html`, `camp_update.html` to phone-first Tailwind extending `base.html`. | Convert `admin_priority.html` from standalone HTML to extend `base.html` with mobile-friendly cards/table. | Restyle `hub_list.html` & `hub_dashboard.html` with phone-first Tailwind extending `base.html`. |
| **Day 5 (12 Dec)** | Build `donor_form.html`, `donor_history.html`, `admin_donations.html` (showing `acceptance_rule`, hiding camps from donors). | Restyle `request_form.html`, `request_list.html`, `request_detail.html`, `camp_allocations.html` (clear badges, big touch targets). | Polish `admin_priority.html` & start `quantile-forest` training script (`engines/forecast_engine.py` prototype). | Restyle `allocation_results.html` + write simultaneous allocation concurrency test in `tests/test_allocation.py`. |
| **Day 6 (13 Dec)** | Write `tests/test_donations.py` (negative qty, duplicate items, district routing, RBAC). **-> Unlocks D4.** | Add absurd-quantity sanity caps & `test_requests.py` coverage for approval + unlisted + same-day duplicate edge cases. | Evaluate baseline vs QRF prototype (MAE, pinball loss, interval coverage) on synthetic data. | Verify `POST /hub/donations/{id}/receive` with A's new `donors_router.py` + test double-receive idempotency. |
| **Day 7 (14 Dec)**<br>**PART 1 GATE** | Merge A's Part 1 branch -> `main`; verify full login + donor flow on all 4 roles. | Merge B's Part 1 branch -> `main`; verify all B pages on phone viewport width. | Merge C's Part 1 branch -> `main`; run full test suite across repo. | Merge D's Part 1 branch -> `main`; run Donor -> Hub -> Fair Allocation integration test. |

---

### PART 2: Automation, ML Forecasting & QR Delivery (15 Dec – 22 Dec)

| Day / Date | Member A (Migrations, Security, HTTPS) | Member B (6 AM Automation, Anomaly UI, QR UI) | Member C (QRF ML Forecasting) | Member D (QR Backend & Allocation Filters) |
|---|---|---|---|---|
| **Day 8 (15 Dec)** | Write `migrations/003_phase2_features.sql` (draft/auto_generated/anomaly columns on `requests`/`request_items`, `unlisted_item_requests`, `qr_token` on `allocations`, `delivered_at`) + register new routers in `main.py`. | Build `engines/norms_engine.py` using cited Sphere Handbook 2018 / NDMA per-person quantities (no fake claims; unstandardized items marked officer-requested) + draft generator. **-> Unlocks D5.** | Finalize `engines/forecast_engine.py` training pipeline (`quantile-forest` `q=0.1/0.5/0.9` -> low/median/high) + Sphere baseline fallback for cold-start camps. | Update `allocation_engine.py` so unconfirmed drafts and `awaiting_approval` items are excluded until confirmed/approved. |
| **Day 9 (16 Dec)** | Review `003` migration on live DB (preserve 6,377 camps); test `admin` user management & session-expiry mid-form redirects. | Build `routers/automation_router.py`: 6 AM daily APScheduler/background job + idempotent `(camp_id, draft_date)` guard + **"Run Now"** button + 2-day inactivity carry-forward. | Save trained QRF model artifact + evaluation report (MAE, coverage % vs baseline); expose `forecast_camp_item()` helper & `/forecast/camp/{id}` JSON endpoint. | Build signed QR token generator (`itsdangerous` HMAC payload `{allocation_id, camp_id, nonce}`) + printable QR cards on `hub_dashboard.html`. |
| **Day 10 (17 Dec)** | Security audit of QR token signing & `require_role` guards on all new endpoints. | Add officer draft confirm/edit flow in `requests_router.py` + `tests/test_automation.py` (scheduler run-twice idempotency + 2-day inactivity flag). | Add `tests/test_forecast.py` (validates low <= median <= high, baseline fallback when history is empty, synthetic data labeling). | Build `POST /allocation/{id}/deliver` and `POST /allocation/verify-qr` (row lock `FOR UPDATE`, camp ownership check, reject double-scan & cancelled). |
| **Day 11 (18 Dec)** | Prepare free HTTPS demo guide (`docs/HTTPS_DEMO_SETUP.md` using `cloudflared` quick tunnel + local fallback). **-> Unlocks D7.** | Connect `request_form.html` & `requests_router.py` to C's `forecast_camp_item()` contract **-> Unlocks D6.** | Support B's integration with `/forecast/camp/{id}`; verify forecast ranges appear for all active items. | Write `tests/test_qr.py` (valid scan -> `delivered`, double-scan rejected, wrong-camp rejected, cancelled rejected). |
| **Day 12 (19 Dec)** | Verify `requirements.txt` includes `quantile-forest`, `qrcode`/`segno`, `apscheduler` (all free) and installs cleanly. | Build non-blocking anomaly triage prompt in `request_form.html` + store `is_anomaly` & `anomaly_reason` in DB (never blocks submission). | Expose admin API/queries for `forecast vs actual` comparison and anomaly flags. | Test full hub flow: Receive donation -> Fair allocate -> Mark dispatched -> QR generated. |
| **Day 13 (20 Dec)** | Test HTTPS tunnel on laptop + phone browser (`https://...trycloudflare.com`). | Build `templates/camp_qr_scan.html` using `jsQR` (camera scan + manual token fallback), calling D's `/allocation/verify-qr`. | Check that `delivered` allocations update camp and hub metrics cleanly. | Pair with B to test live QR scan from Hub (`hub1`) -> Camp Officer phone (`officer1`). |
| **Day 14 (21 Dec)** | Fix any auth/redirect issues seen during phone testing over HTTPS. | Write anomaly & approval queue tests in `tests/test_requests.py`. | Start `routers/dashboard_router.py` data queries (priority rank, stock per hub, pending/delivered counts). | Finalize printable QR label view & hub dispatch confirmation UX. |
| **Day 15 (22 Dec)**<br>**PART 2 GATE** | Merge A's Part 2 branch -> `main`. | Merge B's Part 2 branch -> `main` (Automation + Anomaly + QR Scan UI). | Merge C's Part 2 branch -> `main` (QRF Forecast Engine). | Merge D's Part 2 branch -> `main` (QR Verify API + Allocation Filters). |

---

### PART 3: Admin Dashboard, Map, Demo Mode & Buffer (23 Dec – 1 Jan)

| Day / Date | Member A | Member B | Member C | Member D |
|---|---|---|---|---|
| **Day 16 (23 Dec)** | Update `base.html` admin navbar links to `/dashboard` & `/automation`; verify permissions. | Build admin approval UI for `requires_approval` items & `unlisted_item_requests` queue. | Build `routers/dashboard_router.py` + `templates/admin_dashboard.html` (KPI cards, top priority list, stock per hub, pending vs delivered). | Verify hub stock aggregates & shortage reports match dashboard numbers 100%. |
| **Day 17 (24 Dec)** | Review `test_auth.py` + `test_donations.py` edge cases (session expiry, 403 pages). | Polish mobile emergency button & officer "What is coming" + QR scan navigation. | Add **Leaflet map** (camps colored by priority/status + hubs markers + popups) + **forecast vs actual** + **flagged anomalies / inactive officers** panels. | Verify coordinate precision and `dispatched`/`delivered` state transitions on dashboard. |
| **Day 18 (25 Dec)** | Light catch-up / code review day. | Verify all 15 edge cases belonging to B have both UI error messages and passing tests. | Write `tests/test_dashboard.py` + verify Leaflet map loads cleanly on mobile and desktop. | Stress-test concurrent `POST /allocation/run` calls in `tests/test_allocation.py`. |
| **Day 19 (26 Dec)** | Test fresh DB setup (`schema.sql` + `load_seed.py` vs `migrations/run_migration.py`). | Help C verify realistic officer actions for Demo Mode script. | Build `seed/demo_scenario.py` (1-command seed & reset activating real high-capacity Kerala shelters, limited hub stock, flood progression) + `docs/DEMO_SCRIPT.md`. | Verify demo hub stock & QR codes regenerate cleanly on 1-command demo reset. |
| **Day 20 (27 Dec)** | End-to-end security & RBAC sweep with `DEV_BYPASS_LOGIN=false`. | Test scripted demo steps: headcount surge -> 6 AM auto-draft -> anomaly reason -> emergency -> QR scan. | Expand `tests/test_flow.py` to test the full Phase 2 lifecycle (normalization -> auth -> 6 AM draft -> QRF -> anomaly -> fair allocation -> QR delivery). | Test shortage scenario & multi-hub fair split inside Demo Mode. |
| **Day 21 (28 Dec)** | Merge & verify clean branch state on `main`. | Run full B test suite + live phone UI check. | Merge Dashboard + Demo Mode -> `main`; run full test suite. | Run full D test suite + live hub/dispatch check. |
| **Day 22 (29 Dec)**<br>**PART 3A GATE** | Full Rehearsal #1 (Laptop + Phone over HTTPS tunnel). | Lead Officer, 6 AM draft, Anomaly & QR scan segments. | Lead Forecasting, Dashboard, Leaflet Map & Demo Reset segments. | Lead Donor -> Hub Receive, Fair Allocation & Dispatch segments. |
| **Day 23 (30 Dec)**<br>**BUFFER 1** | Fix bugs from Rehearsal #1 (auth, redirects, HTTPS). | Fix bugs from Rehearsal #1 (forms, automation, jsQR camera). | Fix bugs from Rehearsal #1 (dashboard, map, forecast display). | Fix bugs from Rehearsal #1 (allocation, stock, QR verification). |
| **Day 24 (31 Dec)**<br>**BUFFER 2** | **Code Freeze.** Verify `.env.example`, `requirements.txt`, git clean state. | Run all tests; verify phone layout on real mobile browser. | Run complete `python -m unittest discover -s tests` (0 failures) + check Demo Reset x3. | Verify clean demo reset & no negative stock / orphan rows. |
| **Day 25 (1 Jan)**<br>**BUFFER 3 / DEMO READY** | Final Rehearsal #2 (HTTPS tunnel + `localhost` local fallback). | Final dry run sign-off. | Final dry run sign-off & viva demo checklist ready. | Final dry run sign-off. |

---

## 5. Priority Cut Order (If Anything Falls Behind)

1. **Cut First:** Any stretch extras (PuLP hub-to-hub rebalancing, Malayalam UI, printable bulk PDF manifests).
2. **Cut Second:** Chart.js graphical plots on the admin dashboard (keep clean numeric Forecast-vs-Actual tables + Leaflet map).
3. **Never Cut:** Task 1 (already done), Task 2 (Real Login), Task 3 (Phone-first `base.html`), Task 4 (6 AM Automation), Task 5 (QRF Forecast), Task 6 (Anomaly Flag), Task 7 (QR Delivery), Task 8 (Donor/Hub + Fair Allocation), Task 9 Core (Dashboard + Map), Task 10 (1-Command Demo Reset), and Automated Tests.
