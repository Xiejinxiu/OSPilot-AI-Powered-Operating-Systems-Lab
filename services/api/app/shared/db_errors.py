"""Small helpers for classifying SQLAlchemy integrity errors."""

from sqlalchemy.exc import IntegrityError


def is_unique_violation(exc: IntegrityError) -> bool:
    """Return True only for a database unique-constraint violation.

    PostgreSQL exposes SQLSTATE on psycopg; SQLite exposes numeric extended
    error codes.  The message fallback keeps lightweight/fake drivers testable.
    Other integrity failures (foreign key, not-null, check) must not be turned
    into user-retryable conflicts.
    """
    original = getattr(exc, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate:
        return str(sqlstate) == "23505"
    sqlite_code = getattr(original, "sqlite_errorcode", None)
    if sqlite_code is not None:
        # SQLITE_CONSTRAINT_PRIMARYKEY / SQLITE_CONSTRAINT_UNIQUE
        return int(sqlite_code) in {1555, 2067}
    message = str(original or exc).lower()
    return "unique constraint failed" in message or "duplicate key value violates unique constraint" in message
