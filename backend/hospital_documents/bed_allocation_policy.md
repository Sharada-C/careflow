# Bed Allocation Policy
Type: policy. Synthetic document for the CareFlow demo, not a real hospital policy.

## Principles
Beds are allocated by clinical need first, then by arrival time. A bed is assigned to one patient at a
time and is released only through a recorded discharge or transfer.

## Emergency bed allocation
1. Patients with EMERGENCY priority who need admission receive the first available bed in the
   Emergency ward or ICU, whichever matches the clinical need.
2. When no Emergency bed is free, the bed manager reserves the next bed released in General Medicine
   for Emergency admissions before any scheduled admission.
3. Patients boarding in Emergency for more than 4 hours are escalated to the duty manager, and
   boarding beyond 12 hours triggers a hospital-wide capacity review.

## Isolation and ICU beds
Isolation beds are used only for infection control cases. ICU beds are reserved for patients who
need intensive monitoring; step-down transfers out of ICU are prioritised when ICU occupancy is high.

## High occupancy
When any ward exceeds 90 percent occupancy, discharge planning for that ward starts early the same
morning. At 95 percent or above the bed manager may defer non-urgent scheduled admissions.

## Maintenance
Beds under maintenance are not counted as available. Cleaning after discharge should take no longer
than 45 minutes.
