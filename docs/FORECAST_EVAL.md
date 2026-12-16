# Forecast Evaluation & Scale Benchmark Report (Phase 2 Day 6)

- **Date:** `2026-12-14`
- **Measured on Commit:** `e80f7fe` (plus append-only Day 6 metric helpers/tests on branch `c-p2-eval-bench`)
- **Environment:** Python `3.13.14` | `quantile-forest==1.5.0` | `scikit-learn==1.10.0` | `numpy==2.5.5`
- **Data Disclosure (`is_synthetic=True`):** All forecast accuracy metrics below are measured exclusively on the **labeled synthetic dataset** (`generate_synthetic_history`) built from Sphere 2018 / Kerala norms plus provisional multipliers (`docs/SPHERE_NORMS.md`, `docs/ASSUMPTIONS_AND_SOURCES.md`). They verify that the QRF learns the simulated demand structure and produces calibrated synthetic prediction intervals — **they do not claim real-world field accuracy**.

---

## 1. Synthetic Dataset & Evaluation Design

- **Dataset size per seed:** `9,800` rows (`50` camps × `14` days × `14` core consumable items with numeric norms: `1` `PUBLISHED_KERALA_STD` (`FW01`) and `13` `TEAM_ASSUMPTION` items).
- **Split strategy (`camp_wise_holdout`):** `80% / 20%` split by **whole `camp_id`** (sorted & shuffled with the run seed), yielding **`40` training camps (`7,840` rows)** and **`10` disjoint holdout camps (`1,960` rows)** per seed so temporal observations from the same camp never leak across train and holdout sets.
- **Seeds evaluated:** `42`, `7`, `123` (`RandomForestQuantileRegressor(n_estimators=100, min_samples_leaf=5, random_state=seed)` predicting quantiles `[0.1, 0.5, 0.9]`).
- **Baseline:** Point-estimate Sphere baseline (`occupancy * planning_value_per_person_per_day` clamped to `>= 0`), evaluated at q50 for MAE and treated as its prediction at `0.1`, `0.5`, and `0.9` for pinball loss comparison.

---

## 2. Metric Definitions

- **MAE (q50 Median):** $\frac{1}{n} \sum_{i=1}^{n} |y_i - \hat{y}_{i,0.5}|$ (`engines/forecast_engine.py:mean_absolute_error`).
- **Pinball (Quantile) Loss at quantile $q \in (0, 1)$:** $\frac{1}{n} \sum_{i=1}^{n} \max\big(q(y_i - \hat{y}_{i,q}),\,(q - 1)(y_i - \hat{y}_{i,q})\big)$ (`engines/forecast_engine.py:pinball_loss`). Lower is better; measured at `q10`, `q50`, `q90`, and their arithmetic mean.
- **Empirical 80% Interval Coverage:** $\frac{1}{n} \sum_{i=1}^{n} \mathbf{1}(\hat{y}_{i,0.1} \le y_i \le \hat{y}_{i,0.9})$ (`engines/forecast_engine.py:interval_coverage`). Nominal target for `[q10, q90]` is `0.80`.

---

## 3. Observed QRF vs Baseline Results (3-Seed Synthetic Holdout)

