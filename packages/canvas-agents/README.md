# @picasso/canvas-agents

PRD 4.5's multi-agent layer, plus the provenance rule that makes its output
safe to wire into anything.

| Module | What it is |
|---|---|
| `blackboard.ts` | The typed shared workspace. Facts are append-only; `contested` is derived from the conflict set, not asserted by the agent that wrote the fact. |
| `coordinator.ts` | Turn allocation as wave scheduling over the plan's dependency graph, the shared budget, and the join. |
| `reconciler.ts` | Every number in the answer traces to a cell, or it is a finding. |
| `critic.ts` | The four deterministic critiques that run at every independence tier, and Appendix C.5's ladder. |
| `provenance.ts` | A model-sourced fact cannot feed a compute node without an override that records who, when and why. |
| `digest.ts` | The return card: four lines, deterministic in shape, composed without a model. |
| `redteam.ts` | The suite phase 6 exits on. |
| `context.ts` | PRD 4.6's context builder: the lineage slice, the spatial neighborhood, and the budget that decides what reaches the prompt. |
| `agentNode.ts` | PRD 3.3's AgentNode: a scheduled agent that writes only inside its subgraph, skips runs its budget cannot pay for, and catches up once. |
| `evidence.ts` | PRD 3.3's EvidenceNode: excerpts whose anchors must land on the text they quote, with stance labels and the absence of dissent stated. |
| `synthesis.ts` | PRD 5.7 step 6: the reconciled answer becomes a TextPad whose every number flies to the node that produced it. |

## The exit criterion

> **Reconciler catches 100 percent of injected numeric mismatches in the
> red-team suite.** — Appendix B, phase 6

Measured by `runRedTeam()`:

```
red team: 22/22 caught, 0/8 false positives, 1 documented gap
```

The second number is the one that makes the first mean anything. A checker
that rejects every draft catches 100 percent of injections, so the suite
carries eight clean variants — an honest rounding, a hedged total, a unicode
minus from a copied cell, a form number in the prose, a date, a percent alias
— and none of them may raise a blocking finding.

Every injection also declares the finding kind it should produce, and
`misattributed` is asserted empty. Catching the sign flip for the wrong reason
is not catching it: the analyst reads the finding, and a wrong one sends them
to the wrong place.

## Why the catch rate is structural

The tempting implementation pulls numbers out of prose and looks for a cell
that is close to each one. It fails in both directions: a hallucinated total
that happens to sit near some other cell passes, and an honest number the
matcher cannot place fails.

So the contract runs the other way. The Scribe emits text *with spans*, every
numeral in the text must lie inside a span, and every span names the fact it
renders. Reconciliation is then a chain of equalities:

```
text span  ->  fact.value  ->  cell.value at this cacheKey
```

with units compared at every link and never converted, plus a fourth link for
derived facts (a total is recomputed from its operands) and a fifth for
document-sourced facts (the cited character range has to contain the number).
A number with no handle is not an unparseable number — it is an unsourced one,
and that is the finding.

Every injection in the suite breaks one of those links.

### The tolerance rule

The rendering declares the precision. A narrative that says `-3,870` is
claiming the ones digit: `-3,870.4` in the cell is a correct rounding,
`-3,880` is not. So the tolerance is half a unit in the last displayed place,
read off the text rather than configured.

A fixed relative tolerance would pass `-3,900` against `-3,870` — 0.8 percent,
inside most defaults — which is exactly the PRD's motivating failure with a
smaller typo. A number that wants slack has to say so in the text: `about
4,200` widens to a one percent band, where the analyst can see it.

### The gap that is still a gap

`KNOWN_LIMITS` holds one case, asserted to stay uncaught: a number that is
correct, traceable, in the right unit, and attached to the wrong idea — the
tech leg's vega presented as the semis leg's, where both are dollars and both
are live cells. Nothing short of reading the sentence distinguishes those, and
reading the sentence is the Critic's job. If a later change catches it, the
test fails and the entry should be deleted with the change that earned it.

