import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Check,
  CircleAlert,
  ExternalLink,
  FlaskConical,
  Gauge,
  LayoutDashboard,
  LineChart,
  LoaderCircle,
  MessageSquareText,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import {
  analyzePost,
  getHealth,
  getOverview,
  getSymbols,
  getTimelineKlines,
  getTimelineSnapshot,
  peekOverview,
  peekTimelineKlines,
  peekTimelineSnapshot,
  postJson,
  prefetchKols,
  prefetchOverview,
  prefetchTimeline,
  runPipeline,
  syncKols,
} from "./api";
import ImageLightbox from "./components/ImageLightbox.jsx";
import KlineChart from "./components/KlineChart.jsx";
import KolManagerPage from "./components/KolManagerPage.jsx";
import QuickSubscribeModal from "./components/QuickSubscribeModal.jsx";
import ToastStack from "./components/ToastStack.jsx";
import {
  MODE_LABELS,
  ROUTES,
  actionLabel,
  analyzerLabel,
  classNames,
  cleanReason,
  compactTime,
  dirLabel,
  dirToken,
  displaySymbol,
  entryDisplay,
  fmt,
  fmtConfidence,
  fmtPct,
  fmtPrice,
  fmtUsd,
  isNonTradeSymbol,
  parseSymbolFromLocation,
  pathForTab,
  positionStateLabel,
  postUrl,
  priceDeltaPct,
  quoteUsable,
  resolveRoute,
  signalTypeLabel,
  sourceLabel,
  stateLabel,
  timeText,
  tradeStatusLabel,
  twitterSourceLabel,
} from "./utils.js";
import "./styles.css";

const DEFAULT_SYMBOLS = ["SNDK", "BTC-USD", "ETH-USD", "SOL-USD", "NVDA", "TSLA"];
const LIVE_REFRESH_MS = 15000;
const INTERVAL_OPTIONS = [
  { value: "1m", label: "1分" },
  { value: "5m", label: "5分" },
  { value: "15m", label: "15分" },
  { value: "1h", label: "1时" },
  { value: "4h", label: "4时" },
  { value: "1d", label: "日" },
  { value: "1w", label: "周" },
];
const MARKER_FILTERS = [
  { key: "long", label: "看多", tone: "long" },
  { key: "short", label: "看空", tone: "short" },
  { key: "trade", label: "成交", tone: "trade" },
  { key: "note", label: "笔记", tone: "note" },
];
const SIGNAL_FILTER_TABS = [
  { key: "all", label: "全部" },
  { key: "active", label: "活跃" },
  { key: "executed", label: "已成交" },
  { key: "observed", label: "观察/退出" },
  { key: "archived", label: "归档" },
];
const POST_FILTER_TABS = [
  { key: "all", label: "全部" },
  { key: "signal", label: "信号" },
  { key: "note", label: "观点" },
  { key: "pending", label: "待解析" },
];
const LAB_PRESETS = [
  {
    label: "闪迪区间做多",
    kol: "xtony1314",
    text: "闪迪空已经平了，打算 1290~1300 重仓做多，止损 1210，目标看到 1500。",
  },
  {
    label: "BTC 反弹做空",
    kol: "xtony1314",
    text: "大饼反弹到 67000 附近分批开空，止损 68800，先看 62500。",
  },
  {
    label: "已入场确认",
    kol: "xtony1314",
    text: "闪迪 1345 已经全仓上车做多，现价 1380 拿稳等 1500。",
  },
  {
    label: "非交易杂谈",
    kol: "xtony1314",
    text: "今天天气不错，出去喝杯咖啡复盘一下心态，交易靠自己别盲目跟风。",
  },
];

function markerFilterKey(event) {
  if (event.kind === "trade") return "trade";
  const direction = dirToken(event.direction || event.direction_hint);
  if (direction === "long") return "long";
  if (direction === "short") return "short";
  return "note";
}

function signalBucket(state) {
  if (["waiting_entry", "ready", "waiting_market_data", "waiting_risk_limit"].includes(state)) return "active";
  if (state === "executed") return "executed";
  if (["observed_position", "exit_intent"].includes(state)) return "observed";
  return "archived";
}

function locationState() {
  return { pathname: window.location.pathname, hash: window.location.hash, search: window.location.search };
}

function useBrowserLocation() {
  const [location, setLocation] = useState(locationState);
  useEffect(() => {
    const update = () => setLocation(locationState());
    window.addEventListener("popstate", update);
    window.addEventListener("hashchange", update);
    return () => {
      window.removeEventListener("popstate", update);
      window.removeEventListener("hashchange", update);
    };
  }, []);
  return [location, setLocation];
}

function StatusDot({ tone = "neutral", pulse = false }) {
  return <span className={classNames("status-dot", tone, pulse && "pulse")} aria-hidden="true" />;
}

function ConfidenceMeter({ value }) {
  const num = Number(value);
  const pct = Number.isFinite(num) ? Math.max(0, Math.min(100, Math.round(num * 100))) : 0;
  const tone = pct >= 80 ? "good" : pct >= 60 ? "warn" : "muted";
  return (
    <span className="conf-meter" title={`置信度 ${pct}%`}>
      <span className="conf-track">
        <span className={classNames("conf-fill", tone)} style={{ width: `${pct}%` }} />
      </span>
      <em className="mono">{fmtConfidence(value)}</em>
    </span>
  );
}

function WinSplitBar({ wins = 0, losses = 0 }) {
  const total = wins + losses;
  const pct = total > 0 ? (wins / total) * 100 : 0;
  return (
    <div className="win-bar" aria-hidden="true">
      {total > 0 ? (
        <>
          <span className="win-bar-fill good" style={{ width: `${pct}%` }} />
          <span className="win-bar-fill bad" style={{ width: `${100 - pct}%` }} />
        </>
      ) : (
        <span className="win-bar-empty" />
      )}
    </div>
  );
}

function DirectionBadge({ direction, nonTrade = false }) {
  if (nonTrade) return <span className="dir-chip flat">N/A</span>;
  const token = dirToken(direction);
  return (
    <span className={classNames("dir-chip", token)}>
      {token === "long" ? <ArrowUpRight size={12} /> : token === "short" ? <ArrowDownRight size={12} /> : null}
      {dirLabel(token)}
    </span>
  );
}

function healthSummary(health) {
  if (!health) return { label: "连接中", tone: "neutral", pulse: false };
  if (!health.feed_ready) return { label: "源异常", tone: "danger", pulse: false };
  if (health.auto_poll === false || health.poller?.enabled === false) return { label: "轮询关闭", tone: "warning", pulse: false };
  if (health.poller?.last_fetch_error) return { label: "拉取异常", tone: "danger", pulse: false };
  if (health.poller?.last_analysis_error) return { label: "解析受限", tone: "warning", pulse: false };
  if (health.poller?.analysis_running) return { label: "解析中", tone: "success", pulse: true };
  if (health.poller?.fetch_running) return { label: "拉取中", tone: "success", pulse: true };
  if (health.poller?.last_error) return { label: "异常", tone: "danger", pulse: false };
  if (health.poller?.running) return { label: "同步中", tone: "success", pulse: true };
  return { label: "在线", tone: "success", pulse: true };
}

