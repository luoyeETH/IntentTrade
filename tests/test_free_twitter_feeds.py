"""Tests for free low-frequency Twitter feeds: Syndication, RSS, Fallback, Bird recovery."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from intent_trade.config import Settings, TwitterConfig
from intent_trade.models.domain import SocialPost
from intent_trade.twitter.client import (
    BirdSocialFeed,
    FallbackSocialFeed,
    RssSocialFeed,
    SocialFeed,
    SyndicationSocialFeed,
    create_social_feed,
)


def test_syndication_feed_parses_next_data_and_handles_429(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "props": {
            "pageProps": {
                "timeline": {
                    "entries": [
                        {
                            "type": "tweet",
                            "content": {
                                "tweet": {
                                    "id_str": "2132727814273237419",
                                    "full_text": "Nvidia $NVDA long setup 140 -> 165",
                                    "created_at": "Tue Dec 15 06:41:49 +0000 2026",
                                    "user": {
                                        "screen_name": "unusual_whales",
                                        "name": "unusual_whales",
                                    },
                                    "extended_entities": {
                                        "media": [
                                            {
                                                "media_url_https": "https://pbs.twimg.com/media/sample.jpg",
                                                "ext_alt_text": "chart",
                                            }
                                        ]
                                    },
                                }
                            },
                        }
                    ]
                }
            }
        }
    }
    html_body = (
        '<html><body><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(payload)
        + "</script></body></html>"
    )
    responses = [
        SimpleNamespace(status_code=200, text=html_body),
        SimpleNamespace(status_code=429, text="Rate limit exceeded"),
    ]

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            return responses.pop(0)

    monkeypatch.setattr("httpx.Client", FakeClient)
    feed = SyndicationSocialFeed(rate_limit_cooldown_seconds=60.0)
    posts = feed.fetch_user_posts("@unusual_whales", limit=5)
    assert len(posts) == 1
    assert posts[0].id == "2132727814273237419"
    assert posts[0].author_username == "unusual_whales"
    assert posts[0].media_urls == ["https://pbs.twimg.com/media/sample.jpg"]

    with pytest.raises(RuntimeError, match="429"):
        feed.fetch_user_posts("unusual_whales", limit=5)
    # Cooldown prevents immediately hammering upstream again
    with pytest.raises(RuntimeError, match="cooling down"):
        feed.fetch_user_posts("unusual_whales", limit=5)


def test_rss_feed_parses_rss2_and_extracts_status_id_and_media(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Trader Feed</title>
        <item>
          <title>BTC Setup</title>
          <description><![CDATA[<p>BTC 67000 short<br/>SL 69000</p><img src="https://pbs.twimg.com/media/btc.png" />]]></description>
          <link>https://x.com/trader_a/status/1999888777</link>
          <pubDate>Tue, 15 Dec 2026 06:10:00 GMT</pubDate>
          <author>Trader A</author>
        </item>
      </channel>
    </rss>"""

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            assert url == "http://127.0.0.1:1200/twitter/user/trader_a"
            return SimpleNamespace(status_code=200, text=rss_xml)

    monkeypatch.setattr("httpx.Client", FakeClient)
    feed = RssSocialFeed("http://127.0.0.1:1200/twitter/user/{username}")
    posts = feed.fetch_user_posts("@trader_a", limit=5)
    assert len(posts) == 1
    assert posts[0].id == "1999888777"
    assert "BTC 67000 short" in posts[0].text
    assert posts[0].media_urls == ["https://pbs.twimg.com/media/btc.png"]
    assert posts[0].url == "https://x.com/trader_a/status/1999888777"


def test_bird_auto_refreshes_query_ids_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("intent_trade.twitter.client.shutil.which", lambda _: "/bin/bird")
    feed = BirdSocialFeed("auth-secret", "csrf-secret", command="bird")

    calls: list[list[str]] = []
    outcomes = [
        SimpleNamespace(returncode=1, stdout="", stderr="GraphQL 404 stale queryId"),
        SimpleNamespace(returncode=0, stdout="refreshed", stderr=""),
        SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "tweets": [
                        {
                            "id": "555",
                            "text": "recovered post",
                            "createdAt": "Tue Dec 15 06:00:00 +0000 2026",
                            "author": {"username": "demo", "name": "Demo"},
                        }
                    ]
                }
            ),
            stderr="",
        ),
    ]

    def fake_run(args, **kwargs):
        calls.append(list(args))
        return outcomes.pop(0)

    monkeypatch.setattr("intent_trade.twitter.client.subprocess.run", fake_run)
    posts = feed.fetch_user_posts("demo", limit=5)
    assert [p.id for p in posts] == ["555"]
    assert len(calls) == 3
    assert calls[1][1:3] == ["query-ids", "--fresh"]


def test_fallback_feed_switches_to_secondary_on_error() -> None:
    class FailingFeed(SocialFeed):
        def fetch_user_posts(self, username: str, limit: int = 50) -> list[SocialPost]:
            raise RuntimeError("cookie expired")

    class BackupFeed(SocialFeed):
        def fetch_user_posts(self, username: str, limit: int = 50) -> list[SocialPost]:
            return [
                SocialPost(
                    id="backup-1",
                    author_username=username,
                    text="fallback ok",
                    created_at="2026-12-15T06:00:00",
                )
            ]

    combo = FallbackSocialFeed([("bird", FailingFeed()), ("syndication", BackupFeed())])
    posts = combo.fetch_user_posts("demo", limit=5)
    assert [p.id for p in posts] == ["backup-1"]
    assert combo.last_provider == "syndication"


def test_create_auto_feed_builds_free_chain_without_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TWITTER_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("TWITTER_CT0", raising=False)
    monkeypatch.delenv("AUTH_TOKEN", raising=False)
    monkeypatch.delenv("CT0", raising=False)
    monkeypatch.delenv("TWITTER_RSS_URL_TEMPLATE", raising=False)
    settings = Settings(twitter=TwitterConfig(source="auto"))
    feed = create_social_feed(settings)
    assert isinstance(feed, FallbackSocialFeed)
    assert feed.provider_names == ["syndication"]
