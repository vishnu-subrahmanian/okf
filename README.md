# okf — Project Details

> A CLI tool that generates **Open Knowledge Format (OKF) v0.1** knowledge
> bundles from a Postgres database and answers natural-language questions
> against them using retrieval-augmented SQL generation.

---

## Table of Contents

1. [What is OKF?](#1-what-is-okf)
2. [Project Goal](#2-project-goal)
3. [Folder Structure](#3-folder-structure)
4. [Architecture & Component Roles](#4-architecture--component-roles)
5. [End-to-End Workflow](#5-end-to-end-workflow)
6. [How to Use](#6-how-to-use)
7. [Libraries Used](#7-libraries-used)
8. [Key Concepts Implemented](#8-key-concepts-implemented)
9. [OKF Spec Conformance Points](#9-okf-spec-conformance-points)

---

## 1. What is OKF?

The **Open Knowledge Format** (spec v0.1, by Google Cloud Platform) is a
minimal, human- and agent-friendly convention for representing knowledge as a
directory of Markdown files with YAML frontmatter. Think of it as a
self-describing data catalog that:

- Any human can read with a text editor
- Any agent can parse without bespoke SDKs
- Can be diffed in git and exchanged across organizations

A **bundle** is a directory tree of `.md` files. Every concept (a table, a
metric, an API) lives in its own file. Files link to each other using
bundle-relative paths (`/postgres/tables/orders.md`), expressing relationships
the same way HTML links express hyperlinks.

---

## 2. Project Goal

Two CLI verbs:

| Verb | What it does |
|------|-------------|
| `generate` | Introspects a Postgres schema → enriches each table with an LLM → writes an OKF bundle to disk |
| `ask` | Takes a natural-language question → retrieves relevant concepts from the bundle → generates SQL → executes it and prints results |

A third verb `validate` checks a bundle for §9 conformance.

---

## 3. Folder Structure

```
okf/
│
├── okf_core/                   # Source-agnostic OKF format library (no LLM, no DB)
│   ├── __init__.py
│   ├── models.py               # Concept + BundleConfig dataclasses
│   ├── writer.py               # Serialises concepts, index.md, log.md to disk
│   ├── linker.py               # Converts filesystem paths → bundle-relative links
│   └── validator.py            # §9 conformance checker
│
├── sources/                    # Source adapters (pluggable)
│   ├── __init__.py
│   ├── base.py                 # SourceAdapter ABC + ColumnInfo dataclass
│   └── postgres.py             # PostgresAdapter (information_schema + psycopg2)
│
├── enrichment/                 # LLM-based metadata generation
│   ├── __init__.py
│   └── llm_enrich.py           # Single-prompt table → description + tags
│
├── consumer/                   # Bundle retrieval + text-to-SQL
│   ├── __init__.py
│   ├── retriever.py            # Keyword scorer + one-hop FK expansion
│   └── text_to_sql.py          # Context builder, SQL generation, execution, printer
│
├── bundles/                    # Generated output (gitignored or committed)
│   └── shop_db/                # Example bundle
│       ├── index.md            # Root index with okf_version: "0.1"
│       ├── log.md              # Append-only run history (newest-first)
│       └── postgres/
│           ├── index.md
│           ├── tables/
│           │   ├── index.md
│           │   ├── orders.md   # One concept file per table
│           │   └── …
│           └── metrics/
│               ├── index.md
│               └── total_shipment_value.md   # Hand-authored abstract concept
│
├── cli.py                      # argparse CLI: generate / validate / ask
├── main.py                     # Thin shim → cli.main()
├── pyproject.toml              # Package metadata + dependencies + script entry point
├── .env                        # OPENAI_API_KEY + DATABASE_URL (never committed)
└── uv.lock                     # Locked dependency graph (uv)
```

---

## 4. Architecture & Component Roles

### `okf_core/` — Format Layer

The lowest layer. Has zero knowledge of Postgres, CSV, or LLMs.
Everything else depends on it; it depends on nothing inside the project.

| Module | Responsibility |
|--------|---------------|
| `models.py` | `Concept` dataclass: `type` (required), `title`, `description`, `resource`, `tags`, `timestamp`, `body`, `extra`. `BundleConfig` holds the bundle name and root path. |
| `writer.py` | `write_concept()` serialises a `Concept` to a `.md` file. `write_root_index()` writes the bundle-root `index.md` with `okf_version: "0.1"` frontmatter. `write_subdir_index()` writes subdirectory `index.md` files with **no** frontmatter. `append_log_entry()` prepends date-headed entries to `log.md`. |
| `linker.py` | `bundle_relative_link(target, bundle_root)` converts an absolute filesystem path to a `/relative/path.md` string safe for embedding in concept bodies. |
| `validator.py` | `validate_bundle(root)` walks all `.md` files and enforces §9: every non-reserved `.md` must have parseable frontmatter with a non-empty `type`. Root `index.md` must declare `okf_version`. Subdirectory `index.md` files must have no frontmatter. Returns a list of `ValidationError`; never raises on unknown types or broken links. |

---

### `sources/` — Source Adapters

Pluggable data extraction. All adapters satisfy the `SourceAdapter` ABC.

| Module | Responsibility |
|--------|---------------|
| `base.py` | `SourceAdapter` ABC with `list_tables()`, `get_columns(table) → list[ColumnInfo]`, `sample_rows(table, n) → list[dict]`. `ColumnInfo` is a frozen dataclass: `name`, `data_type`, `nullable`, `is_primary_key`, `foreign_key`. |
| `postgres.py` | `PostgresAdapter`: opens a read-only psycopg2 connection (stripping SQLAlchemy `+asyncpg` dialect suffixes). Uses `information_schema.tables` for table discovery, `information_schema.columns` for column metadata, and `information_schema.key_column_usage` + `constraint_column_usage` for PK/FK detection. `sample_rows()` uses `RealDictCursor` for column-named dicts. |

---

### `enrichment/` — LLM Enrichment

A single-file stage between source extraction and bundle writing.

| Module | Responsibility |
|--------|---------------|
| `llm_enrich.py` | `enrich_table(table, columns, sample_rows, client)` builds a structured prompt (column list + sample rows, long values clipped to 80 chars) and calls the OpenAI Chat API with `response_format={"type": "json_object"}`. Returns `EnrichmentResult(description, tags)`. Gracefully returns empty strings on parse failure. |

---

### `consumer/` — Bundle Consumer

Reads the written bundle; no knowledge of the Postgres schema beyond what's in the `.md` files.

| Module | Responsibility |
|--------|---------------|
| `retriever.py` | `retrieve(query, bundle_root, top_k)` loads all concept `.md` files, scores each by weighted keyword overlap (title ×3, description ×2, tags ×2, body ×1), picks top-k, then follows bundle-relative FK links one hop to pull in related tables. Returns a list of `ConceptMatch` objects. |
| `text_to_sql.py` | `build_context(matches)` assembles matched concepts into a focused schema context string. `generate_sql(question, context, client)` sends a single LLM call requesting a fenced SQL block. `execute_sql(sql, dsn)` runs the query read-only via psycopg2. `print_results()` renders an aligned ASCII table. |

---

## 5. End-to-End Workflow

```
┌──────────────────────────────────────────────────────────────────┐
│  GENERATE                                                        │
│                                                                  │
│  PostgresAdapter ──► list_tables()                               │
│        │             get_columns(table)                          │
│        │             sample_rows(table, 3)                       │
│        │                                                         │
│        ▼                                                         │
│  enrich_table() ──► OpenAI API ──► description + tags            │
│        │                                                         │
│        ▼                                                         │
│  Concept(type="Table", title, description, resource,             │
│          tags, timestamp, body=schema_markdown)                  │
│        │                                                         │
│        ▼                                                         │
│  write_concept() ──► bundles/shop_db/postgres/tables/x.md        │
│                                                                  │
│  write_subdir_index()  (no frontmatter, per spec)                │
│  write_root_index()    (okf_version: "0.1" frontmatter)          │
│  append_log_entry()    (newest-first date heading)               │
└──────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────┐
│  ASK                                                             │
│                                                                  │
│  retrieve(question, bundle_root)                                 │
│    ├─ load all concept .md files                                 │
│    ├─ score by keyword overlap                                   │
│    ├─ pick top-k                                                 │
│    └─ one-hop expansion via bundle-relative FK links             │
│        │                                                         │
│        ▼                                                         │
│  build_context(matches)                                          │
│    └─ "## orders\n*description*\n# Schema\n| col | type |…"      │
│        │                                                         │
│        ▼                                                         │
│  generate_sql(question, context, client)                         │
│    └─ OpenAI API → SQL string                                    │
│        │                                                         │
│        ▼                                                         │
│  execute_sql(sql, dsn) ──► Postgres ──► (cols, rows)             │
│        │                                                         │
│        ▼                                                         │
│  print_results() ──► ASCII table to stdout                       │
└──────────────────────────────────────────────────────────────────┘
```

---

## 6. How to Use

### Prerequisites

- Python 3.12+
- [uv](https://github.com/astral-sh/uv) (package manager)
- A running Postgres instance
- An OpenAI API key

### Setup

```bash
# Clone and enter the project
cd okf

# Create virtual environment and install dependencies
uv sync

# Set environment variables
cp .env.example .env   # then fill in:
# OPENAI_API_KEY=sk-...
# DATABASE_URL=postgresql+asyncpg://user:pass@host:port/dbname
```

### Commands

#### `generate` — Build a bundle from Postgres

```bash
python main.py generate <bundle_name> [options]

# Examples:
python main.py generate shop_db
python main.py generate shop_db --schema public --output bundles --model gpt-4o-mini
```

| Option | Default | Description |
|--------|---------|-------------|
| `bundle_name` | *(required)* | Bundle directory name under `--output` |
| `--output` | `bundles/` | Root directory for all bundles |
| `--schema` | `public` | Postgres schema to introspect |
| `--dsn` | `DATABASE_URL` env | Override the Postgres connection URL |
| `--model` | `gpt-4o-mini` | OpenAI model for enrichment |

**Output:** `bundles/<bundle_name>/` containing one `.md` per table,
a hand-authored metric concept, four `index.md` files, and `log.md`.

---

#### `validate` — Check §9 conformance

```bash
python main.py validate bundles/shop_db
# ✓ 'bundles/shop_db' is conformant (0 errors).
```

---

#### `ask` — Answer a natural-language question

```bash
python main.py ask "<question>" [options]

# Examples:
python main.py ask "which products had the most orders?"
python main.py ask "show me total shipment value by region" --bundle bundles/shop_db
python main.py ask "top 5 tenants by report count" --dry-run   # show SQL, don't execute
```

| Option | Default | Description |
|--------|---------|-------------|
| `question` | *(required)* | Natural-language question |
| `--bundle` | `bundles/shop_db` | Path to bundle root |
| `--dsn` | `DATABASE_URL` env | Postgres connection URL for execution |
| `--top-k` | `3` | Concepts to retrieve before FK expansion |
| `--model` | `gpt-4o-mini` | OpenAI model for SQL generation |
| `--dry-run` | `false` | Print SQL but skip Postgres execution |

---

## 7. Libraries Used

| Library | Version | Purpose |
|---------|---------|---------|
| `pyyaml` | ≥6.0 | YAML serialisation for frontmatter blocks |
| `python-frontmatter` | ≥1.1 | Round-trip frontmatter parsing in the validator |
| `psycopg2-binary` | ≥2.9 | Synchronous Postgres driver for introspection and SQL execution |
| `python-dotenv` | ≥1.0 | Loads `.env` into the environment at startup |
| `openai` | ≥2.0 | Chat Completions API for enrichment and SQL generation |
| `uv` | *(tool)* | Fast Python package manager; manages venv and lockfile |

All are pure-Python or provide binary wheels — no build toolchain required.

---

## 8. Key Concepts Implemented

### Pluggable Source Adapters (ABC pattern)
`SourceAdapter` in `sources/base.py` is an abstract base class. Any new
data source (CSV, BigQuery, REST API) only needs to implement
`list_tables()`, `get_columns()`, and `sample_rows()` — the rest of the
pipeline is unchanged. The `PostgresAdapter` satisfies this contract using
standard SQL introspection views.

### OKF Bundle-Relative Links
Concept files never use absolute filesystem paths or HTTP URLs to reference
each other. Instead, FK relationships are rendered as `/postgres/tables/orders.md`
— rooted at the bundle. This makes bundles portable across machines and
distributable as tarballs or git repos.

### Structured LLM Output (JSON mode)
The enrichment stage uses `response_format={"type": "json_object"}` to
guarantee the model returns valid JSON even without a schema registry.
Temperature is set to 0.2 (enrichment) and 0.0 (SQL generation) for
consistent, factual output.

### Retrieval-Augmented Generation (RAG) over a file system
The `ask` command implements a lightweight RAG pipeline entirely over
`.md` files — no vector database, no embeddings API. Relevance is scored
by weighted keyword overlap. The one-hop FK expansion ensures that when
you ask about `orders`, `products` (linked via `order.product_id → products.id`)
is automatically included in the context.

### The retrieval mechanism is lexical search, wearing a different outfit

This is the part worth sitting with. My `ask` command's relevance scoring — weighted term overlap over frontmatter fields — is structurally the same thing as the Postgres full-text search I benchmarked in [an earlier project](https://github.com/vishnu-subrahmanian/lexical-vs-semantic-search). Different implementation (Python dict scoring vs. `tsvector`/`ts_rank`), same underlying mechanism: it matches words, not meaning.

In that earlier eval, lexical search scored **0.00 hit@5 on every semantically-phrased query** — it found nothing for "how do I make the agent remember previous turns" because none of those words appeared in the target document. The failure mode transfers directly here: if someone asks the OKF consumer a question using different words than what's in the concept's `description` or `tags`, keyword overlap has no way to bridge that gap. The FK one-hop expansion helps *after* the first concept is found, but it does nothing if the first match fails.

I ran six queries against this bundle — three using vocabulary that appears directly in the LLM-generated descriptions and tags, three paraphrased away from it:

| Query | Kind | Top matched concepts | Verdict |
|---|---|---|---|
| "which products had the most orders" | vocab match | `orders` (9.0), `products` (8.0), `shipments` (4.0) | ✓ correct |
| "show me total shipment value by region" | vocab match | `total_shipment_value` metric, `shipments`, `orders` | ✓ correct |
| "how many reports were generated per tenant" | vocab match | `reports`, `tenants`, `reporting_sessions` | ✓ correct |
| "which items sold the best" | paraphrase | `report_draft_items` (2.0) | ✗ wrong table — "items" matched the word in `report_draft_items`, not orders/products |
| "what merchandise moved the most units last quarter" | paraphrase | *(none)* | ✗ complete miss — zero overlap with any concept |
| "show me delivery performance across geographies" | paraphrase | `verified_queries`, `reports`, `report_sections` | ✗ wrong tables — `shipments` not retrieved at all |

3/3 on vocabulary-matching queries. 0/3 on paraphrased ones — and the two non-zero paraphrase results returned entirely wrong tables with very low scores (2.0–4.0 vs. 8.0–9.0 for true matches), which would produce bad SQL and wrong answers.

The third paraphrase failure is the sharpest illustration: "delivery performance across geographies" is a natural way to ask about shipments, but `shipments.md` has `description: "This table tracks shipment details, including carrier information, delivery status, and delays."` — the word "delivery" does appear there. The scorer missed it because `performance` and `geographies` had zero overlap, the combined score was below the top-3 threshold, and `verified_queries` / `reports` edged it out on incidental word matches. The retrieval isn't just weak on pure synonyms; it's sensitive to the specific word mix in the whole query.


The links-as-relationships mechanism is a genuinely different idea from embeddings, though: pulling `products` into context because `orders.product_id` literally links to it is deterministic and inspectable, where a vector store hopes semantically related chunks land close together and gives you no way to check its reasoning. The concept-retrieval step is where OKF is weakest against RAG; the link-traversal step is where it's arguably stronger.

### Progressive Disclosure
The LLM for SQL generation never sees the full 24-table schema dump.
It only sees the 3–6 concepts the retriever selected. This reduces prompt
size, noise, and hallucination risk — and is the core value proposition
of OKF as a consumption format.

### Abstract Concepts (no `resource` field)
The hand-authored `total_shipment_value.md` has `type: Metric` and no
`resource` field, demonstrating that OKF concepts can describe ideas
(a calculated metric, a business process) rather than physical database
assets. Its body contains a SQL template that the retriever surfaces when
relevant questions are asked.

### Spec Conformance (§9)
The validator enforces the three hard rules from §9, and nothing more:
1. Every non-reserved `.md` must have parseable frontmatter with a non-empty `type`.
2. `index.md` files must not carry frontmatter — except the bundle-root `index.md`, which must declare `okf_version: "0.1"`.
3. `log.md` must be valid UTF-8 (no structural requirement beyond that).

Unknown types, missing optional fields, and broken cross-links are
**not** validation failures — the spec is intentionally permissive.

---

## 9. OKF Spec Conformance Points

| Spec Section | Requirement | Implementation |
|---|---|---|
| §3 | Bundle is a directory tree of `.md` files | `bundles/shop_db/` written by `write_concept()` |
| §3.1 | `index.md` and `log.md` are reserved | Validator rejects concept files with these names |
| §4.1 | `type` is the only required frontmatter field | `Concept.__post_init__` raises if `type` is empty |
| §4.1 | Links use bundle-relative paths | `linker.bundle_relative_link()` + inline `/postgres/tables/x.md` in FK notes |
| §6 | Root `index.md` may declare `okf_version` | `write_root_index()` always writes `okf_version: "0.1"` |
| §6 | Non-root `index.md` carries no frontmatter | `write_subdir_index()` never writes a `---` block |
| §7 | `log.md` uses ISO 8601 date headings, newest-first | `append_log_entry()` prepends `## YYYY-MM-DD` |
| §9 | Conformance check is permissive | `validate_bundle()` returns `ValidationError` list, never raises |
