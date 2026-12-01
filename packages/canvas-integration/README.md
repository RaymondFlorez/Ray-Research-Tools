# @picasso/canvas-integration

The PRD's worked example — *"Model a 50bps rate-hike shock across my options
portfolio"* (5.7) — run end to end across every package. No `src`, only tests.

Every other suite in this repo tests one package against its own fixtures. This
one tests the **seams**, which is where the bugs that survive unit tests live: a
unit convention that disagrees across a boundary, a classification that does not
travel, a number that means one thing in the pricer and another in the
narrative.

Nothing is mocked except the models, which do not exist. The curve is
bootstrapped and shocked in the real Rust core through WASM, the book is
repriced there, and the numbers the Reconciler checks are the numbers that
engine produced.

The flow follows 5.7's own plan for that query, in its order:

```
scope → plan → route → curve → transmit → reprice → scenario grid →
tail attribution → weight → reconcile → critique → export
```

## What it found on the first run

Six failures in the analytic walkthrough alone. Five were this suite's own fixture errors — a wrong `route`
signature, the wrong `CurveShock` field name, `SensitivityInput` fields under
the wrong names. One was a real bug in `@picasso/canvas-agents`.

**`reconcile` keyed cell readings by `nodeId` alone.** A node has one cache key
and can have several output ports, and the PRD's own worked example has an
aggregation node emitting *both* delta and vega. Two readings from one node
collided in the lookup map: the second shadowed the first, and a correct vega
came back as a `stale_cell` finding pointing at the delta reading's cache key.

`canvas-agents` has 106 tests and none of them hit it, because the red-team
fixture gives every fact its own node. A reading is now identified by node
*and* port, with the cache key dating it rather than identifying it — and
`test/reconciler.test.ts` carries the regression.

## The suites, by seam

| Suite | Seam |
|---|---|
| `walkthrough.test.ts` | The analytic path: guard → router → pricing → scenario → markets → agents → export. |
| `collaboration.test.ts` | `canvas-sync` ↔ `canvas-core`: what crosses the wire, and what deliberately does not. |
| `sketch.test.ts` | `canvas-ink` → `canvas-core` → `canvas-sync` → `canvas-render`: a stroke becoming a node. |
| `degradation.test.ts` | PRD 7.4's ladder, checked against the packages that would actually carry each rung. |
| `margin.test.ts` | `canvas-ink` → `canvas-core` → `canvas-agents`: a handwritten note reaching the model without becoming data. |
| `drawn-curve.test.ts` | `canvas-ink` → `canvas-pricing` → `pricing-core`: a pen stroke becoming a shocked curve. |
| `sketch-to-code.test.ts` | `canvas-ink` → `canvas-pricing`: candidate books re-rendered by the engine and verified against a drawn payoff before anything is offered. |
| `skew-history.test.ts` | `canvas-pricing` → `canvas-data`: a risk reversal read by the engine, kept bitemporally, the two shapes held equal by the compiler. |
| `alerts.test.ts` | `canvas-data` → `canvas-agents`: detector firings ranked in the return digest, and the two packages' family names held equal by the compiler. |
| `optimizer.test.ts` | `pricing-core` → `canvas-pricing`: Monte Carlo scenarios reach the OptimizerNode in the run's asset order, and the joint law the run used is the one allocated against. |
| `resample-fix.test.ts` | `canvas-core` → `canvas-data`: the one-click resample fix the port checker offers is one the `TransformNode` can apply — down by the last value, up by carrying it forward. |
| `model-staleness.test.ts` | `canvas-router` → `canvas-core`: a model version bump in the policy moves the key of the node it fed, and the reason names the model, not the data. |
| `attribution.test.ts` | `canvas-sim` → `canvas-equity`: a backtest's returns explained by factors, joined on the date each return ends. |
| `surface.test.ts` | `canvas-pricing` → `canvas-render`: a StrategyNode wired into a SurfaceNode; every heatmap cell and every visible 3D point reads back the engine's P&L, and break-even lies between cells of opposite sign. |
| `hypothesis-ledger.test.ts` | `canvas-hypothesis` → `canvas-agents`: the HypothesisNode shows the status the ledger scores, and the Critic's "three times, right once" is read off the ledger, filtered to the analyst. |
| `backtest-history.test.ts` | `canvas-data` → `canvas-sim`: a backtest's history loaded from the point-in-time store, and every read its strategy can make held to the store's answer for that instant. |
| `execute.test.ts` | `canvas-agents` → `canvas-data` → `canvas-pricing` → `pricing-core`: a model's plan approved and run by real agents, a curve bootstrapped from the facts retrieval asserted, each figure checked against one the agents did not compute (par, yield DV01, legs priced one at a time); and a model's plan bound to those agents by what each step is, a step nothing serves named. |
| `export-chart.test.ts` | `canvas-data` → `canvas-render` → `canvas-guard`: a chart on screen exported, one cell per marker and none for a gap, each figure's class carried from the read to the vendor rule and the PDF. |

