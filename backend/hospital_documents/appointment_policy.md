# Appointment Policy
Type: policy. Synthetic document for the CareFlow demo, not a real hospital policy.

## Booking
Outpatient appointments are booked against a doctor's daily capacity. A doctor is not booked beyond
their daily limit. Follow-up visits are booked at the time of consultation where possible.

## Check-in
Patients check in on arrival. A patient who has checked in is placed in the department queue with the
priority recorded at triage or by the booking desk.

## Late arrivals and no-shows
A patient more than 30 minutes late may be asked to rebook if the doctor's list is full. An
appointment is marked NO_SHOW if the patient does not arrive by the end of the session. Repeated
no-shows are reviewed by the department manager.

## Cancellations
Cancellations made more than 24 hours ahead free the slot for another patient. The booking desk
contacts waiting-list patients when a slot is freed.

## Priority over appointments
Appointment times do not override clinical priority: an EMERGENCY or HIGH priority patient is seen
before a scheduled patient who is waiting.
