# pricing-core

Black-Scholes-Merton with the full Greek set, a robust implied-vol solver, American
exercise by Andersen-Lake, multi-leg grid repricing with the accuracy guard from PRD
Appendix C.2, yield curves — bootstrapped, fitted, and shocked — bond analytics with
option-adjusted spreads on a Hull-White lattice, Monte Carlo over four processes, a
multi-asset portfolio simulator with copula dependence, and Heston in closed form with
surface calibration by differential evolution.

```bash
cargo test --release                              # 247 tests
cargo run --release --example grid_bench          # the Phase 2 exit criterion
cargo run --release --example curve_bench         # the sub-millisecond claim, checked
cargo run --release --example al_scan             # what the reference turned out to be
cargo run --release --example al_sweep            # which scheme parameter actually matters
cargo run --release --example error_scan          # fast-vs-exact error sweep
cargo run --release --example lr_steps            # lattice accuracy against cost
cargo run --release --example portfolio_bench     # the PRD's 100k x 252 x 40 shape, timed
cargo run --release --example heston_calibrate    # round-trip recovery, and what noise costs
node ../../scripts/verify-wasm-parity.mjs         # native vs WASM, bit for bit
```

## Heston, and the two things that go wrong

> Calibration: parameters either user-set, fit to history over a chosen window, or fit to
> the current option surface (for Heston, via **differential evolution on the surface fit
> residual**). — PRD 5.8

Differential evolution over a Monte Carlo surface is noise fitting noise — a population
member's score would move more between evaluations than between parameter sets — so
calibration needs a pricer whose only error is quadrature. That is the characteristic
function, and it has two well-known ways of being quietly wrong.

**The branch cut.** Heston's 1993 formulation puts a complex logarithm on a branch the
principal `ln` crosses as maturity grows. The price then jumps *discontinuously*, and a
calibration walking through that region sees a cliff that is not in the model. Albrecher,
Mayer, Schoutens and Tistaert named it "the little Heston trap" in 2007 and showed the fix
is algebraic: writing `g = (kappa - rho sigma iu - d)/(kappa - rho sigma iu + d)` rather
than its reciprocal keeps `|g| <= 1`, which makes the principal branch correct everywhere.
`long_maturities_do_not_jump` walks maturity from 0.1 to 15 years in 0.05 steps and
requires no step to exceed 1.5x its immediate neighbours — compared *locally*, because the
price legitimately rises fastest at the short end and a comparison against the median of
the whole range fails on that while saying nothing about branches. That was this test's
first version.

**The zero-vol-of-vol check is a trap of its own.** The obvious way to verify a Heston
implementation is to drive `sigma` to zero with `v0 = theta` and compare against
Black-Scholes at `sqrt(theta)`. But `C(u,T)` carries `kappa theta / sigma^2` multiplying a
bracket that vanishes with `sigma^2`, and a double runs out of digits to cancel with:

```
     sigma    |heston - bsm|   kappa theta / sigma^2
   1.00e-2          1.39e-4            3.2e3
   1.00e-3          1.39e-6            3.2e5
   1.00e-4          2.20e-7            3.2e7     <- floor
   1.00e-5          5.01e-5            3.2e9
   1.00e-6          5.02e-4            3.2e11
   1.00e-7          4.63e-1            3.2e13
```

Down to `1e-4` the gap falls exactly as `sigma^2`, which is the model difference. Below it
the gap *grows* at the same rate, which is cancellation — and refining the quadrature does
not touch it, while at realistic parameters four times the nodes over four times the range
changes nothing to the last bit. So `conditioning()` reports `kappa theta / sigma^2` and
the Black-Scholes limit is checked at `sigma = 1e-3`, where the method is sound and the
agreement is 1.4e-6.

The quadrature grid is 120 Gauss-Legendre nodes over five geometric panels to `u = 200`,
chosen by measuring the worst error at the *corners of the calibration box* — `kappa = 15`,
`sigma = 3`, `rho = -0.95` — rather than at comfortable parameters:

| nodes | worst error | per price |
|---|---|---|
| 192 | 2.07e-8 | 80.6 µs |
| **120** | **7.13e-8** | **36.6 µs** |
| 96 | 1.13e-5 | 30.7 µs |
| 64 | 4.87e-4 | 19.1 µs |

And the closed form is checked against the crate's own Heston Monte Carlo, which shares no
code with it — a different discretisation of a different representation of the same model.

### What calibration actually recovers

Round trip on a 44-quote surface generated from known parameters, three independent seeds:
every parameter back to four decimal places, RMSE 8e-7 vol points, converging in 93 to 112
generations. That is the only honest test of a calibrator, because a fit to real quotes has
no right answer and "the RMSE is small" is something a fit in the wrong valley says too.

The useful number is what happens when the surface is quoted to a tick. Five noise draws
per level, relative standard deviation of the recovered parameter:

| quote noise | v0 | theta | kappa | sigma | rho |
|---|---|---|---|---|---|
| 0.05 vol pts | 0.1% | 0.3% | 1.1% | 0.2% | 0.1% |
| 0.2 vol pts | 0.6% | 1.1% | 4.3% | 0.8% | 0.6% |
| 0.5 vol pts | 1.4% | 2.7% | **10.1%** | 2.1% | 1.4% |

`kappa` is seven times less identified than `v0` or `rho` at every noise level. That is the
Heston identifiability result, measured here rather than quoted: the surface constrains
where volatility is now and how skewed it is, and says much less about how fast it reverts.
A fit that reports `kappa` to three figures is reporting three figures of noise.

### The DE defaults were measured, and the first guess was wrong

`F = 0.7, CR = 0.9` is the textbook starting point and is what this shipped with. On
Rastrigin in 4D at 300 generations it is the only one of four settings that fails to reach
the global minimum exactly. On the Heston residual at the default budget it is thirty times
worse on RMSE and eighty times worse on `kappa` than `F = 0.5, CR = 0.9`, which is now the
default. The caveat points the other way at small budgets — below a population of about
forty the ordering reverses, because a smaller `F` needs more members to keep its
difference vectors alive — so it is a default tuned for the default budget, not a fact
about DE.

