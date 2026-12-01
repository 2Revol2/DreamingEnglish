import httpx
import pytest

from dreaming_bot.youtube import YouTubeClient, YouTubeError, best_thumbnail, parse_video_item
from dreaming_bot.youtube_ids import ChannelRef


def video_item(video_id, duration="PT10M", live="none", title=None, thumbs=None):
    return {
        "id": video_id,
        "snippet": {
            "title": title or f"Video {video_id}",
            "channelId": "UCchan",
            "channelTitle": "Chan",
            "publishedAt": "2026-10-01T12:00:00Z",
            "liveBroadcastContent": live,
            "thumbnails": thumbs
            or {
                "default": {"url": f"https://i.ytimg.com/vi/{video_id}/default.jpg"},
                "high": {"url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"},
            },
        },
        "contentDetails": {"duration": duration},
    }


def make_client(handler):
    return YouTubeClient("KEY", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_best_thumbnail_order():
    assert best_thumbnail({"default": {"url": "d"}, "high": {"url": "h"}, "maxres": {"url": "m"}}) == "m"
    assert best_thumbnail({"default": {"url": "d"}, "high": {"url": "h"}}) == "h"
    assert best_thumbnail({"default": {"url": "d"}}) == "d"
    assert best_thumbnail({}) is None
    assert best_thumbnail(None) is None


def test_parse_video_item():
    info = parse_video_item(video_item("abcdefghijk", "PT1H2M3S"))
    assert info.youtube_id == "abcdefghijk"
    assert info.duration == 3723
    assert info.thumbnail.endswith("/hqdefault.jpg")
    assert info.published_at.year == 2026
    assert info.live_broadcast_content == "none"


def test_parse_video_item_missing_duration():
    item = video_item("abcdefghijk")
    item["contentDetails"] = {}
    assert parse_video_item(item) is None


async def test_resolve_channel_by_handle():
    seen = {}

    def handler(request: httpx.Request):
        seen.update(request.url.params)
        assert request.url.path.endswith("/channels")
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "UCz4tgANd4yy8Oe0iXCdSWfA",
                        "snippet": {
                            "title": "English with Lucy",
                            "customUrl": "@englishwithlucy",
                            "thumbnails": {"high": {"url": "https://yt3/x.jpg"}},
                        },
                        "contentDetails": {"relatedPlaylists": {"uploads": "UUz4tgANd4yy8Oe0iXCdSWfA"}},
                    }
                ]
            },
        )

    client = make_client(handler)
    info = await client.resolve_channel(ChannelRef("handle", "@EnglishWithLucy"))
    assert seen["forHandle"] == "@EnglishWithLucy"
    assert seen["key"] == "KEY"
    assert info.youtube_channel_id == "UCz4tgANd4yy8Oe0iXCdSWfA"
    assert info.uploads_playlist_id == "UUz4tgANd4yy8Oe0iXCdSWfA"
    assert info.handle == "@englishwithlucy"


async def test_resolve_channel_not_found():
    client = make_client(lambda r: httpx.Response(200, json={"pageInfo": {"totalResults": 0}}))
    assert await client.resolve_channel(ChannelRef("id", "UC" + "x" * 22)) is None


async def test_api_error_message():
    client = make_client(
        lambda r: httpx.Response(403, json={"error": {"message": "quotaExceeded", "code": 403}})
    )
    with pytest.raises(YouTubeError, match="quotaExceeded"):
        await client.playlist_video_ids("UUx")


async def test_network_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    with pytest.raises(YouTubeError, match="network"):
        await make_client(handler).playlist_video_ids("UUx")


async def test_playlist_video_ids():
    def handler(request):
        assert request.url.params["playlistId"] == "UUx"
        return httpx.Response(
            200,
            json={
                "items": [
                    {"contentDetails": {"videoId": "aaaaaaaaaaa"}},
                    {"contentDetails": {"videoId": "bbbbbbbbbbb"}},
                    {"contentDetails": {}},
                ]
            },
        )

    assert await make_client(handler).playlist_video_ids("UUx") == ["aaaaaaaaaaa", "bbbbbbbbbbb"]


async def test_get_videos_batches_and_keeps_order():
    ids = [f"v{i:010d}" for i in range(120)]
    calls = []

    def handler(request):
        batch = request.url.params["id"].split(",")
        calls.append(len(batch))
        # API returns items in arbitrary order and omits private videos
        items = [video_item(v) for v in reversed(batch) if v != "v0000000005"]
        return httpx.Response(200, json={"items": items})

    videos = await make_client(handler).get_videos(ids)
    assert calls == [50, 50, 20]
    assert [v.youtube_id for v in videos] == [v for v in ids if v != "v0000000005"]
