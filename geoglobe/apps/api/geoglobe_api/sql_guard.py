"""Read-only SQL guard for POST /query/sql.

A defense-in-depth check that runs *before* the query reaches the database. It is not
the boundary: the database is, through the API's least-privilege login (db_roles.py),
read-only transactions and a statement timeout. Pure and unit-tested.
"""

from __future__ import annotations

import re

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|merge|"
    r"vacuum|call|do|comment|reindex|refresh|listen|notify)\b",
    re.IGNORECASE,
)


# Functions that read or write server files, run SQL held in a string (which would get
# past the keyword check), or act on other sessions and server settings.
_FORBIDDEN_FUNCTIONS = re.compile(
    r"\b(pg_read_file|pg_read_binary_file|pg_stat_file|pg_ls_\w+|lo_\w+|"
    r"query_to_xml\w*|cursor_to_xml\w*|table_to_xml\w*|schema_to_xml\w*|database_to_xml\w*|"
    r"dblink\w*|set_config|pg_terminate_backend|pg_cancel_backend|pg_reload_conf|"
    r"pg_rotate_logfile|pg_promote|pg_switch_wal|pg_create_\w+|pg_drop_\w+|"
    r"pg_advisory\w*|pg_sleep\w*)\s*\(",
    re.IGNORECASE,
)


class SqlNotAllowed(ValueError):
    """Raised when a SQL string is not a safe, read-only single statement."""


def validate_read_only_sql(sql: str) -> str:
    """Return a normalized query if it is a single read-only statement, else raise.

    Rules: exactly one statement (no stray semicolons), must begin with SELECT or WITH,
    no DML/DDL keywords, no comment markers (which can smuggle payloads past parsers).
    """
    stripped = sql.strip().rstrip(";").strip()
    if not stripped:
        raise SqlNotAllowed("empty query")
    if ";" in stripped:
        raise SqlNotAllowed("multiple statements are not allowed")
    if "--" in stripped or "/*" in stripped:
        raise SqlNotAllowed("comments are not allowed")

    head = stripped.split(None, 1)[0].lower()
    if head not in ("select", "with"):
        raise SqlNotAllowed("only SELECT/WITH queries are allowed")
    if _FORBIDDEN.search(stripped):
        raise SqlNotAllowed("statement contains a forbidden keyword")
    # U&"..." identifiers and strings can spell any name with escapes.
    if re.search(r"\bu&['\"]", stripped, re.IGNORECASE):
        raise SqlNotAllowed("Unicode-escaped identifiers and strings are not allowed")
    match = _FORBIDDEN_FUNCTIONS.search(stripped.replace('"', ""))
    if match:
        raise SqlNotAllowed(f"function '{match.group(1).lower()}' is not allowed")
    return stripped
