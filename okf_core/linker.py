"""OKF bundle linker.

Helpers for producing bundle-relative links between concept files, as
required by the spec (§4 — Links use bundle-relative paths, not absolute
filesystem paths or HTTP URLs).

A bundle-relative link always starts with ``/`` and is resolved from the
bundle root, e.g. ``/tables/orders.md``.
"""

from __future__ import annotations

from pathlib import Path


def bundle_relative_link(
    target_path: Path,
    bundle_root: Path,
) -> str:
    """Return the bundle-relative link string for *target_path*.

    Parameters
    ----------
    target_path:
        Absolute (or bundle-root-relative) filesystem path to the target
        concept file, e.g. ``/my/bundle/tables/orders.md``.
    bundle_root:
        Absolute filesystem path to the bundle root directory,
        e.g. ``/my/bundle``.

    Returns
    -------
    str
        A bundle-relative path starting with ``/``,
        e.g. ``/tables/orders.md``.

    Raises
    ------
    ValueError
        If *target_path* is not inside *bundle_root*.

    Examples
    --------
    >>> bundle_relative_link(
    ...     Path("/bundles/shop/tables/orders.md"),
    ...     Path("/bundles/shop"),
    ... )
    '/tables/orders.md'
    """
    target_path = Path(target_path).resolve()
    bundle_root = Path(bundle_root).resolve()

    try:
        rel = target_path.relative_to(bundle_root)
    except ValueError as exc:
        raise ValueError(
            f"target_path {target_path!r} is not inside bundle_root {bundle_root!r}."
        ) from exc

    return "/" + rel.as_posix()


def markdown_link(label: str, target_path: Path, bundle_root: Path) -> str:
    """Return a complete markdown link ``[label](/rel/path.md)``.

    Parameters
    ----------
    label:
        Display text for the link.
    target_path:
        Absolute filesystem path to the concept file.
    bundle_root:
        Absolute filesystem path to the bundle root.
    """
    link = bundle_relative_link(target_path, bundle_root)
    return f"[{label}]({link})"
