"""OKF data models.

Implements the Concept (§4.1) and BundleConfig container.
No LLM calls; no source-specific logic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass
class Concept:
    """A single unit of knowledge within a bundle (one .md file).

    Attributes
    ----------
    type:
        REQUIRED per §4.1. Short string identifying the kind of concept,
        e.g. "Table", "Metric", "API Endpoint". Not centrally registered.
    title:
        Human-readable display name. Consumers may derive from filename
        when absent.
    description:
        Single sentence summarising the concept. Used by index generators.
    resource:
        Canonical URI for the underlying asset. Absent for abstract
        concepts (metrics, business processes, etc.).
    tags:
        Flat list of string labels.
    timestamp:
        ISO 8601 last-modified datetime.
    body:
        Free-form markdown body that follows the frontmatter block.
    extra:
        Arbitrary producer-defined key/value pairs that are serialised
        into the frontmatter alongside the standard fields.
    """

    type: str  # noqa: A003 — mirrors spec field name
    title: str = ""
    description: str = ""
    resource: str = ""
    tags: list[str] = field(default_factory=list)
    timestamp: datetime | None = None
    body: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.type or not self.type.strip():
            raise ValueError("Concept.type must be a non-empty string (§4.1).")


@dataclass
class BundleConfig:
    """Metadata describing a knowledge bundle.

    Attributes
    ----------
    name:
        Human-readable name for the bundle (used in root index heading).
    root:
        Filesystem path to the bundle root directory.
    """

    name: str
    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root)
