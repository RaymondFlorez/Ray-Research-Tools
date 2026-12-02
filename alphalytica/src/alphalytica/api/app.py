"""Read-only research API.

Serves the evidence registry, historical database, tournament results, the forecast
ledger and scenario outputs. It never fits models on request: every number it
returns was produced by an experiment script with a manifest, so the API cannot
produce an un-audited forecast.

Run:  uvicorn alphalytica.api.app:app --port 8000
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
from fastapi import FastAPI, HTTPException, Query

from .. import __version__
from ..forecast import ledger
from ..history.build import build_cow, build_ucdp
from ..ingest.evidence import all_observations, as_of, independent, to_frame
from ..paths import RESULTS
from ..provenance.store import verify as verify_raw

app = FastAPI(title="Alphalytica research API", version=__version__,
              description="Provenance-tracked conflict-duration evidence, validation and forecasts. Read-only.")


def _json(name: str):
    p = RESULTS / name
    if not p.exists():
        raise HTTPException(404, f"{name} not produced yet; run the experiment scripts")
    return json.loads(p.read_text())


@app.get("/health")
def health():
    return {"status": "ok", "version": __version__, "raw_store_problems": verify_raw(),
            "ledger_problems": ledger.verify()}


@app.get("/evidence")
def evidence(variable: str | None = None, as_of_date: date | None = Query(None, alias="as_of"),
             independent_only: bool = False):
    """Observations with full provenance. ``as_of`` applies the point-in-time rule."""
    obs = all_observations()
    if as_of_date:
        obs = as_of(obs, as_of_date)
    if independent_only:
        obs = independent(obs)
    df = to_frame(obs)
    if variable:
        df = df[df.variable == variable]
    return json.loads(df.to_json(orient="records", date_format="iso"))


@app.get("/history/{dataset}")
def history(dataset: str):
    if dataset == "cow":
        df = build_cow()
    elif dataset == "ucdp":
        df = build_ucdp()
    else:
        raise HTTPException(404, "dataset must be 'cow' or 'ucdp'")
    return json.loads(df.to_json(orient="records", date_format="iso", default_handler=str))


@app.get("/validation/summary")
def validation_summary():
    p = RESULTS / "tournament_summary.csv"
    if not p.exists():
        raise HTTPException(404, "tournament not run")
    return json.loads(pd.read_csv(p).to_json(orient="records"))


@app.get("/validation/comparisons")
def validation_comparisons():
    return _json("tournament_comparisons.json")


@app.get("/forecast/latest")
def forecast_latest(series: str = "russia_ukraine_2022"):
    rec = ledger.latest(series=series)
    if rec is None:
        raise HTTPException(404, "no forecast recorded for this series")
    return rec


@app.get("/forecast/history")
def forecast_history(series: str = "russia_ukraine_2022"):
    return [r for r in ledger.read() if r.get("series") == series]


@app.get("/forecast/ukraine")
def ukraine():
    return _json("ukraine_forecast.json")


@app.get("/scenarios")
def scenarios():
    return _json("scenarios.json")


@app.get("/sensitivity")
def sensitivity():
    return _json("sensitivity.json")


@app.get("/measurement")
def measurement():
    return _json("measurement.json")


@app.get("/regimes")
def regimes():
    return _json("regimes.json")