## The Critic without a model

Appendix C.5 moves the mechanical half of the Critic off the model entirely,
and this package treats that as the primary path rather than the fallback.
`critique()` with `available: []` still returns:

- **assumption extraction** — params on wired nodes whose input port has
  nothing connected, and causal mappings estimated below R² 0.2;
- **base rate** — the analyst's own hypothesis tracker, via
  `@picasso/canvas-hypothesis`;
- **disconfirming retrieval** — the same search with the thesis negated;
- **sensitivity sweep** — one assumption at a time, one sigma, reporting which
  single change flips the conclusion.

Only `prose` goes missing. The ladder is walked in order and never scored:
independence is not a quantity the Critic trades for cost, because a score
that can exchange it will exchange it every time.

## Provenance

A `Fact` carries where its number came from, and two of the four sources are
refused into compute — differently, which is the point.

`checkWire` refuses a model-sourced fact into a compute node, and refuses it
again when the override is a bare flag. An override that does not record an
approver, a time and a reason is indistinguishable from no override, which is
what it would become after one refactor. `OverrideLog` keeps the record
outside the edge, because the edge can be deleted and the fact that somebody
approved a fabricated number into a simulation should outlive it.

A number read off the analyst's own handwriting (`provenance.kind === 'note'`,
PRD 3.2.5) is refused with **no override path at all** — the only refusal here
that has none. A model-sourced number can be approved by somebody who takes
responsibility for it, because somewhere a model did produce it. A number in
the margin is a belief, and there is nothing to take responsibility *for*: an
override would say "I approve treating what I guessed as what I measured",
which is the failure rather than the remedy. `OverrideLog.approve` throws on
one too, so the log cannot record an approval the gate goes on ignoring — a
record of an approval that never took effect reads, later, as evidence that
somebody signed off on the number.

The Reconciler gives it its own finding kind rather than reusing
`unverified_source`, because the remedy is different: a model number wants
checking against a cell, and this one wants the sentence rewritten to say who
thinks so. The Critic picks the same notes up from the other end and lists them
as assumptions — a margin note is the purest assumption on a canvas, load-bearing
precisely because nothing computed it, and the one the analyst is least likely
to name when asked what they assumed.

## The digest

Composed without a model: the selection, the ranking, the numbers and the line
count are computed here, and a supplied prose writer may only restate a line —
never add, drop or reorder one. "Deterministic in shape" is unachievable if
the model chooses what to mention, because two identical mornings would then
produce two different cards.

Measured cost on the policy's 8B row: **0.0033 cents**, against the PRD's
"about 0.02 cents". The payload is a few hundred characters of structured
detector output; the series data never reaches the prompt.

## Context assembly

PRD 4.6 builds the prompt from the canvas rather than from chat history, and
`assembleContext` implements it: the question and the selection, the **lineage
slice**, the spatial neighborhood, pinned canvas memory, retrieved evidence.

Three of its decisions are not restatements of the specification.

**Ancestors, not descendants.** The lineage slice is what the selected value
was computed *from*. The obvious generalisation — everything connected — pulls
in the node's descendants, which are the conclusions drawn from it; handing
those to a model asked to derive them produces agreement with the canvas
because it was read off the canvas. Ancestors carry their distance from the
selection, so a slice that has to be cut is cut at the far end.

**A table is never inlined, structurally.** `tableContext` is the only way to
put a table in a context and it cannot produce rows, because it is never given
any: it takes a schema, summary statistics and the handle of the tool that can
query the table. A 2.5-million-row table enters the prompt as **25 tokens**.

**A note can only arrive as intent.** PRD 3.2.5 sends the analyst's margin
into this builder and constrains it in bold: notes are intent and hypothesis,
**never data**. The laundering path is short and quiet — a loose note is a
node, a node has params, and its recognized text sits in `params.text`, so the
obvious neighborhood loop emits `note-7 TextPad text=GM probably 71`, a param
assignment in the same serialization as a calibrated one. So a loose node
carrying text never reaches `summarizeNode`: it is routed through
`analystNote`, the only producer of an item with `role: 'intent'`, which
refuses any node that is not loose. Laundering a note into data now requires
binding it, which is something the analyst does on purpose.

