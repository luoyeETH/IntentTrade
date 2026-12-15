"""Social feed abstraction: mock (Phase 1 default) + optional X API."""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Optional

from intent_trade.config import Settings
from intent_trade.models.domain import SocialPost


class SocialFeed(ABC):
    @abstractmethod
    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        ...

    def fetch_kols(
        self, usernames: list[str], limit_per_user: int = 50
    ) -> list[SocialPost]:
        posts: list[SocialPost] = []
        for u in usernames:
            posts.extend(self.fetch_user_posts(u, limit=limit_per_user))
        posts.sort(key=lambda p: p.created_at)
        return posts


class UnavailableSocialFeed(SocialFeed):
    """Keeps the dashboard usable when a live feed is not configured."""

    def __init__(self, error: str) -> None:
        self.error = error

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        raise RuntimeError(self.error)


class MockSocialFeed(SocialFeed):
    """Loads sample KOL posts from data/sample/kol_posts.json."""

    def __init__(self, sample_path: Path) -> None:
        self.sample_path = sample_path
        self._posts: list[SocialPost] | None = None

    def _load(self) -> list[SocialPost]:
        if self._posts is not None:
            return self._posts
        if not self.sample_path.exists():
            self._posts = []
            return self._posts
        with self.sample_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        posts: list[SocialPost] = []
        for item in raw:
            created = item.get("created_at")
            if isinstance(created, str):
                created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
                if created_at.tzinfo is not None:
                    created_at = created_at.replace(tzinfo=None)
            else:
                created_at = datetime.utcnow()
            posts.append(
                SocialPost(
                    id=item.get("id") or f"mock_{len(posts)}",
                    platform=item.get("platform", "twitter"),
                    author_username=item["author_username"],
                    author_display_name=item.get("author_display_name", ""),
                    text=item["text"],
                    created_at=created_at,
                    url=item.get("url"),
                    media_urls=item.get("media_urls") or [],
                    media_alt_texts=item.get("media_alt_texts") or [],
                    media_transcripts=item.get("media_transcripts") or [],
                    raw=item.get("raw") or item,
                )
            )
        self._posts = posts
        return posts

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        all_posts = self._load()
        user = username.lstrip("@").lower()
        matched = [
            p for p in all_posts if p.author_username.lstrip("@").lower() == user
        ]
        matched.sort(key=lambda p: p.created_at, reverse=True)
        return matched[:limit]


class XApiSocialFeed(SocialFeed):
    """Optional official X API client via tweepy (Bearer token)."""

    def __init__(self, bearer_token: str) -> None:
        try:
            import tweepy
        except ImportError as e:
            raise RuntimeError("tweepy not installed") from e
        self._client = tweepy.Client(bearer_token=bearer_token, wait_on_rate_limit=True)

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        user = self._client.get_user(username=username.lstrip("@"))
        if not user or not user.data:
            return []
        uid = user.data.id
        resp = self._client.get_users_tweets(
            id=uid,
            max_results=min(limit, 100),
            tweet_fields=["created_at", "entities", "attachments"],
            expansions=["attachments.media_keys"],
            media_fields=["url", "preview_image_url", "alt_text", "type"],
        )
        media_map: dict[str, dict] = {}
        if resp.includes and "media" in resp.includes:
            for m in resp.includes["media"]:
                media_map[m.media_key] = {
                    "url": getattr(m, "url", None)
                    or getattr(m, "preview_image_url", None),
                    "alt_text": getattr(m, "alt_text", None) or "",
                }
        posts: list[SocialPost] = []
        for t in resp.data or []:
            media_urls: list[str] = []
            media_alts: list[str] = []
            if t.attachments and "media_keys" in t.attachments:
                for mk in t.attachments["media_keys"]:
                    info = media_map.get(mk) or {}
                    if info.get("url"):
                        media_urls.append(info["url"])
                        media_alts.append(info.get("alt_text") or "")
            created = t.created_at
            if created and created.tzinfo is not None:
                created = created.replace(tzinfo=None)
            posts.append(
                SocialPost(
                    id=str(t.id),
                    platform="twitter",
                    author_username=username.lstrip("@"),
                    text=t.text or "",
                    created_at=created or datetime.utcnow(),
                    url=f"https://x.com/{username.lstrip('@')}/status/{t.id}",
                    media_urls=media_urls,
                    media_alt_texts=media_alts,
                    raw={"id": str(t.id)},
                )
            )
        return posts


