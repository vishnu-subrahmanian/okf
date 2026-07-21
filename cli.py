"""CLI entry point for okf.

Subcommands:
  generate  — Introspect a Postgres DB and write an OKF bundle.
  validate  — Check a bundle for §9 conformance.
  ask       — Answer a NL question using the bundle as retrieval context.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from okf_core.models import Concept
from okf_core.validator import validate_bundle
from okf_core.writer import (
    append_log_entry,
    write_concept,
    write_root_index,
    write_subdir_index,
)
from sources.base import ColumnInfo
from sources.postgres import PostgresAdapter

# ---------------------------------------------------------------------------
# Hand-authored metric concept
# Abstract concept: no `resource` field, links to tables via bundle-relative paths.
# ---------------------------------------------------------------------------

_METRIC_CONCEPT = Concept(
    type="Metric",
    title="Total Shipment Value",
    description=(
        "Aggregate monetary value of all delivered orders in a given period."
    ),
    tags=["metrics", "shipments", "revenue", "analytics"],
    # No resource field — this is an abstract concept, not a physical DB asset.
    body="""\
# Definition

Total shipment value is the sum of `total_amount` for all
[orders](/postgres/tables/orders.md) whose corresponding
[shipment](/postgres/tables/shipments.md) has `status = 'delivered'`.

```sql
SELECT SUM(o.total_amount)
FROM   orders    o
JOIN   shipments s ON s.order_id = o.id
WHERE  s.status = 'delivered';
```

This metric feeds into revenue reporting dashboards and is recomputed nightly.
""",
)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _schema_body(columns: list[ColumnInfo]) -> str:
    """Return the ``# Schema`` markdown section for a table concept body."""
    lines: list[str] = [
        "# Schema\n",
        "| Column | Type | Nullable | Notes |",
        "|--------|------|----------|-------|",
    ]
    for col in columns:
        notes: list[str] = []
        if col.is_primary_key:
            notes.append("Primary Key")
        if col.foreign_key:
            # foreign_key is "ref_table.ref_column"
            ref_table = col.foreign_key.split(".")[0]
            # Bundle-relative link to the referenced table's concept file.
            link = f"/postgres/tables/{ref_table}.md"
            notes.append(f"FK → [{ref_table}]({link})")
        if not col.nullable and not col.is_primary_key:
            notes.append("NOT NULL")

        nullable = "Yes" if col.nullable else "No"
        notes_str = ", ".join(notes)
        lines.append(
            f"| `{col.name}` | `{col.data_type}` | {nullable} | {notes_str} |"
        )

    return "\n".join(lines) + "\n"


def _table_resource_uri(dsn: str, schema: str, table: str) -> str:
    """Construct a canonical postgresql:// URI for a table (used in resource field)."""
    parsed = urlparse(dsn)
    host = parsed.hostname or "localhost"
    port = f":{parsed.port}" if parsed.port else ""
    db = parsed.path.lstrip("/") or "db"
    return f"postgresql://{host}{port}/{db}/{schema}/{table}"


# ---------------------------------------------------------------------------
# generate subcommand
# ---------------------------------------------------------------------------


def _cmd_generate(args: argparse.Namespace) -> int:
    load_dotenv()

    dsn = args.dsn or os.environ.get("DATABASE_URL", "")
    if not dsn:
        print("ERROR: --dsn or DATABASE_URL env var required.", file=sys.stderr)
        return 1

    openai_key = os.environ.get("OPENAI_API_KEY", "")
    if not openai_key:
        print("ERROR: OPENAI_API_KEY env var required.", file=sys.stderr)
        return 1

    from enrichment.llm_enrich import enrich_table
    from openai import OpenAI

    client = OpenAI(api_key=openai_key)

    schema = args.schema
    bundle_root = Path(args.output) / args.bundle_name
    tables_dir = bundle_root / "postgres" / "tables"
    metrics_dir = bundle_root / "postgres" / "metrics"

    print(f"Connecting to Postgres (schema={schema!r})…")
    with PostgresAdapter(dsn, schema=schema) as pg:
        tables = pg.list_tables()
        print(f"Found {len(tables)} tables: {', '.join(tables)}\n")

        table_entries: list[tuple[str, str]] = []  # (display label, bundle-relative link)

        for table in tables:
            print(f"  [{table}]", end=" ", flush=True)
            columns = pg.get_columns(table)
            rows = pg.sample_rows(table, n=3)

            enriched = enrich_table(table, columns, rows, client, model=args.model)
            print(f"→ {enriched.description[:60]}…")

            concept = Concept(
                type="Table",
                title=table,
                description=enriched.description,
                resource=_table_resource_uri(dsn, schema, table),
                tags=enriched.tags,
                timestamp=datetime.now(timezone.utc),
                body=_schema_body(columns),
            )
            write_concept(concept, tables_dir / f"{table}.md")
            table_entries.append((table, f"/postgres/tables/{table}.md"))

    # ---- Hand-authored metric concept ----------------------------------------
    write_concept(_METRIC_CONCEPT, metrics_dir / "total_shipment_value.md")
    metric_entries: list[tuple[str, str]] = [
        ("Total Shipment Value", "/postgres/metrics/total_shipment_value.md")
    ]

    # ---- Subdirectory index.md files (NO frontmatter per spec §6) ------------
    write_subdir_index(tables_dir, table_entries, heading="Tables")
    write_subdir_index(metrics_dir, metric_entries, heading="Metrics")
    write_subdir_index(
        bundle_root / "postgres",
        [
            ("Tables", "/postgres/tables/index.md"),
            ("Metrics", "/postgres/metrics/index.md"),
        ],
        heading="Postgres",
    )

    # ---- Root index.md (okf_version frontmatter — only root may have it) -----
    write_root_index(
        bundle_root,
        sections={
            "Tables": table_entries,
            "Metrics": metric_entries,
        },
        bundle_name=args.bundle_name,
    )

    # ---- Append log.md entry (newest-first) ----------------------------------
    run_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    append_log_entry(
        bundle_root,
        entry_text=(
            f"Generated bundle `{args.bundle_name}` from schema `{schema}`. "
            f"{len(tables)} table(s) processed. Run at {run_time}."
        ),
    )

    print(f"\n✓ Bundle written to: {bundle_root.resolve()}")
    return 0