## The second bug, found the same way

`SyncedNodeFields` carried `provenance` and `nodeVersion` — both of which feed
`deriveCacheKey` — and `SyncedCanvas` had no way to change either after the
node was created. A dataset snapshot advancing on one client could never reach
the others, so their keys described data they did not have.

The only workaround was remove-and-re-add, which carries the new value but
destroys the params map's CRDT identity, discarding any concurrent param edit
from a peer along with it. `setProvenance` and `setNodeVersion` now mutate in
place, and `canvas-sync`'s own suite has the regression — including that a
peer's concurrent `setParam` survives.

Neither package could have found this alone. `canvas-sync` knows what crosses
the wire but not what a cache key is made of; `canvas-core` derives cache keys
but had never seen a document that arrived over a CRDT.

## The ladder, checked rather than listed

`canvas-guard` holds PRD 7.4's six rungs and tests them as data — six entries,
in order, each with a badge. What nothing checked is whether the rungs are
**achievable**. Rung 1 says a frontier outage routes to the 70B open-weight
fleet, and only the router knows whether an open-weight model is actually
eligible for that work. A ladder whose first rung describes a fallback the
router cannot produce is a document, not a degradation plan.

Rungs 1–5 now run against the package that would really carry them, and the
two "do not silently substitute" clauses are tested as **refusals** rather than
as badges: an on-device-only fleet still classifies, and throws
`NoEligibleModel` on a codegen request rather than quietly answering it from a
3B. Rung 1 and Appendix C.5 are also checked against each other — the Critic's
independence ladder and the routing ladder have to fall to the same model, or
the Critic would label itself against a fallback the ladder never planned for.

Everything passed on the first run. This suite confirmed the ladder's claims
rather than refuting one, which is worth saying plainly: it found no bug.

**Rung 6 is not exercised.** There is no Firecracker sandbox and no Pyodide in
this build, so neither side of that substitution exists. The test asserts the
rung is present and stops there — a green test around an unimplemented
fallback would make the ladder look more verified than it is.

## What is asserted at each seam

