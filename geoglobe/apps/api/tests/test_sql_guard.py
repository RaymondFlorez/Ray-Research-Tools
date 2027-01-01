import pytest

from geoglobe_api.sql_guard import SqlNotAllowed, validate_read_only_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id, mag FROM earthquakes WHERE mag > 5",
        "  select * from earthquakes  ",
        "WITH recent AS (SELECT * FROM earthquakes) SELECT * FROM recent",
        "SELECT id FROM earthquakes;",  # trailing semicolon is stripped
    ],
)
def test_allows_read_only_selects(sql: str) -> None:
    assert validate_read_only_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM earthquakes",
        "UPDATE earthquakes SET mag = 0",
        "DROP TABLE earthquakes",
        "SELECT 1; DROP TABLE earthquakes",
        "SELECT 1 -- comment",
        "SELECT 1 /* block */",
        "INSERT INTO earthquakes VALUES (1)",
        "",
    ],
)
def test_rejects_unsafe_sql(sql: str) -> None:
    with pytest.raises(SqlNotAllowed):
        validate_read_only_sql(sql)


import pytest as _pytest  # noqa: E402

from geoglobe_api.sql_guard import SqlNotAllowed as _NotAllowed  # noqa: E402
from geoglobe_api.sql_guard import validate_read_only_sql as _validate  # noqa: E402


@_pytest.mark.parametrize(
    "sql",
    [
        "SELECT pg_read_file('/etc/passwd')",
        'SELECT "pg_read_file" (\'/etc/passwd\')',
        "SELECT pg_catalog.PG_READ_BINARY_FILE('/proc/self/environ')",
        "SELECT * FROM pg_ls_dir('.')",
        "SELECT lo_import('/etc/passwd')",
        "SELECT query_to_xml(chr(100) || 'elete from earthquakes', true, true, '')",
        "SELECT set_config('role', 'geoglobe', false)",
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity",
        "SELECT dblink('host=10.0.0.1', 'select 1')",
        'SELECT U&"\\0070g_read_file"(\'/etc/passwd\')',
        "SELECT pg_sleep(60)",
    ],
)
def test_dangerous_functions_are_refused(sql):
    with _pytest.raises(_NotAllowed):
        _validate(sql)


def test_similar_looking_names_are_fine():
    assert _validate("SELECT count(*) AS pg_ls, mag AS lo_mag FROM earthquakes")
