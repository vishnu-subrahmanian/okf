"""Bundle retriever.

Loads an OKF bundle, scores every concept against a natural-language
query using keyword overlap (no external embeddings required), and
expands the selection one hop along bundle-relative links so that
FK-joined tables are automatically included.

Algorithm
---------
1. Walk every non-reserved .md file in the bundle.
2. Tokenise the query; score each concept by weighted keyword overlap:
     title  × 3 | description × 2 | tags × 2 | body × 1
3. Take the top-k concepts by score.
4. Follow bundle-relative links inside those concepts (one hop) to pull
   in FK-related tables — this is where "links as relationships" pays off.
5. Return the deduplicated, ordered list of ConceptMatch objects.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_RESERVED = {"index.md", "log.md"}

# Matches YAML frontmatter at the very start of a file.
_FM_RE = re.compile(
    r"^---[ \t]*\r?\n(.*?)^---[ \t]*\r?\n",
    re.MULTILINE | re.DOTALL,
)

# Bundle-relative markdown links: [label](/some/path.md)
_LINK_RE = re.compile(r"\[[^\]]+\]\((/[^)]+\.md)\)")

# Common English stop words — excluded from keyword scoring.
_STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "of", "in", "to", "for", "and", "or", "with", "from", "that",
    "this", "which", "how", "what", "where", "who", "when", "by",
    "at", "on", "as", "it", "its", "not", "all", "each", "more",
    "most", "last", "has", "have", "had", "do", "does", "did",
}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class ConceptMatch:
    """A concept document that matched the retrieval query.

    Attributes
    ----------
    path:
        Absolute filesystem path to the .md file.
    concept_id:
        Bundle-relative path without the .md suffix
        (e.g. ``postgres/tables/orders``).
    score:
        Keyword overlap score. Higher = more relevant.
    frontmatter:
        Parsed YAML frontmatter dict.
    body:
        Markdown body (everything after the closing ---).
    is_expansion:
        True if this concept was pulled in via a one-hop FK link rather
        than by direct query relevance.
    """

    path: Path
    concept_id: str
    score: float
    frontmatter: dict[str, Any]
    body: str
    is_expansion: bool = False

    @property
    def title(self) -> str:
        return str(self.frontmatter.get("title", self.concept_id.split("/")[-1]))

    @property
    def description(self) -> str:
        return str(self.frontmatter.get("description", ""))

    @property
    def tags(self) -> list[str]:
        return list(self.frontmatter.get("tags", []))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> set[str]:
    """Lowercase, split on non-alphanumeric chars, remove stop words."""
    tokens = re.sub(r"[^a-z0-9_]", " ", text.lower()).split()
    return {t for t in tokens if t not in _STOP_WORDS and len(t) > 1}


def _score_concept(query_tokens: set[str], fm: dict[str, Any], body: str) -> float:
    """Weighted keyword overlap between query and concept fields."""
    title_score = 3.0 * len(query_tokens & _tokenize(str(fm.get("title", ""))))
    desc_score = 2.0 * len(query_tokens & _tokenize(str(fm.get("description", ""))))
    tag_score = 2.0 * len(query_tokens & _tokenize(" ".join(fm.get("tags", []))))
    body_score = 1.0 * len(query_tokens & _tokenize(body))
    return title_score + desc_score + tag_score + body_score


def _load_concept(path: Path, bundle_root: Path) -> ConceptMatch | None:
    """Parse a concept file; return None if it has no valid frontmatter."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None

    m = _FM_RE.match(text)
    if m is None:
        return None

    try:
        fm: dict[str, Any] = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        fm = {}

    if not isinstance(fm, dict):
        return None

    body = text[m.end():]
    concept_id = str(path.relative_to(bundle_root).with_suffix(""))
    return ConceptMatch(
        path=path,
        concept_id=concept_id,
        score=0.0,
        frontmatter=fm,
        body=body,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def retrieve(
    query: str,
    bundle_root: Path,
    top_k: int = 3,
) -> list[ConceptMatch]:
    """Return the most relevant concepts for *query* from the bundle.

    Parameters
    ----------
    query:
        Natural-language question (e.g. "which products had the most orders?").
    bundle_root:
        Root directory of the OKF bundle.
    top_k:
        Number of directly-matching concepts to keep before one-hop expansion.

    Returns
    -------
    list[ConceptMatch]
        Directly-matched concepts first (ordered by score descending), then
        one-hop FK expansions.  Concepts with zero score are excluded.
    """
    bundle_root = Path(bundle_root).resolve()
    query_tokens = _tokenize(query)

    # --- Step 1: load and score every concept document --------------------
    all_concepts: dict[str, ConceptMatch] = {}
    print("all_concepts", all_concepts)
    print("bundle_root", [str(x) for x in bundle_root.rglob("*.md")])
    
    for md_path in bundle_root.rglob("*.md"):
        if md_path.name in _RESERVED:
            continue
        match = _load_concept(md_path, bundle_root)
        if match is None:
            continue
        match.score = _score_concept(query_tokens, match.frontmatter, match.body)
        all_concepts[match.concept_id] = match
    # print(all_concepts)
    # --- Step 2: pick top-k by score --------------------------------------
    ranked = sorted(
        (m for m in all_concepts.values() if m.score > 0),
        key=lambda m: m.score,
        reverse=True,
    )
    selected: dict[str, ConceptMatch] = {m.concept_id: m for m in ranked[:top_k]}

    # --- Step 3: one-hop expansion via bundle-relative FK links -----------
    expansions: dict[str, ConceptMatch] = {}
    for match in list(selected.values()):
        for link in _LINK_RE.findall(match.body):
            # link looks like "/postgres/tables/orders.md"
            linked_id = link.lstrip("/").removesuffix(".md")
            if linked_id not in selected and linked_id in all_concepts:
                neighbor = all_concepts[linked_id]
                neighbor.is_expansion = True
                expansions[linked_id] = neighbor

    return list(selected.values()) + list(expansions.values())



if __name__ == "__main__":
    bundle_root = Path("bundles/shop_db")
    query = "which product has had the most orders"
    matches = retrieve(query, bundle_root, top_k=4)
    for match in matches:
        print(match.concept_id, match.score, match.is_expansion)

    