# Discharge Policy
Type: policy. Synthetic document for the CareFlow demo, not a real hospital policy.

## Timing
Discharge decisions are made on the morning ward round so that beds are free before the afternoon
admission peak. The target is that 60 percent of discharges happen before 14:00.

## Requirements before discharge
- The treating doctor has documented the discharge summary.
- Medicines and follow-up instructions have been explained to the patient or carer.
- Any follow-up appointment has been booked.

## Recording
Every discharge is recorded in the system. Recording the discharge releases the bed and starts the
cleaning timer. A bed is never released by editing the bed status by hand.

## Early discharge planning
When ward occupancy is above 90 percent, the ward manager lists patients expected to be discharged in
the next 24 hours and starts their paperwork early. Patients who are medically fit but waiting for
transport are moved to the discharge lounge to free the bed.

## Transfers
Transfers between wards follow the same recording rule: the old admission is closed and a new one
is opened in the receiving ward.
