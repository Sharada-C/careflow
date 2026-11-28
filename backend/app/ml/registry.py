"""Save, load and cache trained models. Artefacts are joblib files written only by our own
training command; never load a model file from an untrusted source (joblib is pickle)."""

from __future__ import annotations

from pathlib import Path

import joblib

from app.core.config import settings

FILES = {"wait_time": "wait_time_model.pkl", "bed_forecast": "bed_forecast_model.pkl"}
_cache: dict[str, tuple[float, dict]] = {}


class ModelUnavailable(RuntimeError):
    """The model file is missing or unreadable."""


def model_path(name: str) -> Path:
    return Path(settings.model_dir) / FILES[name]


def save_bundle(name: str, bundle: dict) -> Path:
    path = model_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, path)
    _cache.pop(name, None)
    return path


def load_bundle(name: str) -> dict:
    path = model_path(name)
    try:
        mtime = path.stat().st_mtime
        cached = _cache.get(name)
        if cached and cached[0] == mtime:
            return cached[1]
        bundle = joblib.load(path)
    except Exception as exc:   # missing file, truncated/corrupt pickle, incompatible library version
        raise ModelUnavailable(f"{name} model is not available") from exc
    _cache[name] = (mtime, bundle)
    return bundle