def _parse_tweet_time(value: object) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    if not value:
        return datetime.utcnow()
    s = str(value).strip()
    # twitterapi.io often returns "Mon Jul 14 08:12:00 +0000 2026"
    for fmt in (
        "%a %b %d %H:%M:%S %z %Y",
        "%Y-%m-%dT%H:%M:%S.%fZ",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is not None:
                dt = dt.replace(tzinfo=None)
            return dt
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return datetime.utcnow()


def _media_from_tweet(t: dict) -> tuple[list[str], list[str]]:
    urls: list[str] = []
    alts: list[str] = []
    for key in ("extendedEntities", "extended_entities", "entities"):
        block = t.get(key) or {}
        media = block.get("media") or []
        for m in media:
            u = m.get("media_url_https") or m.get("media_url") or m.get("url")
            if u and u not in urls:
                urls.append(u)
                alts.append(m.get("ext_alt_text") or m.get("alt_text") or "")
    # flat list variants
    for m in t.get("media") or []:
        if isinstance(m, str):
            if m not in urls:
                urls.append(m)
                alts.append("")
        elif isinstance(m, dict):
            u = m.get("url") or m.get("media_url_https")
            if u and u not in urls:
                urls.append(u)
                alts.append(m.get("alt_text") or "")
    return urls, alts


class TwitterApiIoFeed(SocialFeed):
    """Third-party twitterapi.io — free signup credits, cheap user timeline reads.

    Docs: https://docs.twitterapi.io/
    Endpoint: GET /twitter/user/last_tweets?userName=...
    Auth: header X-API-Key
    """

    BASE = "https://api.twitterapi.io"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        import httpx

        user = username.lstrip("@")
        posts: list[SocialPost] = []
        cursor = ""
        headers = {"X-API-Key": self.api_key}
        with httpx.Client(timeout=30.0, headers=headers) as client:
            while len(posts) < limit:
                params: dict[str, object] = {
                    "userName": user,
                    "includeReplies": "false",
                }
                if cursor:
                    params["cursor"] = cursor
                r = client.get(
                    f"{self.BASE}/twitter/user/last_tweets",
                    params=params,
                )
                if r.status_code == 401 or r.status_code == 403:
                    raise RuntimeError(
                        f"twitterapi.io auth failed ({r.status_code}): {r.text[:300]}. "
                        "Get a free key at https://twitterapi.io"
                    )
                r.raise_for_status()
                data = r.json()
                tweets = data.get("tweets") or data.get("data") or []
                if not tweets:
                    break
                for t in tweets:
                    if len(posts) >= limit:
                        break
                    if not isinstance(t, dict):
                        continue
                    tid = str(t.get("id") or t.get("id_str") or "")
                    if not tid:
                        continue
                    text = t.get("text") or t.get("full_text") or ""
                    author = t.get("author") or {}
                    uname = (
                        author.get("userName")
                        or author.get("username")
                        or author.get("screen_name")
                        or user
                    )
                    dname = (
                        author.get("name")
                        or author.get("displayName")
                        or ""
                    )
                    media_urls, media_alts = _media_from_tweet(t)
                    created = _parse_tweet_time(
                        t.get("createdAt") or t.get("created_at")
                    )
                    posts.append(
                        SocialPost(
                            id=tid,
                            platform="twitter",
                            author_username=str(uname).lstrip("@"),
                            author_display_name=str(dname),
                            text=str(text),
                            created_at=created,
                            url=t.get("url")
                            or f"https://x.com/{str(uname).lstrip('@')}/status/{tid}",
                            media_urls=media_urls,
                            media_alt_texts=media_alts,
                            raw=t,
                        )
                    )
                if not data.get("has_next_page"):
                    break
                cursor = data.get("next_cursor") or ""
                if not cursor:
                    break
        return posts


class BirdSocialFeed(SocialFeed):
    """Read public X timelines through the cookie-authenticated bird CLI."""

    def __init__(
        self,
        auth_token: str,
        ct0: str,
        *,
        command: str = "bird",
        timeout_seconds: int = 60,
    ) -> None:
        if not shutil.which(command):
            raise RuntimeError(
                f"bird CLI not found: {command}. Install @jtsang/bird or set "
                "TWITTER_BIRD_BIN to its executable path."
            )
        self.auth_token = auth_token
        self.ct0 = ct0
        self.command = command
        self.timeout_seconds = max(10, int(timeout_seconds))
        self._last_query_id_refresh = 0.0

    def _bird_env(self) -> dict[str, str]:
        env = os.environ.copy()
        # PM2's Node IPC variables are inherited by the Python service. If they
        # reach bird, its Node runtime treats an unrelated fd as an IPC channel.
        env.pop("NODE_CHANNEL_FD", None)
        env.pop("NODE_CHANNEL_SERIALIZATION_MODE", None)
        env.update(
            {
                "AUTH_TOKEN": self.auth_token,
                "CT0": self.ct0,
                "NO_COLOR": "1",
            }
        )
        return env

    def _maybe_refresh_query_ids(self, stderr: str) -> bool:
        """Auto-refresh X GraphQL query IDs at most once every 30 minutes."""
        low = (stderr or "").lower()
        if not any(tok in low for tok in ("404", "queryid", "query id", "graphql", "operation")):
            return False
        now = time.monotonic()
        if now - self._last_query_id_refresh < 1800:
            return False
        self._last_query_id_refresh = now
        try:
            refreshed = subprocess.run(
                [self.command, "query-ids", "--fresh", "--plain", "--no-color"],
                capture_output=True,
                text=True,
                timeout=min(30, self.timeout_seconds),
                env=self._bird_env(),
                check=False,
            )
            return refreshed.returncode == 0
        except (subprocess.TimeoutExpired, OSError):
            return False

    def _safe_error(self, value: str) -> str:
        message = value.strip()
        for secret in (self.auth_token, self.ct0):
            if secret:
                message = message.replace(secret, "<redacted>")
        return message[-800:] or "unknown bird error"

    @staticmethod
    def _tweet_list(payload: object) -> list[dict]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            tweets = payload.get("tweets") or payload.get("data") or []
            if isinstance(tweets, list):
                return [item for item in tweets if isinstance(item, dict)]
        raise RuntimeError("bird returned an unexpected JSON response")

    @staticmethod
    def _post_from_tweet(tweet: dict, fallback_username: str) -> Optional[SocialPost]:
        tid = str(tweet.get("id") or "")
        text = str(tweet.get("text") or "")
        if not tid or not text:
            return None
        author = tweet.get("author") if isinstance(tweet.get("author"), dict) else {}
        username = str(author.get("username") or fallback_username).lstrip("@")
        display_name = str(author.get("name") or "")
        media_urls: list[str] = []
        media_alts: list[str] = []
        quoted = tweet.get("quotedTweet")
        media_sources = [tweet]
        if isinstance(quoted, dict):
            media_sources.append(quoted)
        for source in media_sources:
            for media in source.get("media") or []:
                if not isinstance(media, dict):
                    continue
                url = (
                    media.get("url")
                    or media.get("previewUrl")
                    or media.get("videoUrl")
                )
                if url and str(url) not in media_urls:
                    media_urls.append(str(url))
                    media_alts.append(str(media.get("altText") or ""))
        return SocialPost(
            id=tid,
            platform="twitter",
            author_username=username,
            author_display_name=display_name,
            text=text,
            created_at=_parse_tweet_time(tweet.get("createdAt")),
            url=f"https://x.com/{username}/status/{tid}",
            media_urls=media_urls,
            media_alt_texts=media_alts,
            raw=tweet,
        )

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        user = username.lstrip("@")
        count = min(20, max(1, int(limit)))
        env = self._bird_env()
        args = [
            self.command,
            "user-tweets",
            f"@{user}",
            "--count",
            str(count),
            "--max-pages",
            "1",
            "--json",
            "--plain",
            "--no-color",
        ]
        try:
            result = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"bird timed out after {self.timeout_seconds}s while reading @{user}"
            ) from exc
        except OSError as exc:
            raise RuntimeError(f"could not run bird CLI: {exc}") from exc
        if result.returncode != 0 and self._maybe_refresh_query_ids(result.stderr):
            try:
                result = subprocess.run(
                    args,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    env=env,
                    check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                pass
        if result.returncode != 0:
            raise RuntimeError(
                f"bird failed for @{user}: {self._safe_error(result.stderr)}"
            )
        try:
            tweets = self._tweet_list(json.loads(result.stdout))
        except json.JSONDecodeError as exc:
            raise RuntimeError("bird returned invalid JSON") from exc
        posts = [self._post_from_tweet(tweet, user) for tweet in tweets]
        parsed = [post for post in posts if post is not None]
        parsed.sort(key=lambda post: post.created_at, reverse=True)
        return parsed[:count]


_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_IMG_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
_STATUS_ID_RE = re.compile(r"/status/(\d+)")


class SyndicationSocialFeed(SocialFeed):
    """Zero-cookie, zero-API-key X profile reader via public syndication endpoint.

    Caveat: X tightly rate-limits this endpoint (429 on bursts) and ranks entries
    partly by popularity rather than strict recency. Best used for ultra-low-
    frequency reads or as a free fallback when cookie auth is unavailable.
    """

    BASE = "https://syndication.twitter.com/srv/timeline-profile/screen-name"

    def __init__(
        self,
        *,
        proxy: Optional[str] = None,
        timeout_seconds: float = 15.0,
        rate_limit_cooldown_seconds: float = 120.0,
    ) -> None:
        self.proxy = proxy
        self.timeout_seconds = max(5.0, float(timeout_seconds))
        self.rate_limit_cooldown_seconds = float(rate_limit_cooldown_seconds)
        self._rate_limited_until = 0.0

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        import httpx

        now = time.monotonic()
        if now < self._rate_limited_until:
            wait_s = max(1, int(self._rate_limited_until - now))
            raise RuntimeError(
                f"X syndication rate limited (429); cooling down {wait_s}s"
            )

        user = username.lstrip("@").strip()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        client_kwargs: dict[str, object] = {
            "timeout": self.timeout_seconds,
            "headers": headers,
            "follow_redirects": True,
        }
        if self.proxy:
            client_kwargs["proxy"] = self.proxy
        try:
            with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
                resp = client.get(f"{self.BASE}/{user}")
        except httpx.HTTPError as exc:
            raise RuntimeError(f"X syndication request failed for @{user}: {exc}") from exc

        if resp.status_code == 429:
            self._rate_limited_until = time.monotonic() + self.rate_limit_cooldown_seconds
            raise RuntimeError(
                "X syndication rate limited (429); slow down polling or use bird cookies"
            )
        if resp.status_code == 404:
            return []
        if resp.status_code >= 400:
            raise RuntimeError(
                f"X syndication HTTP {resp.status_code} for @{user}"
            )

        match = _NEXT_DATA_RE.search(resp.text)
        if not match:
            raise RuntimeError(f"X syndication returned unexpected HTML for @{user}")
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError as exc:
            raise RuntimeError("X syndication returned invalid JSON") from exc

        entries = (
            payload.get("props", {})
            .get("pageProps", {})
            .get("timeline", {})
            .get("entries", [])
        )
        posts: list[SocialPost] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type") != "tweet":
                continue
            tweet = (entry.get("content") or {}).get("tweet") or {}
            if not isinstance(tweet, dict):
                continue
            tid = str(tweet.get("id_str") or tweet.get("id") or "")
            if not tid or tid in seen:
                continue
            seen.add(tid)
            text = str(tweet.get("full_text") or tweet.get("text") or "").strip()
            if not text:
                continue
            author = tweet.get("user") if isinstance(tweet.get("user"), dict) else {}
            uname = str(author.get("screen_name") or user).lstrip("@")
            dname = str(author.get("name") or "")
            media_urls, media_alts = _media_from_tweet(tweet)
            quoted = tweet.get("quoted_tweet")
            if isinstance(quoted, dict):
                q_urls, q_alts = _media_from_tweet(quoted)
                for u, alt in zip(q_urls, q_alts):
                    if u not in media_urls:
                        media_urls.append(u)
                        media_alts.append(alt)
            posts.append(
                SocialPost(
                    id=tid,
                    platform="twitter",
                    author_username=uname,
                    author_display_name=dname,
                    text=text,
                    created_at=_parse_tweet_time(tweet.get("created_at")),
                    url=f"https://x.com/{uname}/status/{tid}",
                    media_urls=media_urls,
                    media_alt_texts=media_alts,
                    raw=tweet,
                )
            )
        posts.sort(key=lambda p: p.created_at, reverse=True)
        return posts[: max(1, int(limit))]


class RssSocialFeed(SocialFeed):
    """Read tweets from any RSS 2.0 / Atom URL template (e.g. self-hosted RSSHub or Nitter)."""

    def __init__(
        self,
        url_template: str,
        *,
        proxy: Optional[str] = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        if "{username}" not in url_template:
            raise RuntimeError(
                "TWITTER_RSS_URL_TEMPLATE must contain '{username}', e.g. "
                "http://127.0.0.1:1200/twitter/user/{username}"
            )
        self.url_template = url_template
        self.proxy = proxy
        self.timeout_seconds = max(5.0, float(timeout_seconds))

    @staticmethod
    def _clean_html(raw: str) -> str:
        text = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.IGNORECASE)
        text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
        text = _HTML_TAG_RE.sub("", text)
        text = html.unescape(text)
        lines = [line.strip() for line in text.splitlines()]
        return "\n".join(line for line in lines if line).strip()

    @staticmethod
    def _parse_rss_time(value: Optional[str]) -> datetime:
        if not value:
            return datetime.utcnow()
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is not None:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
            return dt
        except (TypeError, ValueError):
            return _parse_tweet_time(value)

    @staticmethod
    def _local_tag(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        import httpx

        user = username.lstrip("@").strip()
        url = self.url_template.replace("{username}", user)
        client_kwargs: dict[str, object] = {
            "timeout": self.timeout_seconds,
            "headers": {"User-Agent": "IntentTrade/1.0 (+rss)"},
            "follow_redirects": True,
        }
        if self.proxy:
            client_kwargs["proxy"] = self.proxy
        try:
            with httpx.Client(**client_kwargs) as client:  # type: ignore[arg-type]
                resp = client.get(url)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"RSS feed request failed for @{user}: {exc}") from exc
        if resp.status_code >= 400:
            raise RuntimeError(f"RSS feed HTTP {resp.status_code} for @{user}")

        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise RuntimeError(f"RSS feed returned invalid XML for @{user}") from exc

        posts: list[SocialPost] = []
        items = [el for el in root.iter() if self._local_tag(el.tag) in ("item", "entry")]
        for el in items:
            title = ""
            desc = ""
            link = ""
            guid = ""
            pub = ""
            author = ""
            media_urls: list[str] = []

            for child in el:
                tag = self._local_tag(child.tag)
                if tag == "title" and child.text:
                    title = child.text.strip()
                elif tag in ("description", "summary", "content", "encoded") and child.text:
                    if len(child.text) > len(desc):
                        desc = child.text
                elif tag == "link":
                    href = child.attrib.get("href") or (child.text or "").strip()
                    if href:
                        link = href
                elif tag in ("guid", "id") and child.text:
                    guid = child.text.strip()
                elif tag in ("pubdate", "published", "updated") and child.text:
                    pub = child.text.strip()
                elif tag in ("author", "creator"):
                    if child.text and child.text.strip():
                        author = child.text.strip()
                    else:
                        for sub in child:
                            if self._local_tag(sub.tag) == "name" and sub.text:
                                author = sub.text.strip()
                elif tag in ("enclosure", "content") and child.attrib.get("url"):
                    u = child.attrib["url"]
                    if u not in media_urls:
                        media_urls.append(u)

            for img in _HTML_IMG_RE.findall(desc or ""):
                if img.startswith("http") and img not in media_urls:
                    media_urls.append(img)

            text = self._clean_html(desc) or self._clean_html(title)
            if not text:
                continue
            status_match = _STATUS_ID_RE.search(link) or _STATUS_ID_RE.search(guid)
            if status_match:
                tid = status_match.group(1)
            else:
                tid = hashlib.sha1(f"{user}:{guid or link or text}".encode("utf-8")).hexdigest()[:16]
            canonical_url = (
                f"https://x.com/{user}/status/{tid}"
                if status_match
                else (link or f"https://x.com/{user}")
            )
            posts.append(
                SocialPost(
                    id=tid,
                    platform="twitter",
                    author_username=user,
                    author_display_name=author.lstrip("@") if author else "",
                    text=text,
                    created_at=self._parse_rss_time(pub),
                    url=canonical_url,
                    media_urls=media_urls,
                    media_alt_texts=["" for _ in media_urls],
                    raw={"rss_link": link, "rss_guid": guid},
                )
            )
        posts.sort(key=lambda p: p.created_at, reverse=True)
        return posts[: max(1, int(limit))]


class FallbackSocialFeed(SocialFeed):
    """Try multiple free providers in priority order when one fails."""

    def __init__(self, providers: list[tuple[str, SocialFeed]]) -> None:
        if not providers:
            raise RuntimeError("No social feed providers available")
        self.providers = providers
        self.provider_names = [name for name, _ in providers]
        self.last_provider = providers[0][0]

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        errors: list[str] = []
        for name, provider in self.providers:
            try:
                posts = provider.fetch_user_posts(username, limit=limit)
                self.last_provider = name
                return posts
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
        raise RuntimeError(" | ".join(errors))


class RapidApiTwitter241Feed(SocialFeed):
    """RapidAPI Twttr API (twitter241) — user resolve + user-tweets timeline.

    Env:
      TWITTER_RAPIDAPI_KEY
      TWITTER_RAPIDAPI_HOST  (default twitter241.p.rapidapi.com)
    """

    def __init__(self, api_key: str, host: str | None = None) -> None:
        self.api_key = api_key
        self.host = host or os.getenv(
            "TWITTER_RAPIDAPI_HOST", "twitter241.p.rapidapi.com"
        )
        self.base = f"https://{self.host}"
        self._uid_cache: dict[str, str] = {
            # known live target
            "xtony1314": "1589272961235619840",
        }

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-rapidapi-host": self.host,
            "x-rapidapi-key": self.api_key,
        }

    def resolve_user_id(self, username: str) -> Optional[str]:
        user = username.lstrip("@").lower()
        if user in self._uid_cache:
            return self._uid_cache[user]
        import httpx

        with httpx.Client(timeout=30.0, headers=self._headers()) as client:
            r = client.get(f"{self.base}/user", params={"username": user})
            if r.status_code >= 400:
                raise RuntimeError(
                    f"rapidapi /user failed ({r.status_code}): {r.text[:300]}"
                )
            data = r.json()
        uid = self._extract_user_id(data)
        if uid:
            self._uid_cache[user] = uid
        return uid

    @staticmethod
    def _extract_user_id(data: dict) -> Optional[str]:
        # common shapes
        try:
            u = data["result"]["data"]["user"]["result"]
            rid = u.get("rest_id") or u.get("id")
            if rid and str(rid).isdigit():
                return str(rid)
            # rest_id sometimes base64-ish GraphQL id; prefer legacy/id_str
            leg = u.get("legacy") or {}
            if leg.get("id_str"):
                return str(leg["id_str"])
        except Exception:
            pass

        def walk(o: object) -> Optional[str]:
            if isinstance(o, dict):
                if o.get("rest_id") and str(o["rest_id"]).isdigit():
                    # only accept if looks like user object
                    if "legacy" in o or o.get("__typename") == "User":
                        return str(o["rest_id"])
                if o.get("id_str") and str(o["id_str"]).isdigit() and "screen_name" in o:
                    return str(o["id_str"])
                for v in o.values():
                    found = walk(v)
                    if found:
                        return found
            elif isinstance(o, list):
                for v in o:
                    found = walk(v)
                    if found:
                        return found
            return None

        return walk(data)

    def fetch_user_posts(
        self, username: str, limit: int = 50
    ) -> list[SocialPost]:
        import httpx

        user = username.lstrip("@")
        uid = self.resolve_user_id(user)
        if not uid:
            raise RuntimeError(f"Could not resolve user id for @{user}")

        posts: list[SocialPost] = []
        cursor: Optional[str] = None
        with httpx.Client(timeout=45.0, headers=self._headers()) as client:
            while len(posts) < limit:
                params: dict[str, object] = {
                    "user": uid,
                    "count": str(min(20, max(5, limit - len(posts)))),
                }
                if cursor:
                    params["cursor"] = cursor
                r = client.get(f"{self.base}/user-tweets", params=params)
                if r.status_code >= 400:
                    raise RuntimeError(
                        f"rapidapi /user-tweets failed ({r.status_code}): {r.text[:300]}"
                    )
                data = r.json()
                batch = self._parse_timeline(data, fallback_username=user)
                if not batch:
                    break
                # de-dupe within fetch
                seen = {p.id for p in posts}
                new_items = [p for p in batch if p.id not in seen]
                if not new_items:
                    break
                posts.extend(new_items)
                cursor = None
                if isinstance(data.get("cursor"), dict):
                    cursor = data["cursor"].get("bottom")
                if not cursor:
                    break
        posts.sort(key=lambda p: p.created_at, reverse=True)
        return posts[:limit]

    def _parse_timeline(
        self, data: dict, fallback_username: str
    ) -> list[SocialPost]:
        raw_tweets: list[dict] = []

        def consider(node: dict) -> None:
            # Tweet / TweetWithVisibilityResults
            if node.get("__typename") in (
                "Tweet",
                "TweetWithVisibilityResults",
            ) or "legacy" in node:
                t = node
                if "tweet" in node and isinstance(node["tweet"], dict):
                    t = node["tweet"]
                if "result" in node and isinstance(node["result"], dict):
                    # sometimes nested
                    inner = node["result"]
                    if inner.get("__typename") == "Tweet" or "legacy" in inner:
                        t = inner
                    elif "tweet" in inner:
                        t = inner["tweet"]
                leg = t.get("legacy") if isinstance(t.get("legacy"), dict) else None
                if leg and (leg.get("full_text") or leg.get("text")):
                    raw_tweets.append(t)
                    return
            # entry content itemContent tweet_results
            item = node.get("itemContent") or node.get("content")
            if isinstance(item, dict):
                tr = item.get("tweet_results") or item.get("tweetResults")
                if isinstance(tr, dict) and isinstance(tr.get("result"), dict):
                    consider(tr["result"])

        def walk(o: object) -> None:
            if isinstance(o, dict):
                consider(o)
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)

        walk(data)

        posts: list[SocialPost] = []
        seen: set[str] = set()
        for t in raw_tweets:
            leg = t.get("legacy") or {}
            tid = str(
                t.get("rest_id")
                or leg.get("id_str")
                or leg.get("id")
                or ""
            )
            if not tid or tid in seen:
                continue
            seen.add(tid)
            text = leg.get("full_text") or leg.get("text") or ""
            created = _parse_tweet_time(leg.get("created_at") or t.get("created_at"))
            # author
            uname = fallback_username
            dname = ""
            try:
                core = (
                    t.get("core", {})
                    .get("user_results", {})
                    .get("result", {})
                )
                if isinstance(core, dict):
                    c = core.get("core") or {}
                    uname = c.get("screen_name") or uname
                    dname = c.get("name") or ""
                    leg_u = core.get("legacy") or {}
                    uname = leg_u.get("screen_name") or uname
                    dname = leg_u.get("name") or dname
            except Exception:
                pass
            media_urls, media_alts = _media_from_tweet(leg)
            # also entities on legacy
            posts.append(
                SocialPost(
                    id=tid,
                    platform="twitter",
                    author_username=str(uname).lstrip("@"),
                    author_display_name=str(dname),
                    text=str(text),
                    created_at=created,
                    url=f"https://x.com/{str(uname).lstrip('@')}/status/{tid}",
                    media_urls=media_urls,
                    media_alt_texts=media_alts,
                    raw=t,
                )
            )
        posts.sort(key=lambda p: p.created_at, reverse=True)
        return posts


