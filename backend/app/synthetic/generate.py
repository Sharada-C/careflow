"""Synthetic hospital data generator.

    python -m app.synthetic.generate --patients 30000 --days 90 --seed 42 --reset

How it works (so the output is *internally consistent*, not just random rows):

1. Arrivals: per department, per hour, Poisson counts from a rate that depends on hour of day,
   day of week and a slow seasonal wave.
2. Queue simulation: each department is simulated as a priority queue served by doctors who
   work shifts (with random absences). Waiting times therefore *emerge* from queue length,
   doctors on duty and priority, which is exactly the relationship the ML model has to learn.
   Some patients give up and leave without being seen.
3. Outcomes: tests, treatment, discharge or admission. Admissions allocate real beds
   (no overlaps, boarding when a ward is full).
4. Everything is written as the same rows the API would create (flow events that obey the
   state machine, queue entries, appointments, admissions), plus hourly `hospital_metrics`.

All names, phone numbers and emails are fake (`example.org`, `+00` phone prefix, `SYN` ids).
The data is deterministic for a given --seed.
"""

from __future__ import annotations

import argparse
import heapq
import math
import random
import secrets
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta

import numpy as np
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.orm import Session

from app.core.database import Base, SessionLocal, engine, utcnow
from app.core.security import hash_password
from app.models import (
    Admission,
    Alert,
    Appointment,
    Bed,
    Department,
    Doctor,
    HospitalMetric,
    Patient,
    PatientFlowEvent,
    QueueEntry,
    User,
)
from app.models.enums import (
    AdmissionStatus,
    AppointmentStatus,
    AvailabilityStatus,
    BedStatus,
    BedType,
    QueueStatus,
    Role,
)
from app.seed import DEPARTMENTS
from app.synthetic.specs import (
    BLOOD_GROUPS,
    ED_WARD_SPLIT,
    FIRST_NAMES,
    LAST_NAMES,
    SPECS,
    DeptSpec,
)

INF = math.inf
VISITS_PER_PATIENT = 1.4
PATIENT_REVISIT_GAP_MIN = 30 * 24 * 60   # a patient's visits are >= 30 days apart (LOS cap is 21)
CLEANING_MIN = 30
MAX_BOARDING_MIN = 12 * 60
SYNTHETIC_EMAIL_DOMAIN = "synthetic.example"
RANK = {"EMERGENCY": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}

# simulation event kinds (lower sorts first at equal time)
DEPARTURE, TICK, RENEGE, ARRIVAL = 0, 1, 2, 3


@dataclass(slots=True)
class Visit:
    dept: int                 # index into SPECS
    arrival: float            # minutes since the horizon start
    priority: str
    reg: float
    triage: float
    svc: float
    walk: float
    patience: float
    has_appt: bool
    test: bool
    test_gap: float
    test_dur: float
    treat: bool
    treat_gap: float
    treat_dur: float
    admit: bool
    final_gap: float
    ward: int                 # index into SPECS where an admission would happen
    patient: int = -1
    queued: float = 0.0
    state: str = "new"        # new -> waiting -> started | left
    doc: int = -1
    assigned: float = math.nan
    start: float = math.nan
    end: float = math.nan
    left_at: float = math.nan
    admit_candidate: float = math.nan
    admit_at: float = math.nan
    discharge_at: float = math.nan
    bed_idx: int = -1
    events: list = field(default_factory=list)
    appt_id: int = 0


@dataclass
class BedState:
    id: int
    number: str
    dept: int
    type: BedType
    free_at: float = 0.0


# --------------------------------------------------------------------------- small helpers


def _lognorm(rng: random.Random, median: float, sigma: float) -> float:
    return rng.lognormvariate(math.log(median), sigma)


def _gamma(rng: random.Random, mean: float) -> float:
    return max(0.5, rng.gammavariate(2.0, mean / 2.0))


def _weighted(rng: random.Random, pairs):
    total = sum(w for _, w in pairs)
    r = rng.random() * total
    for item, w in pairs:
        r -= w
        if r <= 0:
            return item
    return pairs[-1][0]


def _trend(spec: DeptSpec, day: int, days: int) -> float:
    """Slow seasonal wave, plus a 'flu season' bump for a few departments."""
    value = 1.0 + 0.10 * math.sin(2 * math.pi * day / 45.0)
    value += spec.bump * math.exp(-(((day - 0.65 * days) / 6.0) ** 2))
    return value