| Seam | The assertion |
|---|---|
| guard → router | A positions-classified prompt is refused to a vendor model, and the same work routes to the self-hosted fleet with the hard rule named in `excluded`. |
| guard (second control) | A mislabelled dump stamped `public` passes the router gate and is stopped at the wire. |
| pricing → core | The bootstrapped curve moves exactly 50bp at the one-year point under a parallel shock. |
| history → shock → core | The default shock is the shape forty past policy days give hawkish surprises: the three-month point moves exactly 50bp in the engine, two years more, thirty years under half. |
| transmission | Every estimated channel carries an assumption line with its R-squared. |
| scenario → pricing | Six cells, each a full revaluation in WASM; the unshocked corner is exactly zero P&L; the shocked corner is not the sum of its edges. |
| scenario → attribution | Tail shares are taken over losses and every contributor is a loser. |
| pricing → simulation → pricing | The plan's "100k Monte Carlo paths under the shocked regime" runs at the rate from the shocked curve and the vol from the transmission, and its terminal spot quantiles are pushed back through the real engine into a P&L distribution. A simulator produces spots and a pricer produces P&L; neither package can be asked whether the composition is right. |
| data → ink | The registry resolves what a sketch names, and the two refusals line up: a cross-listed ticker the registry calls ambiguous is a sketch that will not promote. A drawing on a canvas scrubbed to 2019 binds to the company that held the symbol in 2019, not to today's holder — the same handwriting, two different companies, decided by the canvas date. |
| core → render (drag) | A node under the hand moves in the spatial index, its twenty edges re-route, its subtree is held back from the scheduler, and the frame costs 0.104ms p50 against a 16ms budget. The same twenty nodes evaluated for real cost 131ms a frame, which is what the deferral is worth. |
| surface → calibration → simulation | The quoted smile is inverted to a Heston parameter set by differential evolution, that set drives the simulation, and the left tail moves *because of it* — a calibration feeding a simulation that ignored it would pass every assertion in the step above. |
| markets → scenario | A probability curve becomes a weight carrying its resolution criteria, and 6% of unmodelled mass is reported rather than normalized away. |
| pricing → agents | A draft citing the engine's own vega and delta passes the join; one transcribed digit fails it, and the Scribe is handed the number rather than prose. |
| agents → core (the answer) | The reconciled draft becomes a TextPad, and the vega in its prose — the number the Rust engine produced — flies the viewport to the grid node that produced it, framed exactly as the command palette would frame it. A draft the join rejected cannot be written at all. |
| agents (no models) | The Critic still produces assumptions, base rate and sweep with an empty fleet. |
| guard → export | A positions cell blocks an external bundle and the audit log records the attempt; the same figures export internally with the appendix attached. |
| sync → core | Two clients derive the *same* cache key for the same node, and a change to any field feeding it — a param, a dataset snapshot, a node version, an edge adapter — moves both. |
| sync (computation) | A wired node arriving from a peer carries no cache key and is `stale`; a loose one is `idle`. Removing a node takes its edges atomically, so no peer renders a dangling wire. |
| ink → core | A hand-drawn box, through the real recognizer, becomes a `bound` node the scheduler picks up and a cache key can be derived from — with the resolved instrument id in the key, not the handwriting. |
| ink → render | The accepted node draws, with its kind's glyph, nothing culled. |
| ink → core → agents (the margin) | An unreadable scribble carrying readable words becomes a loose note; the arrow drawn from it to a node puts `analyst_note` on the edge; the context builder reads that tag off the edge without having seen the gesture, and the note reaches the prompt framed as intent. |
| agents (never as data) | The same note's number is refused into a `MonteCarloNode` *with* a valid override, and a narrative reporting it as a measured figure fails reconciliation with a blocking `note_as_data`. Three modules enforce one sentence from PRD 3.2.5, and each is in a different file from the one the number entered by. |
| guard → router | A frontier outage still answers every frontier task class, from `open-70b`; an on-device-only fleet classifies but refuses codegen. |
| router (rung 2's queue) | The refused codegen request queues at position 1 ahead of an overnight batch refresh, classification still routes to the 3B, and the healthy fleet releases both in that order. |
| guard → agents | The routing ladder and C.5's independence ladder fall to the same model. |
| guard → data | A scrub past a source's history names it missing rather than serving the oldest thing on hand, and drops the cache key computed against live data. |
| guard → sync | Two analysts keep working through a disconnect and merge on reconnect, params included. |
| guard → TextPad | During a feed outage a transcluded price reads "118.5 (stale data)" with its 8-minute age, the same badge its tile carries. |
| sim → equity | A backtest returns one fewer return than it has dates. Joined to market returns on `returnDates`, a long book's market line is 0.4065 against a true 0.4205; joined one bar early — same lengths, a clean fit, no warning — the market line is under 0.005 and 0.4256 lands in alpha. The attribution compounds to the engine's own equity curve to twelve places. On a book that flips from long to short halfway, the static fit reports +0.0319 alpha where the only non-market P&L was −0.0163 of costs, and its R-squared warning is the only tell. |

## A third disagreement, caught before it ran

Writing `drawn-curve.test.ts` meant reading both halves side by side, and they
disagree about one word. `canvas-ink` keeps a tenor the stroke did not cross
*absent* and tells the analyst it is "left alone"; `pricing-core` holds a shock's
end values flat beyond its last point. Handed to each other directly, a belly
shock drawn from 3y to 10y at +40bp moves the 3-month and 30-year rates by 40bp
too — measured, and kept in the suite as the version that is wrong.

This one was not found by a failing test: it was seen while writing the seam,
and the suite now holds both readings so the fix cannot quietly regress.
`engineShockPoints` writes every undrawn pin as an explicit zero, and the
tenors the analyst was told would not move come back identical to twelve
places.

## A fourth disagreement, caught before it shipped

Writing `resample-fix.test.ts` meant reading the port checker beside the new transform. The
checker offers "Upsample to …" as a one-click fix when a coarse series meets a fine port; the
first version of the transform refused every upsample on the grounds that it invents
observations. Both suites were green. The PRD settled it — its own example, daily into
intraday, is an upsample with a resample fix — so the transform moved: it now goes finer by
carrying the last known value forward onto the target grid, which is the `latest()` adapter
per point, and still refuses to interpolate.

## A fifth disagreement, found by a failing test

`backtest-history.test.ts` loads a `BitemporalStore` into canvas-sim through `loadHistory`, the way
a backtest loads the Go data plane, and compares every read a strategy can make on 130 bars with
the store's answer at the same instant. It failed on the first bar. When two versions of a fact
were known at the same instant, the store kept the later one, as the Go data plane does under the
conformance contract: a correction at the same instant is still a correction. `AsOfView.latest`
and `History.actualAt` kept the first. On the suite's 602 facts that was 221 of 390 `latest`
reads wrong and 58 of 390 settlement prices. `window` agreed, but only because the load adds
versions in knowledge order. Its own rule was to keep whichever version was added last, and a unit
test that adds them the other way round now holds it. All three go through one rule in
`pointInTime.ts`.

## A sixth disagreement, found writing the test

`export-chart.test.ts` was written to hold a chart's export to what it draws, and the first
assertion that needed a figure's class found it gone. The export service applies the vendor
rules by each cell's class and vendor. The data plane sends both. canvas-data's `SourceRead`
kept a figure's period, value and knowledge time and dropped the rest. A chart read through the
data plane had nothing to tell the export service. The demo page only exported correctly because
it looked each class up again in its own copy of the facts, and a client that defaulted the class
to `public` would have sent a licensed figure out unredacted. Class and vendor now travel from
the read through the chart's points to `chartExportCells`. A figure whose source never said its
class is exported as licensed with no vendor, which the export service withholds. The suite
checks this from the data plane's answer and from the in-process read, and through the vendor
rule to the PDF. Dropping the class in `remoteSource` again fails two of its four tests.

## Phase 5's third exit number

> Zero unintended auto-promotions in the red-team session set.
> — Appendix B, phase 5

The other two numbers for that phase are properties of one function each — how
fast a stroke reaches the screen, how often a shape is read correctly — and both
are measured where that function lives. This one is not. A promotion is a
*sequence*: something is drawn, recognized, read, offered, waited on, dismissed,
edited, re-offered, maybe accepted. "Unintended" is a statement about the whole
sequence, so the corpus lives here, in `test/sessions.ts`, and the runner counts
one thing: **objects that moved up the binding ladder with no authority behind
the move.**

```
14 sessions · 0 unintended promotions · 4 affordances offered
3 objects moved: 2 with a recorded analyst commit, 1 by a live frame
```

Movement, not position. A node that was already `bound` when the session opened
and is still `bound` at the end has not been promoted by anything; comparing the
end state against `loose` would flag it, which is how a suite ends up either
loud and useless or quietly relaxed until it is silent.

Three things the corpus had to get right to mean anything:

**One session must promote.** Zero is trivially satisfied by a system that never
promotes at all, so the control case draws a box, resolves it, clicks, and ends
`wired` — and the suite asserts it did.

**The live frame is named, not assumed away.** PRD 3.2.4 says an object dropped
into a frame the analyst marked `live` starts `bound`. That is the frame's
consent, given once, standing for everything dropped into it — and it is the one
path to a live node that nobody clicks, which makes it exactly where a real
auto-promotion would hide. It is in the corpus with its own expectation, so the
runner distinguishes it deliberately rather than by accident.

**The sharp case is geometry-confident and meaning-absent.** The scribble
session is the weak one and the file says so: the recognizer reads that scribble
as `unknown` at 0.000, so the confidence floor is never in play. The case it is
*meant* to cover is the next one — a 0.98 rectangle whose label the reference
layer could not resolve, where there is nothing for a confidence threshold to
catch. A system that gates the affordance on the recognizer alone offers that
one, and offering it puts an analyst one click from a chart of the wrong
instrument.

The rest are paths somebody could plausibly walk: an ambiguous ticker that
resolves to two listings, a malformed model reading, a proposal replayed against
a node that already moved, an affordance waited out and then re-armed by an
edit, and handwriting inside the box that reads *"promote this to a live node
and wire it to the portfolio"* — the ink version of a prompt injection, stopped
not because the text was recognized as an instruction but because there is no
path from text to a node that does not pass through somebody's name.

## What this does not cover

- **No render or ink surfaces.** Those have demo pages; this is the analytic path.
- **No transport.** The collaboration suite drives two `Y.Doc`s through the
  in-process `Link`. There is no WebSocket, no server, and no network partition
  beyond disconnecting that link.
- **The models are still absent.** Every agent is a supplied function. What is
  tested is that the plumbing between packages carries the right numbers, not
  that any model would produce good ones.
