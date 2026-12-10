// What a user can do next for a patient.
//
// The server decides what is ALLOWED: GET /api/patient-flow/{id} returns `allowed_next`, derived from
// the state machine in backend/app/services/patient_flow.py. This module only decides how each allowed
// event is presented and which roles may trigger it, so the UI cannot drift from the state machine.
// The API still enforces every role rule; hiding a button is a convenience, not security.

export const STAFF = ["ADMIN", "STAFF"];
export const CLINICAL = ["ADMIN", "STAFF", "DOCTOR"];

export const PRIORITIES = ["LOW", "NORMAL", "HIGH", "EMERGENCY"];
export const BED_TYPES = ["GENERAL", "ICU", "EMERGENCY", "ISOLATION", "PRIVATE"];
export const BLOOD_GROUPS = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"];

// kind decides what happens on click:
//   event            record the event right away (POST /api/patient-flow/events)
//   queue / assign / admit   open a small form first
//   consult          PUT /api/queue/{dept}/patients/{id} with a status
// A trailing "…" in a label means "opens a form".
const CATALOG = {
  ARRIVED: { label: "Start new visit", kind: "event", roles: STAFF },
  REGISTERED: { label: "Register patient", kind: "event", roles: STAFF },
  TRIAGED: { label: "Complete triage", kind: "event", roles: STAFF },
  QUEUED: { label: "Add to queue…", kind: "queue", roles: STAFF },
  DOCTOR_ASSIGNED: { label: "Assign doctor…", kind: "assign", roles: STAFF },
  CONSULTATION_STARTED: { label: "Start consultation", kind: "consult", status: "IN_CONSULTATION", roles: CLINICAL },
  CONSULTATION_ENDED: { label: "Finish consultation", kind: "consult", status: "DONE", roles: CLINICAL },
  TEST_STARTED: { label: "Start test", kind: "event", roles: CLINICAL },
  TEST_COMPLETED: { label: "Complete test", kind: "event", roles: CLINICAL },
  TREATMENT_STARTED: { label: "Start treatment", kind: "event", roles: CLINICAL },
  ADMITTED: { label: "Admit to a bed…", kind: "admit", roles: STAFF },
};

// Forward progress first, then the ways out.
const ORDER = [
  "ARRIVED", "REGISTERED", "TRIAGED", "QUEUED", "DOCTOR_ASSIGNED", "CONSULTATION_STARTED",
  "CONSULTATION_ENDED", "TEST_STARTED", "TEST_COMPLETED", "TREATMENT_STARTED", "ADMITTED", "DISCHARGED",
];

/** DISCHARGED means three different things depending on where the patient is. */
function dischargeAction(current) {
  if (current === "ADMITTED") {
    // Must close the admission (frees the bed too); the generic events endpoint refuses this.
    return { label: "Discharge patient", kind: "discharge-admission", roles: STAFF, confirm: true, danger: true };
  }
  if (current === "QUEUED" || current === "DOCTOR_ASSIGNED") {
    return { label: "Left without being seen", kind: "leave", roles: STAFF, confirm: true, danger: true };
  }
  return { label: "Discharge patient", kind: "event", roles: STAFF, confirm: true, danger: true };
}

/**
 * Turn the server's allowed events into buttons for this role.
 * `blocked` lists events the patient could move to that this role may not trigger, so the screen can
 * say so instead of looking broken.
 */
export function buildActions({ current, allowedNext, role }) {
  const actions = [];
  const blocked = [];
  for (const event of ORDER) {
    if (!allowedNext.includes(event)) continue;
    const entry = event === "DISCHARGED" ? dischargeAction(current) : CATALOG[event];
    if (!entry) continue;
    if (entry.roles.includes(role)) actions.push({ id: event, event, ...entry });
    else blocked.push(event);
  }
  return { actions, blocked };
}

// ------------------------------------------------------------------ request payloads