Notes the analyst attached by arrow (PRD 3.2.2's `analyst_note` tag, carried on
the edge by `canvas-core`) are filed in the category of the node they point at
rather than in the neighborhood, so a note explaining why a param is 1.4 is
budgeted beside that node instead of behind every other nearby object.

The rule is enforced in one place. It was first written into the
neighborhood loop alone, and a note the analyst *selected* still reached the
prompt as `text=GM probably 71` with role `data` — found while adding Cmd J,
whose query is scoped to exactly the selection. Every path from a node to a
context item now goes through one helper, so a new path cannot forget it.

**The classification travels.** Every item carries the classification of what
it came from and the assembled context reports the most sensitive one *that
was kept* — a class that got dropped at the ceiling is not reported, because
the gate would then refuse a payload that does not contain it.

### What the floors actually protect

The PRD gives the per-category floors a purpose: "so that retrieval never
crowds out the lineage slice". Measured, that is not what they do here. The
greedy fill is greedy *within* the priority order, so a category is exhausted
before the next is looked at: forty retrieved chunks scoring 100 against six
ancestors scoring 1 leaves the lineage slice **fully intact with no floor at
all**, and the test asserts it both ways.

What does get crowded out is everything below whichever category is large. A
selection with 400 ancestors under a 1,000-token ceiling spends **1,000 on
lineage and 0 on memory** — the analyst's own stated thesis never reaches the
prompt. That is the failure the floors are load-bearing against, and the
README says so rather than repeating the sentence from the PRD.

A floor larger than its category's content is released rather than held: 80
reserved for a lineage slice holding one 10-token ancestor leaves 90 for
evidence under a 100-token ceiling, not 20.

## Synthesis

> **Synthesize.** Answer written into a `TextPad` with inline provenance
> handles. Every number is clickable and flies the viewport to its source node.
> — PRD 5.7, step 6

The Reconciler holds the hard part already — text with spans, every numeral
inside a span, every span naming its fact — so what is left is entirely about
what cannot happen.

**The TextPad is not reachable from an unreconciled draft.** `materialize`
takes the `ReconcileResult` and refuses one that did not pass. The pipeline's
order says the answer is written after reconciliation, and an order written in
a comment is an order until somebody adds a fast path. Constructing a passing
result by hand is possible and is the sort of thing a reviewer sees; a
forgotten call is not.

**A handle resolves to a place, or it is reported as broken.** "Every number is
clickable" is a claim about every number, so a span whose fact cites a node
that has left the canvas is listed rather than rendered as a link that does
nothing. A number nobody can trace should look different from one nobody
clicked. A `literal` waiver — a form name, a quarter — produces no handle at
all, since teaching the analyst that handles sometimes do nothing costs more
than the affordance is worth.

**The viewport is computed at the click.** A handle stores where the source
*is*, not the viewport that would frame it, and `flyToSource` calls
`canvas-core`'s own `flyTo` rather than framing a second way. A viewport
captured at synthesis is wrong as soon as the analyst zooms, and a number that
lands slightly wrong is worse than one that does not move: it puts them on a
different node and tells them nothing has changed.

The answer node arrives `loose`. Prose computes nothing and has nothing to
invalidate; binding it would put it in the scheduler with no work to do. The
handles are what connect it to the canvas, and they point at nodes that are
themselves live.

## Cmd J

PRD 3.8: "Opens a `QueryNode` at cursor, pre-scoped to the current selection."
`openQueryNode` places it at the cursor's world position and scopes it to a
*copy* of the selection taken when the key was pressed — the analyst keeps
clicking while typing, and a scope that followed the live selection would be
answered about whatever was selected at return. Selected ids a peer has just
deleted are reported, not scoped. `queryScope` hands the scope to `scope()` and
to the context builder.