function Shell({
  route,
  symbol,
  health,
  autoRefresh,
  setAutoRefresh,
  syncing,
  onSyncTwitter,
  onOpenSubscribe,
  onNavigate,
  children,
}) {
  const status = healthSummary(health);
  useEffect(() => {
    document.title = route === "timeline" && symbol
      ? `IntentTrade · ${symbol}`
      : `IntentTrade · ${(ROUTES[route] || ROUTES.dash).title}`;
  }, [route, symbol]);

  const nav = [
    { id: "dash", label: "总览", icon: LayoutDashboard },
    { id: "kols", label: "订阅", icon: Users, badge: health?.kol_enabled },
    { id: "timeline", label: "K线", icon: LineChart },
    { id: "tools", label: "解析台", icon: FlaskConical },
  ];

  const pendingCount = health?.pending_analyses ?? 0;

  return (
    <div className={classNames("app-shell", route === "timeline" && "timeline-shell")}>
      <header className="command-bar">
        <div className="command-left">
          <a
            className="brand"
            href="/overview"
            onClick={(event) => { event.preventDefault(); onNavigate("dash"); }}
          >
            <span className="brand-mark"><Activity size={15} /></span>
            <strong>IntentTrade</strong>
          </a>

          <span className="bar-sep" aria-hidden="true" />

          <nav className="nav-links" aria-label="主导航">
            {nav.map(({ id, label, icon: Icon, badge }) => (
              <a
                key={id}
                className={classNames("nav-link", route === id || (id === "dash" && route === "overview") ? "active" : "")}
                href={pathForTab(id)}
                onMouseEnter={() => {
                  if (id === "kols") prefetchKols();
                  else if (id === "timeline") prefetchTimeline(symbol || "SNDK");
                  else if (id === "dash") prefetchOverview("");
                }}
                onClick={(event) => { event.preventDefault(); onNavigate(id); }}
              >
                <Icon size={14} />
                <span>{label}</span>
                {badge != null ? <em className="nav-badge mono">{badge}</em> : null}
              </a>
            ))}
          </nav>
        </div>

        <div className="command-right">
          <div className="engine-status" tabIndex={0}>
            <StatusDot tone={status.tone} pulse={status.pulse} />
            <span>{status.label}</span>
            {pendingCount > 0 ? <em className="pending-pill mono">{pendingCount} 待析</em> : null}
            <div className="status-popover" role="tooltip">
              <div>
                <span>推特源</span>
                <strong>
                  {health?.feed_providers?.length > 1
                    ? health.feed_providers.join(" → ")
                    : twitterSourceLabel(health?.source)}
                </strong>
              </div>
              <div><span>轮询周期</span><strong>{health?.poll_interval_seconds ? `${health.poll_interval_seconds}s · #${health?.poller?.fetch_cycles ?? 0}` : "—"}</strong></div>
              <div><span>解析模型</span><strong>{health?.llm_model || "—"}</strong></div>
              <div><span>监控账号</span><strong>{health?.kols?.length ? health.kols.map((k) => `@${k}`).join(", ") : "无"}</strong></div>
              {health?.poller?.last_fetch_error ? (
                <div className="popover-err"><span>拉取错误</span><strong>{health.poller.last_fetch_error}</strong></div>
              ) : null}
              {health?.poller?.last_analysis_error ? (
                <div className="popover-err"><span>解析提示</span><strong>{health.poller.last_analysis_error}</strong></div>
              ) : null}
            </div>
          </div>

          <button
            type="button"
            className="bar-btn"
            disabled={syncing}
            onClick={onSyncTwitter}
            title="立即拉取所有已启用 KOL 最新推文"
          >
            <RefreshCw size={13} className={syncing ? "spin" : ""} />
            <span>{syncing ? "刷新中" : "刷新推特"}</span>
          </button>

          <button
            type="button"
            className="bar-btn accent"
            onClick={onOpenSubscribe}
            title="订阅新的推特 KOL"
          >
            <UserPlus size={13} />
            <span>订阅 KOL</span>
          </button>

          <label className="refresh-control" title="自动刷新看板数据">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(event) => setAutoRefresh(event.target.checked)}
            />
            <em>15s</em>
          </label>
        </div>
      </header>

      <main className="page-content">{children}</main>

      <footer className="app-footer">
        <span>IntentTrade</span>
        <span>模拟账本 · 仅供参考</span>
      </footer>
    </div>
  );
}

function EmptyState({ children = "暂无数据" }) {
  return <div className="empty-state"><span>{children}</span></div>;
}

function DataTable({ columns, children, empty = "暂无数据", className = "" }) {
  const hasRows = Array.isArray(children) ? children.length > 0 : Boolean(children);
  return (
    <div className={classNames("table-frame", className)}>
      <table>
        <thead>
          <tr>{columns.map((column) => <th key={column}>{column}</th>)}</tr>
        </thead>
        <tbody>
          {hasRows ? children : <tr><td colSpan={columns.length}><EmptyState>{empty}</EmptyState></td></tr>}
        </tbody>
      </table>
    </div>
  );
}

function WatchlistRibbon({
  kols = [],
  activeKol,
  onSelectKol,
  onOpenSubscribe,
  quotes = {},
  onNavigate,
}) {
  const quoteEntries = Object.entries(quotes || {});
  return (
    <section className="watchlist-ribbon">
      <div className="kol-ribbon" role="tablist" aria-label="订阅 KOL 筛选">
        <button
          type="button"
          className={classNames("kol-chip", !activeKol && "active")}
          onMouseEnter={() => prefetchOverview("")}
          onClick={() => onSelectKol("")}
        >
          <span>全部 KOL</span>
          <em className="mono">{kols.filter((k) => k.enabled).length}</em>
        </button>

        {kols.map((kol) => {
          const selected = activeKol && activeKol.toLowerCase() === kol.username.toLowerCase();
          const isFetching = kol.last_fetch_status === "fetching";
          const hasPending = (kol.pending_count || 0) > 0;
          return (
            <button
              type="button"
              key={kol.username}
              className={classNames("kol-chip", selected && "active", !kol.enabled && "paused")}
              onMouseEnter={() => prefetchOverview(kol.username)}
              onClick={() => onSelectKol(selected ? "" : kol.username)}
              title={`${kol.display_name || `@${kol.username}`} · ${kol.posts_count} 帖 · ${kol.signals_count} 信号`}
            >
              {isFetching ? (
                <LoaderCircle size={11} className="spin tone-good" />
              ) : (
                <StatusDot
                  tone={
                    !kol.enabled
                      ? "neutral"
                      : kol.last_fetch_status === "error"
                        ? "danger"
                        : kol.last_fetch_status === "empty"
                          ? "warning"
                          : "success"
                  }
                  pulse={hasPending}
                />
              )}
              <span className="kol-chip-name">{kol.display_name || `@${kol.username}`}</span>
              {isFetching ? (
                <em className="mono tone-good">拉取中</em>
              ) : hasPending ? (
                <em className="mono tone-warn">析{kol.pending_count}</em>
              ) : kol.closed_trades > 0 ? (
                <em className={classNames("mono", kol.win_rate >= 0.5 ? "tone-good" : "tone-bad")}>
                  {Math.round(kol.win_rate * 100)}%
                </em>
              ) : (
                <em className="mono">{kol.signals_count}</em>
              )}
            </button>
          );
        })}

        <button
          type="button"
          className="kol-chip add-chip"
          onClick={onOpenSubscribe}
          title="订阅新 KOL"
        >
          <Plus size={12} />
          <span>订阅</span>
        </button>
      </div>

      {quoteEntries.length ? (
        <div className="ticker-ribbon" aria-label="实时行情">
          {quoteEntries.slice(0, 6).map(([sym, q]) => (
            <a
              key={sym}
              href={pathForTab("timeline", { symbol: sym })}
              className="ticker-pill"
              onMouseEnter={() => prefetchTimeline(sym)}
              onClick={(event) => {
                event.preventDefault();
                onNavigate("timeline", { symbol: sym });
              }}
              title={`${sym} · ${sourceLabel(q.source) || "行情"}`}
            >
              <StatusDot tone={quoteUsable(q) ? "success" : "warning"} />
              <span className="ticker-sym mono">{sym}</span>
              <strong className="mono">{fmtPrice(q.price)}</strong>
            </a>
          ))}
        </div>
      ) : null}
    </section>
  );
}

function KpiStrip({
  counts = {},
  kols = [],
  overall = null,
  kolStats = [],
  activeKol = "",
  quotes = {},
  onAnalyzePending,
  analyzingPending = false,
}) {
  const perf = activeKol
    ? (kolStats.find((s) => s.kol.toLowerCase() === activeKol.toLowerCase()) || {
        closed: 0, wins: 0, losses: 0, win_rate: 0, total_pnl_usd: 0,
      })
    : (overall || { closed: 0, wins: 0, losses: 0, win_rate: 0, total_pnl_usd: 0 });

  const pnl = Number(perf.total_pnl_usd || 0);
  const pnlTone = pnl > 0 ? "good" : pnl < 0 ? "bad" : "";
  const quoteList = Object.values(quotes || {});
  const liveQuotes = quoteList.filter((q) => quoteUsable(q)).length;
  const enabledKols = kols.filter((k) => k.enabled).length;
  const pendingPosts = Number(counts.pending_posts || 0);

  return (
    <section className="kpi-strip executive">
      <div className={classNames("kpi-item hero-kpi", pnlTone)}>
        <div className="kpi-head">
          <span>模拟盈亏 · 胜率</span>
          <em className="mono">{perf.closed ? `${perf.wins}W / ${perf.losses}L` : "暂无平仓"}</em>
        </div>
        <div className="kpi-hero-row">
          <strong className="mono">{perf.closed ? fmtUsd(pnl) : "$0.00"}</strong>
          {perf.closed > 0 ? (
            <span className={classNames("winrate-pill mono", perf.win_rate >= 0.5 ? "good" : "bad")}>
              {(perf.win_rate * 100).toFixed(1)}%
            </span>
          ) : null}
        </div>
        <WinSplitBar wins={perf.wins || 0} losses={perf.losses || 0} />
      </div>

      <div className="kpi-item">
        <div className="kpi-head"><span>结构化信号</span></div>
        <div className="kpi-num-row">
          <strong className="mono">{fmt(counts.signals)}</strong>
          <span className="kpi-sub mono">
            <em className={counts.ready_signals ? "tone-good" : ""}>{counts.ready_signals || 0} 可执行</em>
            {" · "}
            <em className={counts.waiting_signals ? "tone-warn" : ""}>{counts.waiting_signals || 0} 等待</em>
          </span>
        </div>
      </div>

      <div className="kpi-item">
        <div className="kpi-head"><span>模拟仓位</span></div>
        <div className="kpi-num-row">
          <strong className={classNames("mono", counts.open_trades > 0 && "tone-warn")}>{fmt(counts.open_trades)}</strong>
          <span className="kpi-sub mono">{counts.trades || 0} 累计成交</span>
        </div>
      </div>

      <div className="kpi-item">
        <div className="kpi-head"><span>订阅 KOL</span></div>
        <div className="kpi-num-row">
          <strong className="mono">{enabledKols}<em>/{kols.length}</em></strong>
          <span className="kpi-sub mono">{fmt(counts.posts)} 归档推文</span>
        </div>
      </div>

      <div className="kpi-item">
        <div className="kpi-head">
          <span>待解析队列</span>
          {pendingPosts > 0 ? (
            <button
              type="button"
              className="kpi-inline-btn"
              disabled={analyzingPending}
              onClick={onAnalyzePending}
            >
              {analyzingPending ? <LoaderCircle size={11} className="spin" /> : <Sparkles size={11} />}
              解析
            </button>
          ) : null}
        </div>
        <div className="kpi-num-row">
          <strong className={classNames("mono", pendingPosts > 0 && "tone-warn")}>{pendingPosts}</strong>
          <span className="kpi-sub mono">
            {quoteList.length ? `${liveQuotes}/${quoteList.length} 行情实时` : `${fmt(counts.notes)} 观点`}
          </span>
        </div>
      </div>
    </section>
  );
}

