"""Whitelisted market tools exposed to the intent-analysis agent."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Optional

from intent_trade.analysis.ticker_map import TickerMap
from intent_trade.market.klines import _normalize_binance_query


class IntentAgentTools:
    def __init__(
        self,
        ticker_map: TickerMap,
        market: Any,
        *,
        default_lookback_days: int = 365,
    ) -> None:
        self.ticker_map = ticker_map
        self.market = market
        self.default_lookback_days = max(7, min(default_lookback_days, 1000))
        self._discovered: dict[str, dict[str, Any]] = {}
        self._verified_symbols: set[str] = set()
        self._cache: dict[str, dict[str, Any]] = {}

    def start_session(self) -> None:
        """Reset per-post verification and quote caches."""

        self._discovered.clear()
        self._verified_symbols.clear()
        self._cache.clear()

    def definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_instruments",
                "description": (
                    "Search BOTH Binance (USD-M Futures perpetuals, TradFi equity/pre-IPO/"
                    "commodity perpetuals like ANTUSDT/SNDKUSDT/OPENAIUSDT, and bStocks like "
                    "ANTBUSDT) AND Yahoo Finance (US/global equities, ADRs, ETFs, crypto). "
                    "Accepts company names, tickers, or Binance contract symbols (e.g. 'ANTUSDT', "
                    "'ANT', 'Anthropic', 'ZECUSDC', '币安ant合约'). Use this before declaring "
                    "any mentioned asset unmapped."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_market_snapshot",
                "description": (
                    "Get the latest price and source (Binance Spot/bStock/USD-M Futures "
                    "tried before yfinance). When a Binance USD-M Futures contract exists, "
                    "also returns live mark_price, index_price, and last_funding_rate."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {"symbol": {"type": "string"}},
                    "required": ["symbol"],
                },
            },
            {
                "name": "get_futures_funding",
                "description": (
                    "Get Binance USD-M Futures contract metadata, live mark/index price, "
                    "current funding rate, and recent funding-rate settlement history. "
                    "Use this to verify Binance perpetual contracts (e.g. ANTUSDT, BTCUSDT, "
                    "ZECUSDC) and claims about negative/positive funding rates."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                    },
                    "required": ["symbol"],
                },
            },
            {
                "name": "get_price_statistics",
                "description": (
                    "Get recent high, low, current price, high date, and drawdown from "
                    "the high for claims such as 'down 40% from the peak'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string"},
                        "lookback_days": {
                            "type": "integer",
                            "minimum": 7,
                            "maximum": 1000,
                        },
                    },
                    "required": ["symbol"],
                },
            },
            {
                "name": "register_instrument",
                "description": (
                    "Persist a newly discovered instrument into the ticker registry. "
                    "Call only after search_instruments or a successful quote/futures/"
                    "statistics lookup verified the symbol. For Binance TradFi equity "
                    "perpetuals like ANTUSDT (Anthropic, PBC), register the canonical "
                    "equity symbol (e.g. 'ANT') with asset_class='equity' and include "
                    "contract/company aliases (e.g. ['ANT', 'ANTUSDT', 'Anthropic'])."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "symbol": {"type": "string"},
                        "name": {"type": "string"},
                        "asset_class": {
                            "type": "string",
                            "enum": ["crypto", "equity", "etf", "other"],
                        },
                        "aliases": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "yfinance_symbol": {"type": "string"},
                    },
                    "required": ["symbol", "name", "asset_class", "aliases"],
                },
            },
        ]

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        cacheable = name in {
            "search_instruments",
            "get_market_snapshot",
            "get_futures_funding",
            "get_price_statistics",
        }
        cache_key = f"{name}:{json.dumps(arguments, sort_keys=True, default=str)}"
        if cacheable and cache_key in self._cache:
            return {**self._cache[cache_key], "cached": True}
        try:
            if name == "search_instruments":
                output = self.search_instruments(
                    str(arguments.get("query") or ""),
                    int(arguments.get("limit") or 8),
                )
            elif name == "get_market_snapshot":
                output = self.get_market_snapshot(str(arguments.get("symbol") or ""))
            elif name == "get_futures_funding":
                output = self.get_futures_funding(
                    str(arguments.get("symbol") or ""),
                    int(arguments.get("limit") or 12),
                )
            elif name == "get_price_statistics":
                output = self.get_price_statistics(
                    str(arguments.get("symbol") or ""),
                    int(arguments.get("lookback_days") or self.default_lookback_days),
                )
            elif name == "register_instrument":
                output = self.register_instrument(arguments)
            else:
                output = {"ok": False, "error": f"unknown tool: {name}"}
            if cacheable:
                self._cache[cache_key] = output
            return output
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:500]}

    def _yf_search(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        import yfinance as yf

        try:
            search = yf.Search(query, max_results=limit, news_count=0, raise_errors=True)
        except Exception:
            return []
        results: list[dict[str, Any]] = []
        for row in getattr(search, "quotes", []) or []:
            provider_symbol = str(row.get("symbol") or "").strip().upper()
            quote_type = str(row.get("quoteType") or "").strip().upper()
            if not provider_symbol or quote_type not in {
                "EQUITY",
                "ETF",
                "CRYPTOCURRENCY",
            }:
                continue
            asset_class = (
                "crypto"
                if quote_type == "CRYPTOCURRENCY"
                else "etf"
                if quote_type == "ETF"
                else "equity"
            )
            canonical = self.ticker_map.canonicalize_symbol(
                provider_symbol, asset_class
            )
            results.append(
                {
                    "symbol": canonical,
                    "provider_symbol": provider_symbol,
                    "name": str(
                        row.get("longname")
                        or row.get("shortname")
                        or row.get("name")
                        or provider_symbol
                    ),
                    "asset_class": asset_class,
                    "exchange": str(row.get("exchDisp") or row.get("exchange") or ""),
                    "quote_type": quote_type,
                    "source": "yfinance",
                }
            )
        return results

    def _binance_futures_search(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        fn = getattr(self.market, "search_binance_futures", None)
        if not callable(fn):
            return []
        try:
            return list(fn(query, limit=limit) or [])
        except Exception:
            return []

    def _check_bstock_spot(self, base_asset: str) -> Optional[str]:
        checker = getattr(self.market, "is_binance_spot_trading", None)
        if not callable(checker):
            return None
        base = str(base_asset or "").strip().upper()
        if not base or "." in base:
            return None
        pair = f"{base}BUSDT"
        try:
            if checker(pair) is True:
                return pair
        except Exception:
            return None
        return None

    def _record_discovered(self, candidate: dict[str, Any], *extra_keys: str) -> None:
        keys = [
            candidate.get("symbol"),
            candidate.get("provider_symbol"),
            candidate.get("binance_futures_symbol"),
            candidate.get("binance_spot_symbol"),
            *extra_keys,
        ]
        for key in keys:
            if key:
                self._discovered[str(key).strip().upper()] = candidate

    def search_instruments(self, query: str, limit: int = 8) -> dict[str, Any]:
        query = query.strip()
        if not query:
            return {"ok": False, "error": "query is required", "results": []}
        limit = max(1, min(limit, 10))

        # 1. Search Binance USD-M Futures (catches crypto perps, TradFi equities like ANTUSDT,
        #    Pre-IPO contracts like OPENAIUSDT, commodities like XAUUSDT, and CN phrases like '币安ant合约').
        binance_hits = self._binance_futures_search(query, limit=limit)

        # 2. Search Yahoo Finance on the original query and, if Binance matched a TradFi equity
        #    or query had contract suffixes (e.g. 'ANTUSDT' / '币安ant合约'), also look up the base ticker.
        yf_queries: list[str] = [query]
        norm_tokens = _normalize_binance_query(query)
        for hit in binance_hits:
            if hit.get("status") == "TRADING" and hit.get("asset_class") in {"equity", "etf"}:
                base = str(hit.get("base_asset") or "").strip().upper()
                if base and base not in yf_queries:
                    yf_queries.append(base)
        # If query looks like a contract ticker (ANTUSDT, 币安ant合约) and we didn't add the root yet:
        for tok in norm_tokens:
            if tok != query.upper() and 1 <= len(tok) <= 10 and tok not in yf_queries:
                yf_queries.append(tok)
                break

        yf_by_canonical: dict[str, dict[str, Any]] = {}
        yf_ordered: list[dict[str, Any]] = []
        for idx, q in enumerate(yf_queries[:3]):
            # Only perform secondary YF lookup when primary didn't already find that exact symbol
            if idx > 0 and q.upper() in yf_by_canonical:
                continue
            for item in self._yf_search(q, limit=limit):
                canon = item["symbol"].upper()
                if canon not in yf_by_canonical:
                    yf_by_canonical[canon] = item
                    yf_ordered.append(item)

        # 3. Merge Binance Futures hits with Yahoo Finance metadata (preserving exact full company names).
        merged: list[dict[str, Any]] = []
        merged_by_canonical: dict[str, dict[str, Any]] = {}

        for hit in binance_hits:
            status = str(hit.get("status") or "").upper()
            base = str(hit.get("base_asset") or "").upper()
            fsym = str(hit.get("symbol") or "").upper()
            asset_class = str(hit.get("asset_class") or "other").lower()
            canonical = str(hit.get("canonical_symbol") or base).upper()
            utype = str(hit.get("underlying_type") or "").upper()
            ctype = str(hit.get("contract_type") or "").upper()
            sub_types = list(hit.get("underlying_sub_type") or [])

            # If we already have an active TRADING contract for this canonical symbol,
            # don't clobber it with a secondary USDC/SETTLING contract; attach as secondary alias.
            if canonical in merged_by_canonical:
                existing = merged_by_canonical[canonical]
                extras = existing.setdefault("other_binance_contracts", [])
                if fsym != existing.get("binance_futures_symbol") and fsym not in extras:
                    extras.append(fsym)
                self._record_discovered(existing, fsym)
                continue

            yf_match = yf_by_canonical.get(canonical) or yf_by_canonical.get(base)
            # Only enrich equity/etf or exact matching crypto from Yahoo Finance
            if yf_match and (
                yf_match["asset_class"] == asset_class
                or (asset_class == "equity" and yf_match["asset_class"] == "etf")
            ):
                name = yf_match["name"]
                provider_symbol = yf_match["provider_symbol"]
                final_asset_class = yf_match["asset_class"]
                yf_exch = yf_match.get("exchange") or ""
                exchange = (
                    f"Binance Futures ({utype or ctype}) / {yf_exch}"
                    if yf_exch
                    else f"Binance Futures ({utype or ctype})"
                )
                quote_type = yf_match.get("quote_type") or utype or ctype
                source = "binance_futures+yfinance"
            else:
                name = (
                    f"{base} ({'TradFi ' if ctype == 'TRADIFI_PERPETUAL' else ''}{utype or 'Perpetual'})"
                    if status == "TRADING"
                    else f"{base} ({status} {utype or ctype})"
                )
                provider_symbol = base if asset_class != "crypto" else canonical
                final_asset_class = asset_class
                exchange = f"Binance Futures ({utype or ctype})"
                quote_type = utype or ctype
                source = "binance_futures"

            bstock_pair = (
                self._check_bstock_spot(base)
                if final_asset_class in {"equity", "etf"} and status == "TRADING"
                else None
            )

            candidate: dict[str, Any] = {
                "symbol": canonical,
                "provider_symbol": provider_symbol,
                "name": name,
                "asset_class": final_asset_class,
                "exchange": exchange,
                "quote_type": quote_type,
                "source": source,
                "binance_futures_symbol": fsym,
                "binance_futures_status": status,
                "contract_type": ctype,
                "underlying_type": utype,
                "underlying_sub_type": sub_types,
            }
            if bstock_pair:
                candidate["binance_spot_symbol"] = bstock_pair

            # Skip non-trading (e.g. SETTLING premarket ANTHROPICUSDT) when we already have
            # or will get a TRADING contract, but still keep it if nothing else matches.
            merged.append(candidate)
            merged_by_canonical[canonical] = candidate
            if status == "TRADING":
                self._record_discovered(candidate, base, fsym, bstock_pair or "")

        # 4. Append remaining Yahoo Finance results, enriching any equity/crypto that also trades on Binance.
        for yf_item in yf_ordered:
            canon = yf_item["symbol"].upper()
            if canon in merged_by_canonical:
                continue
            candidate = dict(yf_item)
            # Check if Binance also lists a Futures contract for this Yahoo Finance symbol.
            resolver = getattr(getattr(self.market, "klines", None), "resolve_binance_futures_contract", None)
            if callable(resolver):
                try:
                    b_contract = resolver(canon, asset_class=yf_item["asset_class"])
                except Exception:
                    b_contract = None
                if b_contract:
                    candidate["binance_futures_symbol"] = b_contract["symbol"]
                    candidate["binance_futures_status"] = b_contract["status"]
                    candidate["contract_type"] = b_contract["contract_type"]
                    candidate["underlying_type"] = b_contract["underlying_type"]
                    candidate["source"] = "yfinance+binance_futures"
                    if yf_item["asset_class"] in {"equity", "etf"}:
                        bstock = self._check_bstock_spot(b_contract["base_asset"])
                        if bstock:
                            candidate["binance_spot_symbol"] = bstock
            merged.append(candidate)
            merged_by_canonical[canon] = candidate
            self._record_discovered(candidate)

        # Rank active TRADING Binance+YF matches first, demote SETTLING/BREAK contracts.
        def _rank(item: dict[str, Any]) -> tuple[int, int]:
            st = str(item.get("binance_futures_status") or "").upper()
            if st and st != "TRADING":
                return (2, 0)
            src = str(item.get("source") or "")
            if "+" in src:
                return (0, 0)
            if src == "binance_futures":
                return (0, 1)
            return (1, 0)

        merged.sort(key=_rank)
        return {"ok": True, "query": query, "results": merged[:limit]}

    def _resolve_symbol_for_lookup(self, symbol: str) -> str:
        raw = symbol.strip()
        if not raw:
            return ""
        resolved = self.ticker_map.resolve(raw)
        if resolved:
            return resolved
        upper = raw.upper()
        discovered = self._discovered.get(upper)
        if discovered and discovered.get("symbol"):
            return str(discovered["symbol"]).upper()
        # Check Binance Futures catalog directly (e.g. ANTUSDT -> ANT, ZECUSDC -> ZEC-USD)
        klines = getattr(self.market, "klines", None)
        resolver = getattr(klines, "resolve_binance_futures_contract", None)
        if callable(resolver):
            try:
                contract = resolver(upper)
            except Exception:
                contract = None
            if contract:
                return str(contract["canonical_symbol"]).upper()
        return upper

    def get_market_snapshot(self, symbol: str) -> dict[str, Any]:
        canonical = self._resolve_symbol_for_lookup(symbol)
        if not canonical:
            return {"ok": False, "error": "symbol is required"}
        snapshot = self.market.get_current_snapshot(
            canonical,
            allow_fallback=False,
            force=True,
        )
        futures_info = None
        futures_getter = getattr(self.market, "get_binance_futures_info", None)
        if callable(futures_getter):
            try:
                futures_info = futures_getter(symbol.strip().upper(), funding_limit=6)
                if futures_info is None and canonical != symbol.strip().upper():
                    futures_info = futures_getter(canonical, funding_limit=6)
            except Exception:
                futures_info = None

        price = snapshot.price
        source = snapshot.source
        ts = snapshot.ts.isoformat() if snapshot.ts else None
        is_live = snapshot.is_live
        stale = snapshot.stale
        error = snapshot.error

        if (price is None or price <= 0) and futures_info and futures_info.get("mark_price"):
            price = float(futures_info["mark_price"])
            source = "binance_futures"
            ts = futures_info.get("timestamp")
            is_live = True
            stale = False
            error = None

        if price is not None and price > 0:
            self._verified_symbols.add(canonical.upper())

        payload: dict[str, Any] = {
            "ok": price is not None,
            "symbol": canonical,
            "price": price,
            "timestamp": ts,
            "source": source,
            "is_live": is_live,
            "stale": stale,
            "currency": snapshot.currency or ("USDT" if source.startswith("binance") else None),
            "previous_close": snapshot.previous_close,
            "error": error,
        }
        if futures_info:
            payload["binance_futures"] = {
                "futures_symbol": futures_info["futures_symbol"],
                "contract_type": futures_info["contract_type"],
                "underlying_type": futures_info["underlying_type"],
                "mark_price": futures_info["mark_price"],
                "index_price": futures_info["index_price"],
                "last_funding_rate": futures_info["last_funding_rate"],
                "last_funding_rate_pct": futures_info["last_funding_rate_pct"],
                "next_funding_time": futures_info["next_funding_time"],
                "recent_funding_rates": futures_info["recent_funding_rates"],
            }
        return payload

    def get_futures_funding(self, symbol: str, limit: int = 12) -> dict[str, Any]:
        raw = symbol.strip()
        if not raw:
            return {"ok": False, "error": "symbol is required"}
        canonical = self._resolve_symbol_for_lookup(raw)
        futures_getter = getattr(self.market, "get_binance_futures_info", None)
        if not callable(futures_getter):
            return {
                "ok": False,
                "symbol": canonical,
                "error": "binance futures provider is unavailable",
            }
        info = futures_getter(raw.upper(), funding_limit=limit)
        if info is None and canonical != raw.upper():
            info = futures_getter(canonical, funding_limit=limit)
        if not info:
            return {
                "ok": False,
                "symbol": canonical,
                "error": f"no active Binance USD-M Futures contract found for {raw}",
            }
        self._verified_symbols.add(str(info["canonical_symbol"]).upper())
        self._verified_symbols.add(str(info["futures_symbol"]).upper())
        return {"ok": True, **info}

    def get_price_statistics(
        self, symbol: str, lookback_days: int = 365
    ) -> dict[str, Any]:
        canonical = self._resolve_symbol_for_lookup(symbol)
        if not canonical:
            return {"ok": False, "error": "symbol is required"}
        days = max(7, min(int(lookback_days), 1000))
        # Trading calendars have fewer bars than calendar days. Request enough
        # history, then apply an exact calendar-day cutoff below.
        requested_bars = min(max(days + 30, int(days * 1.6)), 1000)
        result = self.market.get_klines(
            canonical,
            interval="1d",
            limit=requested_bars,
            force=True,
        )
        all_bars = result.bars
        if all_bars:
            cutoff = all_bars[-1].ts - timedelta(days=days)
            bars = [bar for bar in all_bars if bar.ts >= cutoff]
        else:
            bars = []
        if not bars:
            return {
                "ok": False,
                "symbol": canonical,
                "error": result.error or "no daily bars returned",
                "source": result.source,
            }
        high_bar = max(bars, key=lambda item: item.high)
        low_bar = min(bars, key=lambda item: item.low)
        snapshot = self.market.get_current_snapshot(
            canonical,
            allow_fallback=False,
            force=True,
        )
        current = snapshot.price if snapshot.price is not None else bars[-1].close
        drawdown = ((current / high_bar.high) - 1) * 100 if high_bar.high else None
        rebound = ((current / low_bar.low) - 1) * 100 if low_bar.low else None
        self._verified_symbols.add(canonical.upper())
        return {
            "ok": True,
            "symbol": canonical,
            "lookback_days": days,
            "bars": len(bars),
            "period_start_at": bars[0].ts.isoformat(),
            "period_end_at": bars[-1].ts.isoformat(),
            "current_price": current,
            "current_timestamp": (
                snapshot.ts.isoformat() if snapshot.ts else bars[-1].ts.isoformat()
            ),
            "period_high": high_bar.high,
            "period_high_at": high_bar.ts.isoformat(),
            "period_low": low_bar.low,
            "period_low_at": low_bar.ts.isoformat(),
            "drawdown_from_high_pct": drawdown,
            "rebound_from_low_pct": rebound,
            "source": result.source,
            "provider_symbol": result.provider_symbol,
            "is_live": result.is_live,
            "current_source": snapshot.source,
            "current_currency": snapshot.currency,
        }

    def register_instrument(self, arguments: dict[str, Any]) -> dict[str, Any]:
        requested = str(arguments.get("symbol") or "").strip().upper()
        yf_symbol = str(arguments.get("yfinance_symbol") or requested).strip().upper()
        asset_class = str(arguments.get("asset_class") or "other").strip().lower()
        canonical = self.ticker_map.canonicalize_symbol(requested, asset_class)
        candidate = (
            self._discovered.get(requested.upper())
            or self._discovered.get(canonical.upper())
            or self._discovered.get(yf_symbol.upper())
        )
        verified = (
            bool(candidate)
            or canonical.upper() in self._verified_symbols
            or requested.upper() in self._verified_symbols
        )
        if not verified:
            return {
                "ok": False,
                "error": (
                    "instrument is not verified; call search_instruments, "
                    "get_futures_funding, or a price lookup before registration"
                ),
                "symbol": canonical,
            }
        if candidate:
            asset_class = str(candidate["asset_class"])
            canonical = str(candidate["symbol"])
            yf_symbol = str(candidate["provider_symbol"])
        aliases = [
            str(value).strip()
            for value in (arguments.get("aliases") or [])
            if str(value).strip()
        ]
        # Auto-attach verified Binance contract/bStock aliases so future tweets mentioning
        # e.g. 'ANTUSDT' or 'ANTBUSDT' resolve directly without extra tool rounds.
        if candidate:
            for extra in (
                candidate.get("binance_futures_symbol"),
                candidate.get("binance_spot_symbol"),
                *(candidate.get("other_binance_contracts") or []),
            ):
                if extra and str(extra).strip() not in aliases:
                    aliases.append(str(extra).strip())
        raw_name = str(arguments.get("name") or "").strip()
        cand_name = str((candidate or {}).get("name") or "").strip()
        name = (
            cand_name
            if (cand_name and (not raw_name or raw_name.upper() in {canonical.upper(), requested.upper()}))
            else (raw_name or cand_name or canonical)
        )
        meta = self.ticker_map.register_instrument(
            canonical,
            name=name,
            asset_class=asset_class,
            aliases=aliases,
            yfinance_symbol=yf_symbol,
            reason="agent_tool_verified",
            persist=True,
        )
        self.market.register_instrument(
            meta.symbol,
            asset_class=meta.asset_class,
            yfinance_symbol=meta.yfinance_symbol or meta.symbol,
        )
        return {
            "ok": True,
            "symbol": meta.symbol,
            "name": meta.name,
            "asset_class": meta.asset_class,
            "aliases": meta.aliases,
            "yfinance_symbol": meta.yfinance_symbol,
            "registered_at": datetime.utcnow().isoformat(timespec="seconds"),
        }
