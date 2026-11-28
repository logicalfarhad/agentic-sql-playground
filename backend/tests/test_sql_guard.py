import pytest

from app.agent.sql_guard import UnsafeSQLError, validate_sql


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT title FROM film",
        "select 'drop table film' as harmless_string",
        "WITH t AS (SELECT 1 AS x) SELECT x FROM t",
        "SELECT a FROM x UNION SELECT b FROM y",
        "SELECT * FROM film WHERE 'Trailers' = ANY(special_features)",
    ],
)
def test_allows_read_queries(sql):
    assert validate_sql(sql, max_rows=10).upper().startswith(("SELECT", "WITH"))


@pytest.mark.parametrize(
    "sql, reason",
    [
        ("DELETE FROM film", "Only read queries"),
        ("SELECT 1; DROP TABLE film", "Exactly one statement"),
        ("WITH d AS (DELETE FROM film RETURNING *) SELECT * FROM d", "DELETE is not allowed"),
        ("SELECT * INTO copy_of_film FROM film", "INTO is not allowed"),
        ("SELECT * FROM film FOR UPDATE", "LOCK is not allowed"),
        ("SELECT pg_sleep(20)", "pg_sleep"),
        ("SELECT pg_read_file('/etc/passwd')", "pg_read_file"),
        ("COPY film TO STDOUT", "Only read queries"),
        ("", "Empty"),
    ],
)
def test_rejects_unsafe_queries(sql, reason):
    with pytest.raises(UnsafeSQLError, match=reason):
        validate_sql(sql, max_rows=10)


def test_adds_limit_only_when_missing():
    assert validate_sql("SELECT title FROM film", max_rows=50).endswith("LIMIT 50")
    assert validate_sql("SELECT title FROM film LIMIT 5", max_rows=50).endswith("LIMIT 5")