function SignalTable({ signals = [], quotes = {}, navigate, previousIds, onLocatePost }) {
  const [expanded, setExpanded] = useState(false);
  const ids = new Set((previousIds || []).map(String));
  const limit = 8;
  const hasMore = (signals || []).length > limit;
  const visible = expanded || !hasMore ? (signals || []) : (signals || []).slice(0, limit);
  const activeDeltaStates = new Set(["waiting_entry", "ready", "waiting_market_data", "waiting_risk_limit"]);

  return (
    <>
      <DataTable
        className="signal-table"
        columns={["时间 / KOL", "标的 / 方向", "入场 / 方式", "现价 / 来源", "止损 / 止盈", "状态 / 摘要", "置信", ""]}
        empty="当前筛选下暂无信号"
      >
        {visible.map((signal) => {
          const nonTrade = isNonTradeSymbol(signal.symbol);
          const direction = dirToken(signal.direction);
          const liveQuote = quotes?.[signal.symbol];
          const currentPx = liveQuote?.price ?? signal.current_price;
          const refEntry = signal.entry_price ?? signal.entry_price_low ?? signal.trigger_price;
          const showDelta = !nonTrade && activeDeltaStates.has(signal.state);
          const delta = showDelta ? priceDeltaPct(currentPx, refEntry) : null;
          const reason = cleanReason(signal.decision_reason || signal.summary || "");
          return (
            <tr
              className={classNames(
                "signal-row",
                !nonTrade && direction,
                nonTrade && "muted-row",
                !ids.has(String(signal.id)) && previousIds?.length && "new-row",
              )}
              key={signal.id || `${signal.post_id}-${signal.symbol}`}
              onClick={() => onLocatePost?.(signal.post_id)}
            >
              <td data-label="时间 / KOL">
                <strong className="mono">{compactTime(signal.signal_time)}</strong>
                <small className="mono">@{signal.kol_username || "—"}</small>
              </td>

              <td data-label="标的 / 方向">
                <div className="sym-dir-cell">
                  {nonTrade ? (
                    <span className="muted">N/A</span>
                  ) : (
                    <a
                      className="sym-link mono"
                      href={pathForTab("timeline", { symbol: signal.symbol })}
                      onMouseEnter={() => prefetchTimeline(signal.symbol)}
                      onClick={(event) => {
                        event.preventDefault();
                        event.stopPropagation();
                        navigate("timeline", { symbol: signal.symbol });
                      }}
                    >
                      {displaySymbol(signal.symbol)}
                    </a>
                  )}
                  <DirectionBadge direction={direction} nonTrade={nonTrade} />
                </div>
                <small>{actionLabel(signal.action)} · {positionStateLabel(signal.position_state)}</small>
              </td>

              <td data-label="入场 / 方式">
                <strong className="mono">{nonTrade ? "—" : entryDisplay(signal)}</strong>
                <small>
                  {nonTrade ? "" : MODE_LABELS[signal.entry_mode] || signal.entry_mode || "—"}
                  {signal.trigger_price != null && signal.entry_price != null ? ` · 触发 ${fmtPrice(signal.trigger_price)}` : ""}
                </small>
              </td>

              <td data-label="现价 / 来源">
                {nonTrade ? "—" : (
                  <>
                    <strong className="mono">{fmtPrice(currentPx)}</strong>
                    <small className="mono">
                      {delta != null ? (
                        <span className={delta > 0 ? "tone-good" : delta < 0 ? "tone-bad" : ""}>
                          {fmtPct(delta)}
                        </span>
                      ) : (
                        sourceLabel(liveQuote?.source || signal.market_source) || "—"
                      )}
                    </small>
                  </>
                )}
              </td>

              <td data-label="止损 / 止盈">
                {nonTrade ? "—" : (
                  <div className="sl-tp-cell mono">
                    <span className={signal.stop_loss != null ? "tone-bad" : "muted"}>
                      SL {fmtPrice(signal.stop_loss)}
                    </span>
                    <span className={signal.take_profit != null ? "tone-good" : "muted"}>
                      TP {fmtPrice(signal.take_profit)}
                    </span>
                  </div>
                )}
              </td>

              <td data-label="状态 / 摘要" className="col-summary">
                <span className={classNames("state", signal.state)}>
                  {nonTrade ? "非交易" : stateLabel(signal.state)}
                </span>
                {reason ? <small className="summary-clip" title={reason}>{reason}</small> : null}
              </td>

              <td data-label="置信">
                <ConfidenceMeter value={signal.confidence} />
              </td>

              <td data-label="" className="col-row-tools">
                <div className="row-hover-tools">
                  {signal.post_id ? (
                    <button
                      type="button"
                      className="icon-button"
                      title="定位原帖"
                      aria-label="定位原帖"
                      onClick={(event) => {
                        event.stopPropagation();
                        onLocatePost?.(signal.post_id);
                      }}
                    >
                      <MessageSquareText size={13} />
                    </button>
                  ) : null}
                  {!nonTrade ? (
                    <button
                      type="button"
                      className="icon-button"
                      title="打开 K 线"
                      aria-label="打开 K 线"
                      onClick={(event) => {
                        event.stopPropagation();
                        navigate("timeline", { symbol: signal.symbol });
                      }}
                    >
                      <LineChart size={13} />
                    </button>
                  ) : null}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>
      {hasMore ? (
        <button
          type="button"
          className="table-expand-btn"
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? "收起信号列表" : `展开全部 ${signals.length} 条信号`}
        </button>
      ) : null}
    </>
  );
}

function TradesTable({ trades = [], navigate }) {
  return (
    <DataTable columns={["时间", "KOL", "标的", "方向", "开仓", "平仓", "状态", "PnL %", "PnL $"]} empty="暂无模拟成交">
      {trades.map((trade) => {
        const pnlTone = (trade.pnl_usd || 0) > 0 ? "tone-good" : (trade.pnl_usd || 0) < 0 ? "tone-bad" : "";
        return (
          <tr key={trade.id || `${trade.kol_username}-${trade.symbol}-${trade.entry_time}`}>
            <td data-label="时间" className="mono">{compactTime(trade.entry_time)}</td>
            <td data-label="KOL" className="mono">@{trade.kol_username || "—"}</td>
            <td data-label="标的">
              <a
                className="sym-link mono"
                href={pathForTab("timeline", { symbol: trade.symbol })}
                onClick={(event) => {
                  event.preventDefault();
                  navigate("timeline", { symbol: trade.symbol });
                }}
              >
                {displaySymbol(trade.symbol)}
              </a>
            </td>
            <td data-label="方向"><DirectionBadge direction={trade.direction} /></td>
            <td data-label="开仓" className="mono">{fmtPrice(trade.entry_price)}</td>
            <td data-label="平仓" className="mono">{fmtPrice(trade.exit_price)}</td>
            <td data-label="状态">
              <span className={classNames("trade-state", trade.status)}>
                {tradeStatusLabel(trade.status)}
              </span>
            </td>
            <td data-label="PnL %" className={classNames("mono", pnlTone)}>{fmtPct(trade.pnl_pct)}</td>
            <td data-label="PnL $" className={classNames("mono", pnlTone)}>{fmtUsd(trade.pnl_usd)}</td>
          </tr>
        );
      })}
    </DataTable>
  );
}

function QuotesTable({ quotes = {}, navigate }) {
  return (
    <DataTable columns={["标的", "最新价", "数据源", "更新时间", "质量", "延迟", "执行资格"]} empty="暂无行情">
      {Object.entries(quotes).map(([symbol, quote]) => (
        <tr key={symbol}>
          <td data-label="标的">
            <a
              className="sym-link mono"
              href={pathForTab("timeline", { symbol })}
              onClick={(event) => {
                event.preventDefault();
                navigate("timeline", { symbol });
              }}
            >
              {symbol}
            </a>
          </td>
          <td data-label="最新价" className="mono"><strong>{fmtPrice(quote.price)}</strong></td>
          <td data-label="数据源">{sourceLabel(quote.source) || "—"}</td>
          <td data-label="更新时间" className="mono">{compactTime(quote.ts)}</td>
          <td data-label="质量">
            <span className={classNames("live-state", quote.is_live ? "live" : "stale")}>
              <StatusDot tone={quote.is_live ? "success" : "warning"} />
              {quote.is_live ? "实时" : "延迟"}
            </span>
          </td>
          <td data-label="延迟" className="mono">{quote.age_seconds == null ? "—" : `${Math.round(quote.age_seconds)}s`}</td>
          <td data-label="执行资格">
            <span className={classNames("state", quoteUsable(quote) ? "ready" : "waiting_market_data")}>
              {quoteUsable(quote) ? "可执行" : "仅观察"}
            </span>
          </td>
        </tr>
      ))}
    </DataTable>
  );
}

function StatsTable({ stats = [], overall, onSelectKol }) {
  const rows = [...stats, ...(overall && overall.closed > 0 ? [overall] : [])];
  return (
    <DataTable columns={["KOL", "已平 / 持仓", "胜 / 负", "胜率分布", "累计 PnL", "覆盖标的"]} empty="暂无胜率记录">
      {rows.map((row) => {
        const isAll = row.kol === "ALL";
        const pnlTone = (row.total_pnl_usd || 0) > 0 ? "tone-good" : (row.total_pnl_usd || 0) < 0 ? "tone-bad" : "";
        return (
          <tr key={row.kol} className={isAll ? "summary-row" : ""}>
            <td data-label="KOL" className="mono">
              {isAll ? (
                <strong>全市场合计</strong>
              ) : (
                <button type="button" className="text-link mono" onClick={() => onSelectKol?.(row.kol)}>
                  @{row.kol}
                </button>
              )}
            </td>
            <td data-label="已平 / 持仓" className="mono">{fmt(row.closed)} / {fmt(row.open)}</td>
            <td data-label="胜 / 负" className="mono">
              <span className="tone-good">{fmt(row.wins)}</span> / <span className="tone-bad">{fmt(row.losses)}</span>
            </td>
            <td data-label="胜率分布">
              <div className="win-cell">
                <span className="mono">{((row.win_rate || 0) * 100).toFixed(1)}%</span>
                <WinSplitBar wins={row.wins} losses={row.losses} />
              </div>
            </td>
            <td data-label="累计 PnL" className={classNames("mono", pnlTone)}>
              <strong>{fmtUsd(row.total_pnl_usd)}</strong>
            </td>
            <td data-label="覆盖标的">
              <div className="symbol-chips-inline">
                {(row.symbols || []).map((s) => <span className="micro-tag mono" key={s}>{s}</span>)}
              </div>
            </td>
          </tr>
        );
      })}
    </DataTable>
  );
}

function PostAnalysis({
  post,
  signals = [],
  notes = [],
  trades = [],
  quotes = {},
  navigate,
  onAnalyzePost,
  analyzingPostId,
}) {
  const postSignals = signals.filter((signal) => String(signal.post_id) === String(post?.id));
  const postNotes = notes.filter((note) => String(note.post_id) === String(post?.id));
  const signalIds = new Set(postSignals.map((signal) => String(signal.id)));
  const postTrades = trades.filter((trade) => signalIds.has(String(trade.signal_id)));
  const hasOutputs = postSignals.length > 0 || postNotes.length > 0;
  const hasExecuted = postSignals.some((s) => s.executed) || postTrades.length > 0;
  const kind = postSignals.length ? "结构化信号" : postNotes.length ? "市场观点" : "待解析";
  const isBusy = Boolean(post && String(analyzingPostId) === String(post.id));

  if (!post) return <div className="review-analysis"><EmptyState>选择原帖查看解析</EmptyState></div>;

  return (
    <aside className="review-analysis" aria-live="polite">
      <div className="analysis-pane-head">
        <div>
          <span className="eyebrow">AI ANALYSIS</span>
          <div className="analysis-title-row">
            <h3>{kind}</h3>
            <span className="analysis-post-time mono">{compactTime(post.created_at)}</span>
          </div>
        </div>
        {!hasExecuted ? (
          <button
            type="button"
            className="mini-action"
            disabled={isBusy}
            onClick={() => onAnalyzePost?.(post.id, hasOutputs)}
            title={hasOutputs ? "重新触发 AI 解析" : "立即触发 AI 解析"}
          >
            {isBusy ? <LoaderCircle size={12} className="spin" /> : <Sparkles size={12} />}
            {isBusy ? "解析中" : hasOutputs ? "重析" : "解析"}
          </button>
        ) : null}
      </div>

      {postSignals.map((signal) => {
        const direction = dirToken(signal.direction);
        const nonTrade = isNonTradeSymbol(signal.symbol);
        const livePrice = quotes?.[signal.symbol]?.price ?? signal.current_price;
        return (
          <div className="linked-analysis signal-analysis" key={signal.id}>
            <div className="analysis-status-row">
              <DirectionBadge direction={direction} nonTrade={nonTrade} />
              {!nonTrade ? (
                <a
                  className="sym-link mono"
                  href={pathForTab("timeline", { symbol: signal.symbol })}
                  onClick={(event) => {
                    event.preventDefault();
                    navigate("timeline", { symbol: signal.symbol });
                  }}
                >
                  {displaySymbol(signal.symbol)}
                </a>
              ) : null}
              <span className={classNames("state", signal.state)}>{stateLabel(signal.state)}</span>
              <span className="analysis-conf-right"><ConfidenceMeter value={signal.confidence} /></span>
            </div>

            <div className="analysis-meta-tags">
              <span className="micro-tag">{actionLabel(signal.action)}</span>
              <span className="micro-tag">{positionStateLabel(signal.position_state)}</span>
              <span className="micro-tag">{MODE_LABELS[signal.entry_mode] || signal.entry_mode || "—"}</span>
              {signal.analyzer && signal.analyzer !== "unknown" ? (
                <span className="micro-tag">{analyzerLabel(signal.analyzer)}</span>
              ) : null}
            </div>

            <p className="analysis-summary">{signal.summary || "—"}</p>

            <div className="price-ladder">
              <div className="ladder-cell bad">
                <span>止损 SL</span>
                <strong className="mono">{fmtPrice(signal.stop_loss)}</strong>
              </div>
              <div className="ladder-cell">
                <span>入场</span>
                <strong className="mono">{entryDisplay(signal)}</strong>
              </div>
              <div className="ladder-cell muted-cell">
                <span>现价</span>
                <strong className="mono">{fmtPrice(livePrice)}</strong>
              </div>
              <div className="ladder-cell good">
                <span>止盈 TP</span>
                <strong className="mono">{fmtPrice(signal.take_profit)}</strong>
              </div>
            </div>

            {signal.reasoning ? (
              <div className="analysis-reasoning">
                <span>判断依据</span>
                <p>{signal.reasoning}</p>
              </div>
            ) : null}
          </div>
        );
      })}

      {postNotes.map((note) => {
        const nonTrade = isNonTradeSymbol(note.symbol);
        return (
          <div className="linked-analysis note-analysis" key={note.id}>
            <div className="analysis-status-row">
              {nonTrade ? (
                <span className="micro-tag">非交易内容</span>
              ) : (
                <>
                  <DirectionBadge direction={note.direction_hint} />
                  <a
                    className="sym-link mono"
                    href={pathForTab("timeline", { symbol: note.symbol })}
                    onClick={(event) => {
                      event.preventDefault();
                      navigate("timeline", { symbol: note.symbol });
                    }}
                  >
                    {displaySymbol(note.symbol)}
                  </a>
                </>
              )}
              {Number(note.confidence) > 0 ? (
                <span className="analysis-conf-right"><ConfidenceMeter value={note.confidence} /></span>
              ) : null}
            </div>
            <p className="analysis-summary">{note.content || "—"}</p>
          </div>
        );
      })}

      {postTrades.length ? (
        <div className="linked-analysis trade-analysis">
          <span className="analysis-block-label">关联模拟成交</span>
          {postTrades.map((trade) => {
            const tone = (trade.pnl_usd || 0) > 0 ? "tone-good" : (trade.pnl_usd || 0) < 0 ? "tone-bad" : "";
            return (
              <div className="linked-trade" key={trade.id}>
                <strong className="mono">{fmtPrice(trade.entry_price)} → {fmtPrice(trade.exit_price)}</strong>
                <span className={classNames("trade-state", trade.status)}>{tradeStatusLabel(trade.status)}</span>
                <span className={classNames("mono", tone)}>{fmtPct(trade.pnl_pct)} · {fmtUsd(trade.pnl_usd)}</span>
              </div>
            );
          })}
        </div>
      ) : null}

      {!postSignals.length && !postNotes.length ? (
        <div className="pending-empty-pane">
          <StatusDot tone="warning" />
          <span>尚未完成 AI 解析</span>
          <button
            type="button"
            className="button accent"
            disabled={isBusy}
            onClick={() => onAnalyzePost?.(post.id, false)}
          >
            {isBusy ? <LoaderCircle size={13} className="spin" /> : <Sparkles size={13} />}
            {isBusy ? "解析中…" : "立即解析"}
          </button>
        </div>
      ) : null}
    </aside>
  );
}

function PostReviewWorkspace({
  posts = [],
  signals = [],
  notes = [],
  trades = [],
  quotes = {},
  pendingIds = [],
  totalPosts = 0,
  activeKol = "",
  isFetching = false,
  selectedPostId = "",
  onClearSelectedPost,
  onAnalyzePost,
  analyzingPostId,
  onOpenImage,
  navigate,
}) {
  const [activePostId, setActivePostId] = useState("");
  const [filter, setFilter] = useState("signal");
  const [userChoseFilter, setUserChoseFilter] = useState(false);
  const [query, setQuery] = useState("");
  const feedRef = useRef(null);
  const scrollRafRef = useRef(0);

  useEffect(() => () => {
    if (scrollRafRef.current) window.cancelAnimationFrame(scrollRafRef.current);
  }, []);

  useEffect(() => {
    setUserChoseFilter(false);
    setFilter("signal");
    setQuery("");
  }, [activeKol]);

  const signalByPost = useMemo(() => {
    const map = new Map();
    for (const sig of signals) {
      if (!map.has(String(sig.post_id))) map.set(String(sig.post_id), sig);
    }
    return map;
  }, [signals]);

  const notePostIds = useMemo(() => new Set(notes.map((n) => String(n.post_id))), [notes]);
  const pendingSet = useMemo(() => new Set((pendingIds || []).map(String)), [pendingIds]);

  const tabCounts = useMemo(() => {
    let signalCount = 0;
    let noteCount = 0;
    let pendingCount = 0;
    for (const post of posts || []) {
      const id = String(post.id);
      const hasSig = signalByPost.has(id);
      const isPending = pendingSet.has(id);
      const hasNote = notePostIds.has(id) || (!hasSig && !isPending);
      if (hasSig) signalCount += 1;
      if (hasNote) noteCount += 1;
      if (isPending) pendingCount += 1;
    }
    return { all: (posts || []).length, signal: signalCount, note: noteCount, pending: pendingCount };
  }, [posts, signalByPost, notePostIds, pendingSet]);

  useEffect(() => {
    if (!userChoseFilter && posts.length > 0 && tabCounts.signal === 0 && filter === "signal") {
      setFilter("all");
    }
  }, [userChoseFilter, posts.length, tabCounts.signal, filter]);

  const filteredPosts = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (posts || []).filter((post) => {
      const id = String(post.id);
      const hasSig = signalByPost.has(id);
      const isPending = pendingSet.has(id);
      const hasNote = notePostIds.has(id) || (!hasSig && !isPending);
      if (filter === "signal" && !hasSig) return false;
      if (filter === "note" && !hasNote) return false;
      if (filter === "pending" && !isPending) return false;
      if (q) {
        const hay = `${post.author_username || ""} ${post.text || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [posts, filter, query, signalByPost, notePostIds, pendingSet]);

  useEffect(() => {
    if (selectedPostId) {
      setFilter("all");
      setQuery("");
      setActivePostId(String(selectedPostId));
      window.setTimeout(() => {
        const el = feedRef.current?.querySelector(`[data-post-id="${selectedPostId}"]`);
        el?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        onClearSelectedPost?.();
      }, 30);
    }
  }, [selectedPostId, onClearSelectedPost]);

  useEffect(() => {
    if (!filteredPosts.length) setActivePostId("");
    else if (!filteredPosts.some((post) => String(post.id) === String(activePostId))) {
      setActivePostId(String(filteredPosts[0].id));
    }
  }, [filteredPosts, activePostId]);

  const activePost = filteredPosts.find((post) => String(post.id) === String(activePostId)) || filteredPosts[0];

  const handleScroll = (event) => {
    const container = event.currentTarget;
    if (scrollRafRef.current) return;
    scrollRafRef.current = window.requestAnimationFrame(() => {
      scrollRafRef.current = 0;
      const items = container.querySelectorAll("[data-post-id]");
      const threshold = container.scrollTop + 72;
      let current = items[0];
      for (const item of items) {
        if (item.offsetTop <= threshold) current = item;
        else break;
      }
      if (current?.dataset.postId) setActivePostId(current.dataset.postId);
    });
  };

  return (
    <section className="content-section review-section" id="post-review-anchor">
      <div className="section-bar">
        <div className="section-bar-left">
          <h2>原帖与 AI 解析</h2>
          <span className="count-pill mono">{filteredPosts.length}{totalPosts > posts.length ? ` / ${totalPosts}` : ""}</span>
          <div className="seg-tabs" role="tablist">
            {POST_FILTER_TABS.map(({ key, label }) => (
              <button
                key={key}
                type="button"
                className={classNames("seg-tab", filter === key && "active")}
                onClick={() => { setUserChoseFilter(true); setFilter(key); }}
              >
                {label}
                <em className="mono">{tabCounts[key] ?? 0}</em>
              </button>
            ))}
          </div>
        </div>
        <div className="section-bar-right">
          <label className="inline-search">
            <Search size={13} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜原帖内容 / @KOL"
            />
            {query ? (
              <button type="button" className="clear-input" onClick={() => setQuery("")} aria-label="清除搜索">
                <X size={12} />
              </button>
            ) : null}
          </label>
        </div>
      </div>

      <div className="review-grid dash-layout">
        <div
          ref={feedRef}
          className="posts-rail review-feed post-list"
          onScroll={handleScroll}
          aria-label="最近原帖"
        >
          {filteredPosts.length ? filteredPosts.map((post) => {
            const url = postUrl(post);
            const active = String(post.id) === String(activePost?.id);
            const sig = signalByPost.get(String(post.id));
            const isPending = pendingSet.has(String(post.id));
            const postTone = sig ? dirToken(sig.direction) : isPending ? "pending" : "note";
            return (
              <article
                className={classNames("post-item", postTone, active && "active")}
                data-post-id={post.id}
                key={post.id}
                tabIndex={0}
                onClick={() => setActivePostId(String(post.id))}
                onFocus={() => setActivePostId(String(post.id))}
              >
                <div className="post-meta">
                  <span className="post-author mono">@{post.author_username || "—"}</span>
                  <time>{compactTime(post.created_at)}</time>
                  {sig ? (
                    <span className={classNames("post-kind-tag", dirToken(sig.direction))}>
                      {dirLabel(sig.direction)} {displaySymbol(sig.symbol)}
                    </span>
                  ) : isPending ? (
                    <span className="post-kind-tag pending">待解析</span>
                  ) : null}
                  {url ? (
                    <a
                      href={url}
                      target="_blank"
                      rel="noreferrer"
                      aria-label="打开原帖"
                      onClick={(event) => event.stopPropagation()}
                    >
                      <ExternalLink size={12} />
                    </a>
                  ) : null}
                </div>
                <p>{post.text || "—"}</p>
                {(post.media_urls || []).length ? (
                  <div className="post-media-grid">
                    {(post.media_urls || []).slice(0, 4).map((media) => (
                      <img
                        key={media}
                        src={media}
                        alt=""
                        loading="lazy"
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpenImage?.(media);
                        }}
                      />
                    ))}
                  </div>
                ) : null}
              </article>
            );
          }) : isFetching && !posts.length ? (
            <div className="loading-line">
              <LoaderCircle size={15} className="spin tone-good" />
              正在拉取 {activeKol ? `@${activeKol}` : ""} 最新推文…
            </div>
          ) : <EmptyState>当前筛选下暂无原帖</EmptyState>}
        </div>

        <PostAnalysis
          post={activePost}
          signals={signals}
          notes={notes}
          trades={trades}
          quotes={quotes}
          navigate={navigate}
          onAnalyzePost={onAnalyzePost}
          analyzingPostId={analyzingPostId}
        />
      </div>
    </section>
  );
}

function DashboardPage({
  health,
  autoRefresh,
  activeKol,
  onSelectKol,
  onOpenSubscribe,
  onNavigate,
  onRefreshHealth,
  notify,
  refreshVersion = 0,
}) {
  const [data, setData] = useState(() => peekOverview(activeKol));
  const [loading, setLoading] = useState(() => !peekOverview(activeKol));
  const [signalFilter, setSignalFilter] = useState("all");
  const [signalQuery, setSignalQuery] = useState("");
  const [bottomTab, setBottomTab] = useState("trades");
  const [lastIds, setLastIds] = useState([]);
  const [locatedPostId, setLocatedPostId] = useState("");
  const [analyzingPostId, setAnalyzingPostId] = useState("");
  const [analyzingQueue, setAnalyzingQueue] = useState(false);
  const [syncAnalyzing, setSyncAnalyzing] = useState(false);
  const [lightboxSrc, setLightboxSrc] = useState("");
  const previousSignalIds = useRef([]);
  const requestSeqRef = useRef(0);

  const refresh = useCallback(async (silent = false) => {
    const seq = ++requestSeqRef.current;
    const cached = peekOverview(activeKol);
    if (!silent) {
      if (cached) {
        // Instant 0ms frame switch using cache or optimistic slice
        setData(cached);
        setLoading(false);
      } else {
        setLoading(true);
      }
    }
    try {
      const next = await getOverview(activeKol, 80);
      if (seq !== requestSeqRef.current) return;
      setLastIds(previousSignalIds.current);
      setData(next);
      previousSignalIds.current = (next.signals || []).map((signal) => signal.id);
    } catch (_) {
      if (seq !== requestSeqRef.current) return;
      if (!silent && !cached) setData(null);
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, [activeKol]);

  useEffect(() => { refresh(); }, [refresh, refreshVersion]);
  useEffect(() => {
    if (!autoRefresh) return undefined;
    const timer = window.setInterval(() => refresh(true), LIVE_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [autoRefresh, refresh]);

  const filteredSignals = useMemo(() => {
    const q = signalQuery.trim().toLowerCase();
    return (data?.signals || []).filter((sig) => {
      if (signalFilter !== "all" && signalBucket(sig.state) !== signalFilter) return false;
      if (q) {
        const hay = `${sig.symbol || ""} ${sig.kol_username || ""} ${sig.summary || ""} ${sig.decision_reason || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [data?.signals, signalFilter, signalQuery]);

  const handleAnalyzeSinglePost = useCallback(async (postId, force = false) => {
    setAnalyzingPostId(String(postId));
    try {
      const res = await analyzePost(postId, { force });
      if (!res.ok) {
        notify?.({ tone: "warning", title: "AI 解析未完成", detail: res.error || "模型服务暂不可用" });
      } else {
        notify?.({
          tone: "success",
          title: "推文解析完成",
          detail: res.signals?.length ? `生成 ${res.signals.length} 条结构化信号` : "已归类为市场观点",
        });
        await refresh(true);
        onRefreshHealth?.();
      }
    } catch (err) {
      notify?.({ tone: "danger", title: "解析请求失败", detail: err.message });
    } finally {
      setAnalyzingPostId("");
    }
  }, [notify, refresh, onRefreshHealth]);

  const handleAnalyzePending = useCallback(async () => {
    setAnalyzingQueue(true);
    try {
      await runPipeline({ skipFetch: true, maxAnalyze: 5, settle: true, background: true });
      notify?.({
        tone: "info",
        title: "已唤醒后台 AI 解析队列",
        detail: "解析结果将逐条实时呈现",
      });
      onRefreshHealth?.();
    } catch (err) {
      notify?.({ tone: "danger", title: "解析失败", detail: err.message });
    } finally {
      setAnalyzingQueue(false);
    }
  }, [notify, onRefreshHealth]);

  const handleSyncAndAnalyze = useCallback(async () => {
    setSyncAnalyzing(true);
    try {
      const res = await syncKols({
        usernames: activeKol ? [activeKol] : undefined,
        analyze: true,
        max_analyze: 5,
        settle: true,
        background: true,
      });
      notify?.({
        tone: "info",
        title: "已启动后台同步与解析",
        detail: `目标 ${res.targets?.length || 0} 个 KOL，结果将逐条更新`,
      });
      refresh(true);
      onRefreshHealth?.();
    } catch (err) {
      notify?.({ tone: "danger", title: "同步失败", detail: err.message });
    } finally {
      setSyncAnalyzing(false);
    }
  }, [activeKol, notify, refresh, onRefreshHealth]);

  const handleLocatePost = useCallback((postId) => {
    if (!postId) return;
    setLocatedPostId(String(postId));
    document.getElementById("post-review-anchor")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  const counts = data?.counts || {};
  const quotes = data?.quotes || {};
  const kols = data?.kols || [];
  const selectedKolObj = activeKol
    ? kols.find((k) => k.username.toLowerCase() === activeKol.toLowerCase())
    : null;
  const fetchingKols = kols.filter((k) => k.last_fetch_status === "fetching");
  const isSelectedFetching = activeKol
    ? selectedKolObj?.last_fetch_status === "fetching"
    : fetchingKols.length > 0;
  const pendingPosts = Number(counts.pending_posts || 0);
  const totalPostsCount = Number(counts.posts || 0);
  const analyzedPostsCount = Math.max(0, totalPostsCount - pendingPosts);
  const progressPct = totalPostsCount > 0 ? Math.min(100, Math.round((analyzedPostsCount / totalPostsCount) * 100)) : 0;
  const needsFastPoll =
    fetchingKols.length > 0 || pendingPosts > 0 || Boolean(health?.poller?.analysis_running);

  useEffect(() => {
    if (!needsFastPoll) return undefined;
    const timer = window.setInterval(() => {
      refresh(true);
      onRefreshHealth?.();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [needsFastPoll, refresh, onRefreshHealth]);

  return (
    <div className="dashboard-view">
      <WatchlistRibbon
        kols={kols}
        activeKol={activeKol}
        onSelectKol={onSelectKol}
        onOpenSubscribe={onOpenSubscribe}
        quotes={quotes}
        onNavigate={onNavigate}
      />

      {isSelectedFetching || pendingPosts > 0 ? (
        <div className="live-progress-strip" role="status" aria-live="polite">
          <div className="live-progress-top">
            <span className="live-progress-label">
              <LoaderCircle size={13} className="spin tone-good" />
              {isSelectedFetching ? (
                <>正在后台拉取 {activeKol ? `@${activeKol}` : fetchingKols.map((k) => `@${k.username}`).join(" ")} 推文…</>
              ) : (
                <>AI 逐条解析中 · 已完成 <strong className="mono">{analyzedPostsCount}/{totalPostsCount}</strong></>
              )}
            </span>
            <span className="live-progress-meta mono">
              {isSelectedFetching ? "拉取完成后自动显示" : `待解析 ${pendingPosts} · ${progressPct}%`}
            </span>
          </div>
          <div className="live-progress-track">
            <span
              className={classNames("live-progress-fill", isSelectedFetching && "indeterminate")}
              style={isSelectedFetching ? undefined : { width: `${progressPct}%` }}
            />
          </div>
        </div>
      ) : null}

      {loading && !data ? (
        <div className="loading-line"><LoaderCircle className="spin" size={16} />加载终端数据…</div>
      ) : (
        <>
          <KpiStrip
            counts={counts}
            kols={kols}
            overall={data?.overall}
            kolStats={data?.kol_stats}
            activeKol={activeKol}
            quotes={quotes}
            onAnalyzePending={handleAnalyzePending}
            analyzingPending={analyzingQueue}
          />

          <section className="content-section">
            <div className="section-bar">
              <div className="section-bar-left">
                <h2>信号矩阵</h2>
                <span className="count-pill mono">{filteredSignals.length}</span>
                <div className="seg-tabs" role="tablist">
                  {SIGNAL_FILTER_TABS.map(({ key, label }) => (
                    <button
                      key={key}
                      type="button"
                      className={classNames("seg-tab", signalFilter === key && "active")}
                      onClick={() => setSignalFilter(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="section-bar-right">
                <label className="inline-search">
                  <Search size={13} />
                  <input
                    value={signalQuery}
                    onChange={(event) => setSignalQuery(event.target.value)}
                    placeholder="搜标的 / KOL / 摘要"
                  />
                  {signalQuery ? (
                    <button type="button" className="clear-input" onClick={() => setSignalQuery("")} aria-label="清除搜索">
                      <X size={12} />
                    </button>
                  ) : null}
                </label>
                <button
                  type="button"
                  className="mini-action"
                  disabled={syncAnalyzing}
                  onClick={handleSyncAndAnalyze}
                  title="拉取最新推文并尝试 AI 解析"
                >
                  {syncAnalyzing ? <LoaderCircle size={12} className="spin" /> : <Sparkles size={12} />}
                  同步解析
                </button>
              </div>
            </div>

            <SignalTable
              signals={filteredSignals}
              quotes={quotes}
              navigate={onNavigate}
              previousIds={lastIds}
              onLocatePost={handleLocatePost}
            />
          </section>

          <PostReviewWorkspace
            posts={data?.posts}
            signals={data?.signals}
            notes={data?.notes}
            trades={data?.trades}
            quotes={quotes}
            pendingIds={data?.pending_post_ids}
            totalPosts={counts.posts}
            activeKol={activeKol}
            isFetching={Boolean(isSelectedFetching)}
            selectedPostId={locatedPostId}
            onClearSelectedPost={() => setLocatedPostId("")}
            onAnalyzePost={handleAnalyzeSinglePost}
            analyzingPostId={analyzingPostId}
            onOpenImage={setLightboxSrc}
            navigate={onNavigate}
          />

          <section className="content-section ledger-section">
            <div className="section-bar">
              <div className="section-bar-left">
                <div className="ledger-tabs" role="tablist">
                  <button
                    type="button"
                    className={classNames("ledger-tab", bottomTab === "trades" && "active")}
                    onClick={() => setBottomTab("trades")}
                  >
                    模拟成交 <em className="mono">{data?.trades?.length || 0}</em>
                  </button>
                  <button
                    type="button"
                    className={classNames("ledger-tab", bottomTab === "stats" && "active")}
                    onClick={() => setBottomTab("stats")}
                  >
                    KOL 胜率 <em className="mono">{data?.kol_stats?.length || 0}</em>
                  </button>
                  <button
                    type="button"
                    className={classNames("ledger-tab", bottomTab === "quotes" && "active")}
                    onClick={() => setBottomTab("quotes")}
                  >
                    实时行情 <em className="mono">{Object.keys(quotes).length}</em>
                  </button>
                </div>
              </div>
            </div>

            {bottomTab === "trades" ? (
              <TradesTable trades={data?.trades} navigate={onNavigate} />
            ) : bottomTab === "stats" ? (
              <StatsTable stats={data?.kol_stats} overall={data?.overall} onSelectKol={onSelectKol} />
            ) : (
              <QuotesTable quotes={quotes} navigate={onNavigate} />
            )}
          </section>
        </>
      )}

      <ImageLightbox src={lightboxSrc} onClose={() => setLightboxSrc("")} />
    </div>
  );
}

function QuoteStrip({ symbol, quote, chartData }) {
  let price = quote?.price;
  let source = sourceLabel(quote?.source);
  const bars = chartData?.bars || [];
  const last = bars[bars.length - 1];
  if (last?.close != null && (price == null || chartData?.is_live || quote?.stale || !quote?.is_live)) {
    price = last.close;
    source = sourceLabel(chartData.source) || source;
  }
  return (
    <div className="quote-strip">
      <strong>{symbol}</strong>
      <span className="quote-price">{fmtPrice(price)}</span>
      <span>{source || "暂无来源"}</span>
      {quote?.ts && !quote.stale ? <time>{timeText(quote.ts, "Asia/Shanghai", true)}</time> : null}
      <span className={classNames("live-state", quoteUsable(quote) ? "live" : "stale")}>
        {quoteUsable(quote) ? "实时可执行" : "仅供观察"}
      </span>
    </div>
  );
}

function TimelineEvent({ event }) {
  const token = dirToken(event.direction);
  const kind = event.kind === "signal" ? "SIGNAL" : event.kind === "trade" ? "TRADE" : "NOTE";
  const reason = cleanReason(event.decision_reason || event.summary || "");
  return (
    <article className={classNames("timeline-event", event.kind, token)}>
      <div className="event-rail"><span className="event-dot" /></div>
      <div className="event-content">
        <div className="event-meta">
          <span className="event-tag">{kind}</span>
          <time>{timeText(event.time, "Asia/Shanghai", true)}</time>
          {event.kol || event.kol_username ? <span className="mono">@{event.kol || event.kol_username}</span> : null}
        </div>
        {event.kind === "signal" ? (
          <>
            <div className="event-title">
              <span className={classNames("direction", token)}>{dirLabel(token)}</span>
              <span className={classNames("state", event.state)}>{stateLabel(event.state)}</span>
              <span>{MODE_LABELS[event.entry_mode] || event.entry_mode || "未明确"}</span>
            </div>
            <p>{reason || "—"}</p>
            <div className="event-levels">
              入场 {fmtPrice(event.entry_price)} · 触发 {fmtPrice(event.trigger_price)} · 当前 {fmtPrice(event.current_price)} · SL {fmtPrice(event.stop_loss)} · TP {fmtPrice(event.take_profit)} · 置信 {fmtConfidence(event.confidence)}
            </div>
          </>
        ) : event.kind === "trade" ? (
          <>
            <div className="event-title">
              <span className={classNames("direction", token)}>{dirLabel(token)}</span>
              <span className="mono">{fmtPrice(event.entry_price)} → {fmtPrice(event.exit_price)}</span>
              <span className={classNames("trade-state", event.status)}>{tradeStatusLabel(event.status)}</span>
            </div>
            <p className="mono">PnL {fmtPct(event.pnl_pct)} / {fmtUsd(event.pnl_usd)}</p>
          </>
        ) : (
          <p>{event.content || "—"}</p>
        )}
      </div>
    </article>
  );
}

function TimelinePage({ initialSymbol, onNavigate }) {
  const initSym = initialSymbol || "SNDK";
  const [symbol, setSymbol] = useState(initSym);
  const [symbols, setSymbols] = useState(DEFAULT_SYMBOLS);
  const [input, setInput] = useState(initSym);
  const [interval, setInterval] = useState("15m");
  const [eventFilters, setEventFilters] = useState({ long: true, short: true, trade: true, note: true });
  const [snapshot, setSnapshot] = useState(() => peekTimelineSnapshot(initSym));
  const [chartData, setChartData] = useState(() => peekTimelineKlines(initSym, "15m"));
  const [loading, setLoading] = useState(() => !peekTimelineKlines(initSym, "15m"));
  const [error, setError] = useState("");
  const requestId = useRef(0);

  useEffect(() => {
    getSymbols().then((list) => {
      const values = new Set([...DEFAULT_SYMBOLS, ...(list || [])]);
      setSymbols([...values].sort());
    }).catch(() => {});
  }, []);

  const load = useCallback(async (nextSymbol, nextInterval, { intervalOnly = false } = {}) => {
    const clean = String(nextSymbol || "").trim();
    if (!clean || isNonTradeSymbol(clean)) return;
    const currentRequest = ++requestId.current;
    const cachedSnap = peekTimelineSnapshot(clean);
    const cachedChart = peekTimelineKlines(clean, nextInterval);
    setError("");
    setSymbol(clean);
    setInput(clean);
    if (cachedSnap && !intervalOnly) setSnapshot(cachedSnap);
    if (cachedChart) {
      setChartData(cachedChart);
      setLoading(false);
    } else {
      setLoading(true);
    }
    try {
      if (intervalOnly && cachedSnap) {
        const nextChart = await getTimelineKlines(clean, nextInterval);
        if (currentRequest !== requestId.current) return;
        setChartData(nextChart);
      } else {
        const [nextSnapshot, nextChart] = await Promise.all([
          getTimelineSnapshot(clean),
          getTimelineKlines(clean, nextInterval),
        ]);
        if (currentRequest !== requestId.current) return;
        setSnapshot(nextSnapshot);
        setChartData(nextChart);
        setSymbols((current) => [...new Set([...current, nextSnapshot.symbol || clean])].sort());
      }
    } catch (loadError) {
      if (currentRequest === requestId.current) {
        setError(loadError.message);
        if (!intervalOnly) setSnapshot(null);
        setChartData(null);
      }
    } finally {
      if (currentRequest === requestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => { load(initialSymbol || "SNDK", interval); }, [initialSymbol, load]);

  const events = useMemo(() => {
    if (!snapshot) return [];
    const signalEvents = (snapshot.structured_signals || []).map((signal) => ({ ...signal, kind: "signal", time: signal.signal_time || signal.created_at }));
    const noteEvents = (snapshot.notes || []).map((note) => ({ ...note, kind: "note", time: note.note_time || note.created_at }));
    const tradeEvents = (snapshot.trades || []).map((trade) => ({ ...trade, kind: "trade", time: trade.entry_time || trade.created_at }));
    return [...signalEvents, ...noteEvents, ...tradeEvents].sort((a, b) => String(b.time).localeCompare(String(a.time)));
  }, [snapshot]);

  const visibleEvents = useMemo(
    () => events.filter((event) => eventFilters[markerFilterKey(event)] !== false),
    [events, eventFilters],
  );

  const visibleChartData = useMemo(() => {
    if (!chartData) return null;
    const visible = (event) => eventFilters[markerFilterKey(event)] !== false;
    return {
      ...chartData,
      events: (chartData.events || []).filter(visible),
      markers: (chartData.markers || []).filter(visible),
    };
  }, [chartData, eventFilters]);

  const submit = (event) => {
    event.preventDefault();
    const clean = input.trim();
    if (!clean) return;
    if (clean === symbol) load(clean, interval);
    else onNavigate("timeline", { symbol: clean, replace: true });
  };
  const resolved = snapshot?.symbol || symbol;

  return (
    <>
      <section className="timeline-toolbar symbol-toolbar">
        <form className="symbol-form" onSubmit={submit} aria-label="标的筛选">
          <span className="symbol-label">标的</span>
          <select
            value={symbols.includes(symbol) ? symbol : ""}
            onChange={(event) => {
              const next = event.target.value;
              if (next) {
                setInput(next);
                if (next === symbol) load(next, interval);
                else onNavigate("timeline", { symbol: next, replace: true });
              }
            }}
            aria-label="选择标的"
          >
            <option value="">快速选择</option>
            {symbols.map((item) => <option value={item} key={item}>{item}</option>)}
          </select>
          <label className="search-field">
            <Search size={15} />
            <input value={input} onChange={(event) => setInput(event.target.value)} placeholder="代码 / 别名（如 SNDK / 闪迪 / BTC）" />
          </label>
          <button className="button timeline-load" type="submit">加载</button>
        </form>
      </section>

      <QuoteStrip symbol={resolved} quote={snapshot?.quote || chartData?.quote} chartData={chartData} />

      <section className="chart-controls">
        <div className="interval-control">
          <div className="intervals" role="group" aria-label="K线周期">
            {INTERVAL_OPTIONS.map(({ value, label }) => (
              <button
                key={value}
                type="button"
                className={classNames("interval-button", interval === value && "active")}
                onClick={() => { setInterval(value); load(symbol, value, { intervalOnly: true }); }}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="event-filter-control" role="group" aria-label="事件筛选">
          {MARKER_FILTERS.map(({ key, label, tone }) => (
            <button
              key={key}
              type="button"
              className={classNames("event-filter-button", eventFilters[key] ? "on" : "off")}
              aria-pressed={!!eventFilters[key]}
              title={label}
              onClick={() => setEventFilters((current) => ({ ...current, [key]: !current[key] }))}
            >
              <span className={classNames("ev-dot", tone)} aria-hidden="true" />
              <span>{label}</span>
            </button>
          ))}
        </div>

        <span className="chart-meta">
          {loading
            ? <><LoaderCircle size={14} className="spin" />加载中</>
            : `${resolved} · ${interval} · ${chartData?.count || 0} 根 · ${visibleEvents.length} 事件`}
        </span>
      </section>

      {error ? <div className="error-banner"><CircleAlert size={16} />{error}</div> : null}
      <section className="chart-section"><KlineChart data={visibleChartData} interval={interval} /></section>

      <section className="timeline-section">
        <div className="section-bar">
          <div className="section-bar-left">
            <h2>事件流</h2>
            <span className="count-pill mono">{visibleEvents.length}</span>
          </div>
        </div>
        {visibleEvents.length ? (
          <div className="timeline-list">
            {visibleEvents.map((event, index) => (
              <TimelineEvent event={event} key={`${event.kind}-${event.id || event.time}-${index}`} />
            ))}
          </div>
        ) : <EmptyState>当前筛选下暂无事件</EmptyState>}
      </section>
    </>
  );
}

function ToolsPage({ health }) {
  const [text, setText] = useState("");
  const [kol, setKol] = useState("xtony1314");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);

  const runAnalyze = async (targetText, targetKol) => {
    const cleanText = String(targetText || "").trim();
    if (!cleanText) return;
    setLoading(true);
    setResult(null);
    try {
      setResult(await postJson("/api/analyze-text", { text: cleanText, kol: String(targetKol || "dryrun").trim() || "dryrun" }));
    } catch (error) {
      setResult({ error: error.message });
    } finally {
      setLoading(false);
    }
  };

  const submit = (event) => {
    event.preventDefault();
    runAnalyze(text, kol);
  };

  return (
    <div className="lab-view">
      <section className="tool-section">
        <div className="section-bar">
          <div className="section-bar-left">
            <h2>意图解析台</h2>
            <div className="preset-chips">
              {LAB_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  className="preset-chip"
                  onClick={() => {
                    setKol(preset.kol);
                    setText(preset.text);
                  }}
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>
          <span className="count-pill mono">DRY RUN</span>
        </div>

        <form className="tool-form" onSubmit={submit}>
          <div className="tool-input-row">
            <label>
              <span>KOL</span>
              <input value={kol} onChange={(event) => setKol(event.target.value)} />
            </label>
            <textarea
              className="tool-textarea"
              rows={2}
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder="输入任意推文文本（如：1345 闪迪上车，止损 1200，目标 1600）"
            />
          </div>
          <button className="button accent" disabled={loading || !text.trim()}>
            {loading ? <LoaderCircle size={14} className="spin" /> : <Sparkles size={14} />}
            {loading ? "解析中…" : "开始解析"}
          </button>
        </form>
      </section>

      {result ? (
        <section className="result-section">
          <div className="section-bar">
            <div className="section-bar-left">
              <h2>解析输出</h2>
              {result.error ? (
                <span className="state rejected">失败</span>
              ) : (
                <span className="state ready"><Check size={13} />完成</span>
              )}
            </div>
          </div>
          {result.error ? (
            <div className="error-banner"><CircleAlert size={16} />{result.error}</div>
          ) : (
            <AnalysisResult result={result} />
          )}
        </section>
      ) : null}

      <section className="content-section engine-spec-section">
        <div className="section-bar">
          <div className="section-bar-left"><h2>引擎参数</h2></div>
        </div>
        <div className="engine-spec-grid mono">
          <div><span>推特源</span><strong>{twitterSourceLabel(health?.source)}</strong></div>
          <div><span>主模型</span><strong>{health?.llm_model || "—"}</strong></div>
          <div><span>门控模型</span><strong>{health?.classifier_model || "—"}</strong></div>
          <div><span>轮询间隔</span><strong>{health?.poll_interval_seconds ? `${health.poll_interval_seconds}s` : "—"}</strong></div>
          <div><span>行情缓存</span><strong>{health?.market_quote_ttl_seconds ? `${health.market_quote_ttl_seconds}s` : "—"}</strong></div>
          <div><span>历史记忆</span><strong>{health?.memory_enabled ? `${Math.round((health.memory_lookback_hours || 0) / 24)}d / ${health.memory_max_items}条` : "关"}</strong></div>
        </div>
      </section>
    </div>
  );
}

function AnalysisResult({ result }) {
  const direction = dirToken(result.direction);
  const symbol = (result.canonical_symbols || [])[0] || "";
  return (
    <div className="analysis-result">
      <div className="lab-verdict-bar">
        <DirectionBadge direction={direction} nonTrade={!symbol} />
        <strong className="mono">{symbol || "N/A"}</strong>
        <span className="micro-tag">{signalTypeLabel(result.signal_type)}</span>
        <span className="micro-tag">{actionLabel(result.action)}</span>
        <span className="micro-tag">{positionStateLabel(result.position_state)}</span>
        <span className="micro-tag">{MODE_LABELS[result.entry_mode] || result.entry_mode || "—"}</span>
        <span className="micro-tag">{analyzerLabel(result.analyzer)}</span>
        <span className="analysis-conf-right"><ConfidenceMeter value={result.confidence} /></span>
      </div>

      <div className="price-ladder lab-ladder">
        <div className="ladder-cell bad">
          <span>止损 SL</span>
          <strong className="mono">{fmtPrice(result.stop_loss)}</strong>
        </div>
        <div className="ladder-cell">
          <span>入场</span>
          <strong className="mono">{entryDisplay(result)}</strong>
        </div>
        <div className="ladder-cell muted-cell">
          <span>现价</span>
          <strong className="mono">{fmtPrice(result.market?.price)}</strong>
        </div>
        <div className="ladder-cell good">
          <span>止盈 TP</span>
          <strong className="mono">{fmtPrice(result.take_profit)}</strong>
        </div>
      </div>

      <div className="result-copy">
        <div><span>摘要</span><p>{result.summary || "—"}</p></div>
        <div><span>推理</span><p>{result.reasoning || result.analysis_text || "—"}</p></div>
      </div>

      {result.decision ? (
        <div className="decision-row">
          <Gauge size={16} />
          <div>
            <span>执行判断</span>
            <strong>{stateLabel(result.decision.state)}</strong>
            <p>{result.decision.reason || "—"}</p>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default function App() {
  const [location, setLocation] = useBrowserLocation();
  const [health, setHealth] = useState(null);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [activeKol, setActiveKol] = useState("");
  const [subscribeOpen, setSubscribeOpen] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [toasts, setToasts] = useState([]);

  const route = resolveRoute(location.pathname, location.hash);
  const symbol = parseSymbolFromLocation(location.pathname, location.hash, location.search) || "SNDK";

  const notify = useCallback((toast) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setToasts((curr) => [...curr.slice(-3), { id, ...toast }]);
    window.setTimeout(() => {
      setToasts((curr) => curr.filter((item) => item.id !== id));
    }, 5200);
  }, []);

  const dismissToast = useCallback((id) => {
    setToasts((curr) => curr.filter((item) => item.id !== id));
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      setHealth(await getHealth());
    } catch (_) {
      setHealth((current) => current || { feed_ready: false });
    }
  }, []);

  useEffect(() => { refreshHealth(); }, [refreshHealth]);
  useEffect(() => {
    if (!autoRefresh) return undefined;
    const timer = window.setInterval(refreshHealth, LIVE_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [autoRefresh, refreshHealth]);

  const navigate = useCallback((tab, options = {}) => {
    const target = pathForTab(tab, options);
    if (options.replace) window.history.replaceState({}, "", target);
    else window.history.pushState({}, "", target);
    setLocation(locationState());
  }, [setLocation]);

  const handleGlobalSync = useCallback(async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      const res = await syncKols({
        usernames: route === "dash" && activeKol ? [activeKol] : undefined,
        analyze: false,
        settle: true,
        background: true,
      });
      notify({
        tone: "info",
        title: "已触发后台刷新推特",
        detail: `正在拉取 ${res.targets?.length || 0} 个 KOL，新推文将自动出现`,
      });
      setRefreshVersion((v) => v + 1);
      refreshHealth();
    } catch (err) {
      notify({ tone: "danger", title: "刷新失败", detail: err.message });
    } finally {
      setSyncing(false);
    }
  }, [syncing, route, activeKol, notify, refreshHealth]);

  const handleSelectKolFromManager = useCallback((username) => {
    setActiveKol(username);
    navigate("dash");
  }, [navigate]);

  return (
    <Shell
      route={route}
      symbol={symbol}
      health={health}
      autoRefresh={autoRefresh}
      setAutoRefresh={setAutoRefresh}
      syncing={syncing}
      onSyncTwitter={handleGlobalSync}
      onOpenSubscribe={() => setSubscribeOpen(true)}
      onNavigate={navigate}
    >
      {route === "kols" ? (
        <KolManagerPage
          health={health}
          onRefreshHealth={refreshHealth}
          onSelectKol={handleSelectKolFromManager}
          notify={notify}
          refreshVersion={refreshVersion}
        />
      ) : route === "timeline" ? (
        <TimelinePage initialSymbol={symbol} onNavigate={navigate} />
      ) : route === "tools" ? (
        <ToolsPage health={health} />
      ) : (
        <DashboardPage
          health={health}
          autoRefresh={autoRefresh}
          activeKol={activeKol}
          onSelectKol={setActiveKol}
          onOpenSubscribe={() => setSubscribeOpen(true)}
          onNavigate={navigate}
          onRefreshHealth={refreshHealth}
          notify={notify}
          refreshVersion={refreshVersion}
        />
      )}

      <QuickSubscribeModal
        open={subscribeOpen}
        onClose={() => setSubscribeOpen(false)}
        onSubscribed={(createdKol) => {
          if (createdKol?.username) {
            setActiveKol(createdKol.username);
            navigate("dash");
          }
          setRefreshVersion((v) => v + 1);
          refreshHealth();
        }}
        notify={notify}
      />

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </Shell>
  );
}