## The Monte Carlo shape the PRD names

> Execution: 100k paths x 252 steps x 40 assets runs on Ray across the cluster; result
> matrices persist to S3 and the node holds a reference plus summary statistics, **so the
> browser never loads a 4GB array.** — PRD 5.8

The sentence about the 4GB array is the one that decides the design. That cube is 8.06 GB
of `f64`, and the obvious implementation — march every path, keep the cube, reduce it
afterwards — cannot run in a browser and is unpleasant anywhere else. The PRD's answer is
to persist the matrix elsewhere; `portfolio.rs`'s answer is that **the summary statistics
never needed the cube**.

Everything on the `distribution` port is computable in one pass. Percentiles and CVaR need
the terminal values, one per path. Moments are sums of powers. A maximum drawdown is a
running peak and a running worst — two `f64` carried *along* the path, not the path. The
sample is a fixed number of paths kept in full, which is what a sample is.

```
   paths  steps  assets    elapsed      steps/s   retained         cube     ratio
   10000    252      40      3.02s      3.336e7       0.3MB         0.8GB     2785x
   25000    252      40      7.52s      3.351e7       0.5MB         1.9GB     3807x
   50000    252      40     14.32s      3.519e7       0.9MB         3.8GB     4338x
  100000    252      40     30.00s      3.360e7       1.6MB         7.5GB     4663x
```

**30.00s on one core**, against PRD 7.1's 4.5s p50 / 9s p95 / 30s ceiling — a budget the
PRD explicitly writes for a cluster. The useful reading is not that a single core misses
it but that the budget assumes about four cores for this shape, which is a thing worth
knowing before anyone builds the distribution layer. Throughput is flat at 3.3e7
asset-steps per second across a 10x range of path counts, so that estimate rests on a
straight line rather than an extrapolation.

**1.6 MB retained against a 7.5 GB cube**, a factor of 4,663, and `retained_values` and
`cube_values` come back on the result so the claim is a number rather than a paragraph.

Two decisions inside it worth stating.

**A process that ignores the Brownian increment is refused, not silently
decorrelated.** Dependence here is induced by correlating the `w` handed to each asset, so
a pure-jump process that builds its increment out of `extra` instead receives none of it —
and the result looks exactly like a correlated simulation. Measured, at a requested
correlation of 0.8:

| pair | implied correlation |
|---|---|
| GBM × GBM | 0.79 |
| Heston × Heston | 0.67 |
| Merton × Merton | 0.69 |
| **variance-gamma × variance-gamma** | **0.0062** |

Heston and Merton come back below 0.8 because each carries independent noise of its own — a
variance shock, a jump — which dilutes the terminal correlation. That is the model. Variance
gamma comes back at 0.0062, which is the value it returns at a requested correlation of
*zero*, to the last digit: the factor has literally no effect on it. `Process` now answers
`uses_brownian` and `simulate_portfolio` refuses on it, naming the asset. A single-asset
variance-gamma simulation belongs in `mc::simulate`, which drives it correctly.

The stationary bootstrap had the same defect and nobody had checked it. `Bootstrap` replays
historical returns and never reads `w`, but it inherited the trait's default
`uses_brownian() == true`, so a portfolio accepted it beside a GBM at a requested
correlation of 0.8 that could not reach it. It answers `false` now and is refused like
variance gamma; the test that found it is
`a_bootstrap_asset_is_refused_rather_than_silently_decorrelated`.

**Pseudorandom only, deliberately.** `mc::simulate` offers Sobol with a Brownian bridge and
it is the right default for one asset. Here the dimension is `steps * assets` — 10,080 at
this shape — against a `MAX_SOBOL_DIMENSIONS` of 16. A Sobol sequence used far past its
constructed dimension is worse than pseudorandom, not better, and it converges without a
standard error to warn anyone. There is no `sampling` field, because offering the option
would be offering a trap.

**The t copula is imposed on the endpoint, because on the steps it does nothing.** PRD
6.2 runs the semis cluster under a t copula "since Gaussian correlation badly understates
joint tail behavior in that group". The obvious construction draws every step's increments
from a t copula. Measured with correlation 0.7 and four degrees of freedom, the share of
draws with both names in their worst 1% is 0.429 for a single step against 0.264 Gaussian —
and 0.267 against 0.258 once twelve steps are summed. Independent increments obey the
central limit theorem whatever their joint law, so the tail dependence is gone long before
a 252-step horizon.

`Dependence::Student { nu }` therefore takes each path's correlated Gaussian endpoint,
scales the vector by one chi-squared draw, maps each component back to a standard normal
through its own t CDF, and rebuilds the path as a correlated Brownian bridge to that point.
Each driver is still exactly a Brownian motion, so a lone asset stays lognormal (its 1%
and 99% quantiles within 0.3% of closed form, its mean 0.44 standard errors from the
forward), and only the joint law of the endpoints moves. Against an independent one-step
reference drawn straight from `copula.rs`, two names held one each have a worst-1% mean of
92.93 under the t and 95.00 under the Gaussian; across four seeds the simulator's t runs
landed within 0.2 of theirs and its Gaussian runs within 0.55. `Gaussian` takes the same
draws as before, bit for bit, and the t path is in the parity harness.

**The bootstrap resamples dates, not series.** `simulate_resampled_portfolio` draws one
historical row per step — by the stationary bootstrap, with iid as the mean-block-1 case —
and applies it to every asset, so a day the whole cluster fell stays a day the whole cluster
fell. Three checks with nothing in common with the code under test: with iid draws the mean
is `S0 · mean(exp r)^steps` exactly, and the run lands within three standard errors of it;
two assets correlated at about 0.6 finish at a terminal correlation of 0.638 against 0.642
from a lined-up reference written in the test, and at under 0.02 once one column's dates
are shuffled; and on an AR(1) with φ = 0.5, blocks of 40 recover 2.81 times the iid
variance of a twenty-step sum against the closed form's 2.80, while blocks of 10 recover
2.52, because a block shorter than the horizon breaks the dependence it spans.

