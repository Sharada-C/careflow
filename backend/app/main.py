import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.routers import (
    admissions,
    alerts,
    analytics,
    appointments,
    assistant,
    auth,
    beds,
    bottlenecks,
    departments,
    doctors,
    documents,
    patient_flow,
    patients,
    predictions,
    queue,
)
from app.services.errors import BusinessError

logger = logging.getLogger("careflow")

app = FastAPI(
    title="CareFlow",
    description="AI-powered hospital operations and patient flow management (synthetic data only).",
    version="0.4.0",
)

for module in (
    auth, patients, doctors, departments, appointments, patient_flow, queue, beds, admissions,
    analytics, bottlenecks, alerts, predictions, documents, assistant,
):
    app.include_router(module.router)


@app.exception_handler(BusinessError)
async def business_error_handler(_: Request, exc: BusinessError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(IntegrityError)
async def integrity_error_handler(_: Request, exc: IntegrityError) -> JSONResponse:
    # A constraint was violated (e.g. a race on a unique key). Details stay in the server log.
    logger.warning("Integrity error: %s", exc.orig)
    return JSONResponse(status_code=409, content={"detail": "Request conflicts with existing data"})


@app.exception_handler(Exception)
async def unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}
