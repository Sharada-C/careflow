FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home appuser && mkdir -p /srv/models && chown appuser /srv/models

COPY app ./app
COPY hospital_documents ./hospital_documents

USER appuser

EXPOSE 8000
# Seed is idempotent: creates tables, departments, demo users and ingests the policy documents.
CMD ["sh", "-c", "python -m app.seed && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