**Scenarios are retained only when asked, and only to a cap.** An optimizer needs each path's
terminal level per asset — `paths × assets` values, not the cube. `simulate_portfolio_scenarios`
and `simulate_resampled_scenarios` return them alongside the usual result, take no extra
draws (the summary is bit-identical with or without them), and refuse past
`MAX_SCENARIO_VALUES`, four million: 100k paths of 40 assets, exactly.

**Drawdown is absolute, not fractional,** and that is a correction rather than a
preference. The first version divided by the running peak, guarded with `if peak > 0.0` so
it would not divide by zero — which means a portfolio whose peak is zero or negative
reported a maximum drawdown of *zero*. A net-short book reaches that state routinely, and
the guard turned "this position lost money all the way down" into "this position never drew
down". A fraction of a peak that can be negative is not a quantity; peak minus trough
always is. The test that found it prices a deterministic riser held short.

## The exit criterion

"40-leg book reprices over a 375-cell grid under 90ms p95." Measured on this machine, with
Andersen-Lake pricing every American cell and the guard sampling on top:

| Book | Repricings | p50 | p95 | |
|---|---|---|---|---|
| 40 European legs | 15,000 | 1.85ms | 1.97ms | 46x inside budget |
| 40 American legs, guard sampling | 15,320 | 30.2ms | 37.6ms | inside budget |
| 120 European legs | 45,000 | 5.60ms | 5.77ms | inside budget |
| 400 European legs | 150,000 | 19.0ms | 20.1ms | inside budget |

The American book was 57.5–59.3ms until 27 November; "Why a grid can afford it" has what
changed, and nothing about the prices did.

**In the browser it is tighter, and one scheme does not fit every target.** WASM runs the
same code about 1.8 times slower here, which takes a book of forty American legs to 53ms p50
at `Standard`: inside the 90ms p95, outside PRD 7.1's 40ms median. `GridSpec::quality` is the
lever (`examples/quality_bench.rs` native, `scripts/bench-grid-wasm.mjs` in Chromium, p50):

| quality | 40 American legs, native | in Chromium | badge |
|---|---|---|---|
| `Draft` | 13.5ms | 21.5–22.6ms | `draft, unchecked` |
| `Standard` | 30.3ms | 52.4–54.3ms | `approx, max err 0.0 ticks` |
| `Exact` | 82.6ms | 150.7–152.4ms | `exact` |

They were 20.8, 56.6 and 143.3ms native, and 49.4, 138.2 and 330.2ms in Chromium, the day
before, by the same two benches on the same machine.

A browser drags at `Draft` and settles at `Standard`, the same trade the canvas already
makes when it drops detail while panning (PRD 3.6). The two are not far apart: across a
40-leg book the worst cell differs by $1.41, against a half-tick tolerance on that book of
$100.

`Draft` does not guard, and says so rather than implying a check it did not run. Its worst
case over 1,680 cases is 4.4e-3 against a 5e-3 tolerance — inside it, with a measured margin
of twelve percent, which is a measurement and not a guarantee. The quality is reported on
`GridResult` because a draft cell and a standard cell are different numbers from different
code, and a cache key that conflated them would serve a dragged approximation as though the
server had confirmed it.

## Bit-identical on client and server

The PRD requires that this crate "produce bit-identical results on client and server",
because the client shows an optimistic local price that the server's authoritative one
replaces, and a disagreement in the last few digits leaves the visual tick that says they
agree flickering forever (PRD 7.1).

**That requirement is not free, and the first build failed it.** With `std`'s `exp`, `ln`
and `pow`, 180 of 1571 sampled values differed between native and WASM at the last bit or
two: natively those come from glibc, in WASM from code compiled into the module. The fix is
the `libm` crate — the same pure-Rust implementation on both targets — plus rebuilding the
lattices so they no longer call `powi` inside the inner loop and leave the arithmetic order
to the compiler.

That is the crate's only dependency, and it is a deliberate exception to the
no-dependencies rule stated in `lib.rs`: the rule exists because every dependency has to
work identically on both targets, and this is the dependency that *makes* them identical.

`scripts/verify-wasm-parity.mjs` compares raw f64 bit patterns — not decimals, which would
hide exactly the disagreement it exists to find — across 5,797 values spanning BSM, all ten
Greeks, both American paths, implied vol, every cell and guard figure of a 40-leg 25x15
grid, curves, bonds, the Hull-White lattice, Monte Carlo, a mixed-process portfolio,
cash dividends in the scalar pricers, the grid and a portfolio run, American Greeks by
adjoint, Heston with its
calibration, the pin and early-exercise thresholds, the volatility analytics, and two
complete SVI fits. It currently reports agreement on every bit.

**The grid had to be added before the second failure showed up.** Every one of the 2250
cell values already agreed; one guard figure did not, and only that one. The cells are the
fast path, so a disagreement confined to `max_error` meant the guard had sampled different
cells on the two targets — which it had. `Lcg::below` reduced with
`(self.next_u64() >> 11) as usize % bound`, and `usize` is 64-bit natively and **32-bit on
wasm32**, so the cast threw away 21 bits before the modulo. Client and server were
spot-checking different cells of the same grid, giving the same book two different badges
and two different cache keys. The reduction now happens in `u64`, before any narrowing.

No native test could have found it: natively the two forms are the same expression. It is
visible only by running the identical code on both targets and comparing.

## The accuracy guard, and what it found

Appendix C.2 specifies a fast approximation on grid paths, an exact method on detail views,
and a guard that spot-checks 2 percent of cells and escalates the affected region when the
approximation drifts past half a tick.

The first version of this crate deviated from C.2 and shipped Bjerksund-Stensland 1993 for
the fast path, on the grounds that Andersen-Lake is a research project of its own. **The
guard is what closed that deviation.** Sweeping 840 parameter combinations, BS93 differed
from the reference by a mean of 2.6 cents per share and a worst case of 70 cents, against a
half-tick tolerance of 0.5 cents — so the guard escalated almost anywhere early exercise
carried value, and the fast path was exact only where early exercise was worthless.