## Persistent agents

An `AgentNode` (PRD 3.3) is "a persistent agent bound to a subgraph with a
role, budget, and schedule". It runs when nobody is watching, so every one of
those four nouns is implemented as a limit.

**Bound** means its only handle on the canvas is an `AgentScope`: it reads its
subgraph and what that subgraph is computed from, writes only its own nodes,
and gets copies on read. A volatility monitor that decides the portfolio node
upstream needs changing is refused. **Budget** is a ceiling per UTC month, and a
run it cannot pay for is skipped with the reason recorded — not run on a cheaper
model under the same name. **Schedule** does not backfill: an hourly agent back
from a 72-hour weekend runs once and reports 71 skipped, rather than spending
three days' budget in a minute on seventy-two answers to a question only the
last one is about.

## Evidence

An `EvidenceNode` (PRD 3.3) is "document excerpts with span anchors and stance
labels", and 5.7's subtext query ends by writing one. `createEvidenceNode`
compares every excerpt's text with its document at its anchor, exactly, and
refuses a mismatch with what the document actually says there. A model quoting
a filing paraphrases without meaning to — drops a "not", tidies a clause — and
an excerpt whose anchor points at the real sentence while its text says
something else is a paraphrase wearing a citation. It is the rule `metric()` in
`canvas-equity` and the Reconciler's document check already apply, at the point
the excerpt is made.

A node with supporting excerpts and none contradicting says so in words — "no
contradicting excerpt was found; that is not the same as none existing" —
because an evidence card that reads as settled when nobody looked is what the
Critic exists to catch.

## A model's plan, read

`readPlan` (`src/planReader.ts`) turns a model's decomposition of a question
into steps for `plan()`, and refuses one that cannot run: each step's kind,
agent and task class is checked against the real vocabularies, each dependency
against the steps, the graph for a circle. Faults are named and nothing is
repaired. Costs are never read from the model; the router prices each step.

`scripts/plan-live.mjs` asks the three local models through the gateway to plan
12 questions about a book, pinned, with `readPlan` deciding escalation. Measured
24 November 2026: SmolLM2-360M 0 of 12, SmolLM2-1.7B 0 of 7, Qwen2.5-1.5B 5 of
12, so 5 of 12 questions got a runnable plan. The faults the reader found: 18
answers with no JSON list of steps, 6 step kinds outside the vocabulary (such as
`retrieve` for `retrieval`), 2 circles, 2 task classes the router does not know,
1 dependency on a step that was not there.

The first run found 2 of 12, and 22 of its faults were the reader's own: it
required ids in lower case starting with a letter, and Qwen numbers its steps
`1`, `2`. An id now only has to be a short printable label, unique.

**A larger model, and a fault in the delivery.** Phi-3-mini-4k-instruct (3.8B,
MIT), alone over the same 12 questions (`PLAN_TIERS=phi3-mini`), first came back
0 of 12, every answer prose. Its chat template has no system role and llama.cpp
dropped the system prompt without an error, so the model never saw its
instructions; asked to plan "how did the book perform", it wrote about a library
book. With the gateway's `systemAsUser` on that provider (measured 26 November
2026): 8 of 12 runnable, against Qwen2.5-1.5B's 5 of 12 rerun alone under the
same script as the control, which reproduced its earlier plans exactly. The other
three models' templates take a system role, so their figures stand. Phi-3's
plans are better formed and still not good: reading an earnings call is assigned
to the quant agent through `embed`, and a final assessment is dispatched as
`plan.decompose`.

**Runnable is not good.** The plans that passed are the shape of a plan, and
read as poor ones: "read the last AAPL call" is a single retrieval step tagged
`intent.classify`; "which positions lost the most since Friday" is six chained
compute steps dispatching `sql.generate`, `doc.extract`, `doc.deep_read` and
`quant.codegen` in no order a person would choose. All five cost under the
25-cent threshold, so under the PRD's rule none would be shown before running.

## A model's plan is shown before it runs

