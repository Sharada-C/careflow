# Browser end-to-end checks

Drives the real dashboard in Chromium against a running backend. It is not part of CI and not part of
`frontend/package.json`: it needs the whole stack up, and Playwright is only a dependency of this folder.

`journey.mjs` walks one patient through the UI (new patient, start visit, register, triage, queue,
assign a doctor, consult, admit to a bed, discharge), then checks the result through the API: the
admission is closed, the bed is free again and the timeline is complete and in order. It also drives the
Queues screen (add, assign, consult, left without being seen) and the Beds screen (admit into a bed,
see the occupant, discharge), and has two browser sessions race for the same free bed (exactly one
admission, the other refused with a 409). It also checks
that a double click records a step once and that a doctor cannot take front-desk steps. It fails on
any browser console error.

It creates its own doctor and bed with unique names on every run, so it does not need the synthetic
data generator. Only the seeded departments and demo users are required.

## Run it

Start the stack (either way works):

```bash
docker compose up --build                  # dashboard on http://localhost:3000
# or: backend on :8000 and `npm run dev` in frontend/  -> http://localhost:5173
```

Then, from this folder:

```bash
npm install
npx playwright install chromium            # once
BASE_URL=http://localhost:3000 E2E_PASSWORD='<SEED_DEMO_PASSWORD>' npm test
```

`BASE_URL` defaults to the Vite dev server (`http://localhost:5173`). `E2E_PASSWORD` is the password
of `admin@`, `staff@` and `doctor@example.com`, i.e. `SEED_DEMO_PASSWORD` from your `.env`. Each run
leaves one doctor, one bed and one patient behind (all synthetic).
