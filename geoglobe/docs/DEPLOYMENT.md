# Deploying GeoGlobe

GeoGlobe ships as three images:

| Image          | Built from            | What it is                                                                                     |
| -------------- | --------------------- | ---------------------------------------------------------------------------------------------- |
| `geoglobe/web` | `apps/web/Dockerfile` | Static app served by unprivileged nginx, which also proxies `/api` (HTTP + agent WebSocket)    |
| `geoglobe/api` | `apps/api/Dockerfile` | FastAPI Data Service + agent; also carries the SQL migrations and the migrate/seed/smoke tools |
| `geoglobe/db`  | `infra/db/Dockerfile` | PostGIS 3.5 on Postgres 16 with pgvector 0.8                                                   |

Plus Redis (stock `redis:7-alpine`) as a shared query cache. Build the web and api images
from the **project root** (`geoglobe/` in the repository); the db image builds from
`infra/db`. All commands in this guide run from `geoglobe/`.

```
browser ──► web (nginx :8080) ──/api──► api (:8000) ──► Postgres (PostGIS + pgvector)
              static app, SPA            │                Redis (query cache)
              fallback, gzip             └──► Anthropic API (agent)
```

Because the browser only ever talks to the web origin, no CORS setup is needed in the
default topology.

---

## 1. Single host: Docker Compose

```bash
cp .env.example .env
# Fill in at least:
#   POSTGRES_PASSWORD           openssl rand -hex 24
#   GEOGLOBE_API_DB_PASSWORD    openssl rand -hex 24  (the API's own read-only login)
#   GEOGLOBE_JWT_SECRET         openssl rand -hex 32
#   GEOGLOBE_ANTHROPIC_API_KEY  (or set GEOGLOBE_AGENT_LLM=demo to try it without one)
docker compose -f docker-compose.prod.yml up -d --build
./scripts/smoke-test.sh --no-build
```

To run the **published release images** instead of building, set
`GEOGLOBE_IMAGE_PREFIX=ghcr.io/raymondflorez/geoglobe-` and `GEOGLOBE_VERSION` in
`.env`, then `docker compose -f docker-compose.prod.yml pull` and `up -d --no-build`.

Startup order is enforced by health checks: `db` → `migrate` (applies migrations, then
loads the demo dataset unless `GEOGLOBE_SEED_DEMO_DATA=false`) → `api` → `web`. Only `web`
publishes a port (`WEB_PORT`, default 8080). Put a TLS-terminating reverse proxy or load
balancer in front of it for anything public.

### Signing in

Auth is **on** by default (`GEOGLOBE_AUTH_REQUIRED=true`). There are two ways in, and
both can be enabled at once.

**Your identity provider (OIDC)**: the normal way for people. Any standards-compliant
provider works: Keycloak, Auth0, Okta, Microsoft Entra ID, Google, Authentik, Zitadel.

1. Register a **single-page application / public client** (no client secret) with the
   Authorization Code flow and PKCE. Set the redirect URI and post-logout redirect URI
   to the app's URL, e.g. `https://globe.example.com/`. Allow that origin for CORS if
   your provider asks (the browser calls the token endpoint).
2. Set:

   ```bash
   GEOGLOBE_OIDC_ISSUER=https://idp.example.com/realms/main   # discovery lives under it
   GEOGLOBE_OIDC_CLIENT_ID=geoglobe-web
   GEOGLOBE_OIDC_AUDIENCE=geoglobe-web    # the `aud` of the token the browser sends
   ```

3. Restart the API. The web app reads these from `/api/auth/config` at runtime and shows
   a **Sign in** button, so the web image needs no rebuild.

| Provider | `GEOGLOBE_OIDC_AUDIENCE`                         | Notes                                                                       |
| -------- | ------------------------------------------------ | --------------------------------------------------------------------------- |
| Keycloak | client id (add an audience mapper) or `account`  | Realm roles appear in `realm_access.roles`                                  |
| Auth0    | your API identifier, e.g. `https://geoglobe/api` | The app passes it as `audience` so Auth0 issues a JWT access token          |
| Entra ID | `api://<app-id>`                                 | Expose an API scope and add it to `GEOGLOBE_OIDC_SCOPES`                    |
| Okta     | `api://default` (default authorization server)   |                                                                             |
| Google   | client id                                        | Access tokens are opaque: set `GEOGLOBE_OIDC_TOKEN=id` (sends the ID token) |

The API verifies each token's signature against the provider's published keys (JWKS,
cached, refetched on key rotation), plus issuer, audience and expiry. Only asymmetric
algorithms are accepted. Every signed-in user gets `GEOGLOBE_OIDC_DEFAULT_SCOPES`
(`scene data rag`). To grant more per user, give them a scope, role or group named
`action` / `mcp`, or the safer namespaced `geoglobe:action` / `geoglobe:mcp`
(`mcp:<server>` grants a single MCP server). The API
reads `scope`, `scp`, `roles`, `groups` and Keycloak's `realm_access.roles`. If the
provider is unreachable, requests get 503, not 401, so users aren't bounced to sign-in.

Tokens are kept in the tab's `sessionStorage`. There are no refresh tokens in the
browser: when the access token expires, the user clicks Sign in again, which is
usually instant because the provider session is still live. Sign out also ends the
provider session where the provider supports RP-initiated logout.

**Operator links**: for service accounts, demos and break-glass access. Needs
`GEOGLOBE_JWT_SECRET`. The operator issues a signed, expiring token and shares the link
the command prints:

```bash
docker compose -f docker-compose.prod.yml exec api \
  python -m geoglobe_api.issue_token --sub alice --scopes scene,data,rag --days 7 \
  --url https://globe.example.com
```

Opening the link stores the token in the tab's `sessionStorage` and removes it from the
address bar. The token travels in the URL fragment, so it never reaches servers or logs.
The scopes are `scene`, `data`, `rag`, `action` (web fetch/geocode), `mcp` (every
MCP server; `mcp:<server>` for one) and `traces` (read every user's agent traces, for
operators). Leave out `action`, `mcp` and `traces` unless the user needs them.

The agent WebSocket receives the token in its first message, never in the URL, so
tokens stay out of nginx and API access logs.

Try the whole OIDC flow locally with the bundled test provider (it signs everyone in;
never expose it):

```bash
cd apps/api && python tests/fake_idp.py --port 9400 &
GEOGLOBE_AUTH_REQUIRED=true GEOGLOBE_OIDC_ISSUER=http://127.0.0.1:9400 \
  GEOGLOBE_OIDC_AUDIENCE=geoglobe-api GEOGLOBE_OIDC_CLIENT_ID=geoglobe-web \
  GEOGLOBE_AGENT_LLM=demo uvicorn geoglobe_api.main:app --port 8000
```

Turning auth off exposes the query endpoints and the agent to anyone who can reach the
port, and the agent spends your Anthropic credits. Only do it on a private network.

### Upgrading

```bash
git pull
docker compose -f docker-compose.prod.yml up -d --build   # migrate runs before the new api starts
./scripts/smoke-test.sh --no-build
```

