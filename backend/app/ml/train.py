"""Train both models from the data in the database and store them under MODEL_DIR.

    docker compose exec backend python -m app.ml.train
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import update

from app.core.database import SessionLocal
from app.ml import bed_forecast, registry, wait_model
from app.models import ModelVersion


def _record(db, name: str, result: dict, dataset_version: str, features: list[str]) -> ModelVersion:
    winner = result["winner"]
    test = result["report"][winner]["test"]
    db.execute(update(ModelVersion).where(ModelVersion.model_name == name).values(is_active=False))
    row = ModelVersion(
        model_name=name, version=datetime.now(UTC).strftime("%Y%m%d%H%M%S"), algorithm=winner,
        dataset_version=dataset_version, mae=test.get("mae"), rmse=test.get("rmse"), r2=test.get("r2"),
        training_features=features, metrics={"report": result["report"], "facts": result["facts"]},
    )
    db.add(row)
    db.commit()
    return row


def main() -> None:
    with SessionLocal() as db:
        wait = wait_model.train(db)
        registry.save_bundle("wait_time", {**wait["bundle"], "version": None})
        f = wait["facts"]
        dataset = f"visits {f['first'][:10]}..{f['last'][:10]}, {f['rows']} rows"
        w = _record(db, "wait_time", wait, dataset, wait["bundle"]["features"])
        print(f"wait_time  winner={wait['winner']}  version={w.version}")
        for name, m in wait["report"].items():
            print(f"  {name:26s} val MAE {m['validation']['mae']:7.2f}   test MAE {m['test']['mae']:7.2f}"
                  f"  RMSE {m['test']['rmse']:7.2f}  R2 {m['test']['r2']:6.3f}")
        try:
            bed = bed_forecast.train(db)
        except ValueError as exc:
            print(f"bed_forecast skipped: {exc}")
            return
        registry.save_bundle("bed_forecast", {**bed["bundle"], "version": None})
        bf = bed["facts"]
        dataset = f"daily peaks, {bf['days']} days to {bf['last_day']}"
        b = _record(db, "bed_forecast", bed, dataset, bed_forecast.FEATURES)
        print(f"bed_forecast  winner={bed['winner']}  version={b.version}")
        for name, m in bed["report"].items():
            print(f"  {name:26s} val MAE {m['validation']['mae']:6.2f} beds   "
                  f"test MAE {m['test']['mae']:6.2f}  RMSE {m['test']['rmse']:6.2f}")


if __name__ == "__main__":
    main()