# --------------------------------------------------------------------------- generation steps


def _caps_matrix(spec: DeptSpec, days: int, base_weekday: int, rng: random.Random) -> np.ndarray:
    caps = np.zeros(days * 24, dtype=int)
    for d in range(days):
        weekday = (base_weekday + d) % 7
        profile = spec.caps[0 if weekday < 5 else (1 if weekday == 5 else 2)]
        absent = min(0.3, max(0.0, rng.gauss(0.05, 0.04)))   # share of staff absent that day
        for h in range(24):
            on_duty = profile[h]
            caps[d * 24 + h] = max(1, round(on_duty * (1 - absent))) if on_duty > 0 else 0
    return caps


def _new_visit(idx: int, spec: DeptSpec, arrival: float, rng: random.Random, ward_of: dict) -> Visit:
    r = rng.random()
    if r < spec.p_emergency:
        priority = "EMERGENCY"
    elif r < spec.p_emergency + spec.p_high:
        priority = "HIGH"
    elif r > 1 - spec.p_low:
        priority = "LOW"
    else:
        priority = "NORMAL"
    svc_scale = {"EMERGENCY": 1.5, "HIGH": 1.2, "NORMAL": 1.0, "LOW": 0.8}[priority]
    admit_scale = {"EMERGENCY": 2.5, "HIGH": 1.5, "NORMAL": 1.0, "LOW": 0.3}[priority]
    admit = rng.random() < min(0.9, spec.p_admit * admit_scale)
    ward = idx
    if admit and spec.name == "Emergency":
        ward = ward_of[_weighted(rng, ED_WARD_SPLIT)]
    return Visit(
        dept=idx,
        arrival=arrival,
        priority=priority,
        reg=_gamma(rng, spec.reg_mean),
        triage=_gamma(rng, spec.triage_mean),
        svc=_lognorm(rng, spec.svc_median, spec.svc_sigma) * svc_scale,
        walk=rng.uniform(1.0, 3.0),
        patience=(_lognorm(rng, spec.lwbs_median, 0.5) if rng.random() < spec.p_lwbs
                  else _lognorm(rng, spec.max_wait_median, 0.4)),
        has_appt=rng.random() < spec.p_appt,
        test=rng.random() < spec.p_test,
        test_gap=rng.uniform(3, 10),
        test_dur=_lognorm(rng, 30, 0.5),
        treat=rng.random() < spec.p_treat,
        treat_gap=rng.uniform(5, 15),
        treat_dur=_lognorm(rng, max(spec.treat_median, 10), 0.5),
        admit=admit,
        final_gap=rng.uniform(2, 10),
        ward=ward,
    )