That converted "the approximation is probably fine" into a number, and the number said a
more accurate method was required rather than optional. Which is how C.2's actual choice
got built, and why it was built second: by measurement, rather than by taking the PRD's
word for it.

`american::fast_price` still holds the closed form. It is thirty times faster than the
solver, exact where early exercise has no value, and useful as an independent sanity check
on a method that is now the primary one.

## The reference was wrong

This is the thing worth reading.

The crate used to price American options with Bjerksund-Stensland and check them against a
Leisen-Reimer lattice, and it claimed the lattice at 51 steps carried "about a ninth of the
tolerance it polices" — 5.6e-4 against a half-tick tolerance of 5e-3. Implementing
Andersen-Lake, which Appendix C.2 asked for in the first place, turned that claim over.

The first sign was a systematic bias. Against the lattice, the new solver looked *worse*
deep in the money on long maturities, and wrong in one direction only. A solver that is
wrong is wrong in both directions; a solver that is right and graded against a biased
yardstick is wrong in one. So the lattice went under the microscope instead:

| | LR 255 | LR 4095 | LR 32767 | Andersen-Lake |
|---|---|---|---|---|
| deep ITM put, 2y | 39.875946 | 39.887902 | 39.888416 | 39.888449 |
| ATM put, 6m | 7.226475 | 7.226096 | 7.226071 | 7.226059 |

The lattice is still climbing at thirty-two thousand steps, towards where Andersen-Lake sat
from the start. The solver was right; the reference was not.

Measured properly — against an Andersen-Lake scheme over-resolved several times over in
every parameter, itself anchored against that 32,767-step lattice — over 1,680 cases:

| method | mean | p95 | worst | cost |
|---|---|---|---|---|
| Bjerksund-Stensland 93 | 0.026266 | 0.130264 | 0.698977 | 0.85µs |
| Leisen-Reimer, 51 steps | 0.002277 | 0.011521 | 0.062449 | 3.2µs |
| Leisen-Reimer, 255 steps | 0.000444 | 0.002263 | 0.012503 | 66µs |
| **Andersen-Lake FAST** | **0.000096** | **0.000486** | **0.002129** | 19µs |
| Andersen-Lake ACCURATE | 0.000024 | 0.000117 | 0.001096 | 107µs |

The 51-step lattice — *the guard's own reference* — has a worst case of 6.2 cents against
the half-tick tolerance of 0.5 cents it was policing. The yardstick was out by twelve times
the thing it was measuring. The 5.6e-4 figure was real, and was measured at the money;
deep in the money on a two-year maturity the error is two orders of magnitude larger, and
that is precisely the region early exercise lives in.

Andersen-Lake is the only method in that table whose worst case fits inside the tolerance,
and it beats a 255-step lattice on accuracy *and* on cost.

## What that costs the guard

C.2's architecture assumes the fast path is much worse than the lattice, so a cheap lattice
can police it. That assumption no longer holds: the fast path is now more accurate than any
lattice the guard could afford to run.

So the guard's reference is Andersen-Lake at a finer scheme, and **it now measures
convergence rather than method error** — it would not catch a mistake common to both
schemes. Stated here because it is a real weakening of the guarantee, not a detail.

The independent check moved to where it can afford to be honest:
`andersen_lake::test::agrees_with_a_lattice_run_to_convergence` checks six cases against a
32,767-step lattice, where a single price takes seconds and nothing has to fit in a frame
budget. The lattice is still the cross-check; it is just no longer in the hot path.

## The method, and one thing that did not work

An American put is a European put plus the premium from exercising early, and Kim's
representation writes that premium as an integral along the exercise boundary. Setting the
spot to the boundary turns it into a nonlinear integral equation for the boundary itself,
which iterates to a fixed point.

Two transformations decide whether that is accurate or merely plausible. The boundary meets
expiry with a `sqrt(t log(1/t))` cusp, so what gets interpolated is `ln(B/B(0))^2` against
`sqrt(t)` — the square cancels the cusp, and a degree-six Chebyshev polynomial then fits
what no polynomial in `t` could. And the integrand carries its own square-root singularity
at the upper limit, which the substitution `u = tv^2` removes exactly.

A third piece of Andersen-Lake is the Jacobi-**Newton** acceleration, and **it is not here,
because three attempts at it all diverged.** From a flat starting boundary the Newton step
lands far below anything a boundary could be; warm-starting it with a fixed-point pass and
adding a trust region and a monotonicity guard each helped and none fixed it — the worst
case went from 0.06 to 27.5 and grew with iteration count. The residual is the same
equation either way, so the root was never in doubt; the step was. What ships is the plain
fixed point, which converges linearly and reliably, and pays for it in iterations: eight
passes where the paper needs three. `examples/al_sweep.rs` shows why that is the only
parameter worth spending on — quadrature nodes, collocation nodes and pricing nodes are all
saturated at their smallest useful settings, and the iteration count moves the error by two
orders of magnitude on its own.

## Why a grid can afford it

Andersen-Lake costs 19µs a price against Bjerksund-Stensland's 0.85µs, and 15,000 of those
would be 285ms — three times over budget.

It fits because the exercise boundary does not depend on the spot, and is homogeneous of
degree one in the strike. A 25x15 grid over a 40-leg book is 15,000 repricings but only 600
distinct `(leg, volatility)` pairs: the spot axis moves the option through a boundary that
does not move with it. `grid::BoundaryCache` solves each one once, at a unit strike, and
every cell then costs one pricing integral.

The same argument goes two levels further down, and it halved the grid. Inside the boundary
solve, the fixed point re-reads the boundary at the same points on every iteration: the
times, the discount factors, the variance half of `d±` and the interpolation weights at those
points do not change between iterations, only the boundary's values do. Inside the pricing
integral, the same is true across the spot axis: everything but the log-moneyness is the
same at every spot. Both are now computed once (`Chebyshev::prepare`, `Solver::premium_table`)
and the loops do what is left — the interpolation itself and two normal CDFs a point. The
guard's own solves are kept per `(leg, volatility)` as well, so two sampled cells on one vol
level share one, and an escalated stratum reuses its column's. `examples/grid_bench.rs`
prints where the time now goes: a boundary at 20µs, a cell's price from its table at 0.35µs
and its Greeks at 0.1µs, and the guard's solves at 51µs each.

