# Changelog

## v0.3.0 — 2027-01-01

The agent moves to the current Claude models, streams its replies and progress notes,
sees the globe and remembers the conversation, and can use external MCP servers. Each
user gets a question quota. **Upgrading from v0.2.0:** no database changes. Under zero
data retention, set `GEOGLOBE_AGENT_PLANNER_MODEL=claude-opus-5-5` (Opus 5.6 needs
30-day retention). Source installs need the `agent` extra's new minimums
(`anthropic>=2.24`, `mcp>=2.4`). `/traces` now shows users only their own traces; give
operators the new `traces` scope. Question limits are on by default (10 a minute, 500
a day per user); raise them or set them to 0 if that's too tight. **Add
`GEOGLOBE_API_DB_PASSWORD` to `.env`** (`openssl rand -hex 24`): the API now connects
with its own read-only login, which migrate creates. On Kubernetes, the API login goes in
`secrets.env` and the owner URL in the new `db-admin.env`.

- **Agent runs on Claude Opus 5.6 (planning) and Claude Sonnet 5.6 (tool loop)**, up from
  Opus 4.8 / Sonnet 4.6. Opus 5.6 requires 30-day data retention. Under zero data
  retention, set `GEOGLOBE_AGENT_PLANNER_MODEL=claude-opus-5-5`.
- Effort is now explicit (`GEOGLOBE_AGENT_EFFORT`, default `medium`). `max_tokens` rose
  to 16,000 because thinking, always on for these models, counts toward it.
- **Refusal handling.** Server-side fallbacks (`fallbacks: "default"`) retry a turn
  declined by a safety classifier on a permitted fallback model. A turn that still ends
  in `refusal`, or is cut off at `max_tokens`, now ends the run with an explanation. Its
  tool calls are never executed; before, they could run.
- Tools run only when the model stops with `tool_use`.
- **Cost estimates include prompt-cache reads and writes** and use the model that
  actually served each turn (which a fallback can change). Traces record cache tokens.
- Requires `anthropic>=2.24` (`agent` extra).
- **Streamed replies.** The chat shows the agent's text as it is written: the socket
  sends `text_delta` events, and each turn's `text` event (the complete text) replaces
  them. Clients that ignore `text_delta` see the same transcript as before.
- **Fix: one chat query no longer stalls the API.** The agent loop ran on the server's
  event loop, so every other request on that worker (health checks, map queries, other
  chats) waited for the whole run. It now runs in a worker thread, and stops at its next
  step when the client disconnects instead of spending tokens for nobody.
- **MCP servers work.** `GEOGLOBE_MCP_SERVERS` lists external MCP servers (Streamable
  HTTP, optional headers). Their tools reach the agent as `<server>__<tool>`; an
  unreachable server only loses its own tools. Requires `mcp>=2.4` (`agent` extra).
  Before, the production MCP client was a stub.
- **Fix: MCP access with sign-in on.** MCP tools needed an `mcp:<server>` scope that no
  token could carry, so signed-in users were always refused. Now `mcp` grants every
  server and `mcp:<server>` (or `geoglobe:mcp:<server>`) grants one. Sessions are only
  offered tools their scopes allow.
- **Fix: the turn after a refusal fallback.** Fallback blocks were replayed with the
  Python field name `from_`, which the API rejects. After a mid-output fallback, the
  declined partial's thinking and tool calls are no longer replayed or run.
- **The agent sees the globe and remembers the conversation.** Each question carries a
  compact summary of the scene (layers, camera, time, selection), so "make that layer
  red" or "zoom in here" resolve to the right layer and place. Follow-up questions see
  earlier ones for as long as the chat's socket is open. **New chat** starts over, and
  very long conversations restart automatically with a notice.
- Socket protocol: `{query, scene?}` and `{type: "reset"}` in; a new `notice` event out.
  Clients that send only `{query}` keep working.
- **Progress notes between tool calls.** On Claude Opus 5.6 and Sonnet 5.6 the notes the
  agent writes between tool calls ("Found the dataset; adding it as a layer.") come
  back empty unless requested, so the chat went quiet during long tool runs. The agent
  now requests them (`thinking.display: "updates"`, beta) and the chat shows each one
  before its tool line. Turn off with `GEOGLOBE_AGENT_PROGRESS_UPDATES=false`.
- **Question limits per user.** Each agent question costs model tokens; by default a
  user may ask 10 a minute and 500 a day (`GEOGLOBE_AGENT_QUESTIONS_PER_MINUTE` /
  `..._PER_DAY`, 0 = off). Over the limit the chat says when to try again. Counts are
  shared across API replicas through Redis when it is configured.
