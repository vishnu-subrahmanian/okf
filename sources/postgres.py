"""PostgresAdapter — SourceAdapter implementation for PostgreSQL.

Uses ``information_schema`` for table/column discovery and a direct
``pg_constraint`` / ``pg_attribute`` query for FK metadata.
Connects via psycopg2 (synchronous) using a standard DSN or
``postgresql://…`` URL.

If your DATABASE_URL contains a SQLAlchemy dialect suffix
(e.g. ``postgresql+asyncpg://…``), the adapter strips it automatically
so psycopg2 can connect.
"""

from __future__ import annotations

import re
from typing import Any

import psycopg2
import psycopg2.extras

from sources.base import ColumnInfo, SourceAdapter

# Matches and strips SQLAlchemy driver suffixes: postgresql+asyncpg → postgresql
_DIALECT_RE = re.compile(r"^(postgresql)\+[^:]+", re.IGNORECASE)


def _normalise_dsn(url: str) -> str:
    """Strip SQLAlchemy driver suffix so psycopg2 can parse the URL."""
    return _DIALECT_RE.sub(r"\1", url)


class PostgresAdapter(SourceAdapter):
    """Introspects a PostgreSQL database via ``information_schema``.

    Parameters
    ----------
    dsn:
        A ``postgresql://user:pass@host:port/dbname`` URL, or a
        psycopg2-compatible DSN string.  SQLAlchemy dialect suffixes
        (e.g. ``+asyncpg``) are stripped automatically.
    schema:
        Database schema to inspect.  Defaults to ``"public"``.

    Examples
    --------
    >>> with PostgresAdapter("postgresql://user:pw@localhost/mydb") as pg:
    ...     tables = pg.list_tables()
    """

    def __init__(self, dsn: str, schema: str = "public") -> None:
        self._dsn = _normalise_dsn(dsn)
        self._schema = schema
        self._conn: Any = None
        self._connect()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def _connect(self) -> None:
        self._conn = psycopg2.connect(self._dsn)
        self._conn.set_session(readonly=True, autocommit=True)

    def close(self) -> None:
        if self._conn and not self._conn.closed:
            self._conn.close()

    # ------------------------------------------------------------------
    # SourceAdapter interface
    # ------------------------------------------------------------------

    def list_tables(self) -> list[str]:
        """Return all user table names in *schema*, sorted alphabetically."""
        sql = """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = %s
              AND table_type = 'BASE TABLE'
            ORDER BY table_name
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, (self._schema,))
            return [row[0] for row in cur.fetchall()]

    def get_columns(self, table: str) -> list[ColumnInfo]:
        """Return column metadata for *table* using information_schema + pg_constraint.

        PK detection uses ``information_schema.table_constraints`` +
        ``information_schema.key_column_usage``.

        FK detection uses ``pg_constraint`` + ``pg_attribute`` for the
        referenced side, which ``information_schema`` alone doesn't expose
        cleanly in all Postgres versions.
        """
        # ---- primary keys ------------------------------------------------
        pk_sql = """
            SELECT kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema    = %s
              AND tc.table_name      = %s
        """

        # ---- foreign keys ------------------------------------------------
        # Returns (column_name, referenced_table, referenced_column)
        fk_sql = """
            SELECT
                kcu.column_name,
                ccu.table_name  AS foreign_table,
                ccu.column_name AS foreign_column
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema    = kcu.table_schema
            JOIN information_schema.constraint_column_usage AS ccu
              ON ccu.constraint_name = tc.constraint_name
             AND ccu.table_schema    = tc.table_schema
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema    = %s
              AND tc.table_name      = %s
        """

        # ---- columns -----------------------------------------------------
        col_sql = """
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = %s
              AND table_name   = %s
            ORDER BY ordinal_position
        """

        with self._conn.cursor() as cur:
            cur.execute(pk_sql, (self._schema, table))
            pk_cols = {row[0] for row in cur.fetchall()}

            cur.execute(fk_sql, (self._schema, table))
            # Map column_name → "ref_table.ref_column"
            fk_map = {row[0]: f"{row[1]}.{row[2]}" for row in cur.fetchall()}

            cur.execute(col_sql, (self._schema, table))
            rows = cur.fetchall()

        return [
            ColumnInfo(
                name=row[0],
                data_type=row[1],
                nullable=(row[2] == "YES"),
                is_primary_key=(row[0] in pk_cols),
                foreign_key=fk_map.get(row[0]),
            )
            for row in rows
        ]

    def sample_rows(self, table: str, n: int = 3) -> list[dict[str, object]]:
        """Return up to *n* rows from *table* as plain Python dicts.

        Uses ``psycopg2.extras.RealDictCursor`` so column names are
        preserved.  The query uses ``LIMIT`` only — no ``ORDER BY`` to
        avoid a full table scan.
        """
        # Table name is not a bind-param placeholder in psycopg2;
        # use psycopg2.sql to avoid injection.
        from psycopg2 import sql as pgsql

        query = pgsql.SQL("SELECT * FROM {schema}.{table} LIMIT %s").format(
            schema=pgsql.Identifier(self._schema),
            table=pgsql.Identifier(table),
        )
        with self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(query, (n,))
            return [dict(row) for row in cur.fetchall()]