**And across reprices, when only the spot moves.** A boundary depends on the scheme, the
rate, the dividend, the volatility and the time, so when the underlier ticks and nothing
else moves, every boundary a grid needs is one it solved last time. `grid::TableCache`
keeps them, keyed on the exact bits of those five, and `reprice_grid_reusing` reprices
through it; the WASM module keeps one, and `pc_grid_cache_clear` empties it.
`GridResult::boundary_solves` says how many a reprice actually solved, so a timing taken
off the cache cannot pass for a full reprice. On the hardest book — 40 American legs at
Standard — a spot tick solves none and reprices in Chromium at 9.2–9.7ms p50, against
52–55ms for the full reprice (`scripts/bench-grid-wasm.mjs`, which reports the two as
separate rows). On a second machine, 13 December, whose CPU runs `grid_bench` 1.36 times
faster (22.2ms p50 for this book against 30.2ms), the full reprice is 37.5ms p50 and 37.9ms
p95 in Chromium: inside the 40ms target there, outside it on the first. Tables are shared rather than copied: copying 2.3KB in and out of the
map cost a full reprice 3–5% in an interleaved comparison with the module before the
cache, and sharing them brought that to within 1% either way. `tests/pricing.rs` holds a
session through one cache — spot ticks, a change of decay, of quality and of market, an
escalating guard, a capacity of 7 that empties mid-session — to fresh reprices, bit for
bit.

Every value is the same expression with its operands in the same order, so every price is
the same to the bit: `examples/bits_digest.rs` folds 30,720 Andersen-Lake prices across every
scheme and every grid cell over three books, three qualities, three decays, three markets and
two guard tolerances into two digests, and they were `30ceea67b42b91c9` and `d71a5b86ad33bfa4`
before the change and after it. `quad`'s tests hold a prepared read to `eval`, bit for bit. No fixed-point solve was found to reach an exact repeat within its iterations, so
stopping early would change bits and was not done.

That is also why `Solver::price` routes through the unit boundary itself rather than
solving at the contract's own strike. The two are identical in algebra and differ in the
last bit, and PRD 7.1 wants the optimistic client price and the authoritative server one to
*agree*, not to nearly agree. One arithmetic path is the only way to get that.

## Curves

PRD 5.3 asks for two ways to get a curve, and they are not the same kind of object.

A **bootstrap reproduces its inputs.** Every instrument it was built from reprices to par
off it, and `Curve::bootstrap_residuals` returns those residuals rather than asserting they
are small — "this curve reproduces the market" is a claim a `CurveNode` should be able to
show. On the twelve-instrument curve in the tests the worst residual is 4e-16, which is the
floor of a double.

A **fit approximates its inputs**, and the residuals are the whole point. Six
Nelson-Siegel-Svensson parameters through thirty bonds will miss something, and PRD 5.3 is
explicit about the failure mode: "a fit with poor residuals shows a warning rather than a
smooth lie." So `NssFit` carries the RMSE, the worst point, *which tenor* it was, and a
warning above two basis points of RMSE — wider than the bid-ask on an on-the-run, so a miss
that size is a bond the curve does not explain.

Only the two decay times are genuinely nonlinear; for any pair of them the best four betas
are one 4x4 solve. So the fit searches a log-spaced grid over the decay times and refines
inside the winning cell — slower than a gradient method and indifferent to where it starts,
on a surface that is known to have local minima.

**Shocks all compile to one representation.** Appendix A puts the wire type as
`{ kind: 'curve'; currency: string; tenorDeltasBps: Record<string, number> }`, so parallel,
steepener, flattener, butterfly and a shape the analyst drew with the pen are constructors
for a vector of basis-point deltas at the standard tenors — not five code paths that can
disagree about what composing two shocks means.

Measured, against the PRD's "sub-millisecond range":

| | p50 | p95 |
|---|---|---|
| bootstrap, 19 instruments | 314µs | 561µs |
| parallel shock, applied | 0.9µs | 0.9µs |
| DV01, 30y bond | 1.9µs | 1.9µs |
| key rate DV01, 10 buckets | 14.2µs | 14.8µs |
| Nelson-Siegel-Svensson fit | 684µs | 739µs |

In the browser the twelve-instrument bootstrap is 0.35ms, also inside it.

### Why the bootstrap uses bisection

A swap's intermediate payments interpolate against the very pin being solved for, so that
leg of the bootstrap is a root find rather than a closed form. It uses bisection, and runs
until the bracket collapses to adjacent doubles.

Bisection's control flow depends on nothing but the *sign* of the objective. A last-bit
disagreement between two targets can only matter within one ulp of the root, where the
bracket still contains it — so the answer moves by bits and the iteration count does not
move at all. Newton's step size *is* the objective's value, so the same last-bit
disagreement changes where the next evaluation lands, how many are needed, and what the two
targets converge to. For a crate that has to be bit-identical on client and server, that is
the difference that matters, and `verify-wasm-parity.mjs` now covers 349 curve values to
prove it.

Running to the last bit rather than to a tolerance costs about three times as much and
stays inside the budget, so precision is the cheaper thing to spend.

## Bonds, and the spread that survives a callable

PRD 5.3's analytics list splits into two questions that are worth keeping apart.

**Yield metrics** compress a bond to one number and then describe its behaviour in that
number's own terms. Conventional, useful, and blind to the curve's shape: a yield moves
when the curve steepens even if nothing about the bond changed.

**Spread metrics** keep the curve and ask what has to be added to it. `z_spread` is the
constant continuous spread that reproduces a price, and it is the number that survives a
shape change — `the_z_spread_survives_a_shape_change_that_moves_the_yield` puts the same
bond on a flat curve and a steepened one and gets the same cheapness out of both.

