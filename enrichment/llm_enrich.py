"""LLM-based table enrichment.

Takes a table name, its column metadata, and a handful of sample rows
and asks the LLM to return:

  - ``description`` — a single sentence summarising what the table stores.
  - ``tags``        — a flat list of short, lowercase keyword labels.

This is a single, well-scoped prompt call — no agent loop, no tool use,
no retries beyond one automatic parse fallback.

The module is intentionally side-effect-free: it receives an
``openai.OpenAI`` client so callers control API key loading and can
inject mocks in tests.

Usage
-----
    from openai import OpenAI
    from enrichment.llm_enrich import enrich_table
    from sources.base import ColumnInfo

    client = OpenAI()          # reads OPENAI_API_KEY from env
    result = enrich_table(
        table="orders",
        columns=[ColumnInfo("id", "uuid", False, True), ...],
        sample_rows=[{"id": "…", "status": "shipped"}, ...],
        client=client,
    )
    print(result.description)  # "Stores customer purchase records …"
    print(result.tags)         # ["orders", "e-commerce", "transactions"]
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass, field

from openai import OpenAI

from sources.base import ColumnInfo

# ---------------------------------------------------------------------------
# Return type
# ---------------------------------------------------------------------------


@dataclass
class EnrichmentResult:
    """LLM-generated metadata for a single table.

    Attributes
    ----------
    description:
        A single sentence summarising the table's business purpose.
        Empty string if the LLM response could not be parsed.
    tags:
        Flat list of short, lowercase keyword labels.
    raw_response:
        The raw JSON string returned by the model, kept for debugging.
    """

    description: str
    tags: list[str] = field(default_factory=list)
    raw_response: str = ""


# ---------------------------------------------------------------------------
# Prompt builder
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = textwrap.dedent("""\
    You are a data catalog assistant. Given a database table's name,
    column definitions, and a few sample rows, you write concise,
    business-oriented metadata for a data catalog.

    Respond ONLY with a valid JSON object with exactly two keys:
      "description": a single sentence (max 25 words) describing what
                     this table stores and its business purpose.
      "tags": a list of 3–7 short, lowercase, hyphen-separated keyword
              labels relevant to the table (e.g. "e-commerce", "orders",
              "shipping").

    Do not include any explanation outside the JSON object.
""")


def _build_user_prompt(
    table: str,
    columns: list[ColumnInfo],
    sample_rows: list[dict[str, object]],
) -> str:
    """Construct the user-turn prompt from table metadata."""
    lines: list[str] = [f"Table: {table}", "", "Columns:"]
    for col in columns:
        flags: list[str] = []
        if col.is_primary_key:
            flags.append("PK")
        if col.foreign_key:
            flags.append(f"FK → {col.foreign_key}")
        if not col.nullable:
            flags.append("NOT NULL")
        flag_str = "  [" + ", ".join(flags) + "]" if flags else ""
        lines.append(f"  {col.name}  {col.data_type}{flag_str}")

    if sample_rows:
        lines += ["", "Sample rows (JSON):"]
        # Serialise rows; truncate long string values to keep tokens low.
        clipped = [_clip_row(row) for row in sample_rows]
        lines.append(json.dumps(clipped, default=str, indent=2))

    return "\n".join(lines)


def _clip_row(row: dict[str, object], max_len: int = 80) -> dict[str, object]:
    """Truncate long string values in a sample row to save tokens."""
    clipped: dict[str, object] = {}
    for k, v in row.items():
        if isinstance(v, str) and len(v) > max_len:
            clipped[k] = v[:max_len] + "…"
        else:
            clipped[k] = v
    return clipped


# ---------------------------------------------------------------------------
# Main enrichment function
# ---------------------------------------------------------------------------


def enrich_table(
    table: str,
    columns: list[ColumnInfo],
    sample_rows: list[dict[str, object]],
    client: OpenAI,
    model: str = "gpt-4o-mini",
) -> EnrichmentResult:
    """Call the LLM once and return description + tags for *table*.

    Parameters
    ----------
    table:
        Table name (used in the prompt).
    columns:
        Column metadata as returned by ``SourceAdapter.get_columns()``.
    sample_rows:
        Sample rows as returned by ``SourceAdapter.sample_rows()``.
    client:
        An initialised ``openai.OpenAI`` instance (caller owns the key).
    model:
        OpenAI model ID.  Defaults to ``gpt-4o-mini`` (cheap, fast,
        sufficient for structured metadata extraction).

    Returns
    -------
    EnrichmentResult
        Parsed description and tags.  On parse failure, ``description``
        is set to an empty string and ``tags`` to ``[]`` — callers
        decide whether to retry or skip.
    """
    user_prompt = _build_user_prompt(table, columns, sample_rows)

    response = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.2,   # low temperature → consistent, factual output
        max_tokens=256,
    )

    raw = response.choices[0].message.content or ""

    try:
        parsed = json.loads(raw)
        description = str(parsed.get("description", "")).strip()
        tags_raw = parsed.get("tags", [])
        tags = [str(t).strip().lower() for t in tags_raw if str(t).strip()]
    except (json.JSONDecodeError, AttributeError):
        return EnrichmentResult(description="", tags=[], raw_response=raw)

    return EnrichmentResult(description=description, tags=tags, raw_response=raw)