def _resolve_proxy(settings: Settings) -> Optional[str]:
    proxy = (
        getattr(settings.market, "http_proxy", "")
        or os.getenv("INTENT_TRADE_HTTP_PROXY")
        or os.getenv("HTTPS_PROXY")
        or os.getenv("ALL_PROXY")
        or ""
    ).strip()
    return proxy or None


def create_social_feed(settings: Settings) -> SocialFeed:
    source = (settings.twitter.source or "mock").lower()
    proxy = _resolve_proxy(settings)
    rss_template = (
        os.getenv("TWITTER_RSS_URL_TEMPLATE")
        or getattr(settings.twitter, "rss_url_template", "")
        or ""
    ).strip()

    if source in ("auto", "free", "hybrid"):
        providers: list[tuple[str, SocialFeed]] = []
        auth_token = os.getenv("TWITTER_AUTH_TOKEN") or os.getenv("AUTH_TOKEN") or ""
        ct0 = os.getenv("TWITTER_CT0") or os.getenv("CT0") or ""
        if auth_token and ct0:
            command = os.getenv("TWITTER_BIRD_BIN") or "bird"
            try:
                providers.append(
                    (
                        "bird",
                        BirdSocialFeed(
                            auth_token,
                            ct0,
                            command=command,
                            timeout_seconds=settings.twitter.bird_timeout_seconds,
                        ),
                    )
                )
            except RuntimeError:
                pass
        if rss_template:
            try:
                providers.append(("rss", RssSocialFeed(rss_template, proxy=proxy)))
            except RuntimeError:
                pass
        providers.append(("syndication", SyndicationSocialFeed(proxy=proxy)))
        return FallbackSocialFeed(providers)

    if source in ("syndication", "x_syndication", "public"):
        return SyndicationSocialFeed(proxy=proxy)

    if source in ("rss", "rsshub", "nitter"):
        if not rss_template:
            raise RuntimeError(
                "twitter.source=rss requires TWITTER_RSS_URL_TEMPLATE "
                "(e.g. http://127.0.0.1:1200/twitter/user/{username})"
            )
        return RssSocialFeed(rss_template, proxy=proxy)

    if source in ("bird", "bird_cli", "cookie"):
        auth_token = os.getenv("TWITTER_AUTH_TOKEN") or os.getenv("AUTH_TOKEN") or ""
        ct0 = os.getenv("TWITTER_CT0") or os.getenv("CT0") or ""
        if not auth_token or not ct0:
            raise RuntimeError(
                "twitter.source=bird but TWITTER_AUTH_TOKEN/TWITTER_CT0 are not set "
                "in .env; copy auth_token and ct0 from an active x.com browser session"
            )
        command = os.getenv("TWITTER_BIRD_BIN") or "bird"
        return BirdSocialFeed(
            auth_token,
            ct0,
            command=command,
            timeout_seconds=settings.twitter.bird_timeout_seconds,
        )
    if source in ("rapidapi", "twitter241", "twttr", "rapidapi_twitter241"):
        key = os.getenv("TWITTER_RAPIDAPI_KEY") or os.getenv("RAPIDAPI_KEY") or ""
        if not key:
            raise RuntimeError(
                "twitter.source=rapidapi but TWITTER_RAPIDAPI_KEY is not set in .env"
            )
        host = os.getenv("TWITTER_RAPIDAPI_HOST") or None
        return RapidApiTwitter241Feed(key, host=host)
    if source in ("twitterapi_io", "twitterapi.io", "third_party"):
        key = os.getenv("TWITTERAPI_IO_KEY") or os.getenv("TWITTERAPI_IO_API_KEY") or ""
        if not key:
            raise RuntimeError(
                "twitter.source=twitterapi_io but TWITTERAPI_IO_KEY is not set. "
                "Sign up free (no card, ~$0.1 credits) at https://twitterapi.io "
                "and put the key in .env"
            )
        return TwitterApiIoFeed(key)
    if source == "x_api":
        token = os.getenv("X_BEARER_TOKEN", "")
        if not token:
            raise RuntimeError(
                "twitter.source=x_api but X_BEARER_TOKEN is not set; "
                "prefer rapidapi for current live reads, or set the token."
            )
        return XApiSocialFeed(token)
    sample = settings.data_dir / "sample" / "kol_posts.json"
    return MockSocialFeed(sample)
