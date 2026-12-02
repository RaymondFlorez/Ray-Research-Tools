# Research roadmap

Ordered by expected value of the work for forecast quality, not by ease.

## Data (highest value)

1. **Machine-read primary sources.** Allow the hosts in `ingest/live.py::SOURCES` and replace the 26
   web-transcribed observations with API pulls (World Bank, UNHCR, IOM DTM, NBU, IMF WEO vintages).
   Keep vintages: forecasts must be re-runnable with what was published at each date.
2. **UCDP Conflict Termination dataset.** Gives termination type (victory, agreement, ceasefire, low activity)
   for UCDP episodes, so the competing-risk model can use post-1946 causes.
3. **Monthly war-end dates** (COW v4 day-level dates; UCDP GED aggregates at the national level only) to
   remove the year-resolution interval censoring that limits sub-year hazards.
4. **ICB crisis data** for a crisis-to-war-to-termination multi-state model.
5. A **ceasefire/agreement** event list to distinguish "termination" from "lower-intensity transition".

## Models

6. Estimate termination links (γ) from history: needs pre-war and in-war national covariates for the
   historical wars (WDI/Maddison for GDP paths, polity/V-Dem for institutions) with strict timing to avoid
   leakage. Until then γ stays at 0 by default.
7. Joint duration-recurrence model (termination, then peace spell, then recurrence) on UCDP.
8. Structural-break tests on the duration distribution (Bai-Perron style on rolling hazard estimates).
9. Stacking or Bayesian model averaging across the survival zoo, weighted by out-of-sample log score
   (only if it beats the single best model in a nested tournament).
10. Fit the demographic flow rates to the measurement model posterior (currently assumptions A-DEM-3).

## Evaluation

11. Pre-registered forecast schedule: monthly ledger entries with automatic scoring when the war ends.
12. A comparison against public forecasting aggregates (e.g. prediction platforms), recorded but never used
    as model inputs.
13. Nested tournament for hyperparameters (prior SDs, knot placement) to avoid tuning on the test windows.

## Engineering

14. Scheduled ingestion with vintage storage; CI that re-runs tests and verifies hashes.
15. Dashboard served from the API (currently static).
