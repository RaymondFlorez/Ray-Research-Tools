# services/dataplane

PRD 2.3's `stream-ingest` and `data-access`, in Go: vendor-independent ingest, a
point-in-time store on Postgres, entitlement-filtered reads, a live stream conflated to
4Hz per series, and loaders for free market data — SEC EDGAR, the US Treasury curve,
FRED/ALFRED, Stooq daily bars, and Coinbase's public ticker feed live.

```bash
cd services/dataplane
go test -race ./...                                    # 49 tests, six of them need Postgres
DATAPLANE_PG_URL=postgres://... go test ./pit/ ./audit/ # the Postgres store and audit trail too
DATAPLANE_REQUIRE_PG=1 ...                             # fail, not skip, without one (CI)

go run ./cmd/dataplane -auth-url https://picasso.example.com -users config/users.json -symbology config/symbology.json \
   [-pg postgres://... -schema pit -migrate] [-replay recording.ndjson -speed 1] [-coinbase BTC-USD,ETH-USD]

go run ./cmd/load -to http://127.0.0.1:8740 -as loader edgar -ticker NVDA \
   -concepts revenue=us-gaap:Revenues:USD:3M,assets=us-gaap:Assets:USD:I -user-agent "Your Org you@example.com"
go run ./cmd/load ... treasury -years 2024,2025
FRED_API_KEY=... go run ./cmd/load ... fred -series GDP -class public
go run ./cmd/load ... stooq -symbol nvda.us -instrument NVDA      # licensed to vendor "stooq"
```

