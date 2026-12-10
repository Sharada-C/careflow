# CareFlow

AI-assisted hospital operations and patient-flow platform: patient flow tracking, operational
analytics, wait-time and bed-demand prediction, bottleneck detection, and a policy-grounded
RAG assistant. **All data is synthetic. No real patient data is ever used.**

> A FastAPI backend (auth and role-based access, hospital operations, synthetic data, analytics,
> bottleneck detection, alerts, two ML models, policy RAG, an operations assistant) and a React
> dashboard. "What is verified" below says exactly what the tests cover and what they do not.

## Quick start

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD and JWT_SECRET
docker compose up --build   # dashboard http://localhost:3000, API docs http://localhost:8000/docs
                            # (port 8000 taken? set API_PORT=8001 in .env)

# load realistic demo data and train the models (about 2 minutes)
docker compose exec backend python -m app.synthetic.generate --patients 30000 --days 90 --reset
docker compose exec backend python -m app.ml.train
```
Sign in at http://localhost:3000 as `admin@example.com` (everything), `staff@example.com` or
`doctor@example.com`, with the password from `SEED_DEMO_PASSWORD`. Changing `API_PORT` only moves the
port the API is published on; the dashboard reaches it through nginx at `/api`, so nothing else changes.

The backend container creates the tables, 8 departments and three demo users
(`admin@`, `doctor@`, `staff@example.com`). Their password is `SEED_DEMO_PASSWORD` from `.env`;
if that is empty, random passwords are generated and printed once in the backend logs.

### Without Docker

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/careflow
export JWT_SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
python -m app.seed
uvicorn app.main:app --reload
```

## Tests

```bash
cd backend
pytest                                   # zero-setup: uses a temporary SQLite file
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/careflow_test pytest --cov=app
```

CI runs against PostgreSQL (`.github/workflows/ci.yml`). **Point `TEST_DATABASE_URL` at a
throwaway database only:** the suite drops and recreates every table. `DATABASE_URL` is
deliberately ignored by the tests so they can never touch your real data.

The PostgreSQL tests run with the database session in `Asia/Kolkata` (`PGTZ`, set in
`tests/conftest.py`). PostgreSQL returns timezone-aware values in the session timezone, so code that
assumes they are UTC fails here instead of passing on a UTC database and breaking elsewhere.

```bash
cd frontend && npm test                  # unit tests (vitest)
cd e2e && npm install && BASE_URL=http://localhost:3000 E2E_PASSWORD=... npm test   # browser journey
```

The browser journey needs the whole stack running; see `e2e/README.md`. It is not part of CI.

## Roles and permissions

| Action | ADMIN | DOCTOR | STAFF |
|---|:-:|:-:|:-:|
| Read departments, doctors, patients, appointments, queues, beds, admissions, flow | yes | yes | yes |
| Create departments, create/update doctors, create/update beds | yes | no | no |
| Create/update/deactivate patients, create appointments | yes | no | yes |
| Add to queue, change priority, assign doctor | yes | no | yes |
| Admit, assign/release bed, discharge | yes | no | yes |
| Record flow events | all | clinical only* | all |
| Start/finish consultation (queue, appointment status) | yes | yes | yes |

\* Doctors can record `CONSULTATION_STARTED/ENDED`, `TEST_STARTED/COMPLETED`, `TREATMENT_STARTED`.

Analytics and bottleneck endpoints are ADMIN-only. Alerts can be listed and acknowledged by
ADMIN and STAFF; refreshing and resolving alerts is ADMIN-only. DOCTOR has no access to any of them.

Predictions: wait-time for any logged-in user, bed-demand for ADMIN and STAFF, model list for ADMIN.
Documents: any logged-in user can list, search and ask; only ADMIN uploads and ingests. The assistant
is ADMIN-only because it summarises admin-only analytics.

The role rules above are asserted in `tests/test_rbac.py` and in the feature test files.

## API

