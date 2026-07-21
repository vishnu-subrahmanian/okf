"""SourceAdapter abstract base class.

All source adapters (Postgres, CSV, …) must implement this interface.
No LLM calls, no OKF formatting — pure data extraction.

Implementing classes live in their own modules (sources/postgres.py,
sources/csv_source.py, …) and must not import from okf_core or each other.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class ColumnInfo:
    """Metadata for a single column returned by ``get_columns()``.

    Attributes
    ----------
    name:
        Column name as reported by the source.
    data_type:
        Source-native type string, e.g. ``"integer"``, ``"text"``,
        ``"timestamp without time zone"``.
    nullable:
        True if the column allows NULL values.
    is_primary_key:
        True if this column is part of the table's primary key.
    foreign_key:
        ``"other_table.other_column"`` if this column is a FK, else ``None``.
    """

    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool
    foreign_key: str | None = None


class SourceAdapter(ABC):
    """Abstract interface every source adapter must satisfy.

    Implementations are responsible for their own connection lifecycle;
    callers should use the adapter as a context manager::

        with PostgresAdapter(dsn) as adapter:
            tables = adapter.list_tables()
    """

    # ------------------------------------------------------------------
    # Context manager support (implementations may override)
    # ------------------------------------------------------------------

    def __enter__(self) -> "SourceAdapter":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Release any held resources (override in implementations)."""

    # ------------------------------------------------------------------
    # Required interface
    # ------------------------------------------------------------------

    @abstractmethod
    def list_tables(self) -> list[str]:
        """Return the names of all user tables in the source.

        Returns
        -------
        list[str]
            Table names, ordered consistently (e.g. alphabetically).
            The exact scope (schema, database) is adapter-defined.
        """

    @abstractmethod
    def get_columns(self, table: str) -> list[ColumnInfo]:
        """Return column metadata for *table*.

        Parameters
        ----------
        table:
            Table name as returned by :meth:`list_tables`.

        Returns
        -------
        list[ColumnInfo]
            One entry per column, in ordinal position order.
        """

    @abstractmethod
    def sample_rows(self, table: str, n: int = 3) -> list[dict[str, object]]:
        """Return up to *n* sample rows from *table*.

        Parameters
        ----------
        table:
            Table name as returned by :meth:`list_tables`.
        n:
            Maximum number of rows to return.

        Returns
        -------
        list[dict[str, object]]
            Each dict maps column name → value.  Values are native Python
            types; adapters must NOT return database-specific objects.
        """
