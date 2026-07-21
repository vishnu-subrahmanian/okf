"""OKF §9 conformance validator.

Walks a bundle directory and checks every .md file against the rules
defined in §9 of the OKF spec.  The validator is deliberately permissive:

  PASS conditions (errors returned as ValidationError objects, not raises):
    - Every non-reserved .md file must have parseable YAML frontmatter
      with a non-empty ``type`` field.
    - ``index.md`` files must NOT have frontmatter, EXCEPT the bundle-root
      ``index.md`` which must carry ``okf_version``.
    - ``log.md`` files must be valid UTF-8 (no frontmatter requirement).

  NOT failures per spec §9:
    - Unknown ``type`` values.
    - Missing optional fields (title, description, resource, tags, …).
    - Broken cross-concept links.
    - Missing index.md / log.md files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import yaml

# Matches a YAML frontmatter block at the very start of a file.
_FRONTMATTER_RE = re.compile(
    r"^---[ \t]*\r?\n(.*?)^---[ \t]*\r?\n",
    re.MULTILINE | re.DOTALL,
)

_RESERVED = {"index.md", "log.md"}


@dataclass
class ValidationError:
    """A single conformance failure found during validation."""

    path: Path
    message: str

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.path}: {self.message}"


def _parse_frontmatter(text: str) -> dict | None:
    """Return parsed frontmatter dict, or None if absent / unparseable."""
    m = _FRONTMATTER_RE.match(text)
    if m is None:
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _has_frontmatter_block(text: str) -> bool:
    return _FRONTMATTER_RE.match(text) is not None


def validate_bundle(bundle_root: Path) -> list[ValidationError]:
    """Validate all ``.md`` files inside *bundle_root*.

    Parameters
    ----------
    bundle_root:
        Root directory of the OKF bundle to validate.

    Returns
    -------
    list[ValidationError]
        Empty list means fully conformant.  Each item describes one
        non-conformance.  The validator never raises on unknown types,
        broken links, or missing optional fields.
    """
    bundle_root = Path(bundle_root).resolve()
    if not bundle_root.is_dir():
        return [ValidationError(bundle_root, "Bundle root is not a directory.")]

    errors: list[ValidationError] = []
    root_index = bundle_root / "index.md"

    for md_path in sorted(bundle_root.rglob("*.md")):
        rel = md_path.relative_to(bundle_root)
        filename = md_path.name

        try:
            text = md_path.read_text(encoding="utf-8")
        except OSError as exc:
            errors.append(ValidationError(md_path, f"Cannot read file: {exc}"))
            continue

        # ------------------------------------------------------------------ #
        # log.md — only UTF-8 validity required (already guaranteed by read). #
        # ------------------------------------------------------------------ #
        if filename == "log.md":
            continue  # valid — no frontmatter requirement

        # ------------------------------------------------------------------ #
        # index.md handling                                                    #
        # ------------------------------------------------------------------ #
        if filename == "index.md":
            if md_path == root_index:
                # Root index.md MUST have parseable frontmatter (okf_version).
                fm = _parse_frontmatter(text)
                if fm is None:
                    errors.append(
                        ValidationError(
                            md_path,
                            "Root index.md must have a parseable YAML frontmatter block.",
                        )
                    )
                elif "okf_version" not in fm:
                    errors.append(
                        ValidationError(
                            md_path,
                            "Root index.md frontmatter must declare 'okf_version'.",
                        )
                    )
            else:
                # Non-root index.md must NOT have frontmatter.
                if _has_frontmatter_block(text):
                    errors.append(
                        ValidationError(
                            md_path,
                            "Non-root index.md must not have a frontmatter block.",
                        )
                    )
            continue

        # ------------------------------------------------------------------ #
        # Concept documents — must have parseable frontmatter with type.      #
        # ------------------------------------------------------------------ #
        fm = _parse_frontmatter(text)
        if fm is None:
            errors.append(
                ValidationError(
                    md_path,
                    "Concept document must have a parseable YAML frontmatter block.",
                )
            )
            continue

        concept_type = fm.get("type")
        if not concept_type or not str(concept_type).strip():
            errors.append(
                ValidationError(
                    md_path,
                    "Concept document frontmatter must contain a non-empty 'type' field (§4.1).",
                )
            )

    return errors