| Method | Path | Notes |
|---|---|---|
| POST/GET | `/api/appointments`, GET/PUT `/api/appointments/{id}` | filters: date range, department, doctor, patient, status; doctor daily capacity enforced |
| POST | `/api/patient-flow/events` | one validated step of the journey; invalid transition = 409 |
| GET | `/api/patient-flow/{patient_id}` | current state, allowed next events, per-visit wait/treatment metrics |
| GET | `/api/patient-flow/{patient_id}/timeline` | ordered events with department names |
| GET | `/api/queue/{department_id}` | priority-ordered queue with estimated waits (`?status=` for in-consultation) |
| POST | `/api/queue/{department_id}/patients` | queue a triaged patient (priority, optional appointment) |
| PUT | `/api/queue/{department_id}/patients/{patient_id}` | change priority, assign doctor, start/finish consultation, mark left |
| POST/GET | `/api/beds`, GET `/api/beds/available`, PUT `/api/beds/{id}` | admin manages beds |
| POST | `/api/beds/{id}/assign`, `/api/beds/{id}/release` | transactional |
| POST/GET | `/api/admissions`, GET `/api/admissions/{id}` | give `bed_id`, or `department_id` (+ `bed_type`) to auto-pick; list filters `status`, `patient_id`, `department_id`, `bed_id`; responses include `patient_name` and `medical_record_number` |
| POST | `/api/admissions/{id}/discharge` | closes admission, frees bed, records DISCHARGED |
| GET | `/api/analytics/hospital`, `/departments`, `/waiting-times`, `/bed-occupancy`, `/patient-volume` | `?date_from=&date_to=` (inclusive UTC dates, default today, max 366 days); `granularity=day\|hour` (hour up to 14 days); `department_id` where relevant |
| POST | `/api/analytics/snapshot` | records the current hour into `hospital_metrics` (the bottleneck baseline); call it hourly |
| GET | `/api/bottlenecks`, `/api/bottlenecks/{department_id}` | current state vs the department's own baseline; severity, primary cause, contributors, suggested actions |
| GET | `/api/alerts` | filters `status`, `severity`, `type`, `department_id` |
| POST | `/api/alerts/refresh` | creates new alerts, updates open ones, auto-resolves cleared ones |
| POST | `/api/alerts/{id}/acknowledge`, `/resolve` | invalid state change = 409 |
| POST | `/api/predictions/wait-time` | give `patient_id` or `department_id` + `priority`; missing queue/doctor/arrival numbers are read live and reported as `live` vs `provided` |
| GET | `/api/predictions/bed-demand` | `?days=1..7&department_id=`: expected peak occupied beds, beds in service, potential shortage; 503 if untrained, 409 if no recent history |
| GET | `/api/predictions/models` | ADMIN: stored model versions and metrics |
| GET | `/api/documents` | |
| POST | `/api/documents/upload` | ADMIN, `.md`/`.txt`, UTF-8, 200 KB max; stored as PENDING |
| POST | `/api/documents/ingest` | ADMIN: registers the shipped synthetic policies, re-ingests changed ones, embeds pending ones |
| POST | `/api/documents/search`, `/api/documents/ask` | retrieval, and answer + source documents |
| POST | `/api/assistant/chat` | ADMIN: `{"question": ...}` -> answer, tools used, the calculated data, sources |
| GET | `/health` | |
| POST | `/api/auth/login` | OAuth2 form; send the email in `username` |
| POST | `/api/auth/logout` | revokes the token (stored `jti` denylist) |
| GET | `/api/auth/me` | current user |
| POST/GET | `/api/patients` | search `?q=` (name, MRN, phone), pagination `?page=&size=` |
| GET/PUT/DELETE | `/api/patients/{id}` | DELETE is a soft delete |
| POST/GET | `/api/doctors`, GET/PUT `/api/doctors/{id}` | create also creates the login |
| POST/GET | `/api/departments`, GET `/api/departments/{id}` | |

## Synthetic data

`python -m app.synthetic.generate` fills the database with ~30,000 patients over 90 days. It is a
per-department queue simulation (arrival curves by hour and weekday, doctor shifts with absences,
priority queues, patients leaving without being seen, tests/treatment/discharge/admission, bed
boarding) driven by a seeded RNG, so the same seed gives the same data. It writes through the same
tables as the API, so every endpoint works on it. A short surge (last 4 hours, Emergency) is
included so bottleneck detection has something to find.

```bash
docker compose exec backend python -m app.synthetic.generate --patients 30000 --days 90 --reset
# options: --seed 42  --no-surge  --reset (wipes operational data first; users are kept)
```

Takes about 1.5 minutes. Identifiers are obviously fake (`MRN-S#######`, `@example.org`, `+00-` phones).
"Now" is the moment of generation: queues and rosters go stale as real time passes, so re-run with
`--reset` for a fresh live state before a demo.

## Bottleneck detection

A department is compared with **its own history**: same hour of day (+/- 1 h), same kind of day
(weekday/weekend), previous 28 full days from `hospital_metrics` (today excluded so a surge cannot
raise its own baseline). Rules (all thresholds are constants in `services/bottleneck_service.py`):