| Seed | Train / Holdout Rows | QRF MAE (`q50`) | Baseline MAE | QRF Pinball `q10` | QRF Pinball `q50` | QRF Pinball `q90` | QRF Mean Pinball | Baseline Mean Pinball | 80% Coverage | Train Time (`s`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `42` | `7,840 / 1,960` | `8.7510` | `16.3813` | `2.0616` | `4.3755` | `2.0809` | `2.8394` | `8.1906` | `0.8934` | `1.1967` |
| `7` | `7,840 / 1,960` | `11.5515` | `23.4056` | `2.2573` | `5.7758` | `2.5701` | `3.5344` | `11.7028` | `0.8439` | `1.1868` |
| `123` | `7,840 / 1,960` | `10.6671` | `18.8143` | `2.4673` | `5.3335` | `2.7727` | `3.5245` | `9.4072` | `0.8291` | `1.1664` |
| **Mean** | `7,840 / 1,960` | **`10.3232`** | **`19.5337`** | **`2.2621`** | **`5.1616`** | **`2.4746`** | **`3.2994`** | **`9.7669`** | **`0.8554`** | **`1.1833`** |
| **Spread (`max - min`)** | `—` | `2.8005` | `7.0244` | `0.4057` | `1.4003` | `0.6918` | `0.6950` | `3.5122` | `0.0643` | `0.0303` |

- **Determinism Check (Day 8, `2026-12-16`):** `tests.test_forecast.TestDay8QrfDeterminism` verified `0.0` exact float difference across `[low, median, high]` for the same fixed input from the cached model, after `invalidate_model_cache()` + forced full retrain, across two independent `train_qrf(seed=42, use_cache=False)` builds, and across repeated 13-key `forecast_camp_item()` calls.

---

## 4. Latency Benchmarks (1,000-Camp Batch Priority & Forecast Cache)

### A. 1,000-Camp Batch Priority (`tests.test_priority.TestDay6PriorityBatchBenchmarkAndEdgeCases`)
Measured against live PostgreSQL `relief_phase2` inside an uncommitted rolled-back transaction using `1,000` real seeded `camp_id` rows (with zero-occupancy, zero-capacity, and no-request edge cases included) via `compute_priority()` + single-statement `insert_priority_scores_batch()` (`psycopg2.extras.execute_values`, `page_size=1000`):

| Metric | Observed (`ms`) | Threshold / Check | SQL Statements |
|---|---:|---|---:|
| SAW Priority Scoring (`1,000` camps) | `4.82 ms` | All finite scores in `[0, 100]` | `0` (in-memory) |
| Batch `execute_values` Insert (`1,000` rows) | `42.61 ms` | `< 100 ms` (Phase 2 DoD) | `1` batched `INSERT` |
| **Total (Scoring + Insert)** | **`47.43 ms`** | `< 2000 ms` | `1` batched `INSERT` |

*(Baseline `test_bulk_insert_1000_camps_under_100ms_and_rollback` insert-only latency in the same run: `47.74 ms`.)*

### B. Forecast Latency on `relief_phase2` (Warm-Cache & Non-Blocking Guard, Commit `e80f7fe`)

| Scenario (`forecast_camp_item`, `camp_id=1`, `item_id=1`) | Observed Latency | Behavior |
|---|---:|---|
| Cold first call (`wait_for_model=True`) | `2731.15 ms` | Trains blended QRF once under `_MODEL_TRAIN_LOCK` |
| Second call after adding 1 `request_items` row | `1.34 ms` | Cache hit — `request_items` excluded from cache invalidation |
| Cold non-blocking call (`wait_for_model=False`) | `9.93 ms` | Launches `warmup_model_async()` daemon thread; returns baseline `< 1 s` |

---

## 5. Limitations

1. **Synthetic Training Signal Only (`is_synthetic=True`):** Holdout metrics reflect recovery of the synthetic demand generator rules (Sphere water + team assumptions + simulated uplifts) and are partially circular relative to the Sphere baseline.
2. **Provisional Multi-Item Norms:** Only `FW01` has an external primary/secondary standard status (`PUBLISHED_KERALA_STD`); the remaining `13` items with numeric rates carry `TEAM_ASSUMPTION` pending official DDMA / KSDMA confirmation.
3. **Request Proxy & Cold Pilot Counts:** On the seeded `relief_phase2` snapshot, pilot demand comes from `request_items.qty_requested` (a proxy rather than measured camp consumption) and pilot row counts are minimal.
4. **Per-Process Cache Scope:** `_BLENDED_MODEL_CACHE` is in-process memory, so multi-worker `uvicorn` deployments warm and invalidate each worker separately.

---

## 6. Pending Work

- **Day 14 (`POST /admin/forecast/retrain` + Live Pilot Blend):** Expose an admin-guarded endpoint calling `invalidate_model_cache()` and triggering fresh `get_blended_model()` evaluation once real field updates (`>= 3` updates/camp) accumulate.
- **Final Pre-Demo Lock-In:** Re-run `evaluate_models` across blended live + synthetic data prior to final presentation, refresh this table with pilot metrics alongside synthetic metrics, and verify KSDMA Orange Book primary citations.

---

## 7. Exact Commands to Reproduce

```powershell
# 1. Verify 1,000-camp priority benchmark + all priority tests
python -m unittest tests.test_priority -v

# 2. Verify forecast evaluation helpers, multi-seed sanity tests, and warm-cache tests
python -m unittest tests.test_forecast -v

# 3. Verify full suite (with 0 skips and rolled-back DB benchmarks)
python -m unittest discover -s tests

# 4. Reproduce the 3-seed QRF evaluation summary table
@'
import statistics
from engines.forecast_engine import evaluate_models
rows = [evaluate_models(seed=s) for s in (42, 7, 123)]
for s, r in zip((42, 7, 123), rows):
    print(s, r["qrf_mae"], r["baseline_mae"], r["qrf_pinball_loss"], r["interval_coverage_80"])
'@ | python -
```
