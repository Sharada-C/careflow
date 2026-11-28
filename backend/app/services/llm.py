"""Thin, defensive client for a local Ollama server.

The LLM only ever *explains* numbers that backend services computed; every failure mode here
(server down, timeout, junk output) is translated into LlmUnavailable / LlmBadOutput so callers can
fall back to plain, calculated text. The rest of CareFlow never depends on this module working.
"""

from __future__ import annotations

import json
import logging
import re

import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import settings

logger = logging.getLogger("careflow.llm")


class LlmUnavailable(RuntimeError):
    """Ollama cannot be reached, timed out, or returned an HTTP error."""


class LlmBadOutput(RuntimeError):
    """Ollama answered, but not with output that matches the expected schema."""


def _post(path: str, payload: dict, timeout: float) -> dict:
    """The one network call. Tests replace this function."""
    response = httpx.post(f"{settings.ollama_url.rstrip('/')}{path}", json=payload, timeout=timeout)
    response.raise_for_status()
    return response.json()


def post(path: str, payload: dict, timeout: float | None = None) -> dict:
    try:
        return _post(path, payload, timeout or settings.ollama_timeout_seconds)
    except (httpx.HTTPError, ValueError, OSError) as exc:
        # Log the type only; payloads can hold hospital context.
        logger.warning("Ollama call failed: %s", type(exc).__name__)
        raise LlmUnavailable("The language model is unavailable") from exc


def extract_json(text: str) -> dict:
    """Recover a JSON object from model output: plain JSON, ```json fences, or prose around it."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start:i + 1])
                        if isinstance(value, dict):
                            return value
                    except ValueError:
                        pass
                    break
        start = text.find("{", start + 1)
    raise LlmBadOutput("No JSON object in model output")


def chat_structured[T: BaseModel](system: str, user: str, schema: type[T], retries: int = 1) -> T:
    """Ask for JSON matching `schema`; recover from fences/prose; retry once on invalid output."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last: Exception | None = None
    for attempt in range(retries + 1):
        data = post("/api/chat", {
            "model": settings.model_name, "messages": messages, "stream": False,
            "format": "json", "options": {"temperature": 0.1},
        })
        content = (data.get("message") or {}).get("content", "") if isinstance(data, dict) else ""
        try:
            return schema.model_validate(extract_json(content))
        except (LlmBadOutput, ValidationError) as exc:
            last = exc
            messages = messages + [
                {"role": "assistant", "content": content[:2000]},
                {"role": "user", "content": "That was not valid. Reply with ONLY one JSON object "
                                            "matching the requested schema."},
            ]
            logger.warning("Invalid LLM output (attempt %d)", attempt + 1)
    raise LlmBadOutput("Model output did not match the expected format") from last


def embed(texts: list[str]) -> list[list[float]]:
    data = post("/api/embed", {"model": settings.embedding_model, "input": texts}, timeout=15.0)
    vectors = data.get("embeddings") if isinstance(data, dict) else None
    if not vectors or len(vectors) != len(texts):
        raise LlmUnavailable("Embedding response was malformed")
    return vectors
