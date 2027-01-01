"""Typed application configuration (12-factor: env-driven)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __version__ as VERSION


class McpServer(BaseModel):
    """One external MCP server the agent may use (Streamable HTTP)."""

    # Tools appear to the model as <name>__<tool>; `mcp:<name>` is the scope for them.
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    url: str = Field(pattern=r"^https?://")
    # Sent with every request, e.g. {"Authorization": "Bearer ..."}.
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=30.0, gt=0, le=300)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GEOGLOBE_", env_file=".env", extra="ignore")

    # "production" turns misconfigurations that are merely risky in dev into startup
    # errors (see _check_production). Every field below maps to GEOGLOBE_<NAME>.
    environment: Literal["development", "production"] = "development"

    # When unset, the app runs against the in-memory repository (dev/tests, no DB needed).
    # In production this is the API's own least-privilege login, e.g.
    # postgresql+psycopg://geoglobe_api:<password>@db:5432/geoglobe
    database_url: str | None = None
    # The database owner's URL, used only by migrate / seed / rag.ingest. When set,
    # migrate also creates or updates the role in GEOGLOBE_DATABASE_URL as a read-only,
    # non-superuser login, so the API never runs user SQL with owner rights.
    admin_database_url: str | None = None

    # Guardrails for query endpoints (enforced regardless of repository).
    max_rows: int = 5000
    statement_timeout_ms: int = 5000

    # LLM agent (Step 7). API key resolved by the Anthropic SDK if unset here.
    anthropic_api_key: str | None = None
    # The planner handles the first turn of each question; the fast model runs the tool
    # loop after it. Claude Opus 5.6 needs 30-day data retention: under zero data
    # retention use claude-opus-5-5. The fast model can't read the planner's thinking,
    # so set both to the same model to keep the plan's reasoning across turns.
    agent_planner_model: str = "claude-opus-5-6"
    agent_fast_model: str = "claude-sonnet-5-6"
    agent_max_turns: int = 12
    # Thinking depth (thinking is always on for the current models). Their API default
    # is "medium"; raise for harder questions, lower for cheaper/faster turns.
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # Room for thinking + the reply in each turn (thinking counts toward the limit).
    agent_max_tokens: int = 16000
    # Server-side refusal fallbacks: a turn declined by a safety classifier is retried on
    # a permitted fallback model within the same call. Claude API only.
    agent_refusal_fallbacks: bool = True
    # Show the model's short progress notes between tool calls in the chat (beta
    # `thinking.display: "updates"`). Claude API only, like the fallbacks.
    agent_progress_updates: bool = True
    # "demo" swaps in a deterministic, key-free LLM (smoke tests, offline demos).
    agent_llm: Literal["anthropic", "demo"] = "anthropic"
    # Agent questions each user may ask (each costs model tokens); 0 turns a limit off.
    # Counted per signed-in subject, shared across replicas through Redis when it is set.
    # With auth disabled everyone counts as one user, so these cap the whole deployment.
    agent_questions_per_minute: int = Field(default=10, ge=0)
    agent_questions_per_day: int = Field(default=500, ge=0)
    # Longest question accepted (every question is sent to the model).
    agent_max_question_chars: int = Field(default=4000, ge=1)
    # Hosts the agent's web_fetch may read (a domain also allows its subdomains), as JSON.
    # Redirects are checked against it too, and internal addresses are always refused.
    action_allowed_domains: list[str] = Field(
        default_factory=lambda: ["example.com", "wikipedia.org", "usgs.gov"]
    )
    # External MCP servers, as JSON: [{"name": "weather", "url": "https://.../mcp",
    # "headers": {"Authorization": "Bearer ..."}}]. Needs the `agent` extra.
    mcp_servers: list[McpServer] = Field(default_factory=list)

    @field_validator("mcp_servers")
    @classmethod
    def _unique_mcp_names(cls, servers: list[McpServer]) -> list[McpServer]:
        names = [s.name for s in servers]
        if len(names) != len(set(names)):
            raise ValueError("MCP server names must be unique")
        return servers

    # Auth (Step 10). Off by default for dev; enable + set a secret in production.
    auth_required: bool = False
    jwt_secret: str | None = None
    jwt_audience: str | None = None

    # OIDC sign-in (any standards-compliant provider: Keycloak, Auth0, Okta, Entra ID,
    # Google, Authentik, ...). The API verifies the provider's RS/ES/PS-signed tokens
    # against its published JWKS; the web app runs Authorization Code + PKCE as a public
    # client. Operator tokens (HS256, jwt_secret) keep working alongside.
    oidc_issuer: str | None = None
    # Expected `aud` of the token the browser sends (often the client id, or an API
    # identifier for providers such as Auth0). Required whenever oidc_issuer is set.
    oidc_audience: str | None = None
    # Public client id the web app signs in with (no secret: PKCE).
    oidc_client_id: str | None = None
    # Which token the web app sends: "access" (JWT access tokens: Keycloak, Auth0 with an
    # audience, Entra, Okta) or "id" (providers with opaque access tokens, e.g. Google).
    oidc_token: Literal["access", "id"] = "access"
    # Space-separated scopes requested at sign-in.
    oidc_scopes: str = "openid profile email"
    # App scopes every signed-in user gets. Further app scopes (scene data rag action mcp)
    # can be granted per user through the token's scope/scp/roles/groups claims.
    oidc_default_scopes: str = "scene data rag"

    # Observability (Step 10).
    trace_buffer_size: int = 200

    # Caching (Step 11). Unset → per-process in-memory TTL cache.
    redis_url: str | None = None
    query_cache_ttl_s: int = 300

    # RAG embeddings. "hashing" is dependency-free keyword matching (dev/tests);
    # "fastembed" runs a local semantic model (needs the `semantic` extra; the production
    # image bakes the model into rag_model_cache_dir).
    rag_embedder: Literal["hashing", "fastembed"] = "hashing"
    rag_embedding_model: str = "BAAI/bge-small-en-v1.5"
    rag_model_cache_dir: str | None = None

    # Migrations (Step 12). Unset → /app/migrations in the image, infra/db/init in a checkout.
    migrations_dir: str | None = None

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:4173",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:4173",
    ]

    @field_validator(
        "database_url",
        "admin_database_url",
        "anthropic_api_key",
        "jwt_secret",
        "jwt_audience",
        "oidc_issuer",
        "oidc_audience",
        "oidc_client_id",
        "redis_url",
        "migrations_dir",
        "rag_model_cache_dir",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # `GEOGLOBE_JWT_SECRET=` in an env file means "not set", not "empty secret".
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _check_production(self) -> "Settings":
        problems: list[str] = []
        if self.auth_required and not (self.jwt_secret or self.oidc_issuer):
            problems.append(
                "GEOGLOBE_AUTH_REQUIRED=true needs GEOGLOBE_JWT_SECRET or GEOGLOBE_OIDC_ISSUER"
            )
        if self.oidc_issuer:
            if not self.oidc_audience:
                # Without an audience check, any token the provider issues to any of its
                # clients would be accepted here.
                problems.append("GEOGLOBE_OIDC_ISSUER needs GEOGLOBE_OIDC_AUDIENCE")
            if not self.oidc_issuer.startswith("https://") and self.environment == "production":
                problems.append("GEOGLOBE_OIDC_ISSUER must be an https:// URL in production")
        if self.environment == "production":
            if not self.database_url:
                problems.append("GEOGLOBE_DATABASE_URL is required in production")
            if self.jwt_secret is not None and len(self.jwt_secret) < 32:
                problems.append(
                    "GEOGLOBE_JWT_SECRET must be at least 32 characters "
                    "(generate one with: openssl rand -hex 32)"
                )
        if problems:
            raise ValueError("Invalid configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


def admin_settings(settings: Settings | None = None) -> Settings:
    """Settings for the owner-level commands (migrate, seed, rag.ingest): the same, but
    connected with GEOGLOBE_ADMIN_DATABASE_URL when it is set."""
    settings = settings or get_settings()
    if settings.admin_database_url:
        return settings.model_copy(update={"database_url": settings.admin_database_url})
    return settings
