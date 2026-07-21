"""OKF bundle writer.

Serialises Concept objects to disk and manages the two reserved
files (index.md, log.md) per the OKF spec:

  §3   — bundle structure, reserved filenames
  §4.1 — frontmatter fields
  §6   — index.md conventions
  §7   — log.md conventions
"""

from __future__ import annotations

import textwrap
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from okf_core.models import BundleConfig, Concept

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _build_frontmatter(data: dict[str, Any]) -> str:
    """Return a YAML frontmatter block (including the --- delimiters)."""
    return "---\n" + yaml.dump(data, allow_unicode=True, sort_keys=False) + "---\n"


def _concept_to_frontmatter_dict(concept: Concept) -> dict[str, Any]:
    """Convert a Concept to the ordered dict written into frontmatter.

    `type` is always first (required field). Optional fields are only
    included when non-empty so the serialised files stay clean.
    """
    fm: dict[str, Any] = {"type": concept.type}

    if concept.title:
        fm["title"] = concept.title
    if concept.description:
        fm["description"] = concept.description
    if concept.resource:
        fm["resource"] = concept.resource
    if concept.tags:
        fm["tags"] = concept.tags
    if concept.timestamp is not None:
        ts = concept.timestamp
        fm["timestamp"] = (
            ts.isoformat() if isinstance(ts, datetime) else ts.isoformat()
        )
    # Merge any producer-defined extra fields last.
    fm.update(concept.extra)
    return fm


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def write_concept(concept: Concept, path: Path) -> None:
    """Write *concept* to *path* as a frontmatter + body markdown file.

    Creates parent directories as needed.  Overwrites an existing file.

    Parameters
    ----------
    concept:
        The concept to serialise.
    path:
        Absolute or relative destination path (should end in `.md`).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fm_dict = _concept_to_frontmatter_dict(concept)
    content = _build_frontmatter(fm_dict)
    if concept.body:
        content += "\n" + concept.body.rstrip() + "\n"

    path.write_text(content, encoding="utf-8")


def write_root_index(
    bundle_root: Path,
    sections: dict[str, list[tuple[str, str]]],
    bundle_name: str = "",
) -> None:
    """Write the bundle root ``index.md``.

    The root index is the **only** index file that may carry frontmatter
    per the OKF spec; it declares ``okf_version: "0.1"``.

    Parameters
    ----------
    bundle_root:
        Filesystem path to the bundle root directory.
    sections:
        Mapping of section heading → list of ``(label, bundle_relative_link)``
        tuples, e.g. ``{"Tables": [("orders", "/tables/orders.md")]}``.
    bundle_name:
        Optional heading for the index body.
    """
    bundle_root = Path(bundle_root)
    bundle_root.mkdir(parents=True, exist_ok=True)

    fm = _build_frontmatter({"okf_version": "0.1"})

    lines: list[str] = []
    if bundle_name:
        lines.append(f"# {bundle_name}\n")

    for section_heading, entries in sections.items():
        lines.append(f"\n## {section_heading}\n")
        for label, link in entries:
            lines.append(f"- [{label}]({link})")

    body = "\n".join(lines) + "\n" if lines else ""
    (bundle_root / "index.md").write_text(fm + "\n" + body, encoding="utf-8")


def write_subdir_index(
    dir_path: Path,
    entries: list[tuple[str, str]],
    heading: str = "",
) -> None:
    """Write a subdirectory ``index.md`` with **no frontmatter**.

    Per the spec, only the bundle-root index.md may carry frontmatter;
    all other index.md files are plain markdown link listings.

    Parameters
    ----------
    dir_path:
        Directory where ``index.md`` should be written.
    entries:
        List of ``(label, bundle_relative_link)`` tuples.
    heading:
        Optional H1 heading for the listing.
    """
    dir_path = Path(dir_path)
    dir_path.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    if heading:
        lines.append(f"# {heading}\n")
    for label, link in entries:
        lines.append(f"- [{label}]({link})")

    content = "\n".join(lines) + "\n"
    (dir_path / "index.md").write_text(content, encoding="utf-8")


def append_log_entry(
    bundle_root: Path,
    entry_text: str,
    entry_date: date | None = None,
) -> None:
    """Prepend a date-headed entry to ``log.md`` (newest-first, §7).

    If ``log.md`` does not exist it is created.  The date heading uses
    the ISO 8601 ``YYYY-MM-DD`` format.

    Parameters
    ----------
    bundle_root:
        Filesystem path to the bundle root directory.
    entry_text:
        Markdown prose to write under the date heading.
    entry_date:
        Date for the heading.  Defaults to today (UTC).
    """
    bundle_root = Path(bundle_root)
    bundle_root.mkdir(parents=True, exist_ok=True)

    if entry_date is None:
        entry_date = date.today()

    date_str = entry_date.isoformat()
    new_entry = f"## {date_str}\n\n{textwrap.dedent(entry_text).strip()}\n"

    log_path = bundle_root / "log.md"
    if log_path.exists():
        existing = log_path.read_text(encoding="utf-8")
        content = new_entry + "\n" + existing
    else:
        content = new_entry + "\n"

    log_path.write_text(content, encoding="utf-8")
