"""Video level detection from a title.

Levels are stored as the prod enum values ("VideoLevel" in Postgres).
"""

from __future__ import annotations

import re

SUPER_BEGINNER = "SUPER_BEGINNER"
BEGINNER = "BEGINNER"
INTERMEDIATE = "INTERMEDIATE"
ADVANCED = "ADVANCED"

LEVELS: tuple[str, ...] = (SUPER_BEGINNER, BEGINNER, INTERMEDIATE, ADVANCED)

# Human labels match the site's Prisma enum names.
LEVEL_LABELS: dict[str, str] = {
    SUPER_BEGINNER: "Superbeginner",
    BEGINNER: "Beginner",
    INTERMEDIATE: "Intermediate",
    ADVANCED: "Advanced",
}

# Single-letter codes used in callback_data.
LEVEL_CODES: dict[str, str] = {
    SUPER_BEGINNER: "S",
    BEGINNER: "B",
    INTERMEDIATE: "I",
    ADVANCED: "A",
}
CODE_TO_LEVEL: dict[str, str] = {code: level for level, code in LEVEL_CODES.items()}

# Order matters: super beginner / pre-A1 are matched first and blanked out, so that
# "Super Beginner" does not also count as "Beginner" and "pre-A1" not as "A1".
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        SUPER_BEGINNER,
        re.compile(r"\bsuper[\s_-]*beginners?\b|\bpre[\s_-]*a1\b|\ba0\b", re.IGNORECASE),
    ),
    (BEGINNER, re.compile(r"\bbeginners?\b|\belementary\b|\ba[12]\b", re.IGNORECASE)),
    (INTERMEDIATE, re.compile(r"\bintermediate\b|\bb[12]\b", re.IGNORECASE)),
    (ADVANCED, re.compile(r"\badvanced\b|\bc[12]\b", re.IGNORECASE)),
)


def detect_level(title: str) -> str | None:
    """Return the prod level for a title, or None if absent or ambiguous."""
    found: set[str] = set()
    text = title
    for level, pattern in _PATTERNS:
        if pattern.search(text):
            found.add(level)
            text = pattern.sub(lambda m: " " * len(m.group(0)), text)
    if len(found) == 1:
        return found.pop()
    return None


def is_valid_level(value: str | None) -> bool:
    return value in LEVELS
