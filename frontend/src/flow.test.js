import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  admissionPayload, buildActions, latestDepartmentId, localToIso, patientPayload, queueRowActions, bedActions, bedAssignPayload,
} from "./flow.js";

// ---------------------------------------------------------------- the real state machine
// Read the table straight from the backend source so a change there fails this test, instead of
// the UI quietly offering (or hiding) the wrong buttons.
const SOURCE = new URL("../../backend/app/services/patient_flow.py", import.meta.url);

function readTransitions() {
  const text = readFileSync(SOURCE, "utf8");
  const start = text.indexOf("TRANSITIONS");
  const block = text.slice(start, text.indexOf("\n}\n", start));
  const table = {};
  for (const m of block.matchAll(/^\s+(None|E\.[A-Z_]+):\s*\{([^}]*)\},?\s*$/gm)) {
    const state = m[1] === "None" ? null : m[1].slice(2);
    table[state] = m[2].split(",").map((s) => s.trim().slice(2)).filter(Boolean);
  }
  return table;
}

const DOCTOR_EVENTS = ["CONSULTATION_STARTED", "CONSULTATION_ENDED", "TEST_STARTED", "TEST_COMPLETED", "TREATMENT_STARTED"];

describe.runIf(existsSync(SOURCE))("buttons vs the backend state machine", () => {
  const table = readTransitions();

  it("parsed the whole table", () => {
    expect(Object.keys(table).length).toBe(13);
    expect(table.QUEUED).toEqual(["DOCTOR_ASSIGNED", "DISCHARGED"]);
  });

  for (const role of ["ADMIN", "STAFF", "DOCTOR"]) {
    it(`${role}: every allowed event gets a button or is reported as blocked`, () => {
      for (const [state, allowed] of Object.entries(table)) {
        const current = state === "null" ? null : state;
        const { actions, blocked } = buildActions({ current, allowedNext: allowed, role });
        const seen = [...actions.map((a) => a.event), ...blocked].sort();
        expect(seen, `${current} as ${role}`).toEqual([...allowed].sort());
      }
    });
  }

  it("never routes ADMITTED through the plain events endpoint, which refuses it", () => {
    for (const [state, allowed] of Object.entries(table)) {
      const { actions } = buildActions({ current: state, allowedNext: allowed, role: "ADMIN" });
      for (const a of actions.filter((x) => x.event === "ADMITTED")) expect(a.kind).toBe("admit");
    }
  });

  it("a doctor is only ever offered the clinical events the API lets doctors record", () => {
    for (const [state, allowed] of Object.entries(table)) {
      const { actions } = buildActions({ current: state, allowedNext: allowed, role: "DOCTOR" });
      for (const a of actions) expect(DOCTOR_EVENTS).toContain(a.event);
    }
  });
});

