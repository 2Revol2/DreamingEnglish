import pytest

from dreaming_bot.durations import format_duration, parse_iso_duration


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("PT1H2M3S", 3723),
        ("PT15M", 900),
        ("PT45S", 45),
        ("PT1H", 3600),
        ("PT10M0S", 600),
        ("P0D", 0),
        ("P1DT2H", 93600),
        ("PT1M30.5S", 90),
    ],
)
def test_parse_iso_duration(value, expected):
    assert parse_iso_duration(value) == expected


@pytest.mark.parametrize("value", ["", "P", "PT", "1H2M", "PT1X", "P1DT"])
def test_parse_iso_duration_invalid(value):
    with pytest.raises(ValueError):
        parse_iso_duration(value)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0:00"), (5, "0:05"), (125, "2:05"), (3600, "1:00:00"), (3723, "1:02:03")],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected
