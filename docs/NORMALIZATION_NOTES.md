# Database Normalization Explained From Scratch (`docs/NORMALIZATION_NOTES.md`)

This guide explains **what database normalization is**, **how far our project is normalized**, **what we changed in Phase 2**, and **why we kept four shortcuts on purpose**—written in plain language from the basics.

---

## Quick Summary (The Short Answer)

* **To what extent is our database normalized?**
  Our database is normalized to **Third Normal Form (3NF)** across its main design—and **Boyce-Codd Normal Form (BCNF)** for all lookup, master, and logbook tables—except for **four intentional shortcuts (intentional denormalization)** kept on purpose so stock locking, priority ranking, and emergency dispatches stay fast and bug-free.

---

## Part 1: The Basics (If You Are New to Normalization)

### 1.1 Tables, Primary Keys, and Foreign Keys
Think of a database like a set of connected Excel spreadsheets:
* A **table** stores one kind of thing (for example, `camps` stores relief camps; `items` stores relief items).
* A **Primary Key (PK)** is a unique ID number for each row (like `camp_id = 1`, `camp_id = 2`), so no two rows can be confused.
* A **Foreign Key (FK)** is a pointer from one table to another table's ID. For example, a request row stores `camp_id = 1` instead of re-typing the camp's full name and address. If you try to enter `camp_id = 999999` (a camp that doesn't exist), PostgreSQL refuses it automatically.

### 1.2 Why Do We Normalize?
If you dump everything into one giant table without rules, three annoying bugs happen:
1. **Typing Mistakes (Inconsistency):** One person types `"Alappuzha"`, another types `"Alapuzha"`. Now a search for `"Alappuzha"` misses half the camps.
2. **Update Bugs:** If `"Food & Water"` is repeated on 30 item rows and you rename it to `"Food & Drinking Water"`, you have to update all 30 rows. Miss one row and your database contradicts itself.
3. **Lost Data:** If a camp only has one row and you overwrite today's headcount over yesterday's headcount, yesterday's numbers are gone forever.

**Normalization** is a set of step-by-step cleanup rules (**1NF -> 2NF -> 3NF -> BCNF**) that prevent these bugs by giving every piece of data one clean home.

---

### 1.3 What Are 1NF, 2NF, 3NF, and BCNF? (In Plain Words)

#### First Normal Form (1NF) — "One value per box, no lists inside a cell"
* **Rule:** Every cell holds one single value (not `"rice 50kg, blanket 30"` jammed into one text box), and every table has a unique primary key.
* **In our project:**
  * Instead of putting a list of requested items inside one `requests` cell, we have a separate `request_items` table with one row per item.
  * *Small deliberate exception:* `priority_runs.weights_json` and `priority_scores.breakdown` use PostgreSQL `JSONB` on purpose to freeze an unchangeable audit snapshot of the exact weights and scores used during a run.

#### Second Normal Form (2NF) — "Don't depend on only half of a combined ID"
* **Rule:** Only matters when a table's Primary Key is made of **two columns combined** (a composite key). Every other column in that table must describe the *whole* combination, not just one half of it.
* **In our project:**
  * Almost all our tables use a single-column ID (`camp_id`, `item_id`, `request_id`), so they pass 2NF automatically.
  * Our `stock` table uses a two-column key `(hub_id, item_id)`. Its columns (`qty_available`, `updated_at`) describe how much of *that item* is in *that hub*—so they depend on the full `(hub_id, item_id)` key. **2NF is satisfied.**

#### Third Normal Form (3NF) — "No indirect chains (A -> B -> C)"
* **Rule:** Non-ID columns should depend directly on the table's Primary Key, **not on another non-ID column**.
* **Simple example from our old Phase 1 code:**
  * In Phase 1, `items` had `item_id -> group_code -> group_kind`:
    * `item_id = 1` (`Rice`) -> `group_code = 'FW'` -> `group_kind = 'core'`
  * Knowing `group_code = 'FW'` already tells you `group_kind = 'core'`. Storing `'core'` inside all 196 `items` rows was a **transitive dependency** (an A -> B -> C chain).
* **How we fixed it:** We moved `group_kind` into its own `item_groups` table (`FW -> core`). Now `items` only stores `group_code`. **That removes the chain and brings the table to 3NF.**

#### Boyce-Codd Normal Form (BCNF) — "Stricter 3NF"
* **Rule:** Every column (or group of columns) that determines another column must be a candidate key (unique identifier) of the table.
* **In our project:** Once `item_groups`, `districts`, `camp_daily_updates`, and `stock_movements` were cleaned up in Phase 2, every lookup, master, and logbook table (`districts`, `item_groups`, `items`, `hubs`, `users`, `camp_daily_updates`, `donations`, `donation_items`, `requests`, `allocation_runs`, `stock_movements`) satisfies **BCNF**.

---

## Part 2: What We Changed in Phase 2 (Before vs. After)

### 2.1 Created `item_groups` Table
* **Before:** `items` repeated `group_kind` (`core` / `extended`) on every row, and group names (`FW` = `Food & Water`) only lived in Python code.
* **After:** Created `item_groups(group_code, name, kind)` with 14 official rows (`6` core + `8` extended). `items.group_code` points to `item_groups(group_code)`, and `items.group_kind` was removed.
* **Why:** One single source of truth for item categories. Changing a group's name or kind happens in one row.

### 2.2 Created `districts` Table
* **Before:** `camps`, `hubs`, and `users` all stored plain text like `"Alappuzha"`.
* **After:** Created `districts(district_id, name)` with Kerala's 14 official districts. `camps`, `hubs`, and `users` now store `district_id` pointing to `districts`. The old text `district` columns were removed.
* **Why:** Prevents spelling mistakes (`"Alapuzha"` vs `"Alappuzha"`) and guarantees donor-to-hub matching by district never fails silently.

### 2.3 Created `camp_daily_updates` History Table
* **Before:** Every time a camp officer updated occupancy, children, elderly, pregnant, disabled, damage, or access difficulty, the `camps` row overwrote the previous day's numbers.
* **After:** Created `camp_daily_updates` with `UNIQUE (camp_id, update_date)`. Every update saves a dated history row in `camp_daily_updates` **and** refreshes the latest snapshot on `camps` inside the same transaction.
* **Why:** Keeps day-by-day historical records needed for demand forecasting (Task 5) and tracking inactive camp officers (Edge Case #11).

### 2.4 Fixed `stock_movements` Reference Columns
* **Before:** `stock_movements` had one vague column called `ref_id`. Sometimes `ref_id` meant a `donation_id`, and sometimes it meant an `allocation_runs.run_id`. Because one column pointed to two different tables, PostgreSQL could not check if the ID actually existed!
* **After:** Removed `ref_id` and added two proper nullable foreign keys:
  * `donation_id` -> points to `donations(donation_id)` (used only when `reason = 'donation_received'`)
  * `allocation_id` -> points to `allocations(allocation_id)` (used only when `reason = 'allocation'`)
  * For `'manual_adjustment'`, both are `NULL`.
* **Why:** Enforces strict database-level links (`chk_stock_movements_ref`) so every stock change traces back to a real donation or allocation.

### 2.5 Aligned `camps` with the Official Kerala Government Data
* Regenerated `seed/seed_camps.csv` directly from `docs/Monsoon-Camp-Details-ALL-Kerala.xlsx` using `seed/import_monsoon_camps.py` (keeping all **6,377** official shelters, authentic capacities, `lsg`, `village`, `camp_type`, `disabled_friendly`, and cleaned coordinates, with baseline occupancy reset to `0`).
* *Note on `lsg` and `village`:* Technically, a village sits inside a local body (`lsg`) inside a district. Because the government Excel file has inconsistent free-text and mixed Malayalam/English names in `LSG` and `Village`, we kept them as descriptive text fields on `camps` rather than forcing an error-prone sub-district lookup table.

---

## Part 3: How We Migrated Without Deleting Data

Normally, running `schema.sql` runs `DROP TABLE ... CASCADE`, which **wipes the entire database** (including all 6,377 camps). Instead, we wrote **non-destructive migration scripts** in `migrations/`:

1. **`migrations/001_phase2_normalize.sql`:**
   * Creates `item_groups`, `districts`, and `camp_daily_updates` (`CREATE TABLE IF NOT EXISTS`).
   * Copies existing text districts into `districts`, links `district_id` via `UPDATE ... FROM`, and drops old text columns only *after* every row is safely linked.
   * Adds `donation_id` and `allocation_id` to `stock_movements`, migrates any old `ref_id` values, and drops `ref_id`.
2. **`migrations/002_authentic_kerala_camps.sql`:**
   * Adds `lsg`, `village`, `camp_type`, and `disabled_friendly` to `camps` and clears old synthetic Phase 1 backfill snapshots.
3. **`migrations/run_migration.py`:**
   * Runs migrations inside a single safe transaction and records finished scripts in `schema_migrations`, so running it twice never breaks anything.

---

## Part 4: Intentional Denormalization (4 Shortcuts Kept On Purpose)

In real-world systems, following normalization textbooks blindly can make critical operations slow or complicated. When a team keeps a calculated or repeated column **deliberately**, and protects it with **one atomic database transaction**, it is called **intentional denormalization**.

We intentionally kept **4** denormalized patterns:

1. **`allocations.camp_id` and `allocations.item_id` (alongside nullable `request_item_id`)**
   * *Why it breaks pure 3NF:* When an allocation comes from a request (`request_item_id` is filled), you could already look up `camp_id` and `item_id` by joining `request_items -> requests`.
   * *Why we keep it:*
     1. Emergency or proactive dispatches can happen *without* a camp request (`request_item_id IS NULL`). Without `camp_id` and `item_id` on `allocations`, we wouldn't know which camp or item was sent!
     2. The camp officer's *"What is coming"* page (`GET /camps/{id}/allocations`) runs much faster using `idx_alloc_camp`.
   * *Safety rule:* Whenever `request_item_id` is provided, `allocation_engine.py` fills `camp_id` and `item_id` from that exact request in the same transaction.

2. **`stock.qty_available` (Derived Stock Balance)**
   * *Why it is denormalized:* In theory, you could calculate current stock by adding up every `+` and `-` row in `stock_movements`.
   * *Why we keep it:* During disasters, two admins might click **Allocate** at the same time. Having a single `stock` row lets PostgreSQL **lock that exact row (`SELECT ... FOR UPDATE`)** and enforce `CHECK (qty_available >= 0)` instantaneously.
   * *Safety rule:* `stock.qty_available` and `stock_movements` always update together inside one transaction.

3. **`request_items.qty_allocated` and `requests.status` (Derived Request Progress)**
   * *Why it is denormalized:* Total allocated quantity could be summed from `allocations` every time.
   * *Why we keep it:* Priority ranking and allocation need to know instantly how much is still pending (`qty_requested - qty_allocated`) without scanning `allocations`.
   * *Safety rule:* Updated atomically inside `run_allocation()` whenever `allocations` rows are created.

4. **Latest Snapshot Columns on `camps` (`occupancy`, vulnerable counts, `damage_level`, `access_difficulty`, `last_supply_at`)**
   * *Why it is denormalized:* They mirror the newest row in `camp_daily_updates` and the newest dispatch timestamp from `allocations`.
   * *Why we keep it:* Our SAW Priority Engine scores all **6,377 camps** in under 15 ms using one flat scan on `camps` instead of heavy date-sorting joins across `camp_daily_updates`.
   * *Safety rule:* Camp updates write `camps` and `camp_daily_updates` in the same transaction; dispatches update `allocations` and `camps.last_supply_at` in the same transaction.

---

## Part 5: Table-by-Table Cheat Sheet (For Viva & Review)

| Table | Normal Form | Notes |
|---|---|---|
| `districts` | **BCNF** | Official list of Kerala's 14 districts. |
| `item_groups` | **BCNF** | Official 14 relief categories (`core` vs `extended`). |
| `items` | **BCNF** | 196 standardized items linked to `item_groups`. |
| `camps` | **3NF + cached snapshot** | `district_id` normalized; latest counts cached for fast ranking; `lsg`/`village` kept as survey text. |
| `camp_daily_updates` | **BCNF** | Daily historical log (`UNIQUE(camp_id, update_date)`). |
| `hubs` | **BCNF** | Warehouses linked to `districts`. |
| `users` | **BCNF** | User accounts linked to optional `camp_id`, `hub_id`, `district_id`. |
| `requests` | **BCNF** | Requisition header (`status` synced transactionally). |
| `request_items` | **3NF + cached sum** | `qty_allocated` cached for fast unmet-need lookup. |
| `stock` | **BCNF + cached balance** | Materialized hub balance for `FOR UPDATE` locks and `qty_available >= 0`. |
| `donations` | **BCNF** | Donor pledges routed to hubs. |
| `donation_items` | **BCNF** | Item lines per donation. |
| `priority_runs` | **3NF (`JSONB` audit)** | `weights_json` freezes exact weights used in that run. |
| `priority_scores` | **3NF (`JSONB` audit)** | `breakdown` freezes exact 6-criterion scores for explainability. |
| `allocation_runs` | **BCNF** | Batch metadata linking to `priority_runs`. |
| `allocations` | **2NF/3NF + documented shortcut** | Keeps `camp_id` and `item_id` for non-request dispatches & fast queries. |
| `stock_movements` | **BCNF** | Immutable ledger with typed `donation_id` / `allocation_id` FKs. |