# ---------------------------------------------------------------------------
# validate subcommand
# ---------------------------------------------------------------------------


def _cmd_validate(args: argparse.Namespace) -> int:
    errors = validate_bundle(Path(args.bundle_path))
    if not errors:
        print(f"✓ {args.bundle_path!r} is conformant (0 errors).")
        return 0
    print(f"✗ {len(errors)} conformance error(s) in {args.bundle_path!r}:")
    for err in errors:
        print(f"  {err}")
    return 1


# ---------------------------------------------------------------------------
# ask subcommand
# ---------------------------------------------------------------------------


def _cmd_ask(args: argparse.Namespace) -> int:
    load_dotenv()

    dsn = args.dsn or os.environ.get("DATABASE_URL", "")
    if not dsn:
        print("ERROR: --dsn or DATABASE_URL env var required.", file=sys.stderr)
        return 1

    openai_key = os.environ.get("OPENAI_API_KEY", "")
    if not openai_key:
        print("ERROR: OPENAI_API_KEY env var required.", file=sys.stderr)
        return 1

    from consumer.retriever import retrieve
    from consumer.text_to_sql import (
        build_context,
        execute_sql,
        generate_sql,
        print_results,
    )
    from openai import OpenAI

    client = OpenAI(api_key=openai_key)
    bundle_root = Path(args.bundle)

    # --- Step 1: retrieve relevant concepts from the bundle ---------------
    print(f"Retrieving context from bundle {bundle_root!r}…")
    matches = retrieve(args.question, bundle_root, top_k=args.top_k)

    if not matches:
        print("No relevant concepts found. Try rephrasing your question.", file=sys.stderr)
        return 1

    direct = [m for m in matches if not m.is_expansion]
    expanded = [m for m in matches if m.is_expansion]
    print(f"  Matched: {[m.title for m in direct]}")
    if expanded:
        print(f"  Expanded (FK): {[m.title for m in expanded]}")

    # --- Step 2: assemble context and generate SQL ------------------------
    context = build_context(matches)
    print("\nGenerating SQL…")
    sql = generate_sql(args.question, context, client, model=args.model)
    print(f"\n--- Generated SQL ---\n{sql}\n")

    # --- Step 3: execute and display results ------------------------------
    if args.dry_run:
        print("(--dry-run: skipping execution)")
        return 0

    try:
        cols, rows = execute_sql(sql, dsn)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR executing SQL: {exc}", file=sys.stderr)
        return 1

    print("--- Results ---")
    print_results(cols, rows)
    return 0


# ---------------------------------------------------------------------------
# CLI wiring
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="okf",
        description="Generate and query OKF knowledge bundles.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # generate ----------------------------------------------------------------
    gen = sub.add_parser(
        "generate", help="Introspect a Postgres DB and write an OKF bundle."
    )
    gen.add_argument("bundle_name", help="Bundle name (used as output sub-directory).")
    gen.add_argument(
        "--dsn", default="", help="Postgres DSN URL (falls back to DATABASE_URL env var)."
    )
    gen.add_argument(
        "--output", default="bundles", help="Root output directory (default: bundles/)."
    )
    gen.add_argument(
        "--schema", default="public", help="Postgres schema to introspect (default: public)."
    )
    gen.add_argument(
        "--model", default="gpt-4o-mini", help="OpenAI model for LLM enrichment."
    )

    # validate ----------------------------------------------------------------
    val = sub.add_parser("validate", help="Check a bundle for §9 conformance.")
    val.add_argument("bundle_path", help="Path to the bundle root directory.")

    # ask ---------------------------------------------------------------------
    ask = sub.add_parser(
        "ask", help="Answer a NL question using the bundle as retrieval context."
    )
    ask.add_argument("question", help="Natural-language question to answer.")
    ask.add_argument(
        "--bundle", default="bundles/shop_db",
        help="Path to the OKF bundle root (default: bundles/shop_db).",
    )
    ask.add_argument(
        "--dsn", default="", help="Postgres DSN URL (falls back to DATABASE_URL env var)."
    )
    ask.add_argument(
        "--top-k", dest="top_k", type=int, default=3,
        help="Number of top concepts to retrieve before FK expansion (default: 3).",
    )
    ask.add_argument(
        "--model", default="gpt-4o-mini", help="OpenAI model for SQL generation."
    )
    ask.add_argument(
        "--dry-run", action="store_true",
        help="Generate SQL but do not execute it against Postgres.",
    )

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    dispatch = {
        "generate": _cmd_generate,
        "validate": _cmd_validate,
        "ask": _cmd_ask,
    }
    sys.exit(dispatch[args.command](args))


if __name__ == "__main__":
    main()
