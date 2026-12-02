"""Experiment: rolling-origin forecasting tournament on two datasets.

Outputs (results/): tournament_rows.parquet, tournament_summary.csv,
tournament_fitlog.csv, tournament_comparisons.json, manifest_tournament.json
"""
import json
import sys
import time

import numpy as np

from alphalytica.experiment import write_manifest
from alphalytica.paths import RESULTS
from alphalytica.validation import tournament as T

FAST = "--fast" in sys.argv
t0 = time.time()
RESULTS.mkdir(exist_ok=True)
zoo = T.model_zoo(include_bayes=not FAST)
runs = [
    ("pooled_cow_ucdp", T.pooled_dataset(), [1880, 1900, 1915, 1930, 1946, 1960, 1975, 1990, 2004]),
    ("ucdp_war_level", T.ucdp_dataset(), [1960, 1975, 1990, 2004]),
]
rows, logs = [], []
for name, df, origins in runs:
    r = T.run(df, origins, zoo, min_train_events=10, dataset_name=name)
    rows.append(r.rows)
    logs.append(r.fit_log)
import pandas as pd

rows = pd.concat(rows, ignore_index=True)
logs = pd.concat(logs, ignore_index=True)
rows.to_parquet(RESULTS / "tournament_rows.parquet", index=False)
logs.to_csv(RESULTS / "tournament_fitlog.csv", index=False)
summ = T.summarise(rows)
summ.to_csv(RESULTS / "tournament_summary.csv", index=False)

comparisons = []
base = "weibull"
for kind in ("onset", "conditional"):
    for m in rows.model.unique():
        if m in (base, "mean_duration_point"):
            continue
        for ds in rows.dataset.unique():
            sub = rows[rows.dataset == ds]
            try:
                c = T.paired_bootstrap(sub, m, base, kind=kind)
                c["dataset"] = ds
                comparisons.append(c)
            except Exception as e:
                comparisons.append(dict(a=m, b=base, kind=kind, dataset=ds, error=str(e)))
(RESULTS / "tournament_comparisons.json").write_text(json.dumps(comparisons, indent=1, default=float))
write_manifest("tournament", inputs=["cow_war_inter.rda", "ucdp_acd.rda", "cow_nmc.rda", "cow_majors.rda"],
               config=dict(runs=[(n, o) for n, _, o in runs], models=list(zoo), fast=FAST),
               outputs=["tournament_rows.parquet", "tournament_summary.csv", "tournament_fitlog.csv",
                        "tournament_comparisons.json"], seconds=time.time() - t0)
print("done", round(time.time() - t0), "s")
