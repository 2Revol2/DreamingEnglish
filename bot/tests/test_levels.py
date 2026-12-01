import pytest

from dreaming_bot.levels import (
    ADVANCED,
    BEGINNER,
    INTERMEDIATE,
    SUPER_BEGINNER,
    detect_level,
)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # Super beginner (must win over "beginner")
        ("Super Beginner English: At the Supermarket", SUPER_BEGINNER),
        ("SUPERBEGINNER - My Morning Routine", SUPER_BEGINNER),
        ("Super-beginners story time", SUPER_BEGINNER),
        ("English for Pre-A1 learners | Colors", SUPER_BEGINNER),
        ("Easy English A0 - Numbers 1 to 10", SUPER_BEGINNER),
        ("Super Beginner Spanish... er, English (pre-A1)", SUPER_BEGINNER),
        # Beginner
        ("Beginner English Listening Practice - Daily Life", BEGINNER),
        ("Learn English for Beginners | Shopping", BEGINNER),
        ("Elementary English Conversation at a Cafe", BEGINNER),
        ("A1 English Listening Practice", BEGINNER),
        ("English Story (A2) - The Lost Dog", BEGINNER),
        ("A1-A2 English Practice", BEGINNER),
        # Intermediate
        ("Intermediate English: Talking about Travel", INTERMEDIATE),
        ("B1 English Listening | Daily Conversation", INTERMEDIATE),
        ("Upper-Intermediate English Podcast", INTERMEDIATE),
        ("b2 level vocabulary", INTERMEDIATE),
        # Advanced
        ("Advanced English Vocabulary for IELTS", ADVANCED),
        ("C1 Advanced listening practice", ADVANCED),
        ("Learn English (C2) – Idioms", ADVANCED),
        # Ambiguous -> None
        ("A2–B1 English Listening Practice", None),
        ("Beginner to Intermediate English Podcast", None),
        ("Super Beginner and Beginner vocabulary", None),
        ("From B2 to C1 in 6 months", None),
        # Nothing -> None
        ("How I learned English in 1 year", None),
        ("Vlog: a day in New York", None),
        # CEFR codes only as separate words
        ("A1C test results explained", None),
        ("The B2B sales podcast", None),
        ("Flight BA1234 vlog", None),
        ("Super Bowl highlights", None),
    ],
)
def test_detect_level(title, expected):
    assert detect_level(title) == expected
