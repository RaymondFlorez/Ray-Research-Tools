"""Database roles: keep the API's own connection least-privilege.

The API runs user-written SQL (`POST /query/sql`). A keyword guard can't make that safe
on its own, so the database must: the API connects as a login that is not a superuser,
holds only SELECT (through `geoglobe_ro`) and defaults to read-only transactions.
`migrate` creates or updates that login from GEOGLOBE_DATABASE_URL when it is given the
owner's GEOGLOBE_ADMIN_DATABASE_URL. `sql_role_problem` is the runtime check that
refuses raw SQL on a connection with more rights than that.
"""

from __future__ import annotations

from typing import Any

# Memberships that read or write server files, or run programs, as the database OS user.
_SERVER_ACCESS_ROLES = ("pg_read_server_files", "pg_write_server_files", "pg_execute_server_program")


class RoleSetupError(RuntimeError):
    pass


def url_user(url: str) -> tuple[str, str | None]:
    """The username and password in a database URL."""
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if not parsed.username:
        raise RoleSetupError("GEOGLOBE_DATABASE_URL has no username")
    return parsed.username, parsed.password


def provision_runtime_role(
    admin_engine: Any, user: str, password: str, statement_timeout_ms: int
) -> str:
    """Create or update `user` as the API's login: LOGIN, not a superuser, no role or
    database creation, member of `geoglobe_ro` (SELECT only), read-only by default.
    Returns "created" or "updated". Runs as the database owner."""
    from psycopg import sql
    from sqlalchemy import text

    with admin_engine.begin() as conn:
        row = conn.execute(
            text("SELECT rolsuper FROM pg_roles WHERE rolname = :u"), {"u": user}
        ).first()
        if row is not None and row[0]:
            raise RoleSetupError(
                f"GEOGLOBE_DATABASE_URL's user '{user}' is a superuser; give the API its own "
                "login (e.g. geoglobe_api) and keep the owner in GEOGLOBE_ADMIN_DATABASE_URL"
            )
        raw = conn.connection.driver_connection
        verb = "CREATE" if row is None else "ALTER"
        statements = [
            sql.SQL(
                verb + " ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS INHERIT PASSWORD {}"
            ).format(sql.Identifier(user), sql.Literal(password)),
            sql.SQL("GRANT geoglobe_ro TO {}").format(sql.Identifier(user)),
            sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(
                sql.Identifier(user)
            ),
            sql.SQL("ALTER ROLE {} SET statement_timeout = {}").format(
                sql.Identifier(user), sql.Literal(int(statement_timeout_ms))
            ),
        ]
        for statement in statements:
            conn.exec_driver_sql(statement.as_string(raw))
    return "created" if row is None else "updated"


def sql_role_problem(conn: Any) -> str | None:
    """Why this connection must not run user SQL, or None if it may: superusers and
    members of the server-file roles can read files and more, whatever the query guard
    allows."""
    from sqlalchemy import text

    checks = " OR ".join(f"pg_has_role(current_user, '{r}', 'MEMBER')" for r in _SERVER_ACCESS_ROLES)
    row = conn.execute(
        text(
            f"SELECT current_user, r.rolsuper, ({checks}) FROM pg_roles r "
            "WHERE r.rolname = current_user"
        )
    ).first()
    if row is None:
        return None
    user, is_super, server_files = row
    if is_super:
        return f"the API's database user '{user}' is a superuser"
    if server_files:
        return f"the API's database user '{user}' can read or write server files"
    return None