| Finding | Fires when | Severity |
|---|---|---|
| HIGH_WAIT_TIME | wait >= 15 min and +25% / +50% / +75% / +150% over baseline | LOW / MEDIUM / HIGH / CRITICAL |
| HIGH_QUEUE | >= 5 waiting and 1.5x / 2x / 3x / 5x baseline | same |
| DOCTOR_SHORTAGE | doctors <= 75% / 60% / 50% / 25% of baseline (baseline >= 2) | same |
| HIGH_PATIENT_VOLUME | arrivals last hour 1.4x / 1.8x / 2.5x / 4x baseline | same (contributor only, no alert) |
| HIGH_OCCUPANCY | beds in use >= 90 / 94 / 97 / 100% | same |
| BED_SHORTAGE | no free bed in a department with >= 4 beds in service | HIGH |

Worked example: wait 51 min vs baseline 29 = +75.9% -> HIGH. Without at least 10 baseline
samples, only the bed rules fire (no guessing). Emergency at HIGH or worse also raises
EMERGENCY_OVERLOAD. The rules are pure functions (`evaluate`) and unit-tested.

## Dashboard

React 19 + Vite, plain CSS, Recharts. The browser only talks to its own origin: nginx (Docker) or the
Vite dev server proxies `/api` to the backend, so no CORS configuration is needed.

| Screen | Roles | What it shows |
|---|---|---|
| Overview | ADMIN (others get shortcuts) | The ward board: every department's wait now vs usual, queue, doctors vs usual, bed use, and the reason when something is off. Today's numbers, 7-day charts, open alerts |
| Queues | all; ADMIN/STAFF act, doctors move consultations | Live queue per department with Waiting and In consultation views. Add a triaged patient, change priority, assign a doctor, start and finish a consultation, mark a patient as left without being seen; model wait prediction per patient |
| Beds | all; ADMIN/STAFF act | Every bed by ward and status; select a bed to see its occupant. ADMIN/STAFF can admit a patient into a free bed (or into any free bed of a ward) and discharge an occupant, which closes the admission, frees the bed and records DISCHARGED together. 7-day bed-demand forecast with shortage warning |
| Patients | all; ADMIN/STAFF act | Search, journey timeline, visit timings. ADMIN/STAFF can add a patient and take the next step from the patient page (register, triage, queue, assign a doctor, consult, admit to a bed, discharge); doctors can record clinical steps |
| Alerts | ADMIN, STAFF | Filter, acknowledge, resolve, check live data (ADMIN) |
| Assistant | ADMIN | Ask questions; shows tools used, sources, and the calculated data |
| Policies | all (upload/process: ADMIN) | Ask or search the policy documents |

Local development: `cd frontend && npm install && npm run dev` (needs the backend on port 8000, or set
`VITE_API_PROXY`). The token is kept in `sessionStorage`, so it ends with the tab; the API still enforces every
role rule, the menu only hides dead ends. Screenshots are in `docs/screenshots/`.

![Overview](docs/screenshots/02-overview.png)
![Beds](docs/screenshots/04-beds.png)
![Assistant](docs/screenshots/06-assistant.png)

## What is verified

- Backend: about 260 automated tests pass on PostgreSQL 16 and on SQLite (SQLite skips the 4
  concurrency tests, which need PostgreSQL), lint clean, about 95% line coverage.
- Frontend: unit tests for formatting, error handling and the next-step logic (including a test that reads
  the backend state machine so the two cannot drift apart), production build, a committed browser journey
  (`e2e/`: new patient through to discharge, checked against the API) and an earlier scripted browser run
  (Playwright, real backend with the 30k-patient dataset) that signed in, opened every screen, asked the
  assistant and the policy search a question, and recorded no browser console errors. There are no
  component tests.
- Not covered by the automated tests: a real Ollama model. The Docker Compose stack
  (`docker compose up --build`) was checked by hand, not by a test. The CI workflow only runs on GitHub.

## Machine learning