- **Lower cost for conversations and tool loops.** Requests now also use automatic
  prompt caching, so earlier turns are read from cache instead of billed again.
- **Fix: zoomed-in views could miss most of the visible data.** The viewport query box
  ignored the screen size and the sphere's geometry, was cut off at ±180° and didn't
  widen toward the poles: at zoom 3 on a 1920×1080 screen, 70 % of what was visible fell
  outside it and was never fetched. It is now the bounding box of the visible spherical
  cap (derived from deck.gl's globe camera and checked against its projection), crosses
  the antimeridian as `west > east` (RFC 7946) and spans all longitudes when a pole is
  in view. See docs/COORDINATE_SYSTEMS.md.
- **Antimeridian-crossing boxes work end to end.** `/query/geo` and `/rag/search`
  accept `west > east` boxes (PostGIS ORs two envelopes), and impossible boxes, centres
  or radii get a 422 instead of an empty result.
- **Fix: an arc layer crashed the globe.** A layer type the schema allows (`arc`) threw
  while building and blanked the whole canvas. One layer that can't be built is now
  skipped and flagged "not drawn" in the Layer panel. Arc layers are implemented as
  great-circle paths (slerp, at most 2° segments, continuous across the antimeridian,
  lifted at the middle).
- **Fix: some data endpoints ignored sign-in.** With `GEOGLOBE_AUTH_REQUIRED=true`,
  `/layers/catalog`, `/tiles/...` and `/rag/search` still answered anyone, so your own
  ingested documents were searchable without signing in. Every data endpoint now needs
  a signed-in caller with its scope (`data`, or `rag` for search), the same scopes the
  agent's tools check; a missing scope gets 403. Vector-tile layers send the sign-in
  token to the app's own API (never to other tile servers).
- Agent questions longer than `GEOGLOBE_AGENT_MAX_QUESTION_CHARS` (4,000) are refused
  before they reach the model.
- **Fix: raw SQL ran as a database superuser.** The API connected as the database
  owner, which the Postgres image makes a superuser, and its query filter only looked
  for keywords. Any signed-in user could read server files and password hashes through
  `POST /query/sql` (e.g. `SELECT pg_read_file('/etc/passwd')`). The API now connects
  with its own login that can only `SELECT` (created by migrate from
  `GEOGLOBE_ADMIN_DATABASE_URL`). Raw SQL is refused on a superuser connection. The
  filter also blocks file, large-object, SQL-in-a-string and session functions.
- **Fix: `web_fetch` could be redirected anywhere.** Only the first URL was checked
  against the allow-list; redirects were followed to any host, so an open redirect on
  an allowed site could reach internal services such as cloud metadata. Every hop is
  now checked, at most 5 redirects are followed, only default ports are allowed, and
  hosts resolving to private, loopback or link-local addresses are refused (unless an
  outbound proxy carries the request). The allow-list is configurable:
  `GEOGLOBE_ACTION_ALLOWED_DOMAINS`.
- **Fix: users could read each other's agent traces.** `/traces` returned every trace,
  questions and tool inputs included, to any signed-in user. Traces now record who
  asked; users see their own, and the new `traces` scope (for operators, never a
  default) sees all.
- The chat transcript is announced to screen readers as it streams.
- **Fix: tool limits are per question again.** With a whole conversation on one socket,
  limits such as 20 web fetches applied to the entire chat instead of each question.
- **Fix: an open chat stops at token expiry.** The agent socket checked the token only
  when it opened, so a tab left open kept working after the token expired. Questions
  after `exp` now get a 401 and the socket closes; the browser asks to sign in again.

## v0.2.0 — 2026-12-21

Semantic search, real sign-in, and shared state across API replicas. **Upgrading from
v0.1.0:** run `python -m geoglobe_api.migrate` (Compose and k8s do it for you), then
`python -m geoglobe_api.rag.ingest --reindex` once to re-embed an existing corpus with
the semantic model. Until then RAG answers 503 with that instruction.

- **Project layout.** GeoGlobe moved into `geoglobe/` so it can share the repository with
  other tools. Run all commands from there. CI only runs when `geoglobe/` changes.
- **Release images.** Pushing a `geoglobe-v<version>` tag smoke tests the release images
  and publishes them to `ghcr.io/<owner>/geoglobe-{web,api,db}` with a GitHub release.
  The k8s base uses them by default. Compose can run them via `GEOGLOBE_IMAGE_PREFIX`.

- **RAG on pgvector in production.** With a database configured, retrieval uses the
  shared, persistent `rag_chunks` store instead of a per-process in-memory index.
  Seeding loads the demo corpus there.
- **`python -m geoglobe_api.rag.ingest`** loads your own geo-tagged documents. Files are
  validated first; re-ingesting a document id replaces it.
- **Fix: RAG returned nothing on pgvector.** Migration 002 built an ivfflat index on an
  empty table, and measured recall was 0 of 5 documents. Migration 003 replaces it with
  HNSW (5 of 5).
- **Fix: re-ingesting duplicated or kept stale chunks.** It duplicated them in memory,
  and on Postgres it kept the old text and extra chunks. Both stores now replace at the
  document level.
- **Postgres integration tests** (migrations, HNSW, ingest, search, bbox, replace) run in
  CI against the real db image.
- The smoke test warns instead of failing on an empty RAG corpus.
- **Fleet-wide agent traces.** With Redis configured, `/traces` is a shared, bounded
  Redis list, so every API replica shows every trace. Before, each process showed only
  its own. Verified with two replicas behind nginx.
- `GET /traces/{id}` now has test coverage (found and 404 cases).
- Redis integration tests (shared cache with TTL, shared bounded traces) run in CI.
- Docs: scaling the API under Compose (nginx needs a restart to see new replicas).
- **Semantic RAG.** Production embeds with a local model (BAAI/bge-small-en-v1.5 via
  fastembed, 384-d), baked into the API image at build time. No API key, no runtime
  downloads. On paraphrased questions that share no keywords with their answer, the
  right document ranks first for all 5 test questions (asserted in CI; the old hashing
  embedder is checked to do worse). Hashing stays the default for dev and tests.
- The corpus records its embedder (migration 004, `rag_meta`). A mismatch makes RAG
  answer 503 with the fix, never wrong results; `python -m geoglobe_api.rag.ingest
--reindex` re-embeds in place in one transaction.
- The API container in Compose now runs with a read-only root filesystem, as on k8s.
- **OIDC sign-in.** Works with any standards-compliant provider (Keycloak, Auth0, Okta,
  Entra ID, Google, ...). The web app runs Authorization Code + PKCE as a public client
  and reads its settings from the new public `/auth/config`, so one image fits any
  provider. The API verifies tokens against the provider's JWKS: asymmetric algorithms
  only, issuer/audience/expiry checked, keys refetched on rotation with a rate limit.
  Users get `GEOGLOBE_OIDC_DEFAULT_SCOPES`, and more through scope/role/group claims.
  An unreachable provider gives 503, not 401. Operator links keep working alongside.
- **Tokens no longer appear in access logs.** The agent WebSocket takes the token in its
  first message instead of the URL (`?token=` is still accepted from older clients).
  Auth failures on the socket now return an error event that explains them.
- Fix (web): a 401 from a request sent before sign-in finished could drop the new
  token. Layers now refetch after signing in or out.
- Tests: the API suite drives the full code + PKCE flow against a bundled test provider
  (`tests/fake_idp.py`, also usable for local demos); browser E2E covers redirect,
  state check, PKCE, token exchange, storage and sign-out.

## v0.1.0 — first release

The full 12-step build from `docs/BUILD_PROMPTS.md`.

- **Foundation:** pnpm monorepo, strict TypeScript, ESLint/Prettier, CI.
- **Scene State:** Zod schema, derived types, validated JSON Patch engine.
- **Globe:** deck.gl `GlobeView` renderer behind a swappable interface; scene-driven
  camera, layers, time and selection.
- **Layers:** adapters for GeoJSON, scatterplot, column, heatmap, arc and vector/raster
  tiles; color scales; attribute and time filters.
- **Data Service:** catalog, geo query, guarded read-only SQL, MVT tiles; PostGIS and
  in-memory repositories.
- **Interactivity:** picking, inspector, timeline scrubber.
- **Agent:** Anthropic tool loop with model routing, prompt caching and streaming over
  WebSocket; golden-trace tests.
- **RAG:** geo-tagged retrieval with hashing embeddings; in-memory and pgvector stores.
- **Tools:** MCP client with namespaced tools; action tools (web fetch, geocode);
  scoped, rate-limited gateway.
- **Hardening:** JWT auth with scopes, patch guard, output truncation, traces with
  token and cost accounting.
- **Performance and polish:** server query cache (Redis or in-memory), viewport culling,
  zoom-based decimation, status badges, legends, light and dark themes, command palette,
  mobile layout, code splitting with a CI bundle budget.
- **Packaging:** web, api and db images; production Compose; Kubernetes base; typed and
  validated production config; forward-only migration runner; token issuing; a smoke
  test that runs one NL query end to end; deployment docs and migration runbook.
