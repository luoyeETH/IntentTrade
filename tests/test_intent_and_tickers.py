"""Tests: ticker registry + AI path structure (rules only as fallback unit)."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from intent_trade.analysis.intent import IntentAnalyzer
from intent_trade.analysis.agent_tools import IntentAgentTools
from intent_trade.analysis.ticker_map import TickerMap
from intent_trade.config import AnalysisConfig
from intent_trade.market.klines import KlineResult
from intent_trade.models.domain import Direction, MarketBar, MarketSnapshot, SocialPost


def test_daping_maps_to_btc():
    tm = TickerMap(ROOT / "config" / "ticker_aliases.yaml")
    assert tm.resolve("大饼") == "BTC-USD"
    assert tm.resolve("比特币") == "BTC-USD"
    assert tm.resolve("闪迪") == "SNDK"


def test_learn_alias_persists(tmp_path: Path | None = None):
    learned = ROOT / "config" / "ticker_aliases.learned.yaml"
    # use isolated learned file
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "learned.yaml"
        tm = TickerMap(ROOT / "config" / "ticker_aliases.yaml", learned_path=p)
        tm.learn_alias("大饼饼", "BTC-USD", reason="unit-test", persist=True)
        assert tm.resolve("大饼饼") == "BTC-USD"
        tm2 = TickerMap(ROOT / "config" / "ticker_aliases.yaml", learned_path=p)
        assert tm2.resolve("大饼饼") == "BTC-USD"


def test_rule_fallback_does_not_crash():
    tm = TickerMap(ROOT / "config" / "ticker_aliases.yaml")
    az = IntentAnalyzer(tm, AnalysisConfig(mode="rule_based"))
    post = SocialPost(
        id="t1",
        author_username="k",
        text="大饼看到7万",
        created_at=datetime(2026, 7, 18),
    )
    a = az.analyze(post)
    # fallback may be descriptive; mapping via catalog still works for 大饼 if in map
    assert "BTC-USD" in (a.canonical_symbols or tm.find_in_text(post.text))


def test_agent_tools_discover_register_and_measure_drawdown(
    monkeypatch,
    tmp_path: Path,
) -> None:
    learned = tmp_path / "learned.yaml"
    ticker_map = TickerMap(
        ROOT / "config" / "ticker_aliases.yaml",
        learned_path=learned,
    )

    class FakeSearch:
        quotes = [
            {
                "symbol": "HXSCF",
                "quoteType": "EQUITY",
                "longname": "SK hynix Inc.",
                "exchDisp": "OTC Markets OTCPK",
            }
        ]

    monkeypatch.setattr(yf, "Search", lambda *args, **kwargs: FakeSearch())

    class FakeMarket:
        def __init__(self) -> None:
            self.registered = None

        def register_instrument(self, symbol, *, asset_class, yfinance_symbol):
            self.registered = (symbol, asset_class, yfinance_symbol)

        def get_current_snapshot(self, symbol, **kwargs):
            return MarketSnapshot(
                symbol=symbol,
                price=60,
                source="yfinance",
                is_live=True,
            )

        def get_klines(self, symbol, **kwargs):
            return KlineResult(
                symbol=symbol,
                interval="1d",
                source="yfinance",
                provider_symbol="HXSCF",
                is_live=True,
                bars=[
                    MarketBar(
                        symbol=symbol,
                        ts=datetime(2026, 1, 1),
                        open=95,
                        high=100,
                        low=90,
                        close=95,
                    ),
                    MarketBar(
                        symbol=symbol,
                        ts=datetime(2026, 7, 1),
                        open=65,
                        high=68,
                        low=55,
                        close=60,
                    ),
                ],
            )

    market = FakeMarket()
    tools = IntentAgentTools(ticker_map, market)
    search = tools.execute("search_instruments", {"query": "SK Hynix"})
    assert search["results"][0]["symbol"] == "HXSCF"

    registered = tools.execute(
        "register_instrument",
        {
            "symbol": "HXSCF",
            "name": "SK hynix Inc.",
            "asset_class": "equity",
            "aliases": ["海力士", "SK Hynix"],
            "yfinance_symbol": "HXSCF",
        },
    )
    assert registered["ok"] is True
    assert ticker_map.resolve("海力士") == "HXSCF"
    assert market.registered == ("HXSCF", "equity", "HXSCF")

    stats = tools.execute(
        "get_price_statistics",
        {"symbol": "海力士", "lookback_days": 365},
    )
    assert stats["period_high"] == 100
    assert stats["current_price"] == 60
    assert stats["drawdown_from_high_pct"] == -40
    assert stats["current_source"] == "yfinance"
    cached_stats = tools.execute(
        "get_price_statistics",
        {"symbol": "海力士", "lookback_days": 365},
    )
    assert cached_stats["cached"] is True

    reloaded = TickerMap(
        ROOT / "config" / "ticker_aliases.yaml",
        learned_path=learned,
    )
    assert reloaded.resolve("海力士") == "HXSCF"
    assert reloaded.by_symbol["HXSCF"].yfinance_symbol == "HXSCF"


def test_price_statistics_uses_calendar_days(tmp_path: Path) -> None:
    ticker_map = TickerMap(
        ROOT / "config" / "ticker_aliases.yaml",
        learned_path=tmp_path / "learned.yaml",
    )

    class FakeMarket:
        def get_current_snapshot(self, symbol, **kwargs):
            return MarketSnapshot(symbol=symbol, price=80, source="yfinance")

        def get_klines(self, symbol, **kwargs):
            return KlineResult(
                symbol=symbol,
                interval="1d",
                source="yfinance",
                bars=[
                    MarketBar(
                        symbol=symbol,
                        ts=datetime(2025, 1, 1),
                        open=190,
                        high=200,
                        low=180,
                        close=190,
                    ),
                    MarketBar(
                        symbol=symbol,
                        ts=datetime(2026, 1, 1),
                        open=95,
                        high=100,
                        low=90,
                        close=95,
                    ),
                    MarketBar(
                        symbol=symbol,
                        ts=datetime(2026, 7, 1),
                        open=85,
                        high=90,
                        low=75,
                        close=80,
                    ),
                ],
            )

    stats = IntentAgentTools(ticker_map, FakeMarket()).execute(
        "get_price_statistics",
        {"symbol": "HXSCF", "lookback_days": 365},
    )

    assert stats["period_high"] == 100
    assert stats["period_start_at"].startswith("2026-01-01")


def test_agent_tools_discover_binance_tradfi_equity_and_hot_reload_ticker_map(
    monkeypatch,
    tmp_path: Path,
) -> None:
    learned = tmp_path / "learned.yaml"
    ticker_map = TickerMap(
        ROOT / "config" / "ticker_aliases.yaml",
        learned_path=learned,
    )
    second_map = TickerMap(
        ROOT / "config" / "ticker_aliases.yaml",
        learned_path=learned,
    )

    class FakeSearch:
        def __init__(self, query, **_kwargs):
            if query.upper() in {"ANT", "ANTHROPIC"}:
                self.quotes = [
                    {
                        "symbol": "ANT",
                        "quoteType": "EQUITY",
                        "longname": "Anthropic, PBC",
                        "exchDisp": "NASDAQ",
                    }
                ]
            else:
                self.quotes = []

    monkeypatch.setattr(yf, "Search", FakeSearch)

    class FakeMarket:
        def __init__(self) -> None:
            self.registered = None

        def register_instrument(self, symbol, *, asset_class, yfinance_symbol):
            self.registered = (symbol, asset_class, yfinance_symbol)

        def search_binance_futures(self, query, limit=8):
            return [
                {
                    "symbol": "ANTUSDT",
                    "pair": "ANTUSDT",
                    "base_asset": "ANT",
                    "quote_asset": "USDT",
                    "status": "TRADING",
                    "contract_type": "TRADIFI_PERPETUAL",
                    "underlying_type": "EQUITY",
                    "underlying_sub_type": ["TradFi"],
                    "asset_class": "equity",
                    "canonical_symbol": "ANT",
                }
            ]

        def is_binance_spot_trading(self, pair):
            return pair == "ANTBUSDT"

        def get_binance_futures_info(self, symbol, asset_class=None, funding_limit=12):
            return {
                "futures_symbol": "ANTUSDT",
                "canonical_symbol": "ANT",
                "base_asset": "ANT",
                "quote_asset": "USDT",
                "status": "TRADING",
                "contract_type": "TRADIFI_PERPETUAL",
                "underlying_type": "EQUITY",
                "underlying_sub_type": ["TradFi"],
                "asset_class": "equity",
                "mark_price": 154.32,
                "index_price": 154.46,
                "last_funding_rate": -0.0004,
                "last_funding_rate_pct": -0.04,
                "next_funding_time": "2026-12-19T08:00:00Z",
                "timestamp": "2026-12-19T04:00:00Z",
                "recent_funding_rates": [
                    {
                        "funding_time": "2026-12-18T08:00:00Z",
                        "funding_rate": -0.00054104,
                        "funding_rate_pct": -0.054104,
                        "mark_price": 139.04,
                    }
                ],
                "source": "binance_futures",
            }

        def get_current_snapshot(self, symbol, **kwargs):
            return MarketSnapshot(
                symbol=symbol,
                price=154.40,
                source="binance_bstock",
                is_live=True,
            )

    market = FakeMarket()
    tools = IntentAgentTools(ticker_map, market)

    search = tools.execute("search_instruments", {"query": "币安ant合约"})
    assert search["ok"] is True
    top = search["results"][0]
    assert top["symbol"] == "ANT"
    assert top["name"] == "Anthropic, PBC"
    assert top["asset_class"] == "equity"
    assert top["binance_futures_symbol"] == "ANTUSDT"
    assert top["binance_spot_symbol"] == "ANTBUSDT"

    funding = tools.execute("get_futures_funding", {"symbol": "ANTUSDT"})
    assert funding["ok"] is True
    assert funding["last_funding_rate_pct"] == -0.04
    assert funding["recent_funding_rates"][0]["funding_rate_pct"] == -0.054104

    # Even if model passes ANTUSDT / crypto, verified Binance+YF candidate enforces canonical ANT / equity.
    reg = tools.execute(
        "register_instrument",
        {
            "symbol": "ANTUSDT",
            "name": "ANT",
            "asset_class": "crypto",
            "aliases": ["ant", "Anthropic", "币安ant合约"],
        },
    )
    assert reg["ok"] is True
    assert reg["symbol"] == "ANT"
    assert reg["name"] == "Anthropic, PBC"
    assert reg["asset_class"] == "equity"
    assert "ANTUSDT" in reg["aliases"]
    assert "ANTBUSDT" in reg["aliases"]
    assert market.registered == ("ANT", "equity", "ANT")

    # Separate TickerMap instance (e.g. web server Pipeline) hot-reloads learned YAML automatically.
    assert second_map.resolve("ANTUSDT") == "ANT"
    assert second_map.resolve("Anthropic") == "ANT"
    assert second_map.asset_class_of("ANT") == "equity"


if __name__ == "__main__":
    test_daping_maps_to_btc()
    test_learn_alias_persists()
    test_rule_fallback_does_not_crash()
    print("all tests passed")