For a **callable** even that question is malformed. Part of the price is a short option, and
a z-spread charges the whole discount to credit. So the option gets priced explicitly, on a
Hull-White trinomial lattice fitted to the curve by forward induction, and the OAS is the
spread that explains what is left.

The test that matters there is `oas_of_a_straight_bond_is_its_z_spread`. A bond with no call
schedule has no option to adjust for, so its OAS *must* be its z-spread — and the two are
computed by entirely separate routes: a bisection over a closed-form discounted sum, and a
bisection over a backward induction on a calibrated tree. They agree to 1e-9, and nothing
makes them agree except both being right.

Two things the tests caught in this module, both mine:

- The lattice dropped the coupon due on the maturity date. The backward induction starts one
  slice before the horizon, so the terminal slice has to carry it — and the zero-coupon
  calibration check passed the whole time, which is what localised it.
- `effective_risk` shocks continuously compounded zero rates, so it produces the **Macaulay**
  duration, not the modified one. Comparing it against a semiannual modified duration looks
  nearly right and is off by `(1 + y/2)` — two percent on a ten-year bond, which is the kind
  of silent bias a risk system carries for years. There is now a test asserting the two
  conventions differ, and visibly.

`asset_swap_spread` takes the notional explicitly rather than assuming 100. The annuity is
per unit of notional and the price is in the flows' own units; guessing would be right for a
bond quoted per hundred and a factor of a hundred wrong for anything else, silently — which
is how the first version of it was wrong.

## Monte Carlo, and what it is held to

PRD 5.8 asks for GBM, Heston, Merton jump-diffusion and variance gamma, with antithetic
variates, control variates and "quasi-random Sobol sequences with Brownian bridge
construction". Every one of those has something to answer to rather than a tolerance
someone chose:

- **GBM** has a closed form in this crate, so the simulation is held to its own standard
  error — three of them, a 99.7% interval. A simulation that misses that is not noisy, it
  is wrong.
- **Heston** with zero vol-of-vol *is* GBM, and **Merton** without jumps is too. Both limits
  are tested against the same closed form.
- **Merton and variance gamma** must keep the forward: the compensator exists precisely so
  the jumps do not add drift, and a test compares the mean terminal value against
  `S·exp((r−q)T)`.
- **Sobol** is checked on its defining property rather than against published values: the
  first 2^k points put exactly one point in each of the 2^k strata of every dimension.

Three things that broke, all mine:

**Skipping the origin broke the stratification.** Sobol's first point is the origin, which
maps to zero and then to negative infinity through the inverse normal, and the usual
shortcut is to skip it. But the stratification holds over `x_0 .. x_{2^k−1}`, so dropping
the first one duplicates a stratum at every power of two — which the test caught on
dimension zero immediately. The half-ulp offset already keeps the value off zero, so there
was nothing left to skip for.

**The antithetic standard error was computed over paths.** Antithetic paths come in
negatively correlated pairs; the independent observation is the *pair mean*. Computing the
error over individual paths ignores the correlation the pairing exists to create, and
reports the variance reduction as though it had not happened. The test showed antithetic
sampling as very slightly *worse*, which is how the bug surfaced.

**Wilson-Hilferty is wrong where variance gamma lives.** The gamma clock has shape `dt/ν`,
which for a 32-step year at ν = 0.35 is 0.09 — far below one, where the expansion assumes
a large shape. Terminal values came out at twice the forward. It is Marsaglia-Tsang with
the `Gamma(a) = Gamma(a+1)·U^(1/a)` boost now, which is exact at small shapes. That sampler
is a rejection method, so it consumes an unpredictable number of draws — which is why
variance gamma cannot be driven by a Sobol point, and why `Process::step` takes the stream.

A quasi-random run reports its standard error as **NaN**, on purpose. A Sobol sequence is
deterministic, so the spread of its points is not a sampling distribution and a confidence
interval built from it would have no probability behind it.

**Not built:** "100k paths x 252 steps x 40 assets runs on Ray across the cluster; result
matrices persist to S3". There is no Ray and no S3 here. What exists is the per-path
arithmetic those would distribute.

## Solver honesty

`implied_vol` returns `NotIdentifiable` rather than a number when vega collapses. Deep in
the money and near expiry the price is intrinsic and carries no information about
volatility: every vol across a wide band reproduces it to the last bit of a double. An
early version happily returned 0.5 for an option whose true vol was 0.08, with a residual
below 1e-10. A chain shows "--" there, and so does this.

## Cash dividends on the grid, and why there is no fast path

The grid's American legs have a fast approximation and a guard that checks it. With cash
dividends there is no fast approximation worth guarding. Measured over 160 options against
an averaged 8,000-step tree (`examples/div_fastpath_scan.rs`), the best closed-form
stand-ins — Andersen-Lake on a continuous yield with the same forward, or that with Black's
pseudo-American for calls — miss by 40 ticks on puts and 73 on calls, against a guard
tolerance of half a tick. Andersen-Lake on the escrowed spot is the worst at 378, because a
put on the escrowed spot exercises at a price below the stock by the dividends still to
come. A guard over any of them would escalate nearly every cell.

So dividend-paying American legs are the tree. A tree per cell would cost 375 trees per leg;
instead each `DividendLadder` roots its tree a few steps before today, so its layer at today
holds the value across the whole spot axis, read by quadratic interpolation, and two trees
(n and n + 1 steps) are averaged against CRR's odd-even oscillation. Standard quality is
200 steps because that is what fits the PRD's 90ms on the worst book — 40 American legs, all
paying dividends, 25×15 cells: 59ms native, 95ms at 250 steps
(`examples/div_grid_bench.rs`). At 200 steps a single option is within 0.80 ticks of an
averaged 4,000-step tree on the tests' schedule and within 1.5 on the scan's harsher ones;
across a book's cells the errors partly cancel, to 0.24 ticks per contract. The badge says
the legs were priced on the tree, not that a guard passed. In WASM under V8 the same book
takes 125–132ms at Standard and 76–80ms at Draft across runs (`scripts/bench-dividend-grid-wasm.mjs`), so a
browser drags at Draft, as it already does for the plain American grid, and the server
settles at Standard.