| Package | PRD | What it does |
|---|---|---|
| `pit` | 5.8 | Point-in-time facts: in memory and on Postgres, append-only enforced by the database; `AsOfMany` answers a batch in one statement, held to each key's single read across the conformance contract |
| `access` | 2.3, 7.2 | As-of reads, with what the caller may not see reported as blocked |
| `entitle` | 7.2 | Whether one record may be shown to one user |
| `ingest` | 2.3 | Adapter interface, the canonical wire format, symbology, sequence gaps, series health, subjects, partitions |
| `conflate` | 7.3 | 4Hz per series, field by field |
| `stream` | 2.3, 7.3 | The hub: decode, sequence, health, one conflator per subscriber; replay of a recording |
| `sources` | 2.3, 5.1, 5.8 | Free sources into point-in-time facts: EDGAR company facts, Treasury par curve, ALFRED vintages, Stooq daily bars; the Coinbase live adapter; `Reconcile`, so a reload never rewrites the past |
| `cmd/load` | 2.3 | Fetches a source, reconciles against what the data plane holds, appends over `POST /v1/facts` |
| `audit` | 7.2 | The audit trail: its own Postgres schema, append-only for everyone, insert-only for the service |
| `identity` | 7.2 | Verifies picasso-auth's session tokens, held to its TypeScript verdicts by `services/auth/testdata/tokens.json` |
| `server` | 2.3 | `/v1/asof`, `POST /v1/asof/batch` (up to 5,000 keys at one knowledge time, each the single read's answer, in one SQL statement), `/v1/history`, `/v1/versions`, `POST /v1/facts` (writers only), `/v1/stream` (Server-Sent Events), `/v1/feed`, `/v1/counts` |

## One set of rules, two languages, one file

`canvas-data` holds the point-in-time, conflation and entitlement rules in TypeScript, for the
browser and for every test that came before this service. Two implementations of one rule
drift unless something holds them together, so `canvas-data/test/conformance.test.ts` writes
down what the TypeScript does on a fixed set of cases — 406 facts, 66 as-of reads, 11 histories and 10 version ranges with
restatements, intra-instant ties and valid-time bounds; 600 ticks through a conflator drained
on a timer, late ticks included; 18 entitlement decisions — into
`testdata/conformance.json`, and fails if the TypeScript stops producing it. The Go tests
read the same file. The conflator's 370 updates match drain for drain and bit for bit; both
stores, memory and Postgres, match every read.

Instants are ISO strings compared byte for byte, as the TypeScript compares them, so the
Postgres columns are `text COLLATE "C"`, not timestamps: a timestamp column orders a bare
date and that date's midnight as equal, and the TypeScript does not.

## The historical morning, on Postgres

Phase 1 exits on "global time scrub reproduces a historical morning exactly", and
`canvas-data`'s test holds that against the in-memory store. `scripts/historical-morning-remote.mjs`
holds it through this service: it loads the same morning into Postgres over `POST /v1/facts`
— Q2 revenue from the 10-Q, then two restatements from a licensed feed, then Q3 — and reads
it back with `canvas-data`'s `RemotePointInTime`, the way a scrubbed canvas reads. Scrubbed to
09:30 on 2024-08-05, Postgres returns exactly what the in-memory store returns; live, the
licensed reader gets the restatements and the unlicensed one gets Q2 *blocked*, not the
superseded 30.04; a restatement that lands afterwards leaves the morning byte-identical; and
the history shows every version, withholding the licensed ones without hiding that they
exist. A series chart draws the same line through the service as in-process and shows the
unlicensed reader Q2 as a gap where it falls; a screen on synthetic market caps reads the same
universe at the morning and today, and leaves NVDA out of the unlicensed reader's universe as
withheld rather than screening it on the older public figure. Then a backtest: `/v1/versions` hands canvas-sim's `loadHistory` every version of the
revenue and of 588 bars of synthetic prices, and the backtest run on it is exactly the one run
on the same facts in-process. The unlicensed reader is refused it, because three of the versions
are withheld, and `/v1/versions` lists them rather than leaving them out. CI runs it in the
`dataplane` job, against the job's Postgres.

## Free market data, never known before it was public

Which data: the best free sources for each kind, each with no key or a free one. SEC EDGAR's
XBRL company facts for fundamentals; the US Treasury's daily par yield curve for rates;
FRED through ALFRED for macro, with every vintage; Stooq for daily bars; Coinbase Exchange's
public websocket for live ticks. The government sources are public domain. Stooq publishes no
licence, so its bars load as licensed to vendor `stooq`. FRED carries third parties' series
under their own terms, so `load fred` will not run without a class.

**A fact is never stamped as known before it was public.** EDGAR dates a filing, ALFRED a
vintage, Treasury a curve, all without a time, and a 10-Q dated the 28th may have gone out at
16:05 that day. So a fact dated without a time is known from 05:00 UTC the next day, which is
midnight in New York in winter and 01:00 in summer. That makes it late by up to a day, never
early, and the EDGAR test checks that a canvas at 09:30 on the filing day does not see the
filing. A daily close is known at 21:00 UTC on its date, at or after 16:00 New York time in
either season.

**A filing's comparatives are not versions.** Every 10-Q repeats earlier quarters, so EDGAR
versions are read in filing order. A later filing is a new version only when the figure
changed, and then it is a restatement. A six- or nine-month year-to-date figure is not read as
a quarter, and a concept or unit the company does not report is an error, not an empty series.

**A reload never rewrites the past.** Stooq and Treasury keep no vintages. A value they
corrected since the last load would come back stamped with its original knowledge time, tie
with the version already held, win, and move every canvas scrubbed to a morning since. So
`sources.Reconcile` skips what is held. A changed value that would land in the past is stamped
with the time the reload found it, as a restatement. `cmd/load`'s test runs that loop against
a real data plane over HTTP: loaded twice, then with a correction at the source, the morning
reads 100.45 throughout and the correction is visible only after it was found. A writer who
may not see the licensed versions already held is refused, because it cannot reconcile
against them.

**Coinbase's sequence is not the ticker channel's.** The ticker carries the product's
sequence, which other channels also advance. Fed to the gap detector it would mark the series
recovering on nearly every tick, so the adapter numbers each product's ticks as they arrive.
An unmapped product is refused at startup, not once per tick.

## Rules enforced where they cannot be skipped

- **Append-only is the database's rule.** Triggers refuse `UPDATE`, `DELETE` and `TRUNCATE`
  whoever asks, and `GrantService` gives the application role `SELECT` and `INSERT` only. The
  test drops the trigger and shows the service role is still refused.
- **Every fact is classified.** The table has no default class, rejects anything outside the
  four, and refuses a licensed fact with no vendor; the Go store refuses both before the
  database sees them.
- **A value the caller may not see is blocked, not replaced.** If Q2 revenue was restated from
  a licensed feed, an unlicensed reader gets "blocked: requires a vendor-b licence" for Q2 —
  not the older public figure, which would be a superseded number shown as current.
- **Reading is not writing.** `POST /v1/facts` takes only users marked `write` in the users
  file, rejects unknown fields rather than ignoring them, and refuses an unclassified fact.
- **A read needs a knowledge time.** `/v1/asof` refuses one without it: a point-in-time API
  that defaults to now is how leakage gets in.
- **An unknown symbol is refused, not guessed**, and counted.
- **A sequence gap is reported once and marks every series on its channel recovering** until a
  snapshot clears it; a duplicate is dropped and counted.
- **A silent series is stale, with the elapsed time** (PRD 7.4, rung 3).
- **Licensed ticks never enter an unlicensed subscriber's conflator.** The subscriber gets one
  blocked notice per instrument instead.

The stream test drives a synthetic feed through a real HTTP server and asserts the cap: about
half a second of 200-a-second ticks arrives as two to four updates.

## The audit trail

PRD 7.2: "every read of position data ... writes an append-only audit record with actor,
resource, purpose, and trace ID", to "a separate store ... with no delete path for application
service accounts".

- **A read that returns positions or MNPI-risk data is recorded before it is served.**
  `/v1/asof`, its batch, `/v1/history` and `/v1/versions` each check what they are about to
  return; a batch records one row per key that returns such data. If
  any of it is position or MNPI-risk data, the request must state a purpose in
  `X-Picasso-Purpose`. The record (actor, tenant, action, key, purpose, trace id) is written
  first. Without a purpose the answer is 400; with no trail configured, or a write that fails,
  it is 503. Either way no data is sent. A read where those values come back blocked serves
  nothing, so it writes nothing.
- **A purpose is a task name**, such as `canvas.render`, of at most 64 characters. "check the
  pm's book" is refused, because free text is how a position would end up in the trail.
- **The trace id is the caller's W3C `traceparent`**, or a new one if the request has none.
  It is returned in `X-Picasso-Trace`.
- **The database holds the rest.** The trail is its own schema, `-audit-schema`, `audit` by
  default. Triggers refuse `UPDATE`, `DELETE` and `TRUNCATE` from anyone, the owner included.
  `audit.GrantService` gives the application's role `INSERT` and nothing else. The test drops
  the trigger and connects as that role. It may insert, and is refused `DELETE`, `UPDATE` and
  `SELECT`: the service cannot even read back what it wrote.
- **Retention is the database's, and the owner's alone.** The schema holds its retention
  period in a table of its own, seven years by default, and the database stamps every
  record's time, so a writer cannot backdate one into expiry. A record is deleted only inside
  `expire()`, which the delete trigger checks for, and only once it is past the period. The
  function is not granted to anyone but the owner. `-audit-expire` runs it and exits. The test
  covers each rule:
  - a backdated insert is stamped now;
  - a plain `DELETE` by the owner is refused;
  - inside the expiry setting, a record still in its period is refused;
  - the service role is refused `expire()`;
  - expiry takes exactly the records past the period;
  - shortening the period takes effect at the next run;
  - the policy row cannot be deleted.
- **Every writer creates the same trail.** The gateway carries this package. The
  collaboration server writes exports to the same table from TypeScript. The schema, as
  Postgres describes it after `Migrate`, and the purposes that pass and fail are in
  `services/audit-contract.json`. This package's test writes the schema part
  (`UPDATE_AUDIT_CONTRACT=1`) and checks it; the TypeScript test must match it.

`scripts/historical-morning-remote.mjs` checks all of this through the binary, on Postgres,
with a SYNTHETIC position:
- `pm`'s read with no purpose is a 400;
- with `canvas.render` it is served, and the trail gains exactly one row,
  `pm|read:asof|book:pm:NVDA.shares|canvas.render`;
- `analyst`, who may not see positions, gets the value blocked and adds no row.

## What is not covered

- **Two sources have been reached; three have not loaded.** The environment's network policy
  refused every source until 20 November 2026, when its hosts were allowed. That day:
  - **Treasury** loaded the 2025 par curve: 3,455 facts over 249 trading days, every tenor.
    The 6-week bill appears from 18 February 2025, when the Treasury added it, and the
    10-year reads 4.57 on 2 January 2025. Each is known at 05:00 UTC the next day.
    On 1 December 2026 the CSV endpoint the loader used answered 404 for every year:
    Treasury's page now downloads a yearly archive (`par-yield-curve-rates-<year>.csv`),
    which also carries bill rates on two bases, an extrapolation factor, and the 20- and
    30-year tenors in two columns each. The loader reads the archive, skips those other
    series by name (any other unknown column is still an error), and takes one value per
    tenor a day, refusing two columns that disagree. That day it loaded 6,647 facts for
    2025–2026, through 30 November.
  - **Coinbase** streamed BTC-USD and ETH-USD live, with no account. Over one minute, 1,250
    ticks were accepted, with no sequence gaps, duplicates or rejections. The conflated stream
    delivered 2.66 updates a second for BTC and 1.31 for ETH, each in its own 250ms window.
    The server's time ran 21–22ms behind the exchange's at p50, and 43–47ms at p95.
  - **Stooq** answers an automated request with a JavaScript proof-of-work page, not CSV
    (`sources/testdata/stooq-browser-check-2026-11-20.html`). That is a gate for browsers,
    and solving it in code would be getting round it. The loader now reports it as such.
    Stooq is not a usable free source for an automated loader.
  - **SEC EDGAR** refuses requests without a User-Agent that names a real contact, as its fair
    access policy requires. Naming one is the operator's decision, so it has not been loaded.
  - **FRED/ALFRED** needs a free API key, which the API takes in the query string, so it
    cannot be supplied by the environment's credential proxy. It has not been loaded.

  The other decoders are still tested only on hand-written samples in each source's documented
  format, labelled synthetic.
- **EDGAR knowledge times are filing dates, not acceptance times.** The submissions API has the
  acceptance time to the second, which would make a filing known up to a day sooner; it is
  not read. A fiscal fourth quarter is usually reported only inside the annual figure, so a `3M`
  series has no Q4 unless the company filed one.
- **No live equities.** Coinbase covers crypto, with no account. No live equity feed is
  built, and every one considered needs an account with its provider.
- **Stooq's adjustments were never learned.** Stooq now refuses automated downloads (above). Stooq does not document whether, or how, its bars are
  adjusted for splits and dividends, so they are not to be mixed with `canvas-data`'s
  corporate actions until that is known. A backtest on them sees each close one bar later
  than one built with `History.addSeries`, because canvas-sim's date clock reads bar D as D at
  midnight. That is conservative, and it is a difference.
- **Coinbase classification is the operator's call.** The dev symbology loads BTC-USD and
  ETH-USD as public; Coinbase's terms for its market data have not been assessed.
- **No Redpanda, ClickHouse, Iceberg or NATS.** The PRD's ingest log, tick store, lakehouse and
  fan-out bus are not here, and Docker has no daemon in this environment. Partitioning
  (`ingest.Partition`) and NATS subject matching (`ingest.Match`) are written to their
  semantics; the hub fans out in-process. Postgres stands in for the point-in-time store,
  which PRD 2.3 puts on Iceberg.
- **Identity is picasso-auth's session token** (`services/auth`), verified against its
  published key, from the `Authorization` header or the session cookie. The token says who,
  and entitlements still come from the users file. `-dev-identity` also accepts a typed name
  in `X-Picasso-User` when no token is sent. It is off unless asked for, and the binary refuses
  to start with neither it nor `-auth-url`. A logged-out session is refused within five
  seconds, the interval at which picasso-auth's revocation list is re-read. If the list cannot
  be read for thirty seconds, every token is refused (`identity` in this module). An open
  `/v1/stream` is re-checked at each health report. A logged-out session's stream ends with
  an `ended` event, giving the reason, and closes, and canvas-data's live tiles stop showing
  values. The test logs out mid-stream; without the check, the stream runs on. A stream also
  ends, with reason `expired`, once the token that opened it is past expiry and the
  thirty-second leeway; a second test opens one inside the leeway and sees it end.
- **The binary does not drop its own privileges.** It writes the trail as whatever role `-pg`
  names, and in development that is the schema's owner, which could drop the triggers.
  `audit.GrantService` makes a role insert-only, and an operator has to run it and connect as
  that role; `main` does not.
- **The retention period is a default, not the PRD's.** The PRD asks for "a distinct
  retention policy" and names no period. The schema keeps a record seven years unless its
  owner sets another (`audit.SetRetention`), and only the owner's expiry removes anything.
  `-audit-expire -audit-expire-every 24h` is that schedule: a process of its own, holding the
  owner's credentials so that no service has to, which expires at once and then at each
  interval, reports each run, and carries on after a failed one (tested on Postgres; on the
  live trail it removed nothing, every record being inside the period). Running that process
  is the operator's: nothing here deploys it.
- **The live stream is not on the trail.** `/v1/stream` checks entitlements per tick, and
  writes no record if the symbology classifies an instrument as positions. There is no export
  endpoint here to audit. canvas-guard's export bundle is built in the browser, and is not
  recorded in this store. Nothing reads the trail through an API either: reading it is a query
  the database owner runs.
- **Server-Sent Events, JSON-encoded**, not WebTransport with a binary encoding (PRD 2.3).
- **No snapshot recovery.** A gap is detected and reported; requesting a snapshot from the
  vendor to fill it is vendor-specific, and `Hub.Recovered` is the call a recovery would make.
- **One consumer.** `apps/canvas-demo/live.html` reads `/v1/stream` through the demo server's
  proxy, with canvas-data's `LiveTiles`, and `live-shots.mjs` checks it against this binary in
  Chromium. `canvas-data`'s `RemotePointInTime` reads `/v1/asof`, `/v1/history` and
  `/v1/versions`; its fact tile, series chart and screen evaluate through it, canvas-sim's
  backtest history loads through it, and the remote morning check holds each to the
  in-process answer.
- **Throughput is not measured.** The PRD's 1.5M messages a second through Redpanda is a
  cluster figure; nothing here claims it.
