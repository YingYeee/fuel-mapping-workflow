"""Path helpers."""

from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "data" / "outputs" / "default"


def display_path(path: Path, root: Path = PROJECT_ROOT) -> str:
    """Show project paths as relative paths, and external paths as absolute paths."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def resolve_project_path(path_text: str, root: Path = PROJECT_ROOT) -> Path:
    """Resolve relative catalogue paths against the project root."""
    path = Path(path_text)
    if path.is_absolute():
        return path
    return root / path