That was a product decision the PRD does not make, and it was taken on 27
November 2026: a plan a model wrote is shown whatever it costs. `plan()` now
requires a `PlanAuthor` — the analyst, or a named model — so the cheaper path
cannot be had by leaving it out, and a model's plan carries `written by <model>,
and a model's plan is shown before it runs` among its approval reasons, which
are now all given rather than the first. The rule covers every model, not only
small ones: what was measured is that small models' plans are runnable and
poor, and nothing here measures whether any model's plan is good, so there is no
size or model this code could exempt on evidence. An analyst's edit keeps the
plan a model's: it is still mostly what the model proposed.

Shown-before-it-runs is enforced, not just reported. `approve(plan, { user, at
})` returns a frozen copy carrying who approved it and when, and `toPlanSteps`,
the way a plan's steps reach `run`, refuses a plan that needs approval unless it
is that copy: a spread of it, or a plan with an `approval` field written on by
hand, is refused, and so is every edit of an approved plan until it is approved
again. It also refuses a plan with blockers — an unresolved mention, a step
whose input is not in the plan — which `plan()` used to warn about while
handing the steps on anyway; such a plan cannot be approved either.

## Agents that do the work

Until now every agent `run` scheduled was a function a test wrote.
`src/workers.ts` has the first three that reach real systems, and they talk to
each other only through the board:

- `retrievalAgent` reads keys through a `PointInTimeSource` — the Go data plane
  over HTTP (`remoteSource`, batched through `/v1/asof/batch`) or the
  in-process store — at the knowledge time it is given, and asserts each
  value as a fact with `cell` provenance on the tile it materializes, keyed on
  the source, the key, the knowledge time and what came back. A withheld key,
  or one with nothing known yet, fails the step, so nothing downstream prices on
  part of its inputs; what it could read stays on the board.
- `curveShockAgent` bootstraps a curve in WASM from par yields its
  dependencies read and reprices a bond sleeve on it and under a shock,
  asserting both values and the P&L with a `derivation` naming the two.
- `bookGridAgent` reprices an options book across a spot-vol grid at the
  spot and rate its dependencies read, and asserts value, delta and vega at
  today's market.

A pricer takes an input only from a step it depends on, never a contested or
retracted one, and only in the unit it reads (`inputFact`). The one sum done in
TypeScript is a sleeve's discounted cash flows; every discount factor, price and
Greek is the WASM module's.

`canvas-integration/test/execute.test.ts` runs a model's plan through approval
and both pricers on the real module and checks each figure against something
the agents do not compute: a bond paying the curve's own par coupons is worth
par (exactly, here), the shock's P&L is minus the yield DV01 times 50bp to
within 0.5% (1.0025 of it, measured), and the options book at today's market is
its legs priced one at a time (exactly). `scripts/execute-live.mjs` does it for
real: the Go data plane on Postgres, Treasury's own daily par curve loaded by
`cmd/load treasury`, read over HTTP, a SYNTHETIC three-bond sleeve repriced.
Measured 28 November 2026 on the curve for 27 November: two waves in 45ms, worst
bootstrap residual 8e-13bp, +50bp P&L of -$396,629 on $20mm face, 1.0075 of the
yield-DV01 estimate.

## The answer, written by a model and reconciled

`modelScribe` (`src/scribe.ts`) is the join's Scribe as a real model. The
reconciler's contract is a handle on every numeral, which a model cannot emit as
offsets, so it is asked to write each number followed by its fact id —
`a loss of $396,628.94 [sleeve:pnl]` — and `readCitations` turns each marker
into a handle over the numeral before it. The model types the digits itself;
rendering facts into placeholders would make every number right by
construction and leave the reconciler checking a template. A rewrite is handed
every finding, not only the digit corrections: a writer can drop a number it had
no source for, which a mechanical patch cannot. A draft that cites none of its
facts fails the step rather than passing the join on silence.

