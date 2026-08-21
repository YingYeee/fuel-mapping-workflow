"""Runtime helpers."""

from __future__ import annotations

from datetime import datetime, timezone


def utc_run_id() -> str:
    """Create a compact UTC run identifier."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("-", "").replace(":", "")
