"""Tests for custom KOL subscriptions, resilient Twitter fetch, and AI parsing APIs."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from intent_trade.config import AnalysisConfig, Settings, TwitterConfig
from intent_trade.models.domain import (
    Direction,
    EntryMode,
    IntentAction,
    IntentAnalysis,
    KOL,
    PositionState,
    SignalType,
    SocialPost,
)
from intent_trade.pipeline.runner import Pipeline
from intent_trade.storage.db import Storage, normalize_kol_username
from intent_trade.twitter.client import SocialFeed
from intent_trade.web import app as web_app


class _FakeFeed(SocialFeed):
    def __init__(self, posts_by_user: dict[str, list[SocialPost]], fail_users: set[str] | None = None) -> None:
        self.posts_by_user = {k.lower(): v for k, v in posts_by_user.items()}
        self.fail_users = {u.lower() for u in (fail_users or set())}
        self.calls: list[tuple[str, int]] = []

    def fetch_user_posts(self, username: str, limit: int = 50) -> list[SocialPost]:
        key = username.lstrip("@").lower()
        self.calls.append((key, limit))
        if key in self.fail_users:
            raise RuntimeError(f"upstream error for @{key}")
        return list(self.posts_by_user.get(key, []))[:limit]


def _make_post(post_id: str, username: str, text: str, display_name: str = "") -> SocialPost:
    return SocialPost(
        id=post_id,
        author_username=username,
        author_display_name=display_name,
        text=text,
        created_at=datetime(2026, 7, 19, 10, 0),
        url=f"https://x.com/{username}/status/{post_id}",
    )


def test_normalize_kol_username_handles_urls_and_rejects_invalid() -> None:
    assert normalize_kol_username("@xtony1314") == "xtony1314"
    assert normalize_kol_username("  https://x.com/ElonMusk?s=20 ") == "ElonMusk"
    assert normalize_kol_username("https://twitter.com/trader_01/status/12345") == "trader_01"
    assert normalize_kol_username("x.com/VitalikButerin/") == "VitalikButerin"

    for bad in ("", "   ", "@", "https://x.com/home", "bad handle!", "a" * 40):
        with pytest.raises(ValueError):
            normalize_kol_username(bad)


def test_kol_storage_seeds_once_and_does_not_resurrect_after_delete(tmp_path) -> None:
    storage = Storage(tmp_path / "kols.db")
    seeded = storage.seed_kols_once([KOL(username="xtony1314", display_name="XTony", enabled=True)])
    assert seeded == 1
    assert [k.username for k in storage.list_kols()] == ["xtony1314"]

    # Deleting the last KOL must NOT cause re-seeding
    assert storage.delete_kol("xtony1314") is True
    assert storage.list_kols() == []
    assert storage.seed_kols_once([KOL(username="xtony1314", display_name="XTony", enabled=True)]) == 0
    assert storage.list_kols() == []


def test_ingest_isolates_per_kol_errors_and_records_status(tmp_path) -> None:
    settings = Settings(
        kols=[
            KOL(username="good_kol", display_name="", enabled=True),
            KOL(username="bad_kol", display_name="Broken", enabled=True),
        ],
        twitter=TwitterConfig(source="mock", max_posts_per_kol=10),
        analysis=AnalysisConfig(mode="rule_based"),
    )
    settings.app.db_path = str(tmp_path / "isolate.db")
    pipe = Pipeline(settings)
    pipe.feed = _FakeFeed(
        {"good_kol": [_make_post("p1", "good_kol", "SNDK 1350 long", display_name="Good Trader")]},
        fail_users={"bad_kol"},
    )
    pipe.feed_error = ""

    new_posts = pipe.ingest()
    assert [p.id for p in new_posts] == ["p1"]
    assert pipe.feed_error == ""  # at least one KOL succeeded

    good = pipe.storage.get_kol("good_kol")
    bad = pipe.storage.get_kol("bad_kol")
    assert good is not None
    assert good.last_fetch_status == "ok"
    assert good.last_fetch_new_count == 1
    assert good.display_name == "Good Trader"  # auto-populated from fetched post

    assert bad is not None
    assert bad.last_fetch_status == "error"
    assert "upstream error" in bad.last_fetch_error


def test_kol_web_api_lifecycle_and_resilient_fetch_when_ai_expired(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "web-kols.db"
    settings = Settings(
        kols=[KOL(username="xtony1314", display_name="逍遥XTony", enabled=True)],
        twitter=TwitterConfig(source="mock", max_posts_per_kol=10),
        analysis=AnalysisConfig(mode="llm"),
    )
    settings.app.db_path = str(db_path)

    pipe = Pipeline(settings)
    fake_feed = _FakeFeed(
        {
            "xtony1314": [_make_post("t1", "xtony1314", "闪迪 1345 做多，止损 1200，目标 1600", "逍遥XTony")],
            "new_trader": [_make_post("t2", "new_trader", "BTC 67000 short SL 69000 TP 62000", "New Trader")],
        }
    )
    pipe.feed = fake_feed
    pipe.feed_error = ""

    # Simulate an expired AI API key across all LLM calls
    def expired_ai(*args, **kwargs):
        raise RuntimeError("401 authentication_error: API key expired")

    monkeypatch.setattr(pipe.analyzer, "analyze", expired_ai)
    monkeypatch.setattr(web_app, "_pipe", lambda: pipe)
    monkeypatch.setattr(web_app, "load_settings", lambda *a, **k: settings)
    monkeypatch.setattr(web_app.bg_poller, "start", lambda: None)
    monkeypatch.setattr(web_app.bg_poller, "stop", lambda: None)

    client = TestClient(web_app.app)

    # 1. SPA /kols route works
    assert client.get("/kols").status_code == 200

    # 2. Initial seeded KOL appears in /api/kols and /api/health
    r_list = client.get("/api/kols")
    assert r_list.status_code == 200
    assert [k["username"] for k in r_list.json()["kols"]] == ["xtony1314"]
    assert client.get("/api/health").json()["kols"] == ["xtony1314"]

    # 3. Subscribe a new KOL via profile URL with fetch_now=True & analyze=True (AI expired must NOT 500)
    r_create = client.post(
        "/api/kols",
        json={
            "username": "https://x.com/new_trader",
            "display_name": "",
            "tags": ["Crypto", "BTC"],
            "weight": 1.5,
            "fetch_now": True,
            "analyze": True,
        },
    )
    assert r_create.status_code == 200
    created = r_create.json()
    assert created["ok"] is True
    assert created["kol"]["username"] == "new_trader"
    assert created["kol"]["display_name"] == "New Trader"
    assert created["fetch"]["fetched"] == 1
    assert created["fetch"]["new_posts"] == 1
    assert len(created["fetch"]["analysis_errors"]) == 1
    assert "expired" in created["fetch"]["analysis_errors"][0]["error"]
    assert set(client.get("/api/health").json()["kols"]) == {"xtony1314", "new_trader"}

    # 4. Sync all KOLs (with analyze=True while AI expired) succeeds on Twitter pull and reports analysis_error cleanly
    r_sync = client.post("/api/kols/sync", json={"analyze": True, "max_analyze": 3})
    assert r_sync.status_code == 200
    sync_body = r_sync.json()
    assert sync_body["ok"] is True
    assert sync_body["total_fetched"] == 2
    assert sync_body["total_new_posts"] == 1  # t1 is new, t2 already archived
    assert "expired" in sync_body["analysis_error"]
    assert sync_body["pending_analyses"] == 2

    # 5. Single-post analyze gracefully surfaces AI error, then succeeds once AI recovers
    r_post_err = client.post("/api/posts/t1/analyze")
    assert r_post_err.status_code == 200
    assert r_post_err.json()["ok"] is False
    assert "expired" in r_post_err.json()["error"]

    # Dry-run analyze-text also gracefully returns JSON error instead of 500
    r_dry_err = client.post("/api/analyze-text", json={"text": "SNDK 1345 long"})
    assert r_dry_err.status_code == 200
    assert "expired" in r_dry_err.json()["error"]

    # Now restore a working analyzer and verify single-post analysis persists a structured signal!
    def working_ai(post: SocialPost, history=None) -> IntentAnalysis:
        return IntentAnalysis(
            post_id=post.id,
            kol_username=post.author_username,
            raw_text=post.text,
            analysis_text=post.text,
            canonical_symbols=["SNDK"],
            direction=Direction.LONG,
            action=IntentAction.OPEN,
            position_state=PositionState.PLANNED,
            entry_mode=EntryMode.LIMIT,
            signal_type=SignalType.STRUCTURED,
            entry_price=1345.0,
            stop_loss=1200.0,
            take_profit=1600.0,
            confidence=0.92,
            summary="闪迪 1345 限价做多",
            analyzer="llm",
        )

    monkeypatch.setattr(pipe.analyzer, "analyze", working_ai)
    r_post_ok = client.post("/api/posts/t1/analyze")
    assert r_post_ok.status_code == 200
    ok_body = r_post_ok.json()
    assert ok_body["ok"] is True
    assert len(ok_body["signals"]) == 1
    assert ok_body["signals"][0]["symbol"] == "SNDK"
    assert ok_body["signals"][0]["entry_price"] == 1345.0

    # 6. Toggle pause & edit KOL via PATCH
    r_patch = client.patch(
        "/api/kols/new_trader",
        json={"enabled": False, "weight": 2.0, "notes": "macro bias"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["kol"]["enabled"] is False
    assert r_patch.json()["kol"]["weight"] == 2.0
    assert client.get("/api/health").json()["kols"] == ["xtony1314"]

    # 7. Unsubscribe deletes subscription but keeps archived posts intact
    r_del = client.delete("/api/kols/new_trader")
    assert r_del.status_code == 200
    assert pipe.storage.get_kol("new_trader") is None
    assert pipe.storage.get_post("t2") is not None


def test_background_subscribe_returns_immediately_and_fetches_async(monkeypatch, tmp_path) -> None:
    import threading
    import time

    release_fetch = threading.Event()
    fetch_done = threading.Event()

    class SlowFeed(SocialFeed):
        def fetch_user_posts(self, username: str, limit: int = 50) -> list[SocialPost]:
            release_fetch.wait(timeout=3.0)
            fetch_done.set()
            return [_make_post("bg-1", username, "SNDK 1400 long", "Async Trader")]

    settings = Settings(
        kols=[],
        twitter=TwitterConfig(source="mock", max_posts_per_kol=10),
        analysis=AnalysisConfig(mode="rule_based"),
    )
    settings.app.db_path = str(tmp_path / "bg-sub.db")
    pipe = Pipeline(settings)
    pipe.feed = SlowFeed()
    pipe.feed_error = ""

    woken = threading.Event()
    monkeypatch.setattr(web_app, "_pipe", lambda: pipe)
    monkeypatch.setattr(web_app, "load_settings", lambda *a, **k: settings)
    monkeypatch.setattr(web_app.bg_poller, "start", lambda: None)
    monkeypatch.setattr(web_app.bg_poller, "stop", lambda: None)
    monkeypatch.setattr(web_app.bg_poller, "wakeup_analysis", lambda: woken.set())

    client = TestClient(web_app.app)
    t0 = time.monotonic()
    resp = client.post(
        "/api/kols",
        json={"username": "@async_trader", "fetch_now": True, "background": True},
    )
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["queued"] is True
    assert body["kol"]["last_fetch_status"] == "fetching"
    assert elapsed < 1.5  # returned immediately without waiting on SlowFeed

    release_fetch.set()
    assert fetch_done.wait(timeout=3.0)
    assert woken.wait(timeout=3.0)
    for _ in range(30):
        kol = pipe.storage.get_kol("async_trader")
        if kol and kol.last_fetch_status == "ok":
            break
        time.sleep(0.05)
    kol = pipe.storage.get_kol("async_trader")
    assert kol is not None and kol.last_fetch_status == "ok"
    assert pipe.storage.get_post("bg-1") is not None