`scripts/execute-live.mjs` with `GATEWAY_URL` adds the step: the model writes
through the gateway, pinned, and the join checks it against the pricer's cells.
Measured 28 November 2026 on the real Treasury curve, three local models:

| Model | Result |
|---|---|
| Phi-3-mini (3.8B) | First draft wrote the loss as **$3,966,289.37**, ten times the cell's -$396,628.94; the join failed it, handed back the correction, and the rewrite passed: every number traced to its cell on the second attempt. |
| Qwen2.5-1.5B | Cited the P&L correctly (as "a loss of -396,628.94"), and wrote the question's "50bp" uncited in every draft; failed after three. |
| SmolLM2-1.7B | Cited nothing; the step failed and the join asked for no rewrite. |

Re-measured 1 December 2026, after the prompt's example was changed to name the
run's own fact ids (below), on the curve for 30 November: Phi-3-mini wrote the loss
right in all three drafts and the question's "50" uncited in all three, and failed;
Qwen2.5-1.5B and SmolLM2-1.7B cited nothing (Qwen also wrote the sleeve's base value
ten times too large, uncited, which the join would have caught had it cited it). The
28 November pass leaned on the old example, `50 [sleeve:shock]`, which happened to be
this run's own ids for this run's own question.

Measured 5 December 2026, models served with `--n_batch 1` (the gateway's README
says why), on the curve for 4 December. Qwen2.5-7B-Instruct's first draft was "a
loss of N [sleeve:pnl]": it copied the `N` of the prompt's example, `... N [id]
...`. The example is now the run's own first fact, number and id, so a copied
example is a citation that holds, and with it Qwen2.5-7B cited the P&L right in
all three drafts — "a loss of -394699.3357689455 [sleeve:pnl]", the minus and the
words both, which the reconciler reads as the loss it is — and restated the
question's "50bp" uncited in all three, and failed. That restatement is now every
model's failure, so the rewrite request names the candidate when an uncited number
is the value of exactly one fact given: "if it is [sleeve:shock] (the parallel
shock applied), cite it, otherwise leave it out". It is a hint, not a citation;
the rewrite still has to write it. Qwen2.5-7B rewrote the same sentence twice.
Phi-3-mini's rewrites added the shock with its id, and then the base value with
its, all three right, and kept the opening "50bp" uncited; it failed too.

The first run found a fault in the checker, not the models: every draft that
wrote "a loss of $396,628.94" failed as a transcription error, because the
reconciler compared +396,628.94 with the cell's -396,628.94, and Phi-3 would
not write the minus however it was asked. Taking the magnitude would let a gain
written as a loss through, so `proseValue` reads the sign the words give it —
"loss of", "down", "fell by" and their kin before a positive number make it
negative — and `redteam.ts` holds both sides: `loss_in_words` must pass and
`gain_as_loss` must be caught. The same run found `-$396,629` read as
+396,629, the minus before a currency symbol lost; `findNumerals` now takes the
symbol into the numeral.

## Reading a document

`documentAgent` (`src/reader.ts`) has a model read named values out of a
document, each with the words it came from, and believes none of it on the
model's say-so: the quote has to be in the document (exactly, or with whitespace
and typographic quotes re-typed and its first letter in either case, nothing
looser) and the value has to be among
the numerals inside the quote, signed as the document signs it. Each value that
passes goes on the board with `document` provenance — the document, the page,
the character span of the quote — which the join's `checkDocument` re-reads. A
quote that is not there, a number that is not in its quote, or a value the model
says is absent fails the step, naming which; what it could read stays.

`scripts/read-live.mjs` runs it on a real document: the US Treasury's release
"Treasury International Capital Data for September" (18 November 2026), fetched
from home.treasury.gov, read by a local model through the gateway, pinned, and
then answered by `modelScribe` with the release as the join's document.
Independently of the model, the release states its own arithmetic — private
inflows less official outflows are the total, private plus official long-term
purchases are the long-term total — and the figures read are held to it.
Measured 1 December 2026:

| Model | Six figures | The headline three, then the answer |
|---|---|---|
| Phi-3-mini | 3 read, each from its own words; said the three long-term figures were not in the release, which they are; step failed | all 3 read, the arithmetic holds; the answer cited both figures it was given and the join re-read both spans: passed on the first attempt |
| Qwen2.5-1.5B | 5 read, the long-term arithmetic holds; wrote -6.0 for "outflows were $6.0 billion", refused | 2 read, the same -6.0 refused; no answer |
| Qwen2.5-7B (5 December) | 5 read, the long-term arithmetic holds; the same -6.0, refused | 2 read, the same -6.0 refused; no answer |

Qwen2.5-7B's first reading was refused 4 of 6, and one refusal was the reader's:
it quoted "Net purchases by foreign official institutions were $38.4 billion"
where the release says "...and net purchases by...". A quotation may capitalize
the sentence it opens, so the first letter now matches in either case, and only
the first: the span asserted is the document's own text either way.

Two faults found on the way, in this code, not the models. A join "passed" on a
run whose read had failed and whose Scribe was skipped, because an empty
narrative claims nothing and reconciles cleanly; a join now asks its spec whether
there is an answer to check (`JoinSpec.ready`) and, when there is not, is not
attempted and does not pass. And the Scribe's example citation was a fixed
`[sleeve:pnl]`, which Phi-3 copied onto the release's figures as `[total:pnl]`;
the example now names the run's own ids.

## A model's plan, bound to the agents and run

`bindPlan` (`src/bind.ts`) matches each step of a plan to the one capability
that serves its kind, role and task class. A capability is an agent the canvas
has already configured — the data plane read of the keys in scope, the sleeve
repricer, the document reader, the Scribe — because a model writing a plan
cannot know which keys to read or which book to price. A step nothing serves is
named and the plan does not run; a step two capabilities serve is refused, not
guessed. Nothing about a step is rewritten to fit. The Scribe answers from what
its own dependencies asserted (`factIds: 'from-dependencies'`), since a model's
plan names its own step ids.

`scripts/execute-live.mjs` with `PLANNER_MODEL` has a local model plan the bond
question through the gateway, pinned; the plan is read, shown with its approval
reason, approved by the operator running the script (the approval says so),
bound, and run on the real agents. Measured 1 December 2026:

| Planner | Plan | Run |
|---|---|---|
| Qwen2.5-1.5B | retrieval by retriever, then compute by quant; both bound | ran in 2 waves, 28ms, on the real curve; the plan had no Scribe step, so no answer |
| Phi-3-mini | retrieval, compute, then reasoning by the Scribe (`synthesis.final`); all three bound | ran end to end; the answer cited the shocked value and the P&L correctly and restated the question's "50" uncited, so the join failed after three drafts |
| SmolLM2-1.7B | not JSON | — |
| Qwen2.5-7B (5 December) | one step, compute by quant; bound | failed at once: "needs UST.par.3M, which none of its (no) dependencies retrieved" |

The 7B's plan bound and was approved, and could not run: binding matched what a
step is, not whether its dependencies supplied what the agent bound to it reads.
Now a capability declares what it `reads` from the steps it depends on (keys, or
`'any'` for the Scribe) and what it `provides`, and `bindPlan` refuses a step
whose dependencies do not supply its reads, naming what is missing and which
capability would supply it — before the plan is shown, so a plan that cannot run
is not put to anyone to approve. `describeRoster` tells the planner the same: "it
must depend on a step run by the data plane read".

With that line in the roster, measured 5 December (one pinned run each, at
`--n_batch 1`, against the same run with the old roster text):

| Planner | Old roster text | With "must depend on" |
|---|---|---|
| Qwen2.5-7B | one compute step; bound under the old binder, failed when run | retrieval, compute, Scribe; all bound and ran; the answer cited the P&L right ("a loss of 394699.34", the sign in the words) and restated "50bp" uncited, so the join failed |
| Phi-3-mini | retrieval, compute, Scribe; all bound | not JSON: a key came out as `"nantyClass"`, and `readPlan` refused it |

The line helped the one and cost the other its JSON, on one sample each, so it is
kept for what it does for the 7B and recorded for what it did to Phi-3. Binding
refuses a plan without its inputs either way.

Asked to plan against the whole vocabulary, as `plan-live.mjs` asks, no plan
bound: Phi-3 gave retrieval steps a model task class (`ink.semantic`), asked
for code generation where a compute step was needed, and handed compute to the
Scribe. The live script's planner is now told the roster (`describeRoster`),
each capability with the kind, role and task class a step needs to bind to it;
binding is no looser for it. Two more of the reader's refusals turned out to be
the reader's, not the models': Phi-3 wrote `"taskClass": null`, and then `""`,
on steps that call no model, which is JSON for an empty field and now reads as
absent; Qwen's `"none"` is a word, and is still refused. The template that
showed `taskClass` on every step was what invited all three, and the live
script's template now shows it only on reasoning steps.

Pinning, and why Phi-3's first planning answer of 1 December differed from the
next three: llama.cpp's server evaluates only the part of a prompt it did not
evaluate last time, so a repeat is split into different batches from a first
asking, and batched arithmetic differs across splits. Measured 5 December: at the
default batch size a fresh server gave one plan and every back-to-back repeat
another, the derailed plan of 1 December; served with `--n_batch 1` the same
request gave one answer five times, an unrelated request between. The gateway's
README has the cost.

## What is not here

- No measure of whether a plan is good. `readPlan` checks that a plan can
  run and approval puts a person in front of it; nothing scores a plan against
  the question, which is why no model's plan runs unshown.
- The runtime makes no model calls of its own. The retriever, the pricers and
  the Scribe are real when the caller hands them a source, the WASM module and a
  model; extraction steps and the Critic's prose are still callbacks.
- The reader matches a quote, not a meaning. A value read from the right number
  in the wrong sentence — the official *inflow* where the outflow was asked
  for, were the release to state both — passes; telling those apart is the
  Critic's job, not the reader's.
- No model passes the Scribe's contract reliably. One of four local models
  passed it once, on its rewrite, leaning on an example that happened to be the
  run's own. A frontier model is untested here (no vendor key), and the uncited
  restatement of the question's own numbers is every model's failure. Whether a
  number the analyst typed needs a source when the answer repeats it is a
  decision about the contract, not made here: the question is not a fact on the
  board, so it cannot be cited.
- `bindPlan` checks inputs only as far as a capability declares them. A
  capability that omits `reads` binds whatever its dependencies are, and one that
  declares `provides` wrongly misleads it; `canvas-integration` holds the real
  retriever and repricer to what they declare, nothing holds a caller's roster.
- No real positions and no live equity prices. The live run reprices a
  synthetic sleeve on the real Treasury curve; the options pricer is checked on
  illustrative inputs, since no equity price source is reachable from here
  without a decision this repo has not been given (EDGAR's contact, a FRED key,
  a price vendor).
- `parInstruments` reads a par yield of a year or less as a deposit and a
  longer one as a semiannual par swap. That reprices its inputs exactly and is
  not the Treasury's own convention for bills or for coupon dates. What
  is measured is the runtime, the reconciliation, the deterministic critiques
  and the plan reader.
- No retrieval index. `disconfirming` takes a `Retrieve` function, and
  `assembleContext` takes evidence already ranked by one.
- No tokenizer. `approximateTokens` is four characters to a token, which
  under-counts code and over-counts long prose; `countTokens` takes a real one.
  The budget's guarantees are exact in whatever unit it is handed.
- `assembleContext` does not decide what a node's latest value is. A
  `PicassoNode` does not carry one — `NodeRuntimeState` holds a status, a cache
  key and a cost — so the value is a caller-supplied function rather than a
  field invented here for two places to disagree about.
- The blackboard runs in one process. The PRD's `agent-runtime` is a Python
  service with concurrent sessions; the scheduling semantics here are the
  contract it would implement, not the service.
