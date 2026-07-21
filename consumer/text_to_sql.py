"""Text-to-SQL consumer.

Takes a natural-language question and a list of ConceptMatch objects
(from the retriever), assembles them as a focused schema context, asks
the LLM to write SQL, executes it against Postgres, and returns the
results.

Design decisions
----------------
- Context is the OKF concept bodies (Schema tables + descriptions), not
  a raw ``information_schema`` dump.  This is the "progressive disclosure"
  payoff: the LLM sees only the relevant tables, pre-linked.
- Single LLM call — no agent loop, no tool use.
- SQL is extracted from a fenced code block; on parse failure the raw
  LLM response is returned so the caller can display it.
- Execution uses psycopg2 (same driver as the adapter) in read-only mode.
"""

from __future__ import annotations

import re
from typing import Any

import psycopg2
import psycopg2.extras
from openai import OpenAI

from consumer.retriever import ConceptMatch
from sources.postgres import _normalise_dsn  # reuse dialect-stripping helper

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are a SQL expert. You will be given context extracted from an OKF
(Open Knowledge Format) knowledge bundle describing database tables —
their columns, types, constraints, and relationships.

Using ONLY the tables and columns described in the context, write a
single, correct PostgreSQL query that answers the user's question.

Rules:
- Output ONLY a fenced SQL code block (```sql ... ```). No prose before
  or after.
- Use table-qualified column names (table.column) when the query joins
  multiple tables.
- Do not invent tables or columns not present in the context.
- If the question cannot be answered from the provided context, output:
  ```sql
  -- Cannot answer: insufficient context
  ```
"""


# ---------------------------------------------------------------------------
# Context builder
# ---------------------------------------------------------------------------


def build_context(matches: list[ConceptMatch]) -> str:
    """Render the retrieved concepts as a focused schema context string.

    Directly-matched concepts come first; one-hop expansions are labelled
    as "Related context" to help the LLM understand their role.
    """
    sections: list[str] = []

    direct = [m for m in matches if not m.is_expansion]
    related = [m for m in matches if m.is_expansion]

    if direct:
        sections.append("## Relevant Tables\n")
        for m in direct:
            sections.append(_format_concept(m))

    if related:
        sections.append("## Related Tables (via FK links)\n")
        for m in related:
            sections.append(_format_concept(m))

    return "\n".join(sections)


def _format_concept(m: ConceptMatch) -> str:
    """Format a single concept as a context block."""
    lines: list[str] = [f"### {m.title}"]
    if m.description:
        lines.append(f"*{m.description}*\n")
    if m.body.strip():
        lines.append(m.body.strip())
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# SQL generation
# ---------------------------------------------------------------------------

_SQL_FENCE_RE = re.compile(r"```(?:sql)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def generate_sql(
    question: str,
    context: str,
    client: OpenAI,
    model: str = "gpt-4o-mini",
) -> str:
    """Ask the LLM to write a SQL query for *question* given *context*.

    Returns
    -------
    str
        The SQL string extracted from the fenced code block.  If no
        fence is found, returns the full raw LLM response so callers
        can display it for debugging.
    """
    user_content = f"Context:\n\n{context}\n\nQuestion: {question}"

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        temperature=0.0,  # deterministic SQL generation
        max_tokens=512,
    )

    raw = response.choices[0].message.content or ""
    m = _SQL_FENCE_RE.search(raw)
    return m.group(1).strip() if m else raw.strip()


# ---------------------------------------------------------------------------
# SQL execution
# ---------------------------------------------------------------------------


def execute_sql(
    sql: str,
    dsn: str,
    max_rows: int = 20,
) -> tuple[list[str], list[tuple[Any, ...]]]:
    """Execute *sql* against Postgres and return (columns, rows).

    Parameters
    ----------
    sql:
        The SQL query to run.
    dsn:
        Postgres DSN (``postgresql+asyncpg://…`` prefixes are stripped).
    max_rows:
        Safety cap on returned rows.

    Returns
    -------
    tuple[list[str], list[tuple]]
        ``(column_names, data_rows)`` — rows are plain Python tuples.
    """
    clean_dsn = _normalise_dsn(dsn)
    conn = psycopg2.connect(clean_dsn)
    conn.set_session(readonly=True, autocommit=True)

    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            cols = [desc[0] for desc in (cur.description or [])]
            rows = cur.fetchmany(max_rows)
            return cols, rows
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Pretty printer
# ---------------------------------------------------------------------------


def print_results(cols: list[str], rows: list[tuple[Any, ...]]) -> None:
    """Print query results as an aligned ASCII table."""
    if not cols:
        print("(no columns returned)")
        return
    if not rows:
        print("(0 rows)")
        return

    # Compute column widths.
    widths = [len(c) for c in cols]
    for row in rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)))

    sep = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    fmt = "|" + "|".join(f" {{:<{w}}} " for w in widths) + "|"

    print(sep)
    print(fmt.format(*cols))
    print(sep)
    for row in rows:
        print(fmt.format(*[str(v) for v in row]))
    print(sep)
    print(f"({len(rows)} row{'s' if len(rows) != 1 else ''})")
