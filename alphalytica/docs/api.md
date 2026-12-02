# API reference

`uvicorn alphalytica.api.app:app --port 8000` (OpenAPI docs at `/docs`). The API is **read-only**: it serves
artifacts produced by the experiment scripts and never fits a model on request, so it cannot emit an
un-audited forecast.

| Method | Path | Returns |
|---|---|---|
| GET | `/health` | version, raw-store hash problems, ledger chain problems (both should be `[]`) |
| GET | `/evidence?variable=&as_of=YYYY-MM-DD&independent_only=bool` | observations with full provenance; `as_of` applies the point-in-time rule (only reports published by that date) |
| GET | `/history/cow`, `/history/ucdp` | historical war records with interval bounds, causes, pre-onset covariates |
| GET | `/validation/summary` | tournament metrics per dataset × kind × model |
| GET | `/validation/comparisons` | paired cluster-bootstrap comparisons vs Weibull |
| GET | `/forecast/latest?series=russia_ukraine_2022` | latest ledger record |
| GET | `/forecast/history?series=` | all ledger records for the series (revision history) |
| GET | `/forecast/ukraine` | full forecast bundle (all models, Bayesian CR, CIF, sensitivity cases) |
| GET | `/scenarios` | conditional scenario outputs with assumptions |
| GET | `/sensitivity` | Sobol, Morris, tornado, information value |
| GET | `/measurement` | latent population posterior, biases, diagnostics, leave-one-out |
| GET | `/regimes` | regime model comparison and profiles |

404 means the artifact has not been produced (`experiments/run_*.py` not yet run).

## Python API (main entry points)

```python
from alphalytica.history.build import build_cow, build_ucdp, russia_ukraine
from alphalytica.survival.design import to_survdata, Standardiser, truncate_at
from alphalytica.survival.models import ParametricSurvival
from alphalytica.survival.bayes_cr import BayesCompetingRisk
from alphalytica.ingest.evidence import all_observations, independent, as_of
from alphalytica.measurement.model import MeasurementModel
from alphalytica.systems.coupled import CoupledParams, simulate
from alphalytica.scenarios.lab import run_scenarios
from alphalytica.forecast import ledger
```
