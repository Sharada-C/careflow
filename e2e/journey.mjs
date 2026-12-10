// End-to-end check of the patient journey through the real UI, against a running backend.
//
//   new patient -> start visit -> register -> triage -> queue -> assign doctor -> consult
//   -> admit to a bed -> discharge, then a double-click check and a doctor-role check.
//
// It creates its own doctor and bed through the API (unique names per run), so it does not depend on
// the synthetic data generator. See README.md in this folder for how to run it.

import { chromium } from "playwright";

const BASE = (process.env.BASE_URL || "http://localhost:5173").replace(/\/$/, "");
const PASSWORD = process.env.E2E_PASSWORD || process.env.SEED_DEMO_PASSWORD;
if (!PASSWORD) {
  console.error("Set E2E_PASSWORD (or SEED_DEMO_PASSWORD) to the demo users' password.");
  process.exit(2);
}

const stamp = Date.now().toString(36).toUpperCase();
let step = 0;
const log = (message) => console.log(`${String(++step).padStart(2, "0")}  ${message}`);

function check(condition, message) {
  if (!condition) throw new Error(`Check failed: ${message}`);
}

// ------------------------------------------------------------------ API helpers (setup and verification)
async function api(path, { method = "GET", token, body } = {}) {
  const response = await fetch(`${BASE}${path}`, {
    method,
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(`${method} ${path} -> ${response.status} ${JSON.stringify(data)}`);
  return data;
}

async function tokenFor(email) {
  const response = await fetch(`${BASE}/api/auth/login`, {
    method: "POST",
    body: new URLSearchParams({ username: email, password: PASSWORD }),
  });
  if (!response.ok) throw new Error(`Login as ${email} failed (${response.status}). Is the password right?`);
  return (await response.json()).access_token;
}

async function signIn(page, email) {
  await page.goto(`${BASE}/login`);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("navigation", { name: "Main" }).waitFor();
}

// ------------------------------------------------------------------ the run
const problems = [];
const watch = (page) => {
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    // Two refusals are expected here: the losing bed assignment in the race (409), and the 7-day bed
    // forecast, which says "not enough history" on a database without the synthetic dataset.
    if (/Failed to load resource/.test(m.text()) && /\/api\/(beds\/\d+\/assign|predictions\/bed-demand)/.test(m.location().url)) return;
    problems.push(`console: ${m.text()}`);
  });
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
};

const admin = await tokenFor("admin@example.com");
const department = (await api("/api/departments", { token: admin })).find((d) => d.active);
check(department, "the database has an active department (run `python -m app.seed`)");

const doctor = await api("/api/doctors", {
  method: "POST", token: admin,
  body: {
    name: `Dr E2E ${stamp}`, email: `e2e.${stamp.toLowerCase()}@example.org`, password: `e2e-${stamp}-pass`,
    department_id: department.id, specialization: "E2E medicine", license_number: `E2E-${stamp}`,
  },
});
const bed = await api("/api/beds", {
  method: "POST", token: admin,
  body: { bed_number: `E2E-${stamp}`, department_id: department.id, bed_type: "GENERAL" },
});
log(`set up ${department.name}: doctor "${doctor.name}", bed ${bed.bed_number}`);