## American Greeks by adjoint, and why not on the lattice

PRD 5.4 wants Greeks "by adjoint differentiation" where there is no closed form, and 9.2 puts
detail views on "the CRR/lattice path with adjoint differentiation". `adjoint.rs` records a
pricer's arithmetic on a tape and sweeps it backwards; the pricer it differentiates is
Andersen-Lake at the pinned-position scheme, not a lattice, because the lattice was built
first and measured (`examples/adjoint_scan.rs`, 180 contracts):

| Exact derivatives of | vega, worst gap | rho, worst gap | gamma, worst gap |
|---|---|---|---|
| Broadie-Detemple lattice with Richardson, 200 steps | 1.01 on 44.3 | 1.61 on 39.0 | 0.049 on 0.073 |
| the same at 400 steps | 0.49 on 16.8 | 1.20 on 32.1 | 0.051 on 0.073 |
| Leisen-Reimer, 201 steps | 0.61 on 48.1 | 1.45 on 81.5 | 0.028 on 0.073 |

The differentiation was not the problem: through the tape, the lattice's exact delta matches its
own central difference to ten digits. What is differentiated is — its exact vega and its own
difference at a bump of 1e-4 already disagree in the fourth decimal, because the bump crosses
steps. A lattice puts the exercise
boundary on its nodes, and as vol or rate moves, nodes flip between exercise and hold one at a
time, so the price is a staircase in the inputs with steps far below a tick. Its exact
derivative is the staircase's slope. Doubling the steps roughly halves the vega error, so a
tenth of a vega point would take tens of thousands. Leisen-Reimer, whose nodes are placed
relative to the strike, fixes the European case — its exact volga matches the closed form to
2e-4 — and not the American one, where the staircase is the exercise decision itself.

Andersen-Lake runs a fixed number of iterations over fixed quadrature nodes, so its price is a
smooth function of every input. `Solver::price_over` is its twin written over a generic number
type, held to the same bits as `price` on every scheme and contract in the tests. Over it:

- **The machinery is checked where the answer is known.** The same tape run over
  Black-Scholes-Merton reproduces all ten closed forms in `bsm::greeks` to 1e-11 relative.
- **The American Greeks are the derivatives of the quoted price.** Delta, vega, rho and theta
  match central differences of `accurate_price` at a step of 1e-5 to 1e-6 relative; gamma,
  vanna, volga, charm and speed match differences of the adjoint Greeks they differentiate to
  1e-5. Vanna from a spot-seeded sweep and from a vol-seeded one agree to 1e-10. With bumps of
  1e-3 the gap to vega and rho is 2e-3 on some contracts, and it closes as the bump shrinks: it
  is the bump's own error, from strong curvature in vol and rate.
- **Second-order Greeks come out of a first-order sweep.** The tape's partials are hyper-dual
  numbers, so the adjoints carry their own derivatives: spot seeded twice gives delta with
  gamma and speed attached, vega with vanna, and maturity with charm; a second sweep seeded on
  vol gives volga.

