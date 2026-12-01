import pytest

from dreaming_bot.youtube_ids import (
    ChannelRef,
    canonical_video_url,
    extract_video_id,
    parse_channel_ref,
)

VID = "FO-4eJwv1iE"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={VID}",
        f"https://youtube.com/watch?v={VID}&t=42s",
        f"https://www.youtube.com/watch?v={VID}&list=PLUCskyzT0rc7w8S71oh0u1DDcOR2YhsOT&index=5",
        f"https://m.youtube.com/watch?feature=share&v={VID}",
        f"https://youtu.be/{VID}",
        f"https://youtu.be/{VID}?si=KMA-rwQthWFFRG9K",
        f"youtu.be/{VID}",
        f"https://www.youtube.com/embed/{VID}?autoplay=1",
        f"https://www.youtube-nocookie.com/embed/{VID}",
        f"https://www.youtube.com/shorts/{VID}",
        f"https://www.youtube.com/live/{VID}?feature=share",
        f"http://www.youtube.com/v/{VID}",
        f"  {VID}  ",
    ],
)
def test_extract_video_id(url):
    assert extract_video_id(url) == VID


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "https://vimeo.com/123456",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/@EnglishWithLucy",
        "https://example.com/watch?v=FO-4eJwv1iE",
        "not a url at all",
    ],
)
def test_extract_video_id_invalid(url):
    assert extract_video_id(url) is None


def test_canonical_video_url_roundtrip():
    url = canonical_video_url(VID)
    assert url == f"https://www.youtube.com/watch?v={VID}"
    assert extract_video_id(url) == VID


CHANNEL_ID = "UCz4tgANd4yy8Oe0iXCdSWfA"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (CHANNEL_ID, ChannelRef("id", CHANNEL_ID)),
        (f"https://www.youtube.com/channel/{CHANNEL_ID}", ChannelRef("id", CHANNEL_ID)),
        (f"youtube.com/channel/{CHANNEL_ID}/videos", ChannelRef("id", CHANNEL_ID)),
        ("@EnglishWithLucy", ChannelRef("handle", "@EnglishWithLucy")),
        ("https://www.youtube.com/@EnglishWithLucy", ChannelRef("handle", "@EnglishWithLucy")),
        ("https://youtube.com/@bbclearningenglish/videos", ChannelRef("handle", "@bbclearningenglish")),
        ("https://m.youtube.com/@dreaming.english", ChannelRef("handle", "@dreaming.english")),
        ("https://www.youtube.com/user/bbclearningenglish", ChannelRef("username", "bbclearningenglish")),
        ("https://www.youtube.com/c/EnglishWithLucy", ChannelRef("handle", "@EnglishWithLucy")),
    ],
)
def test_parse_channel_ref(value, expected):
    assert parse_channel_ref(value) == expected


@pytest.mark.parametrize(
    "value",
    [None, "", "EnglishWithLucy", "https://vimeo.com/@someone", "https://www.youtube.com/", "UC123"],
)
def test_parse_channel_ref_invalid(value):
    assert parse_channel_ref(value) is None
