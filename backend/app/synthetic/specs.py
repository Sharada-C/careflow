"""Behavioural parameters of the synthetic hospital: who arrives when, how long consultations
take, how many doctors are on duty, how many beds each department has.

Every number here is an invented modelling assumption, not real hospital data. The point is
to produce *plausible patterns* (evening Emergency peak, weekday-heavy General Medicine,
long Cardiology consultations, a seasonal wave in occupancy) for analytics and ML demos.
"""

import math
from dataclasses import dataclass

from app.models.enums import BedType

# Arrival weights per hour of day (0-23). Normalised at use, so only ratios matter.
ED_HOURLY = (1.5, 1.2, 1.0, 0.9, 0.9, 1.0, 1.3, 2.0, 3.0, 3.5, 3.8, 4.0,
             4.0, 4.0, 4.2, 4.6, 5.2, 6.0, 6.6, 6.8, 6.2, 5.0, 3.6, 2.4)
OUTPATIENT_HOURLY = (0, 0, 0, 0, 0, 0, 0, 1, 4, 6, 7, 7, 5, 4, 5, 6, 5, 2, 0.5, 0, 0, 0, 0, 0)
PEDS_HOURLY = (0, 0, 0, 0, 0, 0, 0, 1, 3, 5, 6, 6, 5, 4, 5, 6, 6, 4, 2, 1, 0, 0, 0, 0)
LAB_HOURLY = (0, 0, 0, 0, 0, 0, 2, 6, 9, 9, 7, 5, 3, 2, 2, 2, 1, 0.5, 0, 0, 0, 0, 0, 0)


def ed_caps(roster: int) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    """Emergency runs 24/7: thin at night, heavier in the day, full in the evening peak."""
    profile = (
        [math.ceil(0.4 * roster)] * 7 + [math.ceil(0.7 * roster)] * 8 + [roster] * 9
    )
    caps = tuple(profile)
    return caps, caps, caps


def outpatient_caps(roster: int) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    """Weekday clinic hours, half-day Saturday, skeleton Sunday. Evenings wind down so the
    last patients of the day are still seen."""
    weekday = [0] * 24
    weekday[7] = math.ceil(roster / 2)
    for h in range(8, 17):
        weekday[h] = roster
    weekday[17] = math.ceil(roster / 2)
    weekday[18] = math.ceil(roster / 3)
    weekday[19] = 1
    saturday = [0] * 24
    for h in range(8, 13):
        saturday[h] = math.ceil(roster / 2)
    saturday[13] = 1
    sunday = [0] * 24
    for h in range(9, 14):
        sunday[h] = 1
    return tuple(weekday), tuple(saturday), tuple(sunday)


@dataclass(frozen=True)
class DeptSpec:
    name: str
    specialization: str
    share: float                       # share of all visits
    hourly: tuple[float, ...]
    dow: tuple[float, ...]             # Monday..Sunday volume multipliers
    roster: int                        # doctors employed
    caps: tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]  # weekday, Sat, Sun on-duty
    svc_median: float                  # consultation minutes (lognormal median)
    svc_sigma: float
    reg_mean: float                    # registration wait, minutes
    triage_mean: float
    p_emergency: float                 # priority mix; remainder is NORMAL
    p_high: float
    p_low: float
    p_admit: float                     # baseline probability a visit ends in admission
    p_test: float
    p_treat: float
    treat_median: float                # treatment minutes
    p_lwbs: float                      # share of patients who leave if they wait too long
    lwbs_median: float                 # how long such patients tolerate waiting (minutes)
    p_appt: float                      # share of visits that had a booked appointment
    los_median_days: float             # inpatient length of stay
    beds: tuple[tuple[BedType, int], ...]
    bed_prefix: str
    reasons: tuple[str, ...]
    open_only: bool                    # True: no arrivals while the clinic is closed
    bump: float = 0.0                  # size of the seasonal 'flu wave' for this department
    max_wait_median: float = 240.0     # typical limit (minutes) before anyone gives up and leaves


G, ISO, P, ICU, E = (BedType.GENERAL, BedType.ISOLATION, BedType.PRIVATE, BedType.ICU,
                     BedType.EMERGENCY)

