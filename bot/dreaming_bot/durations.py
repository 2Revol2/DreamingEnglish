"""ISO 8601 durations (YouTube contentDetails.duration) and human formatting."""

from __future__ import annotations

import re

_ISO_DURATION = re.compile(
    r"^P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$"
)


def parse_iso_duration(value: str) -> int:
    """'PT1H2M3S' -> 3723. Raises ValueError for malformed input."""
    match = _ISO_DURATION.match(value.strip()) if value else None
    if not match or value.strip() in ("P", "PT") or value.strip().endswith("T"):
        raise ValueError(f"Invalid ISO 8601 duration: {value!r}")
    parts = {k: float(v) if v else 0.0 for k, v in match.groupdict().items()}
    total = (
        parts["weeks"] * 7 * 86400
        + parts["days"] * 86400
        + parts["hours"] * 3600
        + parts["minutes"] * 60
        + parts["seconds"]
    )
    return int(total)


def format_duration(seconds: int) -> str:
    """3723 -> '1:02:03', 125 -> '2:05'."""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
