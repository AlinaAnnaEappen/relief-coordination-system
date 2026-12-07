# Disaster Relief Resource Allocation and Routing Platform for Kerala

A government-operated, priority-based platform that collects relief camp requirements, ranks camps by need, and routes donated supplies through hubs so that relief reaches every camp fairly and without duplication.



---

## 1. Why this project

During the 2018 floods, relief camps were opened in our own area and we saw how uncoordinated donations led to surplus in some camps and shortage in others. Existing NGO listing sites are voluntary and unverified. This platform is different in one key way: **routing is mandatory**. Donations flow through the system, so supply is matched to declared demand.

The platform is a **decision-support tool**. It ranks and recommends, and human authorities (camp officers, district administrators) keep the final say.

## 2. Current stage

| Phase | Status |
|---|---|
| Phase 1: Literature survey (12 papers) | Complete. Submitted as a standalone paper. |
| Phase 2: Working prototype | In progress. Core modules are built; remaining modules are planned for the final semester. |

## 3. What is built

- **Item catalog:** 196 items across 14 groups, served read-only through `GET /items`.
- **Camps:** 6,377 seeded camps with validated daily updates.
- **Requests:** multi-item requests with escalate and cancel options, plus a "What is coming" page.
- **Priority engine (SAW):** Simple Additive Weighting over six criteria (see section 4).
- **Hubs and stock:** hub management, stock tracking and receive-donation flow.
- **Allocation:** greedy nearest-hub allocation and dispatch.
- **Database:** 14 tables on PostgreSQL.
- **Tests:** 40 passing tests.

## 4. How priority is calculated

Each camp's open request gets a score from six criteria. **The weights below are placeholders** and will be replaced with values confirmed by DDMA.

| Criterion | Weight |
|---|---|
| People in camp | 0.20 |
| Vulnerable people | 0.25 |
| Damage severity | 0.20 |
| Access difficulty | 0.15 |
| Time waiting (capped at 72 h) | 0.10 |
| Escalation | 0.10 |

Ties are broken by the oldest open request, then the lowest `camp_id`.

SAW ranking is **deterministic**. It works only on entered data and does not predict anything.

### Damage assessment

Camp officers answer 8 factual, observable questions instead of giving a subjective rating. The system calculates the severity tier automatically, and the district admin can override it.

- **Part A, human impact (max 8):** how people arrived, lack of clothing/footwear, sudden vs slow onset, family separation.
- **Part B, infrastructure and access (max 8):** road access, power, drinking water, structural condition.
- **Tiers (out of 16):** Minor 0–5 (score 2), Moderate 6–11 (score 6), Severe 12–16 (score 10).

## 5. Design decisions

- **Decision-support, not decision-maker.** The platform supports human authority.
- **Mandatory routing** is the core difference from voluntary listing sites.
- **Manual escalation button** and a plain free-text comment field were chosen over NLP/sentiment scoring of urgency, to keep the design simple and trustworthy.
- **Anomaly-aware triage.** Unusual entries are flagged and the officer is asked to explain them. Officers are not challenged or accused.
- **Dropdown-only item selection.** Unlisted items go to an admin approval queue.
- **Free tools only.**

## 6. Tech stack

- **Backend:** Python, FastAPI
- **Database:** PostgreSQL with PostGIS (ACID transactions required)
- **Forecasting (planned):** `quantile-forest` (Quantile Regression Forest)
- **Hub-to-hub optimisation (planned):** PuLP (Transportation Problem)
- **QR scanning (planned):** jsQR

## 7. Not built yet

- Login and role management (`auth_router` is an empty stub). `DEV_BYPASS_LOGIN` is currently `True` in the config for development.
- Donor module (`donors_router` is an empty stub).
- Front-end templates (`base.html` is a stub and the current UI is basic).
- QRF demand forecasting.
- Hub-to-hub redistribution using PuLP.
- QR-based delivery confirmation.
- Road-network routing.
- Anomaly-aware triage.
- Monitoring dashboards.
- Offline / low-connectivity resilience.

**Note on donations:** the code currently routes donors to hubs only (the `donations` table has no `camp_id`). Direct donor-to-camp donation within a set radius, and hub-to-hub surplus redistribution, are planned but not implemented.

## 8. Plan for the final semester

1. **Normalise the database** (faculty feedback: the schema is currently around 2NF).
2. **Automation:** after initial setup, camp officers only update the headcount. Incoming items and usage are marked automatically. At a fixed time (for example 6 AM) the system auto-sends requests for common items such as food and grains. Reusable items are still requested by the officer.
3. **QRF demand forecasting.** It produces ranges, not guarantees.
4. **QR-verified delivery confirmation.**
5. **Authentication and donor module.**
6. **Improved front end.**
7. **Offline / low-connectivity operation,** since disasters often hit low-connectivity regions.
8. **Live pilot from January,** hosted on a free platform through May. Team members act as camp officers and district administrator, with 2–3 extra IDs acting as other camps, so the final demo has real daily records.

## 9. Open items for DDMA

- Final SAW weight values.
- Cap for the Time factor.
- Whether Part A should be weighted more than Part B in damage scoring.
- Final list of emergency-eligible items.
- Whether historical camp-level consumption data exists for training QRF.

Until DDMA confirms, the project proceeds on assumed values that can be changed later.

## 10. Running the project

```bash
git clone https://github.com/AlinaAnnaEappen/relief-coordination-system.git
cd relief-coordination-system
pip install -r requirements.txt
```

1. Create the PostgreSQL database and run `schema.sql`.
2. Run the seed script to load the item catalog and camps.
3. Start the server:

```bash
uvicorn main:app --reload
```

4. Run the tests:

```bash
pytest
```

## 11. Acknowledgements

Item catalog and vitality scores draw on the Sphere Handbook, NDMA reports and World Vision India kit compositions. Communication infrastructure references come from KSDMA documentation. The project is developed in collaboration with KSDMA and has been presented to DDMA officials.
