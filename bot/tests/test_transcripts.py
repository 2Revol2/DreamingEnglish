from dataclasses import dataclass

import pytest
from youtube_transcript_api import IpBlocked, RequestBlocked, TranscriptsDisabled

from dreaming_bot import transcripts
from dreaming_bot.transcripts import clean_transcript, fetch_transcript, truncate


@dataclass
class Snippet:
    text: str


class FakeTranscript:
    def __init__(self, language_code, is_generated, texts):
        self.language_code = language_code
        self.is_generated = is_generated
        self._texts = texts

    def fetch(self):
        return [Snippet(t) for t in self._texts]


def install_fake_api(monkeypatch, list_result=None, error=None):
    created = {}

    class FakeApi:
        def __init__(self, proxy_config=None, http_client=None):
            created["proxy"] = proxy_config

        def list(self, video_id):
            if error:
                raise error
            return list_result

    monkeypatch.setattr(transcripts, "YouTubeTranscriptApi", FakeApi)
    return created


def test_clean_transcript():
    assert clean_transcript(["[Music]", "Hello\nthere,", "  how are  you?", "[Applause]"]) == (
        "Hello there, how are you?"
    )


def test_truncate_on_word_boundary():
    text = "word " * 20_000
    out = truncate(text, 50_000)
    assert len(out) <= 50_000
    assert out.endswith("word")


def test_truncate_short_text_unchanged():
    assert truncate("abc", 10) == "abc"


async def test_prefers_manual_english(monkeypatch):
    install_fake_api(
        monkeypatch,
        [
            FakeTranscript("de", False, ["Hallo"]),
            FakeTranscript("en", True, ["auto"]),
            FakeTranscript("en-GB", False, ["manual", "british"]),
        ],
    )
    result = await fetch_transcript("abcdefghijk")
    assert result.status == "OK"
    assert result.text == "manual british"


async def test_falls_back_to_generated(monkeypatch):
    install_fake_api(
        monkeypatch, [FakeTranscript("fr", False, ["Bonjour"]), FakeTranscript("en", True, ["auto text"])]
    )
    result = await fetch_transcript("abcdefghijk")
    assert result.status == "OK"
    assert result.text == "auto text"


async def test_no_english_is_none(monkeypatch):
    install_fake_api(monkeypatch, [FakeTranscript("es", False, ["Hola"])])
    assert (await fetch_transcript("abcdefghijk")).status == "NONE"


async def test_empty_text_is_none(monkeypatch):
    install_fake_api(monkeypatch, [FakeTranscript("en", False, ["[Music]", " "])])
    assert (await fetch_transcript("abcdefghijk")).status == "NONE"


async def test_disabled_is_none(monkeypatch):
    install_fake_api(monkeypatch, error=TranscriptsDisabled("abcdefghijk"))
    assert (await fetch_transcript("abcdefghijk")).status == "NONE"


@pytest.mark.parametrize(
    ("error", "blocked"),
    [
        (RequestBlocked("abcdefghijk"), True),
        (IpBlocked("abcdefghijk"), True),
        (ConnectionError("down"), False),
    ],
)
async def test_errors_are_failed(monkeypatch, error, blocked):
    install_fake_api(monkeypatch, error=error)
    result = await fetch_transcript("abcdefghijk")
    assert result.status == "FAILED"
    assert result.error
    assert result.blocked is blocked


async def test_proxy_config(monkeypatch):
    created = install_fake_api(monkeypatch, [FakeTranscript("en", False, ["hi"])])
    await fetch_transcript("abcdefghijk", proxy_url="http://user:pw@proxy:8080")
    assert created["proxy"].http_url == "http://user:pw@proxy:8080"
    assert created["proxy"].https_url == "http://user:pw@proxy:8080"
