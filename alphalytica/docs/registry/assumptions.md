# Assumption registry

Every structural parameter that is **not estimated from data** in this build is listed here.
Code comments refer to these IDs. "Basis" says why the value was chosen; none of these
values were fitted, and all are varied in the sensitivity study (Sobol/Morris/tornado) or by
lognormal perturbation (`demography.sample_params`, CV 0.3).

| ID | Parameter | Value | Basis | Sensitivity coverage |
|---|---|---|---|---|
| A-DEM-1 | Baseline annual mortality by age (0-14, 15-64, 65+) | 0.0008 / 0.006 / 0.055 | Order of magnitude of prewar Ukrainian life tables (model knowledge, not a downloaded table) | CV 0.3 perturbation |
| A-DEM-2 | Births per person aged 15-64 per year | 0.012 | Crude proxy for very low wartime fertility (TFR ≈ 1 reported in press; not verified) | CV 0.3 |
| A-DEM-3 | Monthly migration rates (outflow 0.0015, IDP 0.0008, IDP return 0.004, refugee return 0.002, occupation 0.0002) | as listed | Chosen so 2023-2026 net flows are of the order implied by UNHCR/IOM stocks; not fitted | `out_refugee_x`, `refugee_return_x` in Sobol (×0.3 to ×3) |
| A-DEM-4 | Age shares of resident population | 0.15 / 0.66 / 0.19 | Prewar structure, approximate | none (documented gap) |
| A-DEM-5 | Age shares of refugees | 0.28 / 0.58 / 0.14 | Refugee population skews to children and women; approximate | none |
| A-DEM-6 | Age emigration propensity | 1.4 / 0.8 / 0.5 | Martial-law exit restrictions on men 18-60 | none |
| A-ECO-1 | Capital share α | 0.35 | Standard Cobb-Douglas value | none |
| A-ECO-2 | Depreciation | 0.05/yr | Standard | none |
| A-ECO-3 | Gross investment / capital at S=1 | 0.06 | Assumed | none |
| A-ECO-4 | Support elasticity of investment η | 0.3 | Assumed | `mu_S` in Sobol |
| A-ECO-5 | Capital shock rate / mean | 1.5/yr, −1% | Assumed; RDNA damage totals motivate the sign, not the size | `war_damage_att` in Sobol |
| A-INS-1 | Cohesion target sensitivity to output growth | 0.8 | Assumed; no validated cohesion series | `cbar0` in Sobol |
| A-INS-2 | Cohesion target sensitivity to support | 0.2 | Assumed | `cbar0` |
| A-REG-1 | Regime CTMC generator Q (attrition/escalation/de-escalation) | see `coupled.py` | Assumed; labels are interpretive. The historical regime models (UCDP intensity) are not mapped onto these regimes | `q_att_to_deesc` in Sobol |
| A-LNK-1 | Termination links γ (regime, cohesion, output, support → hazard) | 0 by default | **No historical estimate exists in this build.** Turning them on is a scenario assumption, never a default | `gamma_*` in Sobol, scenario `aid_down_with_link` |
| A-HIS-1 | COW major-power list carried forward after 2016 | status in 2016 | peacesciencer `cow_majors` ends 2016 | affects only `major_power_involved` (which does not improve forecasts) |
| A-HIS-2 | UCDP date-precision codes → interval widths | `PRECISION_WIDTH_YEARS` | UCDP codebook semantics (from model knowledge) | none |
| A-HIS-3 | Simultaneous UCDP dyads merged within 31 days when sharing a state | 31 days | Avoids counting one war several times | none |
| A-UKR-1 | Russia-Ukraine war start | 2022-02-24 (alternative: 2014-04) | Full-scale invasion; 2014 start reported as sensitivity | `start_2014` forecast |
| A-UKR-2 | War ongoing at | 2026-11-30 | Ceasefire indicator observation | n/a |
| A-MEA-1 | Instrument bias priors by reliability class | `BIAS_SD` in `measurement/model.py` | Judgement; WPP widened to 0.15 because wartime values are projections | leave-one-instrument-out |
| A-MEA-2 | Student-t(3) innovations on latent log population | df=3 | Allows abrupt 2022 shift; t(2) did not converge | none |

## What is estimated from data

- Survival model parameters (all models in the tournament): COW interstate wars 1816-2007 and UCDP interstate episodes, MAP/Laplace or NUTS.
- Regime transition probabilities and HMM emissions: UCDP intensity sequences.
- Latent Ukrainian population, refugees and IDPs, and instrument biases: measurement model on the evidence registry.