// ---------------------------------------------------------------- how actions are presented
describe("buildActions", () => {
  const staff = (current, allowedNext) => buildActions({ current, allowedNext, role: "STAFF" });

  it("discharging an admitted patient closes the admission", () => {
    const { actions } = staff("ADMITTED", ["DISCHARGED"]);
    expect(actions).toHaveLength(1);
    expect(actions[0]).toMatchObject({ kind: "discharge-admission", confirm: true });
  });

  it("leaving while queued or waiting for a doctor is 'left without being seen'", () => {
    expect(staff("QUEUED", ["DOCTOR_ASSIGNED", "DISCHARGED"]).actions.map((a) => a.label))
      .toEqual(["Assign doctor…", "Left without being seen"]);
    expect(staff("DOCTOR_ASSIGNED", ["CONSULTATION_STARTED", "DISCHARGED"]).actions.at(-1).kind).toBe("leave");
  });

  it("after a consultation the options keep forward steps before the exit", () => {
    const { actions } = staff("CONSULTATION_ENDED", ["DISCHARGED", "ADMITTED", "TREATMENT_STARTED", "TEST_STARTED"]);
    expect(actions.map((a) => a.event)).toEqual(["TEST_STARTED", "TREATMENT_STARTED", "ADMITTED", "DISCHARGED"]);
    expect(actions.at(-1)).toMatchObject({ kind: "event", confirm: true });
  });

  it("asks before the irreversible steps and only those", () => {
    const { actions } = staff("TEST_COMPLETED", ["TEST_STARTED", "TREATMENT_STARTED", "ADMITTED", "DISCHARGED"]);
    expect(actions.filter((a) => a.confirm).map((a) => a.event)).toEqual(["DISCHARGED"]);
  });

  it("starts a new visit for a new or discharged patient", () => {
    expect(staff(null, ["ARRIVED"]).actions[0].label).toBe("Start new visit");
    expect(staff("DISCHARGED", ["ARRIVED"]).actions[0].event).toBe("ARRIVED");
  });

  it("tells a doctor the front desk owns the step they cannot take", () => {
    const result = buildActions({ current: "TRIAGED", allowedNext: ["QUEUED"], role: "DOCTOR" });
    expect(result.actions).toEqual([]);
    expect(result.blocked).toEqual(["QUEUED"]);
  });

  it("lets a doctor run the consultation", () => {
    const { actions } = buildActions({ current: "DOCTOR_ASSIGNED", allowedNext: ["CONSULTATION_STARTED", "DISCHARGED"], role: "DOCTOR" });
    expect(actions.map((a) => a.status)).toEqual(["IN_CONSULTATION"]);
  });
});

// ---------------------------------------------------------------- request bodies
describe("localToIso", () => {
  const now = Date.parse("2026-12-09T10:00:00Z");
  it("treats empty as not set", () => {
    expect(localToIso("", now)).toBeNull();
  });
  it("returns an ISO instant for the same moment", () => {
    const iso = localToIso("2030-01-01T10:00", now);
    expect(iso.endsWith("Z")).toBe(true);
    expect(new Date(iso).getTime()).toBe(new Date("2030-01-01T10:00").getTime());
  });
  it("rejects the past and nonsense", () => {
    expect(() => localToIso("2020-01-01T10:00", now)).toThrow("future");
    expect(() => localToIso("not a date", now)).toThrow("valid");
  });
});

describe("admissionPayload", () => {
  const now = Date.parse("2026-12-09T10:00:00Z");
  it("sends only the bed when one is picked", () => {
    expect(admissionPayload({ patientId: 7, departmentId: "3", bedId: "21", bedType: "ICU" }, now))
      .toEqual({ patient_id: 7, bed_id: 21 });
  });
  it("auto-picks from a department, optionally by bed type", () => {
    expect(admissionPayload({ patientId: 7, departmentId: "3", bedId: "" }, now))
      .toEqual({ patient_id: 7, department_id: 3 });
    expect(admissionPayload({ patientId: 7, departmentId: "3", bedId: "", bedType: "ICU" }, now))
      .toEqual({ patient_id: 7, department_id: 3, bed_type: "ICU" });
  });
  it("trims the reason and leaves empty optional fields out", () => {
    const body = admissionPayload({ patientId: 7, departmentId: "3", reason: "  observation  ", expectedDischarge: "" }, now);
    expect(body).toEqual({ patient_id: 7, department_id: 3, admission_reason: "observation" });
  });
  it("needs a department or a bed", () => {
    expect(() => admissionPayload({ patientId: 7, departmentId: "", bedId: "" }, now)).toThrow("department");
  });
  it("rejects an expected discharge in the past", () => {
    expect(() => admissionPayload({ patientId: 7, departmentId: "3", expectedDischarge: "2020-01-01T10:00" }, now))
      .toThrow("future");
  });
});

describe("latestDepartmentId", () => {
  it("uses the most recent entry that has a department", () => {
    const timeline = [
      { event_type: "ARRIVED", department_id: null },
      { event_type: "QUEUED", department_id: 4 },
      { event_type: "DOCTOR_ASSIGNED", department_id: 4 },
    ];
    expect(latestDepartmentId(timeline)).toBe(4);
    expect(latestDepartmentId([{ department_id: null }])).toBeNull();
    expect(latestDepartmentId([])).toBeNull();
  });
});

