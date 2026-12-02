# 02. Literature review

Database: `data/literature/literature.yaml` (60 entries: authors, year, venue, methodology, findings,
limitations, support grade, and what each entry changed in this build).

> **Provenance warning.** Entries were compiled from the model's training knowledge, not from database
> searches (the network policy blocked scholarly APIs). Every entry has `verified: false`. Check
> bibliographic details before citing.

## 1. Bargaining theories of war duration

Rationalist theories (Fearon 1995; Wagner 2000; Filson & Werner 2002; Slantchev 2003) treat war as a
costly process that reveals private information; it ends when expectations converge. Commitment-problem
accounts (Powell 2006; Reiter 2009) explain why wars persist even after information converges: a side that
expects to be weaker later cannot trust a settlement. These are **theoretical** and make few sharp
predictions about the shape of the hazard except that it need not be constant. Information revelation
suggests early-war hazards differ from late-war hazards; commitment problems suggest long tails.

*Design consequence*: allow non-constant hazards (Weibull, lognormal, log-logistic, piecewise exponential)
and let out-of-sample performance choose. We do not model battlefield information (Slantchev 2003) because
it is operational data outside scope.

## 2. Empirical war duration and termination

Bennett & Stam (1996) fit Weibull models to COW wars and found strategy, terrain, regime type and balance of
forces associated with duration. Several of those covariates are measured during the war and would leak in a
forecasting design. Slantchev (2004) used competing risks to show outcome probabilities change with duration.
Goemans (2000), Croco (2011) and Chiozza & Goemans (2011) link leader security to termination.

*Design consequence*: competing-risk Bayesian model (decisive / non-decisive / transformed) and strictly
pre-onset covariates. The tournament then asks whether those covariates help out of sample. They do not
(section 5 of the paper), which matches Ward, Greenhill & Bakke (2010) on significance versus prediction.

## 3. Ceasefires and recurrence

Fortna (2004) and Werner (1999) show durability of peace depends on agreement strength and post-war power
shifts. This is why termination (end of a spell) is separated from recurrence in the multi-state model.

## 4. Civil war duration

Fearon (2004), Collier, Hoeffler & Soderbom (2004) and Cunningham, Gleditsch & Salehyan (2009) study civil
wars, whose duration distribution differs markedly (sons-of-the-soil conflicts last decades). Intrastate wars
are therefore excluded from the interstate reference class.

## 5. Political economy of war and recovery

Organski & Kugler (1977), Davis & Weinstein (2002) and Miguel & Roland (2011) find that physical destruction
is often followed by recovery to trend within 15-20 years. This motivates mean-reverting productivity and
capital dynamics rather than permanent level losses. Ghobarah, Huth & Russett (2003) document indirect
mortality that outlasts fighting.

## 6. Measurement of contested quantities

Weidmann (2016) shows reporting bias in conflict data is systematic, and Lum, Price & Banks (2013) show
dependence between lists biases naive aggregation. Hence: instrument-specific bias terms, root-source
deduplication (a ministry repeating UNHCR is not a second measurement), and leave-one-instrument-out
analysis. Little & Rubin (2002) frame the missing-not-zero rule.

## 7. Regime switching and complex systems

Hamilton (1989), Rabiner (1989) and Yu (2010) supply HMM and semi-Markov machinery. Early-warning signals of
critical transitions (Scheffer et al. 2009) have low power in short noisy series (Boettiger & Hastings 2012);
we did not operationalise them. Complex-adaptive-system models (Miller & Page 2007) are rarely validated
against data, so no agent-based component was built.

## 8. Forecasting and evaluation

Proper scoring rules (Gneiting & Raftery 2007), calibration-sharpness (Gneiting, Balabdaoui & Raftery 2007),
non-randomised PIT for interval data (Czado, Gneiting & Held 2009), censoring-aware Brier scores (Graf et al.
1999) and the C-index (Harrell et al. 1996) define the tournament. ViEWS (Hegre et al. 2019) and Tetlock
(2005) show history and base rates are hard to beat.

## 9. Bayesian computation, SDE numerics, sensitivity

NUTS (Hoffman & Gelman 2014), rank-normalised R-hat (Vehtari et al. 2021), particle filtering with Liu-West
parameter learning (Gordon et al. 1993; Liu & West 2001), SDE convergence theory (Kloeden & Platen 1992),
jump diffusions (Merton 1976), Sobol and Morris methods (Saltelli et al. 2008; Morris 1991).

## Where the evidence is strong, weak or contested

* **Strong**: significant covariates often fail out of sample; history and base rates are strong
  predictors; physical destruction is followed by substantial recovery.
* **Moderate**: duration dependence in interstate wars; leader-security effects on termination.
* **Theoretical only**: bargaining mechanisms. They justify flexible hazards, not specific parameters.
* **Contested**: early-warning signals of critical transitions.
* **Absent**: any validated quantitative link from national economic or cohesion indicators to interstate
  war termination hazard. This is why the coupled simulator's termination links default to zero.
