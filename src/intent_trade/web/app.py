"""FastAPI dashboard — posts, signals, notes, paper trades, KOL stats."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from intent_trade.config import load_settings
from intent_trade.execution.timing import evaluate_signal
from intent_trade.models.domain import (
    Direction,
    EntryMode,
    IntentAction,
    KOL,
    PositionState,
    SocialPost,
    TradingSignal,
)
from intent_trade.pipeline.runner import Pipeline
from intent_trade.storage.db import Storage, normalize_kol_username
from intent_trade.web import poller as bg_poller

STATIC_DIR = Path(__file__).resolve().parent / "static"
log = logging.getLogger("intent_trade.web")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Start/stop the background KOL poller with the web process."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    bg_poller.start()
    try:
        pipe = _pipe()
        pipe.market.warm_quotes_async(pipe.storage.list_symbols())
    except Exception:  # noqa: BLE001
        pass
    try:
        yield
    finally:
        bg_poller.stop()


app = FastAPI(title="IntentTrade", version="0.1.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


_PIPELINE: Pipeline | None = None
_PIPELINE_LOCK = threading.Lock()


def _pipe() -> Pipeline:
    """Reuse the process pipeline so market caches span API requests."""
    global _PIPELINE
    if _PIPELINE is None:
        with _PIPELINE_LOCK:
            if _PIPELINE is None:
                _PIPELINE = Pipeline(load_settings())
    return _PIPELINE


def _storage() -> Storage:
    return Storage(load_settings().db_path)


def _display_payload(value: Any, timezone_name: str) -> Any:
    """Serialize datetimes with an explicit display offset for API clients."""

    if isinstance(value, datetime):
        aware = value.replace(tzinfo=ZoneInfo("UTC")) if value.tzinfo is None else value
        return aware.astimezone(ZoneInfo(timezone_name)).isoformat()
    if isinstance(value, list):
        return [_display_payload(item, timezone_name) for item in value]
    if isinstance(value, dict):
        return {
            key: _display_payload(item, timezone_name)
            for key, item in value.items()
        }
    return value


def _model_payload(model: Any, timezone_name: str) -> dict[str, Any]:
    return _display_payload(model.model_dump(mode="python"), timezone_name)


def _refresh_signal_decisions(pipe: Pipeline, signals: list) -> list:
    """Refresh active pending signals against warm quotes without stalling HTTP."""
    active_states = {
        "waiting_entry",
        "ready",
        "waiting_market_data",
        "waiting_risk_limit",
    }
    cached_quotes = getattr(pipe.market, "_quotes", {})
    changed = False
    for signal in signals:
        if signal.executed or signal.state.value not in active_states:
            continue
        if signal.symbol not in cached_quotes:
            continue
        pipe.broker.evaluate_signal(signal)
        changed = True
    return pipe.storage.list_signals() if changed else signals


def _fetch_quotes_parallel(
    pipe: Pipeline,
    symbols: list[str],
    timezone_name: str,
    *,
    swr: bool = True,
) -> dict[str, Any]:
    """Fetch quotes concurrently; in SWR mode never stall UI on expired quotes."""
    if not symbols:
        return {}
    getter = (
        pipe.market.get_snapshot_swr
        if swr and hasattr(pipe.market, "get_snapshot_swr")
        else pipe.market.get_current_snapshot
    )
    if len(symbols) == 1:
        sym = symbols[0]
        return {sym: _model_payload(getter(sym), timezone_name)}
    quotes: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=min(6, len(symbols))) as pool:
        futures = {sym: pool.submit(getter, sym) for sym in symbols}
        for sym, fut in futures.items():
            try:
                quotes[sym] = _model_payload(fut.result(), timezone_name)
            except Exception as exc:  # noqa: BLE001
                quotes[sym] = {
                    "symbol": sym,
                    "price": None,
                    "source": "unavailable",
                    "is_live": False,
                    "stale": True,
                    "error": str(exc),
                }
    return quotes


def _slim_post_payload(post: SocialPost, timezone_name: str) -> dict[str, Any]:
    """Serialize post without massive unused raw Twitter GraphQL blob."""
    return {
        "id": post.id,
        "platform": post.platform,
        "author_username": post.author_username,
        "author_display_name": post.author_display_name,
        "text": post.text,
        "created_at": _display_payload(post.created_at, timezone_name),
        "url": post.url,
        "media_urls": post.media_urls,
        "media_alt_texts": post.media_alt_texts,
        "fetched_at": _display_payload(post.fetched_at, timezone_name),
    }


def _enriched_kols(pipe: Pipeline) -> list[dict[str, Any]]:
    """Build subscription roster joined with archived counts and paper stats."""
    pipe.ensure_kols_seeded()
    timezone_name = pipe.settings.app.timezone
    kols = pipe.storage.list_kols(enabled_only=False)
    activity = pipe.storage.kol_activity_summary()
    stats_by_kol = {
        row.kol_username.lstrip("@").lower(): row.as_dict()
        for row in pipe.reporter.kol_stats()
    }
    out: list[dict[str, Any]] = []
    for k in kols:
        key = k.username.lstrip("@").lower()
        act = activity.get(key) or {}
        st = stats_by_kol.get(key) or {}
        row = _model_payload(k, timezone_name)
        row.update(
            {
                "posts_count": int(act.get("posts_count") or 0),
                "signals_count": int(act.get("signals_count") or 0),
                "active_signals_count": int(act.get("active_signals_count") or 0),
                "notes_count": int(act.get("notes_count") or 0),
                "pending_count": int(act.get("pending_count") or 0),
                "latest_post_at": _display_payload(
                    act.get("latest_post_at"), timezone_name
                ),
                "closed_trades": int(st.get("closed") or 0),
                "open_trades": int(st.get("open") or 0),
                "wins": int(st.get("wins") or 0),
                "losses": int(st.get("losses") or 0),
                "win_rate": float(st.get("win_rate") or 0.0),
                "total_pnl_usd": float(st.get("total_pnl_usd") or 0.0),
                "symbols": list(st.get("symbols") or []),
                "profile_url": f"https://x.com/{k.username}",
            }
        )
        out.append(row)
    return out


class KolCreatePayload(BaseModel):
    username: str
    display_name: str = ""
    weight: float = Field(default=1.0, ge=0.1, le=5.0)
    enabled: bool = True
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    fetch_now: bool = True
    analyze: bool = False
    background: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class KolUpdatePayload(BaseModel):
    display_name: Optional[str] = None
    weight: Optional[float] = Field(default=None, ge=0.1, le=5.0)
    enabled: Optional[bool] = None
    notes: Optional[str] = None
    tags: Optional[list[str]] = None


class KolSyncPayload(BaseModel):
    usernames: Optional[list[str]] = None
    analyze: bool = False
    max_analyze: int = Field(default=3, ge=0, le=50)
    settle: bool = True
    background: bool = False
    limit: Optional[int] = Field(default=None, ge=1, le=50)


def _spa_index() -> FileResponse:
    """Serve the dashboard shell for client-side feature routes."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    """Root serves the shell; client normalizes URL to /overview."""
    return _spa_index()


@app.get("/overview", response_class=HTMLResponse)
@app.get("/overview/{rest:path}", response_class=HTMLResponse)
def spa_overview(rest: str = "") -> FileResponse:
    """SPA shell for the overview / dashboard page."""
    return _spa_index()


@app.get("/kols", response_class=HTMLResponse)
@app.get("/kols/{rest:path}", response_class=HTMLResponse)
def spa_kols(rest: str = "") -> FileResponse:
    """SPA shell for the KOL subscriptions page."""
    return _spa_index()


@app.get("/timeline", response_class=HTMLResponse)
@app.get("/timeline/{rest:path}", response_class=HTMLResponse)
def spa_timeline(rest: str = "") -> FileResponse:
    """SPA shell for the symbol-timeline page (/timeline or /timeline/SNDK)."""
    return _spa_index()


@app.get("/tools", response_class=HTMLResponse)
@app.get("/tools/{rest:path}", response_class=HTMLResponse)
def spa_tools(rest: str = "") -> FileResponse:
    """SPA shell for the tools page."""
    return _spa_index()


@app.get("/symbol/{symbol}", response_class=HTMLResponse)
def spa_symbol(symbol: str) -> FileResponse:
    """Legacy deep-link → same shell; client maps to /timeline/{symbol}."""
    return _spa_index()


@app.get("/api/health")
def health() -> dict[str, Any]:
    s = load_settings()
    active_kols: list[str] = [k.username for k in s.kols if k.enabled]
    total_kols = len(active_kols)
    pending_count = 0
    feed_providers: list[str] = []
    feed_last_provider = s.twitter.source
    try:
        pipe = _pipe()
        feed_error = pipe.feed_error
        feed_providers = list(getattr(pipe.feed, "provider_names", []) or [s.twitter.source])
        feed_last_provider = str(getattr(pipe.feed, "last_provider", "") or s.twitter.source)
        pipe.ensure_kols_seeded()
        all_kols = pipe.storage.list_kols(enabled_only=False)
        active_kols = [k.username for k in all_kols if k.enabled]
        total_kols = len(all_kols)
        pending_count = len(pipe.storage.pending_post_ids())
    except Exception as exc:
        feed_error = str(exc)
    poll = bg_poller.status()
    return {
        "ok": True,
        "source": s.twitter.source,
        "feed_providers": feed_providers,
        "feed_last_provider": feed_last_provider,
        "poll_interval_seconds": s.twitter.poll_interval_seconds,
        "auto_poll": bool(getattr(s.twitter, "auto_poll", True)),
        "auto_poll_max_analyze": int(
            getattr(s.twitter, "auto_poll_max_analyze", 1) or 1
        ),
        "auto_poll_agent_tools": bool(
            getattr(s.twitter, "auto_poll_agent_tools", True)
        ),
        "poller": poll,
        "analysis_mode": s.analysis.mode,
        "llm_model": s.analysis.llm_model,
        "classifier_model": (
            s.analysis.classifier_model or s.analysis.llm_model
        ),
        "vision_model": (
            s.analysis.vision_model or s.analysis.llm_model
        ),
        "classifier_min_confidence": s.analysis.classifier_min_confidence,
        "memory_enabled": s.analysis.memory_enabled,
        "memory_lookback_hours": s.analysis.memory_lookback_hours,
        "memory_max_items": s.analysis.memory_max_items,
        "agent_tools_enabled": s.analysis.agent_tools_enabled,
        "agent_max_rounds": s.analysis.agent_max_rounds,
        "timezone": s.app.timezone,
        "market_quote_ttl_seconds": s.market.quote_ttl_seconds,
        "market_require_live_for_execution": s.market.require_live_for_execution,
        "feed_ready": not bool(feed_error),
        "feed_error": feed_error,
        "kols": active_kols,
        "kol_total": total_kols,
        "kol_enabled": len(active_kols),
        "pending_analyses": pending_count,
        "db": str(s.db_path),
    }


@app.get("/api/symbols")
def api_symbols() -> dict[str, Any]:
    """Fast distinct tradeable symbols list for Timeline quick-selector."""
    pipe = _pipe()
    return {"symbols": pipe.storage.list_symbols()}


@app.get("/api/overview")
def overview(
    kol: Optional[str] = Query(None, description="Optional KOL username filter"),
    post_limit: int = Query(60, ge=10, le=200),
) -> dict[str, Any]:
    pipe = _pipe()
    st = pipe.storage
    timezone_name = pipe.settings.app.timezone
    clean_kol = kol.lstrip("@").strip() if kol else None
    raw_signals = st.list_signals()
    symbols = sorted(
        {
            signal.symbol
            for signal in raw_signals
            if signal.symbol not in {"UNKNOWN", "N/A", ""}
        }
    )
    # Serve cached quotes immediately (SWR) and refresh stale quotes in background.
    quotes = _fetch_quotes_parallel(pipe, symbols, timezone_name, swr=True)
    all_signals = _refresh_signal_decisions(pipe, raw_signals)
    signals = (
        [
            s
            for s in all_signals
            if s.kol_username.lstrip("@").lower() == clean_kol.lower()
        ]
        if clean_kol
        else all_signals
    )
    recent_posts = st.list_posts(username=clean_kol, limit=post_limit, include_raw=False)
    # Ensure every visible signal's original tweet is included in PostReviewWorkspace.
    signal_post_ids = [s.post_id for s in signals[:80] if s.post_id]
    linked_posts_map = st.get_posts_by_ids(signal_post_ids, include_raw=False)
    posts_by_id = {p.id: p for p in recent_posts}
    for pid, post in linked_posts_map.items():
        if pid not in posts_by_id:
            posts_by_id[pid] = post
    posts = sorted(posts_by_id.values(), key=lambda p: p.created_at, reverse=True)

    notes = st.list_notes(limit=max(120, post_limit * 2), timezone_name=timezone_name, kol=clean_kol)
    trades = st.list_trades(kol=clean_kol)
    kol_stats = [x.as_dict() for x in pipe.reporter.kol_stats(kol=clean_kol)]
    overall = pipe.reporter.overall()
    kol_roster = _enriched_kols(pipe)
    pending_ids = st.pending_post_ids(kol=clean_kol)
    signal_states: dict[str, int] = {}
    for signal in signals:
        signal_states[signal.state.value] = signal_states.get(signal.state.value, 0) + 1
    if clean_kol:
        roster_row = next(
            (r for r in kol_roster if r["username"].lower() == clean_kol.lower()),
            {},
        )
        counts_payload = {
            "posts": int(roster_row.get("posts_count") or len(posts)),
            "signals": int(roster_row.get("signals_count") or len(signals)),
            "notes": int(roster_row.get("notes_count") or len(notes)),
            "trades": len(trades),
            "open_trades": sum(1 for t in trades if t.status.value == "open"),
            "pending_posts": len(pending_ids),
            "signal_states": signal_states,
            "waiting_signals": signal_states.get("waiting_entry", 0),
            "ready_signals": signal_states.get("ready", 0),
        }
    else:
        base_counts = st.counts()
        counts_payload = {
            **base_counts,
            "open_trades": sum(1 for t in trades if t.status.value == "open"),
            "pending_posts": len(pending_ids),
            "signal_states": signal_states,
            "waiting_signals": signal_states.get("waiting_entry", 0),
            "ready_signals": signal_states.get("ready", 0),
        }
    return {
        "counts": counts_payload,
        "posts": [_slim_post_payload(p, timezone_name) for p in posts],
        "signals": [_model_payload(s, timezone_name) for s in signals[:80]],
        "notes": [_model_payload(n, timezone_name) for n in notes[:120]],
        "trades": [_model_payload(t, timezone_name) for t in trades[:60]],
        "kol_stats": kol_stats,
        "overall": overall,
        "quotes": quotes,
        "kols": kol_roster,
        "pending_post_ids": pending_ids[:200],
        "active_filter_kol": clean_kol,
    }


@app.get("/api/kols")
def api_list_kols() -> dict[str, Any]:
    """List all custom/seeded KOL subscriptions with live stats."""
    pipe = _pipe()
    items = _enriched_kols(pipe)
    return {
        "kols": items,
        "total": len(items),
        "enabled": sum(1 for item in items if item.get("enabled")),
        "source": pipe.settings.twitter.source,
        "feed_ready": not bool(pipe.feed_error),
        "feed_error": pipe.feed_error,
    }


_INFLIGHT_KOL_FETCHES: set[str] = set()
_INFLIGHT_KOL_LOCK = threading.Lock()


def _spawn_kol_fetch(pipe: Pipeline, username: str, *, limit: int = 20) -> bool:
    """Kick off a non-blocking single-KOL fetch thread and wake analysis when done."""
    key = username.lstrip("@").strip().lower()
    with _INFLIGHT_KOL_LOCK:
        if key in _INFLIGHT_KOL_FETCHES:
            return False
        _INFLIGHT_KOL_FETCHES.add(key)

    pipe.storage.record_kol_fetch(username, status="fetching", new_count=0, error="")

    def _worker() -> None:
        try:
            res = pipe.ingest_kol(username, limit=limit)
            if res.get("new_posts"):
                bg_poller.wakeup_analysis()
        except Exception as exc:  # noqa: BLE001
            log.warning("background fetch for @%s failed: %s", username, exc)
        finally:
            with _INFLIGHT_KOL_LOCK:
                _INFLIGHT_KOL_FETCHES.discard(key)

    threading.Thread(
        target=_worker,
        name=f"intent-trade-fetch-{key[:16]}",
        daemon=True,
    ).start()
    return True


@app.post("/api/kols")
def api_create_kol(payload: KolCreatePayload) -> dict[str, Any]:
    """Subscribe a Twitter/X KOL and optionally fetch their latest posts."""
    pipe = _pipe()
    pipe.ensure_kols_seeded()
    try:
        handle = normalize_kol_username(payload.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_tags = [str(t).strip() for t in (payload.tags or []) if str(t).strip()][:8]
    existing = pipe.storage.get_kol(handle)
    kol = pipe.storage.upsert_kol(
        KOL(
            username=handle,
            display_name=payload.display_name.strip(),
            weight=payload.weight,
            enabled=payload.enabled,
            notes=payload.notes.strip(),
            tags=clean_tags,
        )
    )

    fetch_result: Optional[dict[str, Any]] = None
    queued = False
    if payload.fetch_now and payload.background:
        _spawn_kol_fetch(pipe, kol.username, limit=payload.limit)
        queued = True
    elif payload.fetch_now:
        fetch_result = _run_single_kol_fetch(
            pipe,
            kol.username,
            limit=payload.limit,
            analyze=payload.analyze,
            max_analyze=3 if payload.analyze else 0,
        )
        if fetch_result.get("new_posts"):
            bg_poller.wakeup_analysis()
    elif kol.enabled:
        bg_poller.wakeup_fetch()

    roster = _enriched_kols(pipe)
    created_row = next(
        (item for item in roster if item["username"].lower() == kol.username.lower()),
        _model_payload(kol, pipe.settings.app.timezone),
    )
    return {
        "ok": True,
        "created": existing is None,
        "queued": queued,
        "kol": created_row,
        "fetch": fetch_result,
    }


@app.patch("/api/kols/{username}")
def api_update_kol(username: str, payload: KolUpdatePayload) -> dict[str, Any]:
    """Update subscription settings (enabled, display_name, weight, notes, tags)."""
    pipe = _pipe()
    pipe.ensure_kols_seeded()
    updated = pipe.storage.update_kol(
        username,
        display_name=payload.display_name,
        weight=payload.weight,
        enabled=payload.enabled,
        notes=payload.notes,
        tags=payload.tags,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到订阅的 KOL: @{username.lstrip('@')}")
    if payload.enabled is True:
        bg_poller.wakeup_fetch()
    roster = _enriched_kols(pipe)
    row = next(
        (item for item in roster if item["username"].lower() == updated.username.lower()),
        _model_payload(updated, pipe.settings.app.timezone),
    )
    return {"ok": True, "kol": row}


@app.delete("/api/kols/{username}")
def api_delete_kol(username: str) -> dict[str, Any]:
    """Unsubscribe a KOL (historical archived posts and signals are preserved)."""
    pipe = _pipe()
    pipe.ensure_kols_seeded()
    deleted = pipe.storage.delete_kol(username)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"未找到订阅的 KOL: @{username.lstrip('@')}")
    return {"ok": True, "username": username.lstrip("@")}


def _run_single_kol_fetch(
    pipe: Pipeline,
    username: str,
    *,
    limit: int = 20,
    analyze: bool = False,
    max_analyze: int = 3,
) -> dict[str, Any]:
    """Pull posts for one KOL and optionally analyze pending posts without 500 on AI failure."""
    timezone_name = pipe.settings.app.timezone
    handle = username.lstrip("@").strip()
    try:
        res = pipe.ingest_kol(handle, limit=limit)
    except RuntimeError as exc:
        return {
            "ok": False,
            "username": handle,
            "fetched": 0,
            "new_posts": 0,
            "analyzed": 0,
            "structured_signals": 0,
            "notes": 0,
            "feed_error": str(exc),
            "analysis_errors": [],
            "analyses": [],
            "posts": [],
            "pending_analyses": len(pipe.storage.pending_post_ids(kol=handle)),
        }

    new_posts = res["new_posts"]
    posts = res["posts"]
    analyses_out: list[dict[str, Any]] = []
    analysis_errors: list[dict[str, str]] = []
    signals_total = 0
    notes_total = 0

    if analyze and max_analyze > 0:
        pending = pipe.pending_posts(limit=max(50, max_analyze), kol=handle)[:max_analyze]
        for p in pending:
            try:
                a = pipe.analyze_post(p)
                pipe.storage.save_analysis(
                    p.id, p.author_username, _model_payload(a, timezone_name)
                )
                sigs, notes = pipe.persist_analyses([a])
                pipe.execute_pending_signals()
                signals_total += len(sigs)
                notes_total += len(notes)
                persisted = [s for s in pipe.storage.list_signals() if s.post_id == p.id]
                analyses_out.append(
                    {
                        "post_id": p.id,
                        "text": p.text[:120],
                        "signal_type": a.signal_type.value,
                        "direction": a.direction.value,
                        "symbols": a.canonical_symbols,
                        "entry": a.entry_price,
                        "sl": a.stop_loss,
                        "tp": a.take_profit,
                        "action": a.action.value,
                        "position_state": a.position_state.value,
                        "entry_mode": a.entry_mode.value,
                        "confidence": a.confidence,
                        "summary": a.summary,
                        "persisted_signals": len(sigs),
                        "persisted_notes": len(notes),
                        "signals": [_model_payload(s, timezone_name) for s in persisted],
                    }
                )
            except Exception as exc:  # noqa: BLE001
                analysis_errors.append({"post_id": p.id, "error": str(exc)})
                # Stop after first upstream auth/rate error so we don't spam failures
                break

    if new_posts:
        bg_poller.wakeup_analysis()

    return {
        "ok": True,
        "username": handle,
        "fetched": res["fetched"],
        "new_posts": len(new_posts),
        "provider": res.get("provider") or pipe.settings.twitter.source,
        "analyzed": len(analyses_out),
        "structured_signals": signals_total,
        "notes": notes_total,
        "feed_error": "",
        "analysis_errors": analysis_errors,
        "analyses": analyses_out,
        "posts": [_model_payload(p, timezone_name) for p in posts],
        "pending_analyses": len(pipe.storage.pending_post_ids(kol=handle)),
    }


@app.post("/api/kols/{username}/fetch")
def api_fetch_kol(
    username: str,
    limit: int = Query(20, ge=1, le=50),
    analyze: bool = Query(False),
    max_analyze: int = Query(3, ge=0, le=20),
    background: bool = Query(False),
) -> dict[str, Any]:
    """Pull latest tweets for a specific KOL (and optionally analyze)."""
    pipe = _pipe()
    pipe.ensure_kols_seeded()
    try:
        handle = normalize_kol_username(username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if background:
        _spawn_kol_fetch(pipe, handle, limit=limit)
        roster = _enriched_kols(pipe)
        row = next((item for item in roster if item["username"].lower() == handle.lower()), None)
        return {
            "ok": True,
            "queued": True,
            "username": handle,
            "fetched": 0,
            "new_posts": 0,
            "analyzed": 0,
            "structured_signals": 0,
            "notes": 0,
            "feed_error": "",
            "analysis_errors": [],
            "pending_analyses": len(pipe.storage.pending_post_ids(kol=handle)),
            "kol": row,
        }
    result = _run_single_kol_fetch(
        pipe,
        handle,
        limit=limit,
        analyze=analyze,
        max_analyze=max_analyze,
    )
    if not result["ok"] and result["feed_error"]:
        raise HTTPException(status_code=503, detail=result["feed_error"])
    roster = _enriched_kols(pipe)
    row = next((item for item in roster if item["username"].lower() == handle.lower()), None)
    result["kol"] = row
    return result


@app.post("/api/kols/sync")
def api_sync_kols(payload: Optional[KolSyncPayload] = None) -> dict[str, Any]:
    """Pull latest tweets across all enabled KOLs (or a specified subset)."""
    body = payload or KolSyncPayload()
    pipe = _pipe()
    pipe.ensure_kols_seeded()
    targets = (
        [u.lstrip("@").strip() for u in body.usernames if str(u).strip()]
        if body.usernames
        else pipe.active_kol_usernames()
    )
    if not targets:
        return {
            "ok": True,
            "targets": [],
            "results": [],
            "total_fetched": 0,
            "total_new_posts": 0,
            "analyzed": 0,
            "structured_signals": 0,
            "notes": 0,
            "new_trades": 0,
            "settled_trades": 0,
            "feed_error": "",
            "analysis_error": "",
            "pending_analyses": len(pipe.storage.pending_post_ids()),
        }

    limit = body.limit or pipe.settings.twitter.max_posts_per_kol
    if body.background:
        for handle in targets:
            _spawn_kol_fetch(pipe, handle, limit=limit)
        if body.analyze:
            bg_poller.wakeup_analysis()
        return {
            "ok": True,
            "queued": True,
            "targets": targets,
            "results": [],
            "total_fetched": 0,
            "total_new_posts": 0,
            "analyzed": 0,
            "structured_signals": 0,
            "notes": 0,
            "new_trades": 0,
            "settled_trades": 0,
            "feed_error": "",
            "analysis_error": "",
            "pending_analyses": len(pipe.storage.pending_post_ids()),
        }

    per_kol: list[dict[str, Any]] = []
    total_fetched = 0
    total_new = 0
    feed_errors: list[str] = []

    for handle in targets:
        res = _run_single_kol_fetch(
            pipe, handle, limit=limit, analyze=False, max_analyze=0
        )
        per_kol.append(
            {
                "username": handle,
                "ok": res["ok"],
                "fetched": res["fetched"],
                "new_posts": res["new_posts"],
                "feed_error": res["feed_error"],
            }
        )
        total_fetched += int(res["fetched"])
        total_new += int(res["new_posts"])
        if res["feed_error"]:
            feed_errors.append(f"@{handle}: {res['feed_error']}")

    analyzed = 0
    structured_signals = 0
    notes_count = 0
    new_trades = 0
    settled_trades = 0
    analysis_error = ""

    if body.analyze and body.max_analyze > 0:
        try:
            analyses, sigs, notes = pipe.analyze_new_posts(
                max_analyze=body.max_analyze
            )
            analyzed = len(analyses)
            structured_signals = len(sigs)
            notes_count = len(notes)
        except Exception as exc:  # noqa: BLE001
            analysis_error = str(exc)

    trades = pipe.execute_pending_signals()
    new_trades = len([t for t in trades if t])
    if body.settle:
        settled = pipe.broker.settle_open_trades(
            path_resolution=pipe.settings.backtest.path_resolution
        )
        settled_trades = len(settled)

    if total_new > 0:
        bg_poller.wakeup_analysis()

    return {
        "ok": len(feed_errors) < len(targets),
        "targets": targets,
        "results": per_kol,
        "total_fetched": total_fetched,
        "total_new_posts": total_new,
        "analyzed": analyzed,
        "structured_signals": structured_signals,
        "notes": notes_count,
        "new_trades": new_trades,
        "settled_trades": settled_trades,
        "feed_error": "; ".join(feed_errors),
        "analysis_error": analysis_error,
        "pending_analyses": len(pipe.storage.pending_post_ids()),
    }


@app.post("/api/posts/{post_id}/analyze")
def api_analyze_post(
    post_id: str,
    force: bool = Query(False, description="Re-analyze if no executed trade exists"),
) -> dict[str, Any]:
    """Analyze (or safely re-analyze) one archived post on demand."""
    pipe = _pipe()
    timezone_name = pipe.settings.app.timezone
    post = pipe.storage.get_post(post_id)
    if post is None:
        raise HTTPException(status_code=404, detail=f"未找到推文 {post_id}")

    if force:
        if pipe.storage.post_has_executed_outputs(post_id):
            raise HTTPException(
                status_code=409,
                detail="该推文已产生模拟成交记录，为保障成交账本一致性不允许覆盖重析",
            )
    else:
        existing_sigs = [s for s in pipe.storage.list_signals() if s.post_id == post_id]
        existing_notes = [
            n for n in pipe.storage.list_notes(limit=2000) if n.post_id == post_id
        ]
        if existing_sigs or existing_notes:
            return {
                "ok": True,
                "post_id": post_id,
                "already_analyzed": True,
                "signals": [_model_payload(s, timezone_name) for s in existing_sigs],
                "notes": [_model_payload(n, timezone_name) for n in existing_notes],
                "trades": [],
            }

    try:
        analysis = pipe.analyze_post(post)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "post_id": post_id,
            "error": str(exc),
        }

    if force and not pipe.storage.clear_unexecuted_post_outputs(post_id):
        raise HTTPException(
            status_code=409,
            detail="该推文已产生模拟成交记录，为保障成交账本一致性不允许覆盖重析",
        )
    pipe.storage.save_analysis(
        post.id, post.author_username, _model_payload(analysis, timezone_name)
    )
    sigs, notes = pipe.persist_analyses([analysis])
    trades = pipe.execute_pending_signals()
    persisted = [s for s in pipe.storage.list_signals() if s.post_id == post.id]
    return {
        "ok": True,
        "post_id": post_id,
        "already_analyzed": False,
        "analysis": _model_payload(analysis, timezone_name),
        "signals": [_model_payload(s, timezone_name) for s in persisted or sigs],
        "notes": [_model_payload(n, timezone_name) for n in notes],
        "trades": [_model_payload(t, timezone_name) for t in trades if t],
    }


@app.get("/api/symbol/{symbol}")
def symbol_view(symbol: str) -> dict[str, Any]:
    pipe = _pipe()
    resolved = pipe.ticker_map.resolve(symbol) or symbol
    timezone_name = pipe.settings.app.timezone
    snapshot = _display_payload(
        pipe.storage.symbol_snapshot(resolved, timezone_name), timezone_name
    )
    getter = (
        pipe.market.get_snapshot_swr
        if hasattr(pipe.market, "get_snapshot_swr")
        else pipe.market.get_current_snapshot
    )
    snapshot["quote"] = _model_payload(getter(resolved), timezone_name)
    return snapshot


@app.get("/api/market/{symbol}")
def market_view(symbol: str) -> dict[str, Any]:
    """Read the latest quote and recent bars for one canonical symbol."""

    pipe = _pipe()
    resolved = pipe.ticker_map.resolve(symbol) or symbol
    quote = pipe.market.get_current_snapshot(resolved)
    bars = pipe.market.get_history(resolved, days=30)
    timezone_name = pipe.settings.app.timezone
    return {
        "symbol": resolved,
        "quote": _model_payload(quote, timezone_name),
        "bars": [_model_payload(bar, timezone_name) for bar in bars[-60:]],
    }


@app.get("/api/klines/{symbol}")
def klines_view(
    symbol: str,
    interval: str = Query("1d", description="1m|5m|15m|1h|4h|1d|1w"),
    limit: int = Query(300, ge=1, le=1000),
    markers: bool = Query(True, description="Include signal/trade overlay markers"),
    include_quote: bool = Query(True, description="Include the latest quote payload"),
) -> dict[str, Any]:
    """OHLCV candles for TradingView-style chart + optional intent markers."""

    from intent_trade.market.klines import SUPPORTED_INTERVALS, normalize_interval

    pipe = _pipe()
    # Accept aliases (e.g. 闪迪 → SNDK) the same way as /api/symbol
    resolved = pipe.ticker_map.resolve(symbol) or symbol.upper()
    if resolved == symbol and symbol != symbol.upper():
        resolved = pipe.ticker_map.resolve(symbol.upper()) or resolved
    timezone_name = pipe.settings.app.timezone
    try:
        interval_n = normalize_interval(interval)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    result = pipe.market.get_klines(resolved, interval=interval_n, limit=limit)
    quote = pipe.market.get_current_snapshot(resolved) if include_quote else None
    payload: dict[str, Any] = {
        "symbol": resolved,
        "asset_class": pipe.ticker_map.asset_class_of(resolved),
        "interval": interval_n,
        "intervals": list(SUPPORTED_INTERVALS),
        "limit": limit,
        "source": result.source,
        "provider_symbol": result.provider_symbol,
        "is_live": result.is_live,
        "error": result.error,
        "count": len(result.bars),
        "bars": [
            {
                "ts": _display_payload(b.ts, timezone_name),
                "time": int(b.ts.timestamp()),
                "open": b.open,
                "high": b.high,
                "low": b.low,
                "close": b.close,
                "volume": b.volume,
            }
            for b in result.bars
        ],
        "quote": _model_payload(quote, timezone_name) if quote is not None else None,
    }

    if markers:
        snap = pipe.storage.symbol_snapshot(resolved, timezone_name)
        signals_raw = snap.get("structured_signals") or []
        notes_raw = snap.get("notes") or []
        trades_raw = snap.get("trades") or []

        def _as_dict(item: Any) -> dict[str, Any]:
            if hasattr(item, "model_dump"):
                return item.model_dump(mode="python")
            return item if isinstance(item, dict) else {}

        def _dir_token(value: Any) -> str:
            """Normalize Direction enum / 'Direction.LONG' / 'long' → long|short|…"""
            if value is None:
                return "unknown"
            if hasattr(value, "value"):
                value = value.value
            s = str(value).strip()
            if s.startswith("Direction."):
                s = s.split(".", 1)[1]
            s = s.lower()
            if s in {"long", "short", "flat", "unknown"}:
                return s
            return "unknown"

        def _ts_unix(value: Any) -> Optional[int]:
            if value is None:
                return None
            if isinstance(value, datetime):
                dt = value.replace(tzinfo=ZoneInfo("UTC")) if value.tzinfo is None else value
                return int(dt.timestamp())
            try:
                raw = str(value).replace("Z", "+00:00")
                dt = datetime.fromisoformat(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=ZoneInfo("UTC"))
                return int(dt.timestamp())
            except ValueError:
                return None

        post_ids: list[str] = []
        for s in signals_raw:
            s = _as_dict(s)
            if s.get("post_id"):
                post_ids.append(str(s["post_id"]))
        for n in notes_raw:
            n = _as_dict(n)
            if n.get("post_id"):
                post_ids.append(str(n["post_id"]))
        get_posts = getattr(pipe.storage, "get_posts_by_ids", None)
        posts_by_id = get_posts(post_ids) if callable(get_posts) else {}

        def _post_payload(post_id: str | None) -> dict[str, Any]:
            if not post_id:
                return {}
            post = posts_by_id.get(str(post_id))
            if not post:
                return {"post_id": post_id}
            return {
                "post_id": post.id,
                "post_text": post.text,
                "post_url": post.url,
                "post_author": post.author_username,
                "post_time": _display_payload(post.created_at, timezone_name),
            }

        event_markers: list[dict[str, Any]] = []
        for s in signals_raw:
            s = _as_dict(s)
            ts_unix = _ts_unix(s.get("signal_time") or s.get("created_at"))
            if ts_unix is None:
                continue
            direction = _dir_token(s.get("direction"))
            is_long = direction == "long"
            is_short = direction == "short"
            # long=green↑, short=red↓, unknown=gray●
            if is_long:
                color, shape, position, label = (
                    "#3dd68c",
                    "arrowUp",
                    "belowBar",
                    "看多",
                )
            elif is_short:
                color, shape, position, label = (
                    "#ff6b7a",
                    "arrowDown",
                    "aboveBar",
                    "看空",
                )
            else:
                color, shape, position, label = (
                    "#9a9a9a",
                    "circle",
                    "belowBar",
                    "观察",
                )
            post_bits = _post_payload(s.get("post_id"))
            event_markers.append(
                {
                    "time": ts_unix,
                    "position": position,
                    "shape": shape,
                    "color": color,
                    "text": label,
                    "kind": "signal",
                    "direction": direction,
                    "price": s.get("entry_price") or s.get("current_price"),
                    "entry_price": s.get("entry_price"),
                    "stop_loss": s.get("stop_loss"),
                    "take_profit": s.get("take_profit"),
                    "state": s.get("state"),
                    "kol": s.get("kol_username"),
                    "summary": s.get("summary") or s.get("decision_reason") or "",
                    "source_text": (s.get("source_text") or "")[:500],
                    **post_bits,
                }
            )

        for n in notes_raw:
            n = _as_dict(n)
            ts_unix = _ts_unix(n.get("note_time") or n.get("created_at"))
            if ts_unix is None:
                continue
            hint = _dir_token(n.get("direction_hint"))
            is_long = hint == "long"
            is_short = hint == "short"
            # notes: gray by default; green/red only with explicit long/short hint
            if is_long:
                color, position = "#3dd68c", "belowBar"
            elif is_short:
                color, position = "#ff6b7a", "aboveBar"
            else:
                color, position = "#9a9a9a", "belowBar"
            post_bits = _post_payload(n.get("post_id"))
            event_markers.append(
                {
                    "time": ts_unix,
                    "position": position,
                    "shape": "circle",
                    "color": color,
                    "text": "笔记",
                    "kind": "note",
                    "direction": hint,
                    "kol": n.get("kol_username"),
                    "summary": (n.get("content") or "")[:240],
                    "source_text": (n.get("content") or "")[:500],
                    **post_bits,
                }
            )

        trade_markers: list[dict[str, Any]] = []
        for tr in trades_raw:
            tr = _as_dict(tr)
            ts_unix = _ts_unix(tr.get("entry_time") or tr.get("created_at"))
            if ts_unix is None:
                continue
            trade_markers.append(
                {
                    "time": ts_unix,
                    "position": "belowBar",
                    "shape": "square",
                    "color": "#e8b84a",
                    "text": "成交",
                    "kind": "trade",
                    "price": tr.get("entry_price"),
                    "status": tr.get("status"),
                    "kol": tr.get("kol_username"),
                    "summary": f"模拟成交 {tr.get('entry_price')}",
                }
            )

        price_lines: list[dict[str, Any]] = []
        latest = _as_dict(signals_raw[0]) if signals_raw else None
        if latest:
            for key, title, color in (
                ("entry_price", "入场", "#c8c8c8"),
                ("stop_loss", "止损", "#ff6b7a"),
                ("take_profit", "止盈", "#3dd68c"),
                ("trigger_price", "触发", "#e8b84a"),
            ):
                val = latest.get(key)
                if val is not None:
                    try:
                        price_lines.append(
                            {
                                "price": float(val),
                                "title": title,
                                "color": color,
                                "lineWidth": 1,
                                "lineStyle": 2,
                            }
                        )
                    except (TypeError, ValueError):
                        pass
        payload["markers"] = event_markers + trade_markers
        payload["price_lines"] = price_lines
        payload["events"] = event_markers  # richer payload for hover tooltips
    return payload


@app.post("/api/fetch")
def api_fetch(
    username: str = Query("xtony1314"),
    limit: int = Query(10, ge=1, le=50),
    analyze: bool = Query(True),
    vision: bool = Query(
        False,
        description="Deprecated; original images are analyzed automatically",
    ),
) -> dict[str, Any]:
    """Pull latest posts for one KOL; optionally LLM-analyze new ones."""
    pipe = _pipe()
    result = _run_single_kol_fetch(
        pipe,
        username.lstrip("@"),
        limit=limit,
        analyze=analyze,
        max_analyze=limit if analyze else 0,
    )
    if not result["ok"] and result["feed_error"]:
        raise HTTPException(status_code=503, detail=result["feed_error"])
    return {
        "fetched": result["fetched"],
        "new_posts": result["new_posts"],
        "analyzed": result["analyzed"],
        "analyses": result["analyses"],
        "analysis_errors": result["analysis_errors"],
        "pending_analyses": result["pending_analyses"],
        "posts": result["posts"],
    }


@app.post("/api/run")
def api_run(
    skip_fetch: bool = Query(False),
    max_analyze: int = Query(10, ge=0, le=50),
    settle: bool = Query(True),
    vision: bool = Query(False),
    background: bool = Query(False),
) -> dict[str, Any]:
    pipe = _pipe()
    if background:
        if not skip_fetch:
            for handle in pipe.active_kol_usernames():
                _spawn_kol_fetch(pipe, handle, limit=pipe.settings.twitter.max_posts_per_kol)
        bg_poller.wakeup_analysis()
        return {
            "ok": True,
            "queued": True,
            "new_posts": 0,
            "analyses": 0,
            "structured_signals": 0,
            "notes": 0,
            "new_trades": 0,
            "settled_trades": 0,
            "feed_error": pipe.feed_error,
            "analysis_error": "",
            "pending_analyses": len(pipe.storage.pending_post_ids()),
        }
    posts_new = pipe.ingest() if not skip_fetch else []
    analyses: list = []
    signals: list = []
    notes: list = []
    analysis_error = ""
    if max_analyze > 0:
        try:
            analyses, signals, notes = pipe.analyze_new_posts(
                vision=vision,
                max_analyze=max_analyze,
            )
        except Exception as exc:  # noqa: BLE001
            analysis_error = str(exc)
    trades = pipe.execute_pending_signals()
    settled: list = []
    if settle:
        settled = pipe.broker.settle_open_trades(
            path_resolution=pipe.settings.backtest.path_resolution
        )
    if posts_new:
        bg_poller.wakeup_analysis()
    stats = {
        "kol": [s.as_dict() for s in pipe.reporter.kol_stats()],
        "overall": pipe.reporter.overall(),
    }
    signal_states: dict[str, int] = {}
    for signal in pipe.storage.list_signals():
        signal_states[signal.state.value] = signal_states.get(signal.state.value, 0) + 1
    return {
        "new_posts": len(posts_new),
        "analyses": len(analyses),
        "structured_signals": len(signals),
        "notes": len(notes),
        "new_trades": len([t for t in trades if t]),
        "settled_trades": len(settled),
        "signal_states": signal_states,
        "waiting_signals": signal_states.get("waiting_entry", 0),
        "ready_signals": signal_states.get("ready", 0),
        "feed_error": pipe.feed_error,
        "analysis_error": analysis_error,
        "pending_analyses": len(pipe.storage.pending_post_ids()),
        "stats": stats,
    }


@app.post("/api/analyze-text")
def analyze_text(payload: dict[str, Any]) -> dict[str, Any]:
    text = str(payload.get("text") or "").strip()
    if not text:
        return {"error": "请输入待解析的文本"}
    pipe = _pipe()
    post = SocialPost(
        id="web_dryrun",
        author_username=str(payload.get("kol") or "dryrun"),
        text=text,
        created_at=datetime.utcnow(),
    )
    try:
        a = pipe.analyzer.analyze(post)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"AI 解析失败：{exc}"}
    timezone_name = pipe.settings.app.timezone
    result = _model_payload(a, timezone_name)
    if a.canonical_symbols:
        signal = TradingSignal(
            post_id=post.id,
            kol_username=post.author_username,
            symbol=a.canonical_symbols[0],
            direction=a.direction,
            action=a.action,
            position_state=a.position_state,
            entry_mode=a.entry_mode,
            entry_price=a.entry_price,
            entry_price_low=a.entry_price_low,
            entry_price_high=a.entry_price_high,
            trigger_price=a.trigger_price,
            stop_loss=a.stop_loss,
            take_profit=a.take_profit,
            take_profit_levels=a.take_profit_levels,
            entry_condition=a.entry_condition,
            time_horizon=a.time_horizon,
            confidence=a.confidence,
            summary=a.summary,
            source_text=a.analysis_text,
            signal_time=post.created_at,
        )
        quote = pipe.market.get_current_snapshot(signal.symbol)
        decision = evaluate_signal(
            signal,
            quote,
            require_live=(
                pipe.settings.market.require_live_for_execution
                and (pipe.settings.twitter.source or "mock").lower() != "mock"
            ),
            max_age_hours=0,
            tolerance_pct=pipe.settings.execution.entry_tolerance_pct,
        )
        result["decision"] = _model_payload(decision, timezone_name)
        result["market"] = _model_payload(quote, timezone_name)
    return result