With release images: bump `GEOGLOBE_VERSION` in `.env`, then `pull` and `up -d --no-build`.
Read the version's CHANGELOG entry first. v0.3.0 needs `GEOGLOBE_API_DB_PASSWORD` in
`.env` (see [Database logins](#database-logins)); Compose refuses to start without it. v0.2.0 switches production RAG to semantic
embeddings, and an existing corpus needs a one-off `python -m geoglobe_api.rag.ingest
--reindex` (see [Embeddings](#embeddings)).

### Releasing

Bump the version in `package.json` (all five), `apps/api/pyproject.toml`,
`apps/api/geoglobe_api/__init__.py`, `.env.example`, the image defaults in
`docker-compose.prod.yml` and `infra/k8s/kustomization.yaml`.
Give `CHANGELOG.md` a `## v<version>` section, merge to `main`, then push a tag
`geoglobe-v<version>`, or create it as a release in the GitHub UI on `main`. The
**GeoGlobe release** workflow checks that the tag matches the version, builds the three
images, runs the production smoke test against them, pushes them to
`ghcr.io/<owner>/geoglobe-{web,api,db}` (version and `latest`) and creates the GitHub
release from the CHANGELOG section. New GHCR packages start private. Make them public in
the package settings, or give your cluster a pull secret.

### Scaling the API

```bash
docker compose -f docker-compose.prod.yml up -d --no-build --scale api=3
docker compose -f docker-compose.prod.yml restart web
```

nginx resolves `api` once at startup, so restart `web` after changing the replica count,
or new replicas won't get traffic. The query cache and agent traces live in Redis, so
every replica sees the same ones. On Kubernetes, scale the `geoglobe-api` Deployment;
no restart is needed, because the web pods proxy through a Service address.

---

## 2. Kubernetes

`infra/k8s` is a kustomize base: namespace, PostGIS StatefulSet, Redis, API (2 replicas),
web (2 replicas), a demo-data seed Job and an ingress (ingress-nginx + cert-manager).

```bash
# 1. Images: the base uses the published release images (ghcr.io/raymondflorez/geoglobe-*).
#    For your own builds, push them and repoint the `images:` block:
#      docker build -f apps/api/Dockerfile -t <registry>/geoglobe-api:<tag> .   (and web, db)
#      kustomize edit set image geoglobe/api=<registry>/geoglobe-api:<tag> ...
cd infra/k8s

# 3. Secrets (gitignored), host, then apply
cp secrets.env.example secrets.env && $EDITOR secrets.env
cp db-admin.env.example db-admin.env && $EDITOR db-admin.env   # owner URL, migrations only
$EDITOR ingress.yaml          # replace globe.example.com and the cert-manager issuer
kubectl apply -k .

# 4. Verify, then issue a sign-in link
kubectl -n geoglobe rollout status deploy/geoglobe-api
kubectl -n geoglobe exec deploy/geoglobe-api -- python -m geoglobe_api.smoke --base-url http://geoglobe-web/api
kubectl -n geoglobe exec deploy/geoglobe-api -- python -m geoglobe_api.issue_token --sub alice --url https://globe.example.com
```

How the pieces behave:

- **Migrations** run in an init container in every API pod. The runner takes a Postgres
  advisory lock, so replicas serialize: the first applies and the rest find nothing to do.
  A failed migration blocks the rollout. Old pods keep serving because of
  `maxUnavailable: 0`.
- **Probes.** Liveness hits `/health`, which never touches dependencies, so a database blip
  doesn't restart pods. Readiness hits `/ready`, which queries the repository, so traffic
  drains from pods that can't serve.
- **Hardening.** Pods run as non-root with all capabilities dropped, a read-only root
  filesystem (API) and the RuntimeDefault seccomp profile. A PodDisruptionBudget keeps at
  least one API pod up during node drains.
- **Secrets** come from kustomize's `secretGenerator`. For real clusters, prefer External
  Secrets Operator, Sealed Secrets or your cloud's secret manager.
- **Database.** The bundled StatefulSet is a single instance, fine for starting out. For
  production, use managed Postgres with the `postgis` and `vector` extensions, delete
  `postgres.yaml` from the kustomization, and point `GEOGLOBE_ADMIN_DATABASE_URL`
  (owner) and `GEOGLOBE_DATABASE_URL` (the API's login) at it.

### Frontend on a CDN

To serve the app from a CDN or static host instead of the web pod:

1. Build with the API's public URL: `VITE_API_URL=https://api.example.com pnpm --filter @geoglobe/web build`.
2. Upload `apps/web/dist/`. Cache `assets/*` forever (the filenames are content-hashed)
   and make `index.html` revalidate (`Cache-Control: no-cache`).
3. Expose the API, including WebSocket upgrades on `/ws/agent`, at that URL. Set
   `GEOGLOBE_CORS_ORIGINS='["https://globe.example.com"]'`.

---

## 3. Configuration reference

All API settings are `GEOGLOBE_*` environment variables, parsed and validated by the
typed `Settings` class in `apps/api/geoglobe_api/config.py`. `.env.example` documents each
one. A blank value counts as unset.

With `GEOGLOBE_ENVIRONMENT=production`, the API **refuses to start** if:

- `GEOGLOBE_DATABASE_URL` is missing, or
- `GEOGLOBE_JWT_SECRET` is set but shorter than 32 characters, or
- `GEOGLOBE_OIDC_ISSUER` is not an `https://` URL.

`GEOGLOBE_AUTH_REQUIRED=true` with neither a JWT secret nor an OIDC issuer also fails, in
any environment, as does an OIDC issuer without an audience.

| Variable                                              | Default                | Notes                                                               |
| ----------------------------------------------------- | ---------------------- | ------------------------------------------------------------------- |
| `GEOGLOBE_ENVIRONMENT`                                | `development`          | `production` enables the startup checks above                       |
| `GEOGLOBE_DATABASE_URL`                               | unset (in-memory)      | The API's read-only login, `postgresql+psycopg://user:pass@host/db` |
| `GEOGLOBE_ADMIN_DATABASE_URL`                         | unset                  | Owner URL for migrate/seed/ingest; migrate creates the API login    |
| `GEOGLOBE_REDIS_URL`                                  | unset (per-process)    | Shared cache across replicas                                        |
| `GEOGLOBE_QUERY_CACHE_TTL_S`                          | `300`                  | `/query/geo` result TTL                                             |
| `GEOGLOBE_AUTH_REQUIRED`                              | `false`                | `.env.example` and k8s set `true`                                   |
| `GEOGLOBE_JWT_SECRET` / `GEOGLOBE_JWT_AUDIENCE`       | unset                  | Operator tokens: HS256 secret / expected `aud`                      |
| `GEOGLOBE_OIDC_ISSUER`                                | unset                  | Identity provider; needs `..._AUDIENCE`; https in production        |
| `GEOGLOBE_OIDC_AUDIENCE` / `..._CLIENT_ID`            | unset                  | Expected `aud` / public client id for the web app's sign-in         |
| `GEOGLOBE_OIDC_TOKEN`                                 | `access`               | `id` for providers with opaque access tokens (Google)               |
| `GEOGLOBE_OIDC_SCOPES`                                | `openid profile email` | Requested at sign-in                                                |
| `GEOGLOBE_OIDC_DEFAULT_SCOPES`                        | `scene data rag`       | App scopes for every signed-in user                                 |
| `GEOGLOBE_AGENT_LLM`                                  | `anthropic`            | `demo` = deterministic, key-free (tests/demos)                      |
| `GEOGLOBE_ANTHROPIC_API_KEY`                          | unset                  | Falls back to the SDK's own env lookup                              |
| `GEOGLOBE_AGENT_PLANNER_MODEL` / `..._FAST_MODEL`     | Opus 5.6 / Sonnet 5.6  | Opus 5.6 needs 30-day data retention (ZDR: `claude-opus-5-5`)       |
| `GEOGLOBE_AGENT_MAX_TURNS`                            | `12`                   | Agent loop cap                                                      |
| `GEOGLOBE_AGENT_EFFORT`                               | `medium`               | Thinking depth: `low` … `max`                                       |
| `GEOGLOBE_AGENT_MAX_TOKENS`                           | `16000`                | Per turn, thinking included                                         |
| `GEOGLOBE_AGENT_REFUSAL_FALLBACKS`                    | `true`                 | Retry classifier-declined turns on a fallback model                 |
| `GEOGLOBE_AGENT_PROGRESS_UPDATES`                     | `true`                 | Show the agent's notes between tool calls (beta; Claude API)        |
| `GEOGLOBE_MCP_SERVERS`                                | `[]`                   | External MCP servers (JSON); see "MCP servers" below                |
| `GEOGLOBE_ACTION_ALLOWED_DOMAINS`                     | example/wikipedia/usgs | Hosts `web_fetch` may read (JSON list; subdomains included)         |
| `GEOGLOBE_AGENT_QUESTIONS_PER_MINUTE` / `..._PER_DAY` | `10` / `500`           | Per signed-in user (0 = off); shared via Redis when set             |
| `GEOGLOBE_AGENT_MAX_QUESTION_CHARS`                   | `4000`                 | Longest agent question accepted                                     |
| `GEOGLOBE_MAX_ROWS` / `GEOGLOBE_STATEMENT_TIMEOUT_MS` | `5000` / `5000`        | Query guardrails                                                    |
| `GEOGLOBE_TRACE_BUFFER_SIZE`                          | `200`                  | Recent agent traces kept (`/traces`); shared via Redis when set     |
| `GEOGLOBE_RAG_EMBEDDER`                               | `hashing`              | `fastembed` = local semantic model; `.env.example`/k8s set it       |
| `GEOGLOBE_RAG_EMBEDDING_MODEL`                        | bge-small-en-v1.5      | fastembed model; the image bakes the same one in                    |
| `GEOGLOBE_RAG_MODEL_CACHE_DIR`                        | unset                  | `/app/models` in the image (read-only, baked at build time)         |
| `GEOGLOBE_CORS_ORIGINS`                               | localhost dev ports    | JSON list; only needed for cross-origin frontends                   |
| `GEOGLOBE_MIGRATIONS_DIR`                             | auto                   | `/app/migrations` in the image, `infra/db/init` in a checkout       |
| `WEB_CONCURRENCY`                                     | `1`                    | Uvicorn workers per container (scale replicas instead)              |
| `API_UPSTREAM` (web image)                            | `http://api:8000`      | Where nginx proxies `/api`                                          |

---

## 4. Smoke test

`python -m geoglobe_api.smoke` checks `/ready`, `/health`, the catalog, a geo query and
RAG search, then runs one natural-language query over the agent WebSocket. It asserts
that the agent streams at least one scene patch and finishes. It mints its own short-lived
token when `GEOGLOBE_JWT_SECRET` is set, and `--allow-no-llm` tolerates a missing
Anthropic key. `scripts/smoke-test.sh` wraps it for the compose stack and runs it
**through nginx**, so the proxy and the WebSocket upgrade are exercised too. CI runs this
on every push with the demo LLM (`deploy-smoke` job).

## 5. Your own documents (RAG corpus)

With a database configured, retrieval runs on pgvector (`rag_chunks`, HNSW index), so
the corpus persists and every API replica shares it. Seeding loads the bundled demo
documents. To add your own, write a JSON array of geo-tagged documents:

```json
[
  {
    "id": "tohoku-2011",
    "title": "2011 Tōhoku earthquake",
    "longitude": 142.37,
    "latitude": 38.32,
    "text": "Paragraphs of text…"
  }
]
```

Then load it:

```bash
docker compose -f docker-compose.prod.yml cp my-docs.json api:/tmp/my-docs.json
docker compose -f docker-compose.prod.yml exec api python -m geoglobe_api.rag.ingest /tmp/my-docs.json
```

On Kubernetes, use `kubectl cp` to the API pod's `/tmp` (the only writable path), then
the same `kubectl exec`.

- `id` is the document's stable key. Re-ingesting an id replaces all of that document's
  chunks, including when it gets shorter.
- Each document needs a location, because results are pinned to the globe and can be
  limited to the current view.
- The file is validated before anything is written: coordinates must be in range and
  ids unique.
- Long texts are split by paragraph, then by length.

Without a database (dev), RAG uses an in-memory index of the bundled documents.

### Embeddings

Production uses a real semantic model, BAAI/bge-small-en-v1.5 (384 dimensions), run
locally on ONNX by `fastembed`. You don't need an API key and there's no per-query
cost. The API image downloads the model **at build time** into `/app/models` and runs
with `HF_HUB_OFFLINE=1`, so nothing is downloaded at runtime and the read-only root
filesystem is fine. Questions match by meaning, not shared words: "where do the
continents pull apart under the ocean" finds the Mid-Atlantic Ridge.

- Build arguments: `RAG_EMBEDDING_MODEL` picks another fastembed model.
  `BAKE_EMBEDDING_MODEL=false` gives a smaller image; then set
  `GEOGLOBE_RAG_EMBEDDER=hashing` (keyword matching, the dev and test default).
- The database records which embedder built the corpus (`rag_meta`). An empty corpus
  adapts to the configured embedder automatically, including the column dimension.
- **Switching embedders on an existing corpus is explicit.** Until you re-embed, the
  API keeps serving maps and queries but answers RAG with 503 (the agent sees a tool
  error that names the fix). Re-embed in place, from text already stored:

  ```bash
  docker compose -f docker-compose.prod.yml exec api python -m geoglobe_api.rag.ingest --reindex
  ```

  It takes a lock and swaps the column type, rows and HNSW index in one transaction.
  Restart the API afterwards so every replica re-checks the corpus.

### MCP servers

The agent can use tools from external MCP servers over Streamable HTTP. List them in
`GEOGLOBE_MCP_SERVERS` as JSON (keep it in `.env` or a k8s Secret if headers carry
credentials):

```bash
GEOGLOBE_MCP_SERVERS='[{"name": "weather", "url": "https://weather.example.com/mcp",
  "headers": {"Authorization": "Bearer <token>"}, "timeout_s": 30}]'
```

- `name` (lowercase letters, digits, `-`) prefixes the server's tools for the model,
  e.g. `weather__forecast`, and names the scope: `mcp:weather` grants this server,
  `mcp` grants all of them. Users only see tools their scopes allow.
- The API image includes the MCP client (`agent` extra).
- If a server is down, its tools are left out of new chats; the API retries after 30 s.
  Tool lists are cached for 5 minutes, so restart the API to pick up a changed list
  immediately.
- Tool descriptions go into the model's prompt and results into its context (capped
  at 20,000 characters). Only connect servers you trust as much as the agent itself,
  and allow the API to reach their hosts in your network policy.

### Database logins

The API runs user-written SQL (`POST /query/sql`), and a query filter can't make that
safe on its own: a superuser can read server files and password hashes with an innocent
looking `SELECT`. So the API connects with its own login, and only the migration steps
use the owner:

- `GEOGLOBE_ADMIN_DATABASE_URL`: the owner (in Compose, `POSTGRES_USER`). Used by
  `migrate`, `seed` and `rag.ingest`.
- `GEOGLOBE_DATABASE_URL`: the API's login (Compose: `geoglobe_api` with
  `GEOGLOBE_API_DB_PASSWORD`). `migrate` creates or updates it: it can log in, is not a
  superuser, can only `SELECT` (through `geoglobe_ro`) and defaults to read-only
  transactions with the statement timeout.

If the API still connects as a superuser (one URL for everything), raw SQL answers 503
with the fix; maps, tiles, RAG and the agent keep working. On managed Postgres, where the
owner isn't a superuser, the same split still keeps the API from writing.

## 6. Operations notes and known limits

- **Database migrations:** see [runbooks/database-migrations.md](runbooks/database-migrations.md).
- **Backups:** the compose volume `geoglobe_db-data` and the StatefulSet PVC hold all
  durable state, including the RAG corpus. Use `pg_dump` or your provider's snapshots.
  Redis is a cache only and needs no backup.
- **Embeddings** are local and English-tuned (bge-small). For other languages, build
  with a multilingual fastembed model and run `--reindex`.
- **Traces** (`/traces`) hold each question and its tool inputs, so users see only
  their own; a token with the `traces` scope sees everyone's. They go to a Redis list
  shared by all replicas whenever
  `GEOGLOBE_REDIS_URL` is set (Compose and the k8s base both set it). The list keeps
  the last `GEOGLOBE_TRACE_BUFFER_SIZE` traces and is lost if Redis restarts. For
  long-term history, ship traces to a log or trace backend. Without Redis, each process
  keeps its own ring.
- **Sign-in** has no refresh tokens in the browser (by design: nothing long-lived in
  JavaScript). Sessions last as long as the provider's access-token lifetime.