describe("patientPayload", () => {
  it("trims names and drops optional fields that were left blank", () => {
    expect(patientPayload({
      first_name: " Asha ", last_name: "Rao ", date_of_birth: "1990-05-01", gender: "", phone: " ", blood_group: "O+",
    })).toEqual({ first_name: "Asha", last_name: "Rao", date_of_birth: "1990-05-01", blood_group: "O+" });
  });
});

describe("queueRowActions", () => {
  const waiting = { status: "WAITING", doctor_id: null };
  const ids = (entry, role) => queueRowActions({ entry, role }).map((a) => a.id);

  it("offers assignment, then start, to a waiting patient", () => {
    expect(ids(waiting, "STAFF")).toEqual(["assign", "leave"]);
    expect(ids({ ...waiting, doctor_id: 4 }, "STAFF")).toEqual(["start", "leave"]);
  });
  it("never offers to start a consultation before a doctor is assigned", () => {
    for (const role of ["ADMIN", "STAFF", "DOCTOR"]) expect(ids(waiting, role)).not.toContain("start");
  });
  it("lets doctors move the consultation but not assign or send patients away", () => {
    expect(ids({ ...waiting, doctor_id: 4 }, "DOCTOR")).toEqual(["start"]);
    expect(ids({ status: "IN_CONSULTATION", doctor_id: 4 }, "DOCTOR")).toEqual(["finish"]);
    expect(ids(waiting, "DOCTOR")).toEqual([]);
  });
  it("asks for confirmation before marking someone as left", () => {
    const leave = queueRowActions({ entry: waiting, role: "STAFF" }).find((a) => a.id === "leave");
    expect(leave).toMatchObject({ confirm: true, danger: true });
  });
  it("offers nothing for finished entries", () => {
    expect(ids({ status: "DONE", doctor_id: 4 }, "ADMIN")).toEqual([]);
  });
});

describe("bed actions and payloads", () => {
  const NOW = Date.parse("2026-12-10T10:00:00Z");
  it("offers admit on a free bed and discharge on an occupied one, to front-desk roles only", () => {
    expect(bedActions({ bed: { status: "AVAILABLE" }, role: "STAFF" }).map((a) => a.id)).toEqual(["admit"]);
    expect(bedActions({ bed: { status: "OCCUPIED" }, role: "ADMIN" }).map((a) => a.id)).toEqual(["discharge"]);
    expect(bedActions({ bed: { status: "OCCUPIED" }, role: "DOCTOR" })).toEqual([]);
    expect(bedActions({ bed: { status: "AVAILABLE" }, role: "DOCTOR" })).toEqual([]);
  });
  it("offers nothing on reserved or out-of-service beds", () => {
    for (const status of ["RESERVED", "MAINTENANCE"]) expect(bedActions({ bed: { status }, role: "ADMIN" })).toEqual([]);
  });
  it("confirms before discharging", () => {
    expect(bedActions({ bed: { status: "OCCUPIED" }, role: "STAFF" })[0]).toMatchObject({ confirm: true, danger: true });
  });
  it("builds the assign body without bed or department", () => {
    expect(bedAssignPayload({ patientId: 7 }, NOW)).toEqual({ patient_id: 7 });
    expect(bedAssignPayload({ patientId: 7, reason: "  chest pain ", expectedDischarge: "2099-01-01T10:00" }, NOW))
      .toMatchObject({ patient_id: 7, admission_reason: "chest pain" });
  });
  it("requires a patient and a future discharge time", () => {
    expect(() => bedAssignPayload({}, NOW)).toThrow("Choose a patient.");
    expect(() => bedAssignPayload({ patientId: 1, expectedDischarge: "2000-01-01T10:00" }, NOW)).toThrow("future");
  });
});