It does not buy speed. With five inputs, reverse mode has nothing to amortize: all ten Greeks
take 3.3–3.6ms across runs (`examples/adjoint_scan.rs`), 27 to 29 prices' worth at a price of
about 123µs, where bumping, at 25 prices, takes 3.1–3.3ms — about even, the adjoint a tenth
slower. On 27 November the price path had its loop invariants hoisted (see "Why a grid can
afford it") and the tape had not, which left the adjoint at 5.3–5.7ms, 1.7 times bumping; the
tape's boundary solve now records each invariant once rather than once an iteration. That
moved the price, delta, gamma and speed by nothing and the vol, rate and time Greeks by at most
1e-12 relative (one node's adjoint now gathers eight iterations' contributions before it is
propagated, which rounds differently), over 108 contracts. Each Greeks call still solves the
boundary twice, once per seeded sweep, though the spot-seeded one does not need it.
What it buys is exact derivatives of the price on the screen, with no step size to choose.
Where Andersen-Lake hands a contract to Black-Scholes — no exercise region, or degenerate
inputs — the Greeks are the closed forms. One finding worth knowing: as the rate goes to zero
the American put's Greeks converge on the European ones except rho, because the early-exercise
premium grows about in proportion to the rate and its rate derivative does not vanish with it.

## Cash dividends in the portfolio simulator

`simulate_portfolio_dividends` (and `pc_mc_asset_dividend` at the boundary) takes one
cash-dividend schedule per asset, on the same escrowed model as the scalar pricers and the
grid: each process drives the stock less the present value of the dividends still to come
before the horizon, and the reported level adds that present value back. The price falls on
each ex-date; the terminal level is the escrowed process; a call on it prices to
Black-Scholes-Merton on the escrowed spot inside the run's own standard error. With no
schedule, or only empty ones, the run is bit-identical to the one without the argument.

The terminal law is not what this changes. A continuous yield chosen to give the same forward,
at the same vol, has exactly the same terminal distribution, and on the same draws the two
runs' terminal levels agree to 1e-12. So per-asset scenarios handed to the optimizer are no
different, and the reason to give the schedule is the path: the `distribution` port's
drawdowns and the path sample. There the obvious guess — the ex-date drops make drawdowns
deeper — is wrong. The escrowed stock diffuses on the smaller base until each ex-date, and
that outweighs the drops: with four 1.25 dividends at 20% vol, the mean maximum drawdown is
22.02 under the cash schedule against 22.32 under the matched yield, a gap of eleven standard
errors (`the_path_is_where_the_two_models_part`).

The portfolio value is price, not total return: the dividend leaves the stock and is not
reinvested, as the yield's `r - q` drift already treats it. A replay of history has no rate to
escrow at and its returns already carry what history paid, so the bootstrap refuses a schedule
(`-7`), as does a run whose dividends before the horizon are worth the whole stock.

## Pin and early exercise, and why they are here

`risk.rs` is four small functions and none of them is interesting arithmetic:
a log over a square root, and two differences of exponentials. They are in the
crate anyway, because of what is done with the answer.

Both are compared against a threshold. Pin risk asks whether the distance to a
short strike, in units of the move the underlier still has left, is inside one
sigma; assignment risk asks whether the carry from exercising early exceeds the
time value it throws away. A comparison against a threshold is precisely where a
last-place difference between two math libraries stops being invisible: the
browser shows the analyst a pin warning and the server's export does not carry
it, and nothing about the two numbers looks different when anybody checks.

So the transcendentals are here and the surrounding bookkeeping — shares at
risk, which leg, the Reg-T formulas — stays in TypeScript, where it is addition,
multiplication and `max` on values that already crossed the boundary and that
every IEEE-754 implementation agrees on exactly.

The measure itself is scale-free, which a percentage band is not. Two percent
from the strike with two days left is **1.852 sigma** on a twelve-vol name and
**0.247** on a ninety-vol one: the same band, and the right answer is opposite
in the two cases. And the carry comparison degenerates the way the textbook
says it should — a call on a non-dividend payer has negative carry at every
strike and every maturity, so it is never flagged, where a rule phrased as "deep
in the money and close to expiry" would flag it constantly.

## SVI, and what "the constraints cannot be satisfied" can mean

PRD 5.4 asks for SVI per expiry under the Gatheral-Jacquier conditions, "and an
explicit flag when the constraints cannot be satisfied, which is itself
information." `svi.rs` fits raw SVI in total variance against log-moneyness.

**Butterfly is a statement about the density, so it is checked on the
density.** Gatheral and Jacquier's `g(k)` is non-negative exactly when the slice
implies a non-negative risk-neutral density. Parameter bounds cannot express
it: Axel Vogt's slice, the paper's own counterexample, passes every bound this
module imposes and has `g = -0.0329` at `k = 0.88`. The test checks `g` against
something that does not call it — the convexity of Black-Scholes call prices in
strike, by a three-point second difference — and the two agree in sign on both
Vogt's slice and a clean one.

**A slice can always be made arbitrage-free, so the flag means something
else.** Flatten it and the density is fine. What cannot always be done is fit
*these quotes* without arbitrage. So every slice is fitted twice, with and
without the density constraint, and the flag fires when the unconstrained fit
has a negative density and removing it costs more than a tenth of a vol point.
On Vogt's quotes it costs **0.44 vol points of RMSE**, and that number travels
with the flag rather than being thresholded away.

**The optimizer found the grid's gaps twice.** The density penalty first ran on
61 points while the check ran on 201; differential evolution returned a slice on
Vogt's quotes whose negative density sat entirely between penalty points. On the
same grid, it returned one sitting on the constraint's edge, `+5e-11` at the 201
points and `-5.5e-7` on a 200,001-point grid. The penalty now holds `g` above
`1e-4`, which keeps the fine-grid minimum at `+9.9e-5` and costs a thousandth of
a vol point. An optimizer is a search for exactly the place a check does not
look.

**Calendar arbitrage is found, not repaired.** Total variance must not fall with
maturity at any `k`; `canvas-pricing` checks neighbouring expiries and reports
the pair and the worst `k`. Repairing it means refitting slices jointly, trading
fit on one expiry against another, and that trade is the analyst's.

Both SVI fits run through the parity harness: two full differential-evolution
searches, every candidate scored at 201 grid points, bit-identical native and
WASM.

## What is not covered

- **The cluster.** "100k paths x 252 steps x 40 assets runs on Ray ... result matrices
  persist to S3": no Ray and no S3. What exists is the per-path arithmetic they would
  distribute, at 3.3e7 asset-steps a second on one core. Nor does it run across this
  machine's cores: the paths share one random stream and a path's draws vary in number
  (jumps), so a parallel run that kept today's results to the bit cannot find where its
  paths start. It would need a stream per path, which changes every Monte Carlo figure
  quoted here; that is a decision to take with the cluster, not to chase a budget the PRD
  sets for one.
- **PRD 7.1's median on the hardest book in a browser, for a full reprice.** Forty American
  legs at Standard reprice from nothing in Chromium at 52–55ms p50, inside the 90ms p95 but
  over the 40ms median. A spot tick, the common case, meets it at 9.2–9.7ms because the
  boundaries are kept; a change of vol, rate, dividend or decay re-solves them and is a
  full reprice. What a full reprice spends is about 600 boundary solves, each dominated by
  two normal CDFs a quadrature point, and the guard's own solves.
- **The adjoint is not faster than bumping.** Ten American Greeks by adjoint take about a
  tenth longer than 25 bumped prices; each call solves the boundary once per seeded sweep, and
  the spot sweep's solve could be shared.
- **Andersen-Lake's Newton acceleration.** Three attempts diverged; the plain fixed-point
  iteration ships (see *The method, and one thing that did not work*).
- **Quasi-random sampling across assets.** Sobol with a Brownian bridge is single-asset;
  the portfolio simulator is pseudorandom by design, for the dimension reason above.
- **Mixed portfolios.** The parametric simulator (GBM, Heston, Merton, under a Gaussian or
  t copula) and the joint bootstrap are separate runs, and variance gamma is in neither.
- **Arbitrage-free surfaces by construction.** SVI is raw SVI fitted per slice, with the
  butterfly condition penalised and the calendar condition checked afterwards, not SSVI.
- **Discrete dividends in single-asset Monte Carlo and Andersen-Lake.** The scalar
  pricers, the grid and the portfolio simulator take a cash-dividend schedule (escrowed
  model, checked against Roll-Geske-Whaley and Black-Scholes-Merton); Andersen-Lake and
  `mc::european_mc` take a continuous yield only, and the joint bootstrap takes none.
- **The escrowed model's own approximation.** It applies the vol to the stock less the
  dividends, so a vol quoted on the stock itself understates long-dated options with large
  dividends a little. The simulator inherits this; it is a question of which vol to feed in.