```bash
docker compose exec backend python -m app.ml.train     # after generating data; ~15 s
```
Trained files go to the `models` volume (`/srv/models`, not committed). Each run also stores a row in
`model_versions` (version, algorithm, dataset, held-out MAE/RMSE/R2, features, every candidate's metrics).

**Wait-time model.** Target: minutes from QUEUED to CONSULTATION_STARTED. Features: priority, hour and
weekday (cyclic), weekend, patients ahead in the queue, doctors on duty, arrivals in the previous hour,
the historical mean wait for that department and hour, department. The split is by time (oldest 70% train,
next 15% validation, newest 15% test, ~6,000 test visits). The winner is chosen on validation MAE, never on
the test set. Results on the 30k-patient synthetic data (minutes):

| Model | Validation MAE | Test MAE | Test RMSE | Test R2 |
|---|---:|---:|---:|---:|
| Baseline: always the training median (2.5 min) | 7.65 | 3.43 | 10.73 | -0.063 |
| Baseline: mean wait for department + hour | 9.59 | 6.95 | 11.48 | -0.217 |
| Linear regression | 7.86 | 5.35 | 9.59 | 0.151 |
| **Random forest (selected)** | **4.59** | **2.79** | **7.68** | **0.455** |

Waits are heavily right-skewed: in the training window the median wait is 2.5 min, the mean 8.8 and the
95th percentile about 36. That makes the department-hour *mean* a poor yardstick for MAE (it predicts about
9 min for patients who typically wait 2.5), so the fair no-ML reference is the plain median. Against it the
random forest cuts MAE by about 19% on the test set (3.43 to 2.79) and about 40% on validation (7.65 to 4.59);
the larger gap to the mean baseline flatters the model. The newest 15% of visits is also calmer than the
older windows (95th-percentile wait 17.8 min against about 36), which is why every model scores a lower MAE
on test than on validation. A constant prediction can never have a positive R2, so the median baseline's
-0.063 is expected. The department-hour mean is negative partly because it was fitted on a busier window
(mean wait 8.8 min) than the one it is scored on (5.1).

**Bed-demand forecast.** Target: daily peak of occupied beds per department, forecast 1-7 days ahead
(recursively), trained on occupancy fractions so small and large wards share one model. Scored on rolling
origins over validation/test days (MAE in beds, mean over horizons 1-7):

| Model | Validation MAE | Test MAE |
|---|---:|---:|
| **Moving average (7 days, selected)** | **1.75** | 2.50 |
| Seasonal naive (same weekday last week) | 1.98 | 2.62 |
| Linear regression | 1.94 | 2.50 |
| Random forest | 2.06 | 2.48 |

Numbers move a little each time the data is regenerated (the generator anchors "now" to the moment you run it),
so a re-run may pick a different bed-forecast winner. Both tables come from one run of the commands above
(`generate --patients 30000 --days 90 --reset`, then `python -m app.ml.train`, seed 42).

What these results do and do not show. The data is synthetic, so the numbers show that the models can learn
the simulator's patterns, not how they would do in a real hospital. Patients who left without being seen have no wait and
are excluded from training. For beds, the four candidates are within about 0.3 beds of each other on only
~2 weeks of test days, so which one wins is close to a coin toss. Selection uses validation MAE as described
above, and that a plain moving average can win is a reminder that simple baselines are hard to beat on little data.

**Not built:** a delay-risk classifier and XGBoost. The assistant's "patients at risk of long waits"
answer is a plain ranking by time already waited, labelled as such.

## Policy RAG and the operations assistant

Five synthetic policy documents live in `backend/hospital_documents/` (triage, bed allocation, discharge,
appointments, patient flow). They are ingested at container start: clean -> chunk by heading and paragraph
-> embed -> store (`documents`, `document_chunks`).

- **Embeddings.** Ollama (`nomic-embed-text`) when reachable, otherwise a built-in hashing embedder with
  IDF weighting. The hashing embedder matches *wording*, not meaning. Each chunk records which model embedded
  it and queries use the same model. Vectors are stored as JSON and compared in Python (fine for tens of
  chunks). pgvector would be the next step if the corpus grew to thousands of chunks; it is not installed
  or used, and the database is plain PostgreSQL 16.
- **Retrieval eval** (`backend/eval/rag_eval.json`, 17 questions, built-in embedder): the right document is
  first for 13/17 (76%) and in the top 3 for 17/17. Of 3 off-topic questions, 2 are correctly rejected by the
  score threshold and 1 ("cafeteria menu") slips through, so the LLM prompt also tells the model to say when
  the excerpts do not answer. Ollama embeddings should do better, but that has not been measured.
- **Assistant.** A rule-based router picks tools (`get_department_metrics`, `get_bottlenecks`,
  `get_bed_occupancy`, `get_forecast`, `get_patient_wait_time`, `get_longest_waiting`,
  `search_hospital_policy`). Backend code calculates every number. The LLM only writes the explanation, and
  every number in its answer (digits, or spelled out from "two") must appear in the tool output, otherwise the
  answer is discarded and the calculated text is shown. Small numbers are not exempt, rounding is allowed, and
  dates are ignored. This is a check for *invented* figures, not for correctness: a real figure attached to
  the wrong department or metric would pass, and the word "one" is not checked. Failure handling:
  Ollama down, timeout, malformed JSON (fence/prose recovery plus one retry), empty retrieval, missing model
  or data. Each case returns calculated text instead of an error, e.g. "AI explanation is currently
  unavailable. Here is the calculated..." The question text is not written to the audit log.
- **Optional LLM:** `docker compose --profile ai up -d`, then
  `docker compose exec ollama ollama pull llama3.2` and `... pull nomic-embed-text`. Without it everything
  above still works. The tests fake the Ollama server, so the LLM happy path is checked against a stub,
  not a real model.

## Design decisions (and why)

- **Constraints live in the database, not just the API.** CHECK constraints on every status
  column, and *partial unique indexes* guaranteeing one ACTIVE admission per bed and per
  patient. The transactional bed assignment relies on these as a backstop.
- **Logout actually works.** JWTs are stateless, so logout stores the token's `jti` in a
  `revoked_tokens` table, which `get_current_user` checks. Deactivating a user also kills
  their existing tokens immediately.
- **No user enumeration.** Unknown email, wrong password and inactive account return the same
  401, and a dummy hash is verified for unknown emails so response time doesn't leak either.
- **Secrets only from the environment.** `DATABASE_URL` and `JWT_SECRET` have no defaults; the
  app refuses to start without them.
- **Audit log stores ids, never patient data.** Verified by a test. Queue priority changes are audited
  too (who, which entry, from and to), because priority decides who is seen first and is not a flow event.
- **Internal errors are never exposed.** Unhandled exceptions return a generic 500; database
  conflicts return 409.
- **Timestamps are timezone-aware UTC.**

## Patient flow state machine

One module (`services/patient_flow.py`) owns every transition; the router, queue and
admission code all call `record_event`, so no path can skip validation.

```
(new) -> ARRIVED -> REGISTERED -> TRIAGED -> QUEUED -> DOCTOR_ASSIGNED -> CONSULTATION_STARTED
      -> CONSULTATION_ENDED -> [TEST_STARTED <-> TEST_COMPLETED] / TREATMENT_STARTED
      -> ADMITTED | DISCHARGED          (DISCHARGED -> ARRIVED starts a new visit)
```

- Timestamps may be backdated (to load history) but never in the future or before the
  previous event.
- `QUEUED` creates the queue entry; consultation events update the queue entry and linked
  appointment automatically. `DISCHARGED` straight from the queue = left without being seen.
- Metrics per visit: registration wait, triage wait, doctor wait, consultation, treatment,
  total journey. Visits are split at each `ARRIVED`; an admitted visit ends at admission.
- Queue order: EMERGENCY > HIGH > NORMAL > LOW, then earliest arrival. The wait estimate
  is `(position // doctors_on_duty) * 15 min`, a simple placeholder. The ML estimate is a separate
  endpoint (`POST /api/predictions/wait-time`).

## Bed assignment and concurrency

Admission is one transaction: lock patient, lock bed (`SELECT ... FOR UPDATE`, with
`SKIP LOCKED` for auto-assign so concurrent requests get different beds), validate the flow
state, create the admission, mark the bed OCCUPIED, commit. Any failure rolls back all of it.
The partial unique indexes are the second layer if the lock logic ever had a bug.

`tests/test_concurrency.py` (runs only on PostgreSQL) fires simultaneous requests and asserts:

- 20 patients, 1 bed: exactly 1 gets 201, 19 get 409
- 20 patients, 5 beds, department-level assign: exactly 5 succeed, each on a different bed
- 1 patient, 10 beds: admitted exactly once
- 10 simultaneous discharges of one admission: released exactly once

## Next steps

- Alembic migrations in place of `create_all`.
- A delay-risk classifier, and pgvector similarity search (not installed today) once the policy corpus outgrows a Python scan.
- Make the doctor daily-capacity check race-proof (see the last limitation below).

## Known limitations

- Tables are created with `create_all` rather than Alembic migrations.
- Doctors can read all patients, not only their assigned ones.
- Queue wait estimates in `GET /api/queue/...` still use a fixed 15-minute average; the ML estimate is `POST /api/predictions/wait-time`.
- Trained models are joblib (pickle) files: only ever load files produced by your own `app.ml.train`.
- The assistant has no conversation memory (each question stands alone) and is ADMIN-only.
- Analytics hours and days are UTC. The generator's roster-based "now" state goes stale (see above).
- Bottleneck baselines need history: on a fresh database they are empty until snapshots accumulate
  (call `POST /api/analytics/snapshot` hourly, e.g. from cron). The generator backfills 90 days.
- Bed occupancy uses today's bed inventory as the denominator for historical ranges.
- All thresholds are plausible defaults, not clinical guidance.
- Doctor daily-capacity check is not race-proof (two simultaneous bookings could both pass);
  bed assignment, which matters more, is.