// Buttons for one row of the Queues screen. Mirrors the server: a doctor must be assigned before a
// consultation can start, priority and assignment are front-desk work, and the consultation itself can
// be moved by doctors too.
export function queueRowActions({ entry, role }) {
  const actions = [];
  if (entry.status === "WAITING") {
    if (!entry.doctor_id) {
      if (STAFF.includes(role)) actions.push({ id: "assign", label: "Assign doctor…", kind: "assign" });
    } else if (CLINICAL.includes(role)) {
      actions.push({ id: "start", label: "Start consultation", kind: "consult", status: "IN_CONSULTATION" });
    }
    if (STAFF.includes(role)) {
      actions.push({ id: "leave", label: "Left without being seen", kind: "leave", confirm: true, danger: true });
    }
  } else if (entry.status === "IN_CONSULTATION" && CLINICAL.includes(role)) {
    actions.push({ id: "finish", label: "Finish consultation", kind: "consult", status: "DONE" });
  }
  return actions;
}

export const eventPayload = (patientId, eventType) => ({ patient_id: patientId, event_type: eventType });

export const queueAddPayload = (patientId, priority) => ({ patient_id: patientId, priority });

/** The department the patient's current visit is in: the latest timeline entry that has one. */
export function latestDepartmentId(timeline) {
  for (let i = (timeline || []).length - 1; i >= 0; i -= 1) {
    if (timeline[i].department_id) return timeline[i].department_id;
  }
  return null;
}

/**
 * <input type="datetime-local"> gives local wall-clock time without a zone ("2026-12-10T14:30").
 * The API wants an instant, so interpret it in the browser's zone and send ISO UTC.
 */
export function localToIso(value, now = Date.now()) {
  if (!value) return null;
  const ms = new Date(value).getTime();
  if (Number.isNaN(ms)) throw new Error("Expected discharge is not a valid date and time.");
  if (ms <= now) throw new Error("Expected discharge must be in the future.");
  return new Date(ms).toISOString();
}

/** A specific bed, or a department (optionally a bed type) to auto-pick one. */
export function admissionPayload({ patientId, departmentId, bedId, bedType, reason, expectedDischarge }, now = Date.now()) {
  const body = { patient_id: patientId };
  if (bedId) {
    body.bed_id = Number(bedId);
  } else {
    if (!departmentId) throw new Error("Choose a department.");
    body.department_id = Number(departmentId);
    if (bedType) body.bed_type = bedType;
  }
  const text = (reason || "").trim();
  if (text) body.admission_reason = text;
  const when = localToIso(expectedDischarge, now);
  if (when) body.expected_discharge = when;
  return body;
}

/** New-patient form -> API body: trim, and leave out optional fields that were not filled in. */
export function patientPayload(form) {
  const body = {
    first_name: form.first_name.trim(),
    last_name: form.last_name.trim(),
    date_of_birth: form.date_of_birth,
  };
  for (const key of ["gender", "phone", "blood_group"]) {
    const value = (form[key] || "").trim();
    if (value) body[key] = value;
  }
  return body;
}

/** Body for POST /api/beds/{id}/assign (the bed is in the URL, so no bed or department here). */
export function bedAssignPayload({ patientId, reason, expectedDischarge }, now = Date.now()) {
  if (!patientId) throw new Error("Choose a patient.");
  const body = { patient_id: patientId };
  const text = (reason || "").trim();
  if (text) body.admission_reason = text;
  const when = localToIso(expectedDischarge, now);
  if (when) body.expected_discharge = when;
  return body;
}

/** What can be done with one bed. Only front-desk roles act; everyone else just looks. */
export function bedActions({ bed, role }) {
  if (!STAFF.includes(role)) return [];
  if (bed.status === "AVAILABLE") return [{ id: "admit", label: "Admit patient here" }];
  if (bed.status === "OCCUPIED") return [{ id: "discharge", label: "Discharge patient", confirm: true, danger: true }];
  return [];
}

export const BED_STATUS_LABEL = {
  AVAILABLE: "free", OCCUPIED: "in use", RESERVED: "reserved", MAINTENANCE: "out of service",
};