const browser = await chromium.launch();
try {
  const staffPage = await (await browser.newContext()).newPage();
  watch(staffPage);
  await signIn(staffPage, "staff@example.com");
  const kpi = (label) => staffPage.locator(".kpi", { hasText: label }).locator("b");
  const notice = (text) => staffPage.getByRole("status").filter({ hasText: text }).waitFor();
  const press = (name) => staffPage.getByRole("button", { name, exact: true }).click();

  // 1. New patient
  await staffPage.goto(`${BASE}/patients`);
  await press("New patient");
  await staffPage.getByLabel("First name").fill("Journey");
  await staffPage.getByLabel("Last name").fill(`Walker${stamp}`);
  await staffPage.getByLabel("Date of birth").fill("1990-05-01");
  await press("Create patient");
  await staffPage.waitForURL(/\/patients\/\d+$/);
  const patientId = Number(staffPage.url().match(/(\d+)$/)[1]);
  await kpi("current step").filter({ hasText: "No visits yet" }).waitFor();
  log(`created patient ${patientId} and landed on their page`);

  // 2. Front desk steps
  await press("Start new visit"); await notice("Recorded: Arrived.");
  await press("Register patient"); await notice("Recorded: Registered.");
  await press("Complete triage"); await notice("Recorded: Triaged.");
  await kpi("current step").filter({ hasText: "Triaged" }).waitFor();
  log("arrived, registered, triaged");

  // 3. Queue and doctor
  await press("Add to queue…");
  await staffPage.getByLabel("Department").selectOption({ label: department.name });
  await staffPage.getByLabel("Priority").selectOption({ label: "High" });
  await press("Add to queue");
  await notice(/Added to the .* queue, position \d+\./);
  await press("Assign doctor…");
  await staffPage.getByLabel("Doctor").selectOption({ label: `${doctor.name} · ${doctor.specialization}` });
  await press("Assign doctor");
  await notice("Doctor assigned.");
  log("queued as High priority and assigned a doctor");

  // 4. Consultation
  await press("Start consultation"); await notice("Consultation started.");
  await press("Finish consultation"); await notice("Consultation finished.");
  log("consultation started and finished");

  // 5. Admit to the specific bed
  await press("Admit to a bed…");
  await staffPage.locator("label", { hasText: "Any free bed" }).locator("select").selectOption({ label: `${bed.bed_number} · General` });
  await press("Admit patient");
  await notice(`Admitted to bed ${bed.bed_number}.`);
  await kpi("current step").filter({ hasText: "Admitted" }).waitFor();
  const admitted = (await api(`/api/admissions?patient_id=${patientId}&status=ACTIVE`, { token: admin })).items;
  check(admitted.length === 1 && admitted[0].bed_id === bed.id, "one ACTIVE admission, in the chosen bed");
  check((await api(`/api/beds?department_id=${department.id}&size=200`, { token: admin })).items
    .find((b) => b.id === bed.id).status === "OCCUPIED", "the bed is OCCUPIED");
  log(`admitted to ${bed.bed_number}; the API shows one active admission and the bed occupied`);

  // 6. Discharge closes the admission and frees the bed
  await press("Discharge patient");
  await staffPage.getByRole("group", { name: /Confirm: Discharge patient/ }).waitFor();
  await press("Yes, confirm");
  await notice(`Discharged from bed ${bed.bed_number}. The bed is free again.`);
  await kpi("current step").filter({ hasText: "Discharged" }).waitFor();
  const closed = await api(`/api/admissions/${admitted[0].id}`, { token: admin });
  check(closed.status === "DISCHARGED" && closed.actual_discharge, "the admission is closed with a discharge time");
  check((await api(`/api/beds?department_id=${department.id}&size=200`, { token: admin })).items
    .find((b) => b.id === bed.id).status === "AVAILABLE", "the bed is AVAILABLE again");
  const events = (await api(`/api/patient-flow/${patientId}/timeline`, { token: admin })).map((e) => e.event_type);
  const expected = ["ARRIVED", "REGISTERED", "TRIAGED", "QUEUED", "DOCTOR_ASSIGNED", "CONSULTATION_STARTED",
    "CONSULTATION_ENDED", "ADMITTED", "DISCHARGED"];
  check(JSON.stringify(events) === JSON.stringify(expected), `timeline is ${expected.join(" > ")} (got ${events.join(" > ")})`);
  log("discharged: admission closed, bed free, timeline complete and in order");

  // 7. A double click records the step once
  await staffPage.getByRole("button", { name: "Start new visit", exact: true }).dblclick();
  await notice("Recorded: Arrived.");
  const after = (await api(`/api/patient-flow/${patientId}/timeline`, { token: admin })).map((e) => e.event_type);
  check(after.filter((e) => e === "ARRIVED").length === 2 && after.length === expected.length + 1,
    "a double click added exactly one ARRIVED event");
  check(await staffPage.locator(".notice.error").count() === 0, "no error banner after the double click");
  log("double click on a step recorded it once, with no error");

  // 7b. The Queues screen: add a triaged patient, assign, consult, and mark another as left
  const triaged = async (last) => {
    const p = await api("/api/patients", { method: "POST", token: admin,
      body: { first_name: "Queue", last_name: `${last}${stamp}`, date_of_birth: "1985-03-02" } });
    for (const event_type of ["ARRIVED", "REGISTERED", "TRIAGED"]) {
      await api("/api/patient-flow/events", { method: "POST", token: admin, body: { patient_id: p.id, event_type } });
    }
    return p;
  };
  const stays = await triaged("Stays");
  const leaves = await triaged("Leaves");
  await staffPage.goto(`${BASE}/queue?dept=${department.id}`);
  await press("Add patient…");
  await staffPage.getByLabel("Find patient").fill(`Stays${stamp}`);
  await staffPage.getByRole("button", { name: `Add Queue Stays${stamp} to the queue` }).click();
  await notice(/added, position \d+\./);
  await staffPage.getByLabel("Find patient").fill(`Leaves${stamp}`);
  await staffPage.getByRole("button", { name: `Add Queue Leaves${stamp} to the queue` }).click();
  await notice(/Leaves.* added, position \d+\./);
  await press("Add patient…"); // close the panel
  const row = (last) => staffPage.getByRole("row").filter({ hasText: `${last}${stamp}` });
  await row("Stays").getByRole("button", { name: /^Assign doctor/ }).click();
  await row("Stays").getByLabel("Doctor").selectOption({ label: doctor.name });
  await row("Stays").getByRole("button", { name: "Assign", exact: true }).click();
  await notice("doctor assigned.");
  await row("Stays").getByRole("button", { name: /^Start consultation/ }).click();
  await notice("consultation started.");
  await staffPage.getByRole("button", { name: "In consultation", exact: true }).click();
  await row("Stays").getByRole("button", { name: /^Finish consultation/ }).click();
  await notice("consultation finished.");
  await staffPage.getByRole("button", { name: "Waiting", exact: true }).click();
  await row("Leaves").getByRole("button", { name: /^Left without being seen/ }).click();
  await row("Leaves").getByRole("button", { name: "Yes, confirm" }).click();
  await notice("recorded as left without being seen.");
  const last = async (p) => (await api(`/api/patient-flow/${p.id}`, { token: admin })).current_state;
  check(await last(stays) === "CONSULTATION_ENDED", "the patient whose consultation finished is CONSULTATION_ENDED");
  check(await last(leaves) === "DISCHARGED", "the patient who left is DISCHARGED");
  check(await row("Leaves").count() === 0, "the patient who left is gone from the waiting list");
  log("queue screen: added two patients, assigned a doctor, ran a consultation, recorded one as left");

  // 7c. The Beds screen: admit from a bed, see the occupant, discharge with the admissions endpoint
  const ready = async (last) => {
    const p = await triaged(last);
    const send = (event_type, extra = {}) =>
      api("/api/patient-flow/events", { method: "POST", token: admin, body: { patient_id: p.id, event_type, ...extra } });
    await send("QUEUED", { department_id: department.id, priority: "NORMAL" });
    await send("DOCTOR_ASSIGNED", { department_id: department.id, doctor_id: doctor.id });
    await send("CONSULTATION_STARTED");
    await send("CONSULTATION_ENDED");
    return p;
  };
  const bedTwo = await api("/api/beds", { method: "POST", token: admin,
    body: { bed_number: `E2E-B-${stamp}`, department_id: department.id, bed_type: "GENERAL" } });
  const onBed = await ready("OnBed");
  await staffPage.goto(`${BASE}/beds`);
  await staffPage.getByRole("button", { name: new RegExp(`^Bed ${bedTwo.bed_number}, .*free$`) }).click();
  await staffPage.getByLabel("Find patient").fill(`OnBed${stamp}`);
  await staffPage.getByRole("button", { name: `Select Queue OnBed${stamp}` }).click();
  await staffPage.getByLabel("Reason (optional)").fill("e2e observation");
  await press("Admit patient");
  await notice(`Queue OnBed${stamp} admitted to bed ${bedTwo.bed_number}.`);
  await staffPage.getByRole("button", { name: new RegExp(`^Bed ${bedTwo.bed_number}, .*in use$`) }).waitFor();
  await staffPage.getByRole("link", { name: `Queue OnBed${stamp}` }).waitFor();
  await press("Discharge patient");
  await staffPage.getByRole("group", { name: "Confirm: Discharge patient" }).waitFor();
  await press("Yes, confirm");
  await notice(/discharged from bed .* The bed is free again\./);
  check(await last(onBed) === "DISCHARGED", "discharging from the bed panel records DISCHARGED");
  const bedNow = (await api(`/api/beds?department_id=${department.id}&size=200`, { token: admin })).items.find((b) => b.id === bedTwo.id);
  check(bedNow.status === "AVAILABLE", "the bed is free again after discharging from the Beds screen");
  const closedByBed = (await api(`/api/admissions?bed_id=${bedTwo.id}`, { token: admin })).items;
  check(closedByBed.length === 1 && closedByBed[0].status === "DISCHARGED", "the admission was closed, not deleted");
  log("beds screen: admitted into a bed, saw the occupant, discharged through the admissions endpoint");

  // 7d. Two sessions race for the same free bed: exactly one wins, the other gets a clear refusal
  const raceBed = await api("/api/beds", { method: "POST", token: admin,
    body: { bed_number: `E2E-R-${stamp}`, department_id: department.id, bed_type: "GENERAL" } });
  const racers = [await ready("RaceA"), await ready("RaceB")];
  const sessions = [];
  for (const [i, racer] of racers.entries()) {
    const page = await (await browser.newContext()).newPage();
    watch(page);
    await signIn(page, "staff@example.com");
    await page.goto(`${BASE}/beds`);
    await page.getByRole("button", { name: new RegExp(`^Bed ${raceBed.bed_number}, .*free$`) }).click();
    await page.getByLabel("Find patient").fill(`Race${"AB"[i]}${stamp}`);
    await page.getByRole("button", { name: `Select Queue Race${"AB"[i]}${stamp}` }).click();
    sessions.push({ page, racer });
  }
  const assignUrl = new RegExp(`/api/beds/${raceBed.id}/assign$`);
  const outcomes = await Promise.all(sessions.map(async ({ page }) => {
    const response = page.waitForResponse((r) => assignUrl.test(r.url()) && r.request().method() === "POST");
    await page.getByRole("button", { name: "Admit patient", exact: true }).click();
    return (await response).status();
  }));
  check(JSON.stringify([...outcomes].sort()) === JSON.stringify([201, 409]), `one 201 and one 409 (got ${outcomes})`);
  const winnerIndex = outcomes.indexOf(201);
  const loser = sessions[1 - winnerIndex];
  await loser.page.locator(".next-step .notice.error").waitFor();
  const active = (await api(`/api/admissions?bed_id=${raceBed.id}&status=ACTIVE`, { token: admin })).items;
  check(active.length === 1 && active[0].patient_id === sessions[winnerIndex].racer.id, "the bed has exactly one active admission, for the winner");
  check(await last(loser.racer) === "CONSULTATION_ENDED", "the loser was not admitted and is still waiting for a bed");
  log(`bed race: sessions got ${outcomes.join(" and ")}; one patient admitted, the other untouched`);

  // 8. Doctors cannot take front-desk steps
  const doctorPage = await (await browser.newContext()).newPage();
  watch(doctorPage);
  await signIn(doctorPage, "doctor@example.com");
  await doctorPage.goto(`${BASE}/patients`);
  check(await doctorPage.getByRole("button", { name: "New patient" }).count() === 0, "a doctor has no New patient button");
  await doctorPage.goto(`${BASE}/patients/${patientId}`);
  await doctorPage.getByText("is handled by front-desk staff").waitFor();
  check(await doctorPage.getByRole("button", { name: "Register patient" }).count() === 0, "a doctor cannot register a patient");
  log("a doctor sees the patient read-only, with a note that the front desk owns the next step");

  check(problems.length === 0, `no browser console errors (got: ${problems.join(" | ")})`);
  log("no browser console errors");
  console.log("\nE2E journey passed.");
} catch (error) {
  console.error(`\nE2E journey FAILED: ${error.message}`);
  process.exitCode = 1;
} finally {
  await browser.close();
}
