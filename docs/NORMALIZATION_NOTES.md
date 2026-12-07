# Phase 2 Task 1 — Database Normalization & Intentional Denormalization Notes

## 1. Normalized Tables Added in Phase 2
1. **`item_groups (group_code, name, kind)`**
   - `group_code` is the primary key (`FW`, `CB`, `SH`, `MF`, `KU`, `SU`, `SG`, `CA`, `SS`, `WI`, `PR`, `LV`, `RC`, `TL`).
   - `kind` is `'core'` or `'extended'`.
   - `items.group_code` references `item_groups(group_code)`. The redundant `items.group_kind` column was removed in favor of joining `item_groups`.
2. **`districts (district_id, name)`**
   - Stores the canonical list of Kerala's 14 districts.
   - `camps.district_id`, `hubs.district_id`, and `users.district_id` reference `districts(district_id)`.
   - Redundant free-text `district` columns on `camps`, `hubs`, and `users` were migrated to `district_id` and removed to prevent spelling drift.
3. **`camp_daily_updates`**
   - Stores historical daily snapshots `(camp_id, update_date, occupancy, children_count, elderly_count, pregnant_count, disabled_count, damage_level, access_difficulty, updated_by, updated_at)` with `UNIQUE (camp_id, update_date)`.
   - Enables time-series tracking and forecasting while `camps` retains the latest operational snapshot.
4. **`stock_movements` Split Foreign Keys**
   - Replaced the untyped `ref_id` column with explicit nullable foreign keys:
     - `donation_id INT REFERENCES donations(donation_id)`
     - `allocation_id INT REFERENCES allocations(allocation_id)`
   - Enforced by a `CHECK` constraint matching `reason` (`'donation_received'` -> `donation_id`, `'allocation'` -> `allocation_id`, `'manual_adjustment'` -> both `NULL`).

## 2. Intentional Denormalization (Kept On Purpose)
The following columns are **intentionally denormalized** for performance, safety, and operational flexibility, and are strictly updated inside single ACID database transactions:

1. **`allocations.camp_id` and `allocations.item_id` (alongside nullable `request_item_id`)**
   - **Why kept:** Allows emergency or proactive allocations that are not tied to a prior `request_item_id` (`request_item_id IS NULL`), and eliminates extra multi-table joins on hot camp-facing delivery queries (`GET /camps/{id}/allocations` via `idx_alloc_camp`).
   - **Invariant:** Whenever `request_item_id IS NOT NULL`, `allocation_engine.py` populates `camp_id` and `item_id` from the corresponding `requests` and `request_items` rows in the same transaction.
2. **Latest snapshot columns on `camps`** (`occupancy`, `children_count`, `elderly_count`, `pregnant_count`, `disabled_count`, `damage_level`, `access_difficulty`)
   - **Why kept:** The SAW priority engine (`priority_router.py`) evaluates all 6,377 camps in a single scan without window/lateral joins over `camp_daily_updates`.
   - **Invariant:** Every camp situational update writes both `camps` and `camp_daily_updates` inside one transaction.
3. **Derived columns: `stock.qty_available`, `request_items.qty_allocated`, and `camps.last_supply_at`**
   - **Why kept:** Computing current stock by summing `stock_movements` on every allocation check or enforcing `CHECK (qty_available >= 0)` via row locks (`SELECT ... FOR UPDATE`) requires a materialized balance row. Similarly, `qty_allocated` and `last_supply_at` provide fast `O(1)` lookup and lockable state.
   - **Invariant:** All updates to `stock.qty_available`, `request_items.qty_allocated`, and `camps.last_supply_at` occur atomically inside the same transaction as `stock_movements`, `allocations`, and `allocation` dispatch updates.