def _generate_visits(total_visits, days, base_weekday, now_min, caps, surge_cells, rng, nrng):
    ward_of = {s.name: i for i, s in enumerate(SPECS)}
    visits: list[Visit] = []
    for idx, spec in enumerate(SPECS):
        weights = [spec.dow[(base_weekday + d) % 7] * _trend(spec, d, days) for d in range(days)]
        daily_base = spec.share * total_visits / sum(weights)
        hourly = np.array(spec.hourly, dtype=float)
        hourly /= hourly.sum()
        lam = np.zeros((days, 24))
        for d in range(days):
            lam[d] = daily_base * weights[d] * hourly
        if spec.open_only:
            lam *= (caps[idx].reshape(days, 24) > 0)
        if spec.name == "Emergency":
            for cell in surge_cells:
                # A spike (+7 patients/hour at least), so it stands out even in quiet hours.
                lam[cell // 24, cell % 24] = max(lam[cell // 24, cell % 24] * 1.7,
                                                 lam[cell // 24, cell % 24] + 7.0)
        counts = nrng.poisson(lam)
        for d, h in zip(*np.nonzero(counts), strict=True):
            for _ in range(int(counts[d, h])):
                minute = (int(d) * 24 + int(h)) * 60 + rng.random() * 60
                if minute <= now_min:
                    visits.append(_new_visit(idx, spec, minute, rng, ward_of))
    visits.sort(key=lambda v: v.arrival)
    return visits


def _assign_patients(visits: list[Visit], rng: random.Random) -> int:
    """Pick the patient for each visit. 30% are returning patients, never within 30 days of
    their previous visit, so visits and admissions of one patient can't overlap."""
    pending: deque = deque()
    pool: list[int] = []
    next_id = 0
    for v in visits:
        while pending and pending[0][0] <= v.arrival - PATIENT_REVISIT_GAP_MIN:
            pool.append(pending.popleft()[1])
        if pool and rng.random() < 0.30:
            i = rng.randrange(len(pool))
            pool[i], pool[-1] = pool[-1], pool[i]
            v.patient = pool.pop()
        else:
            v.patient = next_id
            next_id += 1
        pending.append((v.arrival, v.patient))
    return next_id


def _simulate_department(visits: list[Visit], caps: np.ndarray, roster: int, now_min: float):
    """Priority queue served by on-duty doctors. Mutates the visits; returns doctor busy flags."""
    heap: list = []
    seq = 0

    def push(t, kind, payload):
        nonlocal seq
        seq += 1
        heapq.heappush(heap, (t, kind, seq, payload))

    for v in visits:
        v.queued = v.arrival + v.reg + v.triage + 1.0
        if v.queued <= now_min:
            push(v.queued, ARRIVAL, v)
    for hour in range(int(now_min // 60) + 1):
        push(hour * 60.0, TICK, hour)

    waiting: list = []
    busy = [False] * roster
    cap = 0
    wseq = 0

    def dispatch(t: float) -> None:
        while True:
            while waiting and waiting[0][3].state != "waiting":
                heapq.heappop(waiting)
            if not waiting:
                return
            free = next((i for i in range(min(cap, roster)) if not busy[i]), None)
            if free is None:
                return
            v = heapq.heappop(waiting)[3]
            v.state, v.doc, v.assigned = "started", free, t
            v.start = t + v.walk
            v.end = v.start + v.svc
            busy[free] = True
            push(v.end, DEPARTURE, free)

    while heap:
        t, kind, _, payload = heapq.heappop(heap)
        if t > now_min:
            break
        if kind == TICK:
            cap = int(caps[payload]) if payload < len(caps) else 0
        elif kind == ARRIVAL:
            payload.state = "waiting"
            wseq += 1
            heapq.heappush(waiting, (RANK[payload.priority], t, wseq, payload))
            if payload.patience < INF:
                push(t + payload.patience, RENEGE, payload)
        elif kind == DEPARTURE:
            busy[payload] = False
        elif kind == RENEGE and payload.state == "waiting":
            payload.state, payload.left_at = "left", t
        dispatch(t)
    return busy


def _build_events(v: Visit, dept_id: int, doctor_ids: list[int]) -> None:
    """Flow events for one visit, in order, before bed allocation. Obeys the state machine."""
    ev = [
        ("ARRIVED", v.arrival, None, None, None),
        ("REGISTERED", v.arrival + v.reg, None, None, None),
        ("TRIAGED", v.arrival + v.reg + v.triage, None, None, None),
        ("QUEUED", v.queued, dept_id, None, None),
    ]
    if v.state == "left":
        ev.append(("DISCHARGED", v.left_at, dept_id, None, "Left without being seen"))
    elif v.state == "started":
        doc = doctor_ids[v.doc]
        ev += [
            ("DOCTOR_ASSIGNED", v.assigned, dept_id, doc, None),
            ("CONSULTATION_STARTED", v.start, dept_id, doc, None),
            ("CONSULTATION_ENDED", v.end, dept_id, doc, None),
        ]
        cur = v.end
        if v.test:
            ev.append(("TEST_STARTED", cur + v.test_gap, dept_id, doc, None))
            cur += v.test_gap + v.test_dur
            ev.append(("TEST_COMPLETED", cur, dept_id, doc, None))
        if v.treat:
            ev.append(("TREATMENT_STARTED", cur + v.treat_gap, dept_id, doc, None))
            cur += v.treat_gap + v.treat_dur
        final = cur + v.final_gap
        if v.admit:
            v.admit_candidate = final
        else:
            ev.append(("DISCHARGED", final, dept_id, doc, None))
    v.events = ev


def _make_beds(first_id: int) -> tuple[list[BedState], dict[int, list[BedState]]]:
    beds: list[BedState] = []
    by_dept: dict[int, list[BedState]] = {}
    bed_id = first_id
    for idx, spec in enumerate(SPECS):
        n = 0
        for bed_type, count in spec.beds:
            for _ in range(count):
                n += 1
                bed = BedState(bed_id, f"{spec.bed_prefix}-{n:03d}", idx, bed_type)
                beds.append(bed)
                by_dept.setdefault(idx, []).append(bed)
                bed_id += 1
    return beds, by_dept


def _allocate_beds(visits: list[Visit], by_dept, doctor_ids, dept_ids, rng, beds) -> None:
    candidates = sorted((v for v in visits if v.admit and v.state == "started"),
                        key=lambda v: v.admit_candidate)
    index = {b.id: i for i, b in enumerate(beds)}
    for v in candidates:
        pool = by_dept.get(v.ward)
        ta = v.admit_candidate
        if not pool:  # defensive: department without beds -> treat as discharge
            v.admit = False
            v.events.append(("DISCHARGED", ta, dept_ids[v.dept], doctor_ids[v.dept][v.doc], None))
            continue
        spec = SPECS[v.ward]
        default_type = spec.beds[0][0]
        roll = rng.random()
        pref = default_type
        if roll < 0.15 and any(b.type == BedType.ICU for b in pool):
            pref = BedType.ICU
        elif roll < 0.20 and any(b.type == BedType.ISOLATION for b in pool):
            pref = BedType.ISOLATION
        elif roll < 0.30 and any(b.type == BedType.PRIVATE for b in pool):
            pref = BedType.PRIVATE
        typed = [b for b in pool if b.type == pref] or pool
        free = [b for b in typed if b.free_at <= ta] or [b for b in pool if b.free_at <= ta]
        if free:
            bed, at = min(free, key=lambda b: b.free_at), ta
        else:
            bed = min(typed, key=lambda b: b.free_at)
            at = bed.free_at + 1.0
            if at - ta > MAX_BOARDING_MIN:   # nowhere to put them: send home instead
                v.admit = False
                v.events.append(
                    ("DISCHARGED", ta, dept_ids[v.dept], doctor_ids[v.dept][v.doc], None)
                )
                continue
        median = 0.8 if (spec.name == "Emergency") else spec.los_median_days
        if bed.type == BedType.ICU:
            median *= 0.8
        los_days = min(max(_lognorm(rng, median, 0.5), 0.2 if spec.name == "Emergency" else 0.25),
                       3.0 if spec.name == "Emergency" else 21.0)
        v.admit_at, v.discharge_at = at, at + los_days * 1440.0
        v.bed_idx = index[bed.id]
        bed.free_at = v.discharge_at + CLEANING_MIN
        doc = doctor_ids[v.dept][v.doc]
        v.events.append(("ADMITTED", at, dept_ids[v.ward], doc, None))
        v.events.append(("DISCHARGED", v.discharge_at, dept_ids[v.ward], doc, None))


def _snapshots(visits, caps, bed_states, admissions, n_hours, now_min, dept_ids, base):
    """Hourly hospital_metrics rows, computed from the simulation ground truth."""
    rows = []
    starts = np.arange(n_hours) * 60.0
    for idx, dept_id in enumerate(dept_ids):
        mine = [v for v in visits if v.dept == idx and v.state != "new"]
        queued = np.sort(np.array([v.queued for v in mine]))
        ended = np.sort(np.array(
            [v.start if v.state == "started" else v.left_at for v in mine if v.state != "waiting"]
        ))
        qlen = (np.searchsorted(queued, starts, side="right")
                - np.searchsorted(ended, starts, side="right"))
        arrivals = np.bincount((queued // 60).astype(int), minlength=n_hours)[:n_hours]
        started = [v for v in mine if v.state == "started" and v.start <= now_min]
        hours = np.array([int(v.start // 60) for v in started], dtype=int)
        waits = np.array([v.start - v.queued for v in started], dtype=float)
        n_started = np.bincount(hours, minlength=n_hours)[:n_hours]
        sum_wait = np.bincount(hours, weights=waits, minlength=n_hours)[:n_hours]
        mine_beds = [b for b in bed_states if b.dept == idx]
        adm = [a for a in admissions if a[1] == idx]
        admit_t = np.sort(np.array([a[2] for a in adm]))
        disch_t = np.sort(np.array([a[3] for a in adm]))
        occupied = (np.searchsorted(admit_t, starts, side="right")
                    - np.searchsorted(disch_t, starts, side="right"))
        for h in range(n_hours):
            rows.append({
                "timestamp": base + timedelta(hours=h),
                "department_id": dept_id,
                "queue_length": int(qlen[h]),
                "doctors_on_duty": int(caps[idx][h]),
                "arrivals": int(arrivals[h]),
                "consultations_started": int(n_started[h]),
                "avg_wait_min": round(float(sum_wait[h] / n_started[h]), 2) if n_started[h] else None,
                "occupied_beds": int(occupied[h]),
                "total_beds": len(mine_beds),
            })
    return rows


# --------------------------------------------------------------------------- database side


def _bulk(db: Session, model, rows: list[dict], chunk: int = 5000) -> None:
    for i in range(0, len(rows), chunk):
        db.execute(insert(model), rows[i:i + chunk])


def _ensure_departments(db: Session) -> dict[str, int]:
    for name, description, location, capacity in DEPARTMENTS:
        if not db.scalar(select(Department.id).where(Department.name == name)):
            db.add(Department(name=name, description=description, location=location, capacity=capacity))
    db.flush()
    return {name: i for name, i in db.execute(select(Department.name, Department.id)).all()}


def wipe_operational_data(db: Session) -> None:
    """Remove everything the generator creates. Users, departments and the demo accounts stay."""
    for model in (PatientFlowEvent, QueueEntry, Admission, Appointment, Alert, HospitalMetric,
                  Bed, Patient):
        db.execute(delete(model))
    synthetic_users = select(User.id).where(User.email.like(f"%@{SYNTHETIC_EMAIL_DOMAIN}"))
    db.execute(delete(Doctor).where(Doctor.user_id.in_(synthetic_users)))
    db.execute(delete(User).where(User.email.like(f"%@{SYNTHETIC_EMAIL_DOMAIN}")))
    db.flush()


def _max_id(db: Session, model) -> int:
    return db.scalar(select(text("COALESCE(MAX(id), 0)")).select_from(model)) or 0


def _roster(db: Session, dept_ids: list[int], rng: random.Random):
    """Doctors per department (existing ones are reused), creating the missing ones."""
    shared_hash = hash_password(secrets.token_urlsafe(24))   # nobody can log in as these
    next_user, next_doc = _max_id(db, User) + 1, _max_id(db, Doctor) + 1
    users, doctors, ids = [], [], []
    serial = 0
    for idx, spec in enumerate(SPECS):
        existing = list(db.scalars(
            select(Doctor.id).where(Doctor.department_id == dept_ids[idx]).order_by(Doctor.id)
        ))[: spec.roster]
        mine = list(existing)
        while len(mine) < spec.roster:
            serial += 1
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            users.append({
                "id": next_user, "name": f"Dr. {first} {last}", "role": Role.DOCTOR.value,
                "email": f"dr{serial:03d}@{SYNTHETIC_EMAIL_DOMAIN}", "password_hash": shared_hash,
                "is_active": True,
            })
            doctors.append({
                "id": next_doc, "user_id": next_user, "department_id": dept_ids[idx],
                "specialization": spec.specialization, "license_number": f"SYN-{serial:04d}",
                "availability_status": AvailabilityStatus.AVAILABLE.value,
                "max_daily_appointments": 60,
            })
            mine.append(next_doc)
            next_user += 1
            next_doc += 1
        ids.append(mine)
    return users, doctors, ids


def _patient_rows(n_patients, first_visit, base, first_id, rng):
    rows = []
    for pid in range(n_patients):
        dept_idx, arrival_min = first_visit[pid]
        child = SPECS[dept_idx].name == "Pediatrics"
        age_years = rng.uniform(0, 14.9) if child else min(95, max(16, rng.gauss(46, 19)))
        arrived = base + timedelta(minutes=arrival_min)
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        dob = (arrived - timedelta(days=age_years * 365.25)).date()
        number = first_id + pid
        rows.append({
            "id": number,
            "medical_record_number": f"MRN-S{number:07d}",
            "first_name": first, "last_name": last, "date_of_birth": dob,
            "gender": rng.choice(("female", "male")),
            "phone": f"+00-{rng.randrange(10**8):08d}",
            "email": f"{first}.{last}.{number}@example.org".lower().replace("'", ""),
            "address": f"{rng.randrange(1, 400)} Synthetic Street, Testville",
            "emergency_contact": "Synthetic Contact +00-00000000",
            "blood_group": _weighted(rng, BLOOD_GROUPS), "is_active": True,
            "created_at": arrived - timedelta(minutes=10), "updated_at": arrived - timedelta(minutes=10),
        })
    return rows


def generate(
    db: Session,
    *,
    patients: int = 30000,
    days: int = 90,
    seed: int = 42,
    surge: bool = True,
    reset: bool = False,
    now: datetime | None = None,
) -> dict:
    """Populate the database. With `surge`, Emergency is hit by a demand spike and staff
    shortage in the last 4 hours so that bottleneck detection has something to find."""
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    now = (now or utcnow()).astimezone(UTC)
    ids_by_name = _ensure_departments(db)
    dept_ids = [ids_by_name[s.name] for s in SPECS]

    if db.scalar(select(Patient.id).limit(1)) is not None:
        if not reset:
            raise RuntimeError("Database already contains patients. Re-run with reset=True/--reset.")
    if reset:
        wipe_operational_data(db)

    base = datetime.combine(now.date() - timedelta(days=days - 1), time(0), tzinfo=UTC)
    base_weekday = base.weekday()
    now_min = (now - base).total_seconds() / 60.0
    cur_hour = int(now_min // 60)

    caps = [_caps_matrix(spec, days, base_weekday, rng) for spec in SPECS]
    surge_cells: list[int] = []
    if surge:
        ed = [i for i, s in enumerate(SPECS) if s.name == "Emergency"][0]
        surge_cells = [c for c in range(cur_hour - 3, cur_hour + 1) if c >= 0]
        for c in surge_cells:
            caps[ed][c] = max(2, caps[ed][c] - 2)

    visits = _generate_visits(round(patients * VISITS_PER_PATIENT), days, base_weekday, now_min,
                              caps, surge_cells, rng, nrng)
    n_patients = _assign_patients(visits, rng)

    users, doctors, doctor_ids = _roster(db, dept_ids, rng)
    busy_flags = []
    for idx in range(len(SPECS)):
        mine = [v for v in visits if v.dept == idx]
        busy_flags.append(_simulate_department(mine, caps[idx], SPECS[idx].roster, now_min))
        for v in mine:
            _build_events(v, dept_ids[idx], doctor_ids[idx])

    next_bed = _max_id(db, Bed) + 1
    bed_states, beds_by_dept = _make_beds(next_bed)
    _allocate_beds(visits, beds_by_dept, doctor_ids, dept_ids, rng, bed_states)

    # ---- admissions that have actually started by now
    admissions = []   # (visit, ward idx, admit_at, discharge_at)
    for v in visits:
        if v.admit and v.state == "started" and v.admit_at <= now_min:
            admissions.append((v, v.ward, v.admit_at, v.discharge_at))

    snapshot_rows = _snapshots(
        visits, caps, bed_states, [(a[0], a[1], a[2], a[3]) for a in admissions],
        cur_hour + 1, now_min, dept_ids, base,
    )

    # ---- row construction
    first_visit: dict[int, tuple[int, float]] = {}
    for v in visits:
        first_visit.setdefault(v.patient, (v.dept, v.arrival))
    next_patient = _max_id(db, Patient) + 1
    patient_rows = _patient_rows(n_patients, first_visit, base, next_patient, rng)

    next_appt = _max_id(db, Appointment) + 1
    appt_rows, queue_rows, event_rows = [], [], []
    ts = lambda m: base + timedelta(minutes=m)   # noqa: E731
    for v in visits:
        spec = SPECS[v.dept]
        patient_id = next_patient + v.patient
        kept = [e for e in v.events if e[1] <= now_min]
        types = {e[0] for e in kept}
        for etype, minute, dept, doc, notes in kept:
            event_rows.append({
                "patient_id": patient_id, "event_type": etype, "timestamp": ts(minute),
                "department_id": dept, "doctor_id": doc, "notes": notes,
            })
        if "QUEUED" not in types:
            continue
        if "DISCHARGED" in types and "CONSULTATION_STARTED" not in types:
            q_status, a_status = QueueStatus.LEFT, AppointmentStatus.NO_SHOW
        elif "CONSULTATION_ENDED" in types:
            q_status, a_status = QueueStatus.DONE, AppointmentStatus.COMPLETED
        elif "CONSULTATION_STARTED" in types:
            q_status, a_status = QueueStatus.IN_CONSULTATION, AppointmentStatus.IN_CONSULTATION
        else:
            q_status, a_status = QueueStatus.WAITING, AppointmentStatus.WAITING
        doctor_id = doctor_ids[v.dept][v.doc] if "DOCTOR_ASSIGNED" in types else None
        appt_id = None
        if v.has_appt and spec.name != "Emergency":
            appt_id = next_appt
            next_appt += 1
            when = ts(v.arrival)
            appt_rows.append({
                "id": appt_id, "patient_id": patient_id, "doctor_id": doctor_id,
                "department_id": dept_ids[v.dept], "appointment_date": when.date(),
                "scheduled_time": time(when.hour, (when.minute // 5) * 5),
                "status": a_status.value, "priority": v.priority,
                "reason": rng.choice(spec.reasons), "created_at": when - timedelta(days=2),
            })
        queue_rows.append({
            "department_id": dept_ids[v.dept], "patient_id": patient_id,
            "appointment_id": appt_id, "doctor_id": doctor_id, "priority": v.priority,
            "arrival_time": ts(v.arrival), "status": q_status.value, "estimated_wait_minutes": None,
        })

    # Future SCHEDULED appointments and a few historical no-shows / cancellations.
    outpatient = [i for i, s in enumerate(SPECS) if s.name != "Emergency" and s.p_appt > 0]
    per_day = {i: max(1, round(SPECS[i].share * patients * VISITS_PER_PATIENT / days * 0.6))
               for i in outpatient}
    for ahead in range(1, 4):
        day = (now + timedelta(days=ahead)).date()
        if day.weekday() >= 5:
            continue
        for i in outpatient:
            for _ in range(per_day[i]):
                appt_rows.append({
                    "id": next_appt, "patient_id": next_patient + rng.randrange(n_patients),
                    "doctor_id": rng.choice(doctor_ids[i]), "department_id": dept_ids[i],
                    "appointment_date": day,
                    "scheduled_time": time(rng.randrange(8, 17), rng.choice((0, 15, 30, 45))),
                    "status": AppointmentStatus.SCHEDULED.value, "priority": "NORMAL",
                    "reason": rng.choice(SPECS[i].reasons), "created_at": now - timedelta(days=1),
                })
                next_appt += 1
    for _ in range(round(len(appt_rows) * 0.06)):
        i = rng.choice(outpatient)
        when = ts(rng.uniform(0, now_min))
        appt_rows.append({
            "id": next_appt, "patient_id": next_patient + rng.randrange(n_patients),
            "doctor_id": rng.choice(doctor_ids[i]), "department_id": dept_ids[i],
            "appointment_date": when.date(), "scheduled_time": time(rng.randrange(8, 17), 0),
            "status": rng.choice((AppointmentStatus.NO_SHOW, AppointmentStatus.CANCELLED)).value,
            "priority": "NORMAL", "reason": rng.choice(SPECS[i].reasons),
            "created_at": when - timedelta(days=3),
        })
        next_appt += 1

    admission_rows = []
    active_bed: set[int] = set()
    for v, ward, admit_at, discharge_at in admissions:
        bed = bed_states[v.bed_idx]
        active = discharge_at > now_min
        if active:
            active_bed.add(v.bed_idx)
        admission_rows.append({
            "patient_id": next_patient + v.patient, "department_id": dept_ids[ward], "bed_id": bed.id,
            "admission_time": ts(admit_at),
            "expected_discharge": ts(admit_at + (discharge_at - admit_at) * rng.uniform(0.9, 1.2)),
            "actual_discharge": None if active else ts(discharge_at),
            "admission_reason": rng.choice(SPECS[v.dept].reasons),
            "status": (AdmissionStatus.ACTIVE if active else AdmissionStatus.DISCHARGED).value,
        })

    free_idx = [i for i in range(len(bed_states)) if i not in active_bed]
    maintenance = set(rng.sample(free_idx, min(3, len(free_idx))))
    bed_rows = [{
        "id": b.id, "bed_number": b.number, "department_id": dept_ids[b.dept],
        "bed_type": b.type.value,
        "status": (BedStatus.OCCUPIED if i in active_bed
                   else BedStatus.MAINTENANCE if i in maintenance else BedStatus.AVAILABLE).value,
    } for i, b in enumerate(bed_states)]

    # ---- doctors' live availability at "now"
    status_of: dict[int, str] = {}
    for idx, spec in enumerate(SPECS):
        on_duty = int(caps[idx][cur_hour])
        is_surge_dept = surge and spec.name == "Emergency"
        for i, doc_id in enumerate(doctor_ids[idx]):
            if i < on_duty:
                status_of[doc_id] = (AvailabilityStatus.BUSY if busy_flags[idx][i]
                                     else AvailabilityStatus.AVAILABLE).value
            elif is_surge_dept and i < on_duty + 2:
                status_of[doc_id] = AvailabilityStatus.ON_LEAVE.value
            else:
                status_of[doc_id] = AvailabilityStatus.OFFLINE.value
    for row in doctors:
        row["availability_status"] = status_of[row["id"]]

    # ---- write
    _bulk(db, User, users)
    _bulk(db, Doctor, doctors)
    existing_doc_ids = {d for ids in doctor_ids for d in ids} - {r["id"] for r in doctors}
    for status in {status_of[d] for d in existing_doc_ids}:
        same = [d for d in existing_doc_ids if status_of[d] == status]
        db.execute(update(Doctor).where(Doctor.id.in_(same)).values(availability_status=status))
    _bulk(db, Patient, patient_rows)
    _bulk(db, Bed, bed_rows)
    _bulk(db, Appointment, appt_rows)
    _bulk(db, QueueEntry, queue_rows)
    _bulk(db, PatientFlowEvent, event_rows, chunk=10000)
    _bulk(db, Admission, admission_rows)
    _bulk(db, HospitalMetric, snapshot_rows)
    if engine.dialect.name == "postgresql":
        for table in ("users", "doctors", "patients", "beds", "appointments"):
            db.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"(SELECT COALESCE(MAX(id), 1) FROM {table}))"
            ))
    db.commit()

    return _stats(visits, bed_states, admissions, active_bed, now_min, days, {
        "patients": len(patient_rows), "visits": len(visits), "flow_events": len(event_rows),
        "appointments": len(appt_rows), "queue_entries": len(queue_rows),
        "admissions": len(admission_rows), "beds": len(bed_rows), "doctors": len(doctors),
        "hospital_metrics": len(snapshot_rows),
    })


def _stats(visits, bed_states, admissions, active_bed, now_min, days, counts) -> dict:
    waits = {s.name: [] for s in SPECS}
    for v in visits:
        if v.state == "started" and v.start <= now_min:
            waits[SPECS[v.dept].name].append(v.start - v.queued)
    horizon = max(0.0, now_min - 30 * 1440)
    occupancy = {}
    for idx, spec in enumerate(SPECS):
        n_beds = sum(1 for b in bed_states if b.dept == idx)
        if not n_beds:
            continue
        busy_min = sum(max(0.0, min(d, now_min) - max(a, horizon))
                       for _, w, a, d in admissions if w == idx)
        occupancy[spec.name] = round(100 * busy_min / (n_beds * (now_min - horizon)), 1)
    return {
        "counts": counts,
        "avg_wait_min": {k: round(sum(w) / len(w), 1) for k, w in waits.items() if w},
        "avg_bed_occupancy_pct_last_30d": occupancy,
        "left_without_being_seen": sum(1 for v in visits if v.state == "left"),
        "currently_waiting": sum(1 for v in visits if v.state == "waiting"),
        "currently_admitted": len(active_bed),
        "days": days,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic CareFlow hospital data")
    parser.add_argument("--patients", type=int, default=30000)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-surge", action="store_true", help="skip the Emergency demand spike")
    parser.add_argument("--reset", action="store_true", help="delete existing generated data first")
    args = parser.parse_args()
    if not 100 <= args.patients <= 100_000 or not 7 <= args.days <= 365:
        parser.error("--patients must be 100..100000 and --days 7..365")
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        stats = generate(db, patients=args.patients, days=args.days, seed=args.seed,
                         surge=not args.no_surge, reset=args.reset)
    print("Generated:")
    for key, value in stats["counts"].items():
        print(f"  {key:18s}{value:>9,}")
    print("Average wait (min):", stats["avg_wait_min"])
    print("Bed occupancy % (last 30 days):", stats["avg_bed_occupancy_pct_last_30d"])
    print("Left without being seen:", stats["left_without_being_seen"],
          "| waiting now:", stats["currently_waiting"], "| admitted now:", stats["currently_admitted"])


if __name__ == "__main__":
    main()