SPECS: tuple[DeptSpec, ...] = (
    DeptSpec(
        "Emergency", "Emergency Medicine", 0.28, ED_HOURLY, (1.10, 1.0, 1.0, 1.0, 1.10, 1.20, 1.15),
        5, ed_caps(5), 20, 0.5, 4.0, 6.0, 0.12, 0.28, 0.10, 0.12, 0.35, 0.5, 60, 0.05, 60, 0.0,
        0.8, ((E, 10), (ICU, 2)), "ED",
        ("Chest pain", "Fracture", "Fever", "Abdominal pain", "Laceration", "Breathlessness"),
        open_only=False, bump=0.15, max_wait_median=360.0,
    ),
    DeptSpec(
        "General Medicine", "Internal Medicine", 0.30, OUTPATIENT_HOURLY,
        (1.35, 1.15, 1.05, 1.0, 0.95, 0.5, 0.1),
        7, outpatient_caps(7), 11, 0.45, 3.0, 2.0, 0.01, 0.09, 0.15, 0.03, 0.15, 0.10, 15, 0.015,
        150, 0.65, 4.5, ((G, 46), (ISO, 4)), "GM",
        ("Fever", "Diabetes review", "Hypertension check", "Cough", "Fatigue"),
        open_only=True, bump=0.30,
    ),
    DeptSpec(
        "Cardiology", "Cardiology", 0.08, OUTPATIENT_HOURLY, (1.2, 1.1, 1.0, 1.0, 1.0, 0.3, 0.05),
        4, outpatient_caps(4), 26, 0.4, 3.0, 2.0, 0.01, 0.12, 0.25, 0.06, 0.40, 0.15, 25, 0.01,
        150, 0.85, 4.0, ((G, 16), (ICU, 4)), "CAR",
        ("Palpitations", "ECG follow-up", "Chest tightness", "Hypertension"),
        open_only=True,
    ),
    DeptSpec(
        "Orthopedics", "Orthopedics", 0.10, OUTPATIENT_HOURLY, (1.3, 1.1, 1.0, 1.0, 0.9, 0.4, 0.05),
        3, outpatient_caps(3), 14, 0.4, 3.0, 2.0, 0.01, 0.08, 0.15, 0.06, 0.20, 0.25, 30, 0.015,
        150, 0.80, 5.0, ((G, 20), (P, 4)), "ORT",
        ("Knee pain", "Fracture follow-up", "Back pain", "Sports injury"),
        open_only=True,
    ),
    DeptSpec(
        "Neurology", "Neurology", 0.06, OUTPATIENT_HOURLY, (1.2, 1.1, 1.0, 1.0, 0.95, 0.3, 0.05),
        3, outpatient_caps(3), 22, 0.4, 3.0, 2.0, 0.01, 0.10, 0.25, 0.06, 0.15, 0.15, 25, 0.01,
        150, 0.85, 6.0, ((G, 20), (ICU, 4)), "NEU",
        ("Headache", "Migraine", "Seizure follow-up", "Numbness"),
        open_only=True,
    ),
    DeptSpec(
        "Pediatrics", "Pediatrics", 0.12, PEDS_HOURLY, (1.2, 1.05, 1.0, 1.0, 1.0, 0.8, 0.15),
        4, outpatient_caps(4), 12, 0.4, 3.0, 2.0, 0.01, 0.10, 0.10, 0.02, 0.10, 0.10, 15, 0.01,
        150, 0.60, 3.0, ((G, 8), (ISO, 2)), "PED",
        ("Fever", "Vaccination", "Cough and cold", "Growth check"),
        open_only=True, bump=0.30,
    ),
    DeptSpec(
        "Radiology", "Radiology", 0.03, OUTPATIENT_HOURLY, (1.1, 1.1, 1.0, 1.0, 1.0, 0.5, 0.1),
        2, outpatient_caps(2), 18, 0.4, 3.0, 2.0, 0.01, 0.08, 0.0, 0.0, 0.0, 0.0, 0, 0.01,
        150, 0.90, 0.0, (), "RAD",
        ("X-ray", "Ultrasound", "MRI scan", "CT scan"),
        open_only=True,
    ),
    DeptSpec(
        "Laboratory", "Pathology", 0.03, LAB_HOURLY, (1.2, 1.1, 1.0, 1.0, 1.0, 0.6, 0.1),
        2, outpatient_caps(2), 8, 0.4, 2.0, 1.5, 0.0, 0.03, 0.0, 0.0, 0.0, 0.0, 0, 0.01,
        150, 0.90, 0.0, (), "LAB",
        ("Blood test", "Urine test", "Lipid profile"),
        open_only=True,
    ),
)

# Emergency admissions: half stay in ED observation beds, half move to a ward.
ED_WARD_SPLIT = (
    ("Emergency", 0.50), ("General Medicine", 0.25), ("Cardiology", 0.10),
    ("Orthopedics", 0.075), ("Neurology", 0.075),
)

FIRST_NAMES = (
    "Aarav", "Anaya", "Vivaan", "Diya", "Arjun", "Isha", "Kabir", "Meera", "Rohan", "Saanvi",
    "Aditya", "Kavya", "Nikhil", "Priya", "Rahul", "Sneha", "Karthik", "Lakshmi", "Varun",
    "Pooja", "Suresh", "Anita", "Manoj", "Divya", "Imran", "Fatima", "Joseph", "Maria",
    "Gurpreet", "Simran", "Ravi", "Deepa", "Harish", "Nandini", "Prakash", "Rekha", "Sanjay",
    "Tara", "Vikram", "Zoya",
)
LAST_NAMES = (
    "Sharma", "Iyer", "Nair", "Reddy", "Patel", "Gowda", "Rao", "Kumar", "Singh", "Menon",
    "Hegde", "Joshi", "Shetty", "Khan", "Das", "Bose", "Mehta", "Kulkarni", "Naik", "Pillai",
    "Verma", "Gupta", "Bhat", "Desai", "Fernandes", "D'Souza", "Chatterjee", "Banerjee",
    "Agarwal", "Kapoor",
)
BLOOD_GROUPS = (("O+", 38), ("A+", 22), ("B+", 25), ("AB+", 7), ("O-", 3), ("A-", 2),
                ("B-", 2), ("AB-", 1))
