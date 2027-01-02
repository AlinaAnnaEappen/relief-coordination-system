# Forecast Evaluation & Scale Benchmark Report (Phase 2 Day 21 Lock-In)

- **Date:** `2027-01-02`
- **Measured on Commit / Branch:** `92aa566` (`c-p2-qrf-benchmark`)
- **Database:** `relief_demo_scratch` (`6,377` camps, `196` items, `8` active demo camps)
- **Environment:** Python `3.13.14` | `quantile-forest==1.5.0` | `scikit-learn==1.10.0` | `numpy==2.5.5`
- **Data Disclosure (`is_synthetic=True`, `n_real=0`):** All forecast accuracy metrics below are measured exclusively on the **labeled synthetic dataset** (`generate_synthetic_history`) built from Sphere 2018 / Kerala norms plus provisional multipliers (`docs/SPHERE_NORMS.md`, `docs/ASSUMPTIONS_AND_SOURCES.md`). They verify that the QRF learns the simulated demand structure and produces calibrated synthetic prediction intervals — **they do not claim real-world field accuracy**.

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

## 3. Observed QRF vs Baseline Results (3-Seed Synthetic Holdout, `2027-01-02`, Commit `92aa566`)

| Seed | Train / Holdout Rows | QRF MAE (`q50`) | Baseline MAE | QRF Pinball `q10` | QRF Pinball `q50` | QRF Pinball `q90` | QRF Mean Pinball | Baseline Mean Pinball | 80% Coverage | Train Time (`s`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `42` | `7,840 / 1,960` | `8.7510` | `16.3813` | `2.0616` | `4.3755` | `2.0809` | `2.8394` | `8.1906` | `0.8934` | `2.6431` |
| `7` | `7,840 / 1,960` | `11.5515` | `23.4056` | `2.2573` | `5.7758` | `2.5701` | `3.5344` | `11.7028` | `0.8439` | `2.7008` |
| `123` | `7,840 / 1,960` | `10.6671` | `18.8143` | `2.4673` | `5.3335` | `2.7727` | `3.5245` | `9.4072` | `0.8291` | `2.7454` |
| **Mean** | `7,840 / 1,960` | **`10.3232`** | **`19.5337`** | **`2.2621`** | **`5.1616`** | **`2.4746`** | **`3.2994`** | **`9.7669`** | **`0.8555`** | **`2.6964`** |
| **Spread (`max - min`)** | `—` | `2.8005` | `7.0243` | `0.4057` | `1.4003` | `0.6918` | `0.6950` | `3.5122` | `0.0643` | `0.1023` |

- **Two-Run Reproducibility Check (`2027-01-02`, Commit `92aa566`):** Running `evaluate_models(seed=s)` twice back-to-back for seeds `42`, `7`, and `123` produced identical `qrf_mae`, `baseline_mae`, `qrf_pinball_loss`, and `interval_coverage_80` (`identical_two_runs = True` for all 3 seeds).
- **Determinism Check (Historical Day 8, `2026-12-16`):** `tests.test_forecast.TestDay8QrfDeterminism` verified `0.0` exact float difference across `[low, median, high]` for the same fixed input from the cached model, after `invalidate_model_cache()` + forced full retrain, across two independent `train_qrf(seed=42, use_cache=False)` builds, and across repeated 13-key `forecast_camp_item()` calls.

---

## 4. Demo Pilot Data Inspection (`2027-01-02`, Commit `92aa566`, DB `relief_demo_scratch`)

Kept strictly separate from synthetic holdout metrics (`load_training_data(conn, disaster_id=1)` read-only check):

| Field | Observed Value | Notes |
|---|---:|---|
| Active `disaster_id` | `1` | `relief_demo_scratch` |
| `camp_daily_updates` rows | `24` | `3` days × `8` active demo camps |
| Confirmed non-draft `requests` | `0` | Clean demo baseline before request submission |
| `n_synthetic` (synthetic rows) | `9,800` | Labeled `is_synthetic=True` |
| `n_real` (real pilot demand rows) | `0` | `has_real_data = False`, `n_real_camps = 0`, `real_data_error = None` |
| Pilot-only MAE / 80% coverage | `N/A` | No real pilot demand rows yet on seeded baseline |

---

## 5. Latency Benchmarks

### A. 1,000-Camp SAW Priority + Batch `execute_values` (`2027-01-02`, Commit `92aa566`, DB `relief_demo_scratch`)
Measured via `tests/test_priority.py` inside uncommitted rolled-back transactions on `relief_demo_scratch` using `1,000` real seeded `camp_id` rows via `compute_priority()` + single-statement `insert_priority_scores_batch()` (`psycopg2.extras.execute_values`, `page_size=1000`):

| Test / Phase (`tests/test_priority.py`) | Observed (`ms`) | Check / SQL |
|---|---:|---|
| `TestDay6PriorityBatchBenchmarkAndEdgeCases` — SAW Scoring (`1,000` camps) | `5.76 ms` | `0` SQL (in-memory) |
| `TestDay6PriorityBatchBenchmarkAndEdgeCases` — Batch `execute_values` Insert (`1,000` rows) | `52.11 ms` | `1` batched `INSERT` |
| `TestDay6PriorityBatchBenchmarkAndEdgeCases` — **Total (Scoring + Insert)** | **`57.88 ms`** | Rollback clean (`< 2000 ms`) |
| `TestPriorityScaleAndBatchInsert` — Standalone `1,000`-row `execute_values` insert | `57.55 ms` | `1` batched `INSERT` |

### B. 1,000-Camp QRF Batch Prediction Latency, Separate from SAW (`2027-01-02`, Commit `92aa566`, DB `relief_demo_scratch`)
Measured via `get_forecast_vs_actual(..., wait_for_model=True)` inside an uncommitted rolled-back transaction on `relief_demo_scratch` with `1,008` open camps (`1,000` rolled-back simulated camps with `3` `camp_daily_updates` rows each + `8` demo camps) × `14` Sphere-norm items (`14,112` QRF quantile predictions per call):

| Scenario | Observed Latency | Output Parity & Behavior |
|---|---:|---|
| Cold first call (`clear_model_cache()` + train + predict `14,112` cells) | `4631.64 ms` | `qrf_camps = 1008`, `baseline_camps = 0` |
| Warm cached runs (`5` iterations) | `[952.75, 587.45, 1003.63, 900.78, 675.79] ms` | **Median: `900.78 ms`** |
| Cold vs. repeated warm reproducibility | `0.0` difference | `identical_cold_vs_warm = True` |

### C. Non-Blocking `/dashboard` & Single-Item Warm-Cache Timings
- **`GET /dashboard` on `relief_demo_scratch` (`2027-01-02`, Commit `92aa566`):** `TestDay19DashboardForecastMetrics` (`M = 0`) observed `cold = 133.22 ms` (returns `calculating` + `null` while background worker runs separately), `warm_json = 61.48 ms`, `warm_html = 42.58 ms`.
- **Single-camp `forecast_camp_item` (`2026-12-14`, Historical Commit `e80f7fe`, DB `relief_phase2`):** Cold first call (`wait_for_model=True`) `2731.15 ms`; warm hit after adding `request_items` `1.34 ms`; cold non-blocking (`wait_for_model=False`) `9.93 ms`.

---

## 6. Limitations

1. **Synthetic Training Signal Only (`is_synthetic=True`, `n_real=0`):** Holdout metrics reflect recovery of the synthetic demand generator rules (Sphere water + team assumptions + simulated uplifts) and are partially circular relative to the Sphere baseline.
2. **Provisional Multi-Item Norms:** Only `FW01` has an external primary/secondary standard status (`PUBLISHED_KERALA_STD`); the remaining `13` items with numeric rates carry `TEAM_ASSUMPTION` pending official DDMA / KSDMA confirmation.
3. **Request Proxy & Cold Pilot Counts:** On `relief_demo_scratch` (`2027-01-02`), `camp_daily_updates = 24` and confirmed `requests = 0`, yielding `0` pilot `(camp, date, item)` training rows; pilot demand during active runs uses `request_items.qty_requested` as a consumption proxy.
4. **Per-Process Cache Scope:** `_BLENDED_MODEL_CACHE` and `_EVAL_METRICS_CACHE` live in process memory, so multi-worker `uvicorn` deployments warm and refresh each worker independently.

---

## 7. Exact Commands to Reproduce (on `relief_demo_scratch`)

```powershell
# 1. Verify 1,000-camp SAW + execute_values benchmarks
python -m unittest -v tests.test_priority.TestPriorityScaleAndBatchInsert.test_bulk_insert_1000_camps_under_100ms_and_rollback tests.test_priority.TestDay6PriorityBatchBenchmarkAndEdgeCases.test_day6_1000_camp_end_to_end_scoring_and_batch_insert_benchmark

# 2. Verify forecast evaluation helpers, 3-seed sanity, warm-cache, Day 19 & Day 21 benchmarks
python -m unittest -v tests/test_forecast.py

# 3. Verify full suite
python -m unittest discover -s tests
```
