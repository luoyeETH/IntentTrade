export const STATE_LABELS = {
  waiting_market_data: "等待行情",
  waiting_entry: "等待入场",
  ready: "可执行",
  waiting_risk_limit: "风控额度限制",
  observed_position: "已入场观察",
  exit_intent: "退出意图",
  executed: "已模拟成交",
  superseded: "已被后续更新",
  expired: "已过期",
  rejected: "已拒绝",
};

export const MODE_LABELS = {
  market: "市价",
  limit: "限价",
  stop: "突破",
  range: "区间",
  unknown: "未明确",
};

export const ACTION_LABELS = {
  open: "开仓",
  add: "加仓",
  close: "平仓",
  reduce: "减仓",
  hold: "持有",
  watch: "观察",
  unknown: "未明确",
};

export const POSITION_STATE_LABELS = {
  planned: "计划单",
  entered: "已入场",
  exiting: "退出中",
  unknown: "未明确",
};

export const TRADE_STATUS_LABELS = {
  open: "持仓中",
  closed_tp: "止盈平仓",
  closed_sl: "止损平仓",
  closed_manual: "手动平仓",
  expired: "已过期",
};

export const SIGNAL_TYPE_LABELS = {
  structured: "结构化信号",
  descriptive: "市场观点",
};

export const ANALYZER_LABELS = {
  llm: "AI 语义引擎",
  llm_gate: "AI 门控",
  llm_multimodal: "AI 多模态",
  hybrid: "混合引擎",
  rule_based: "规则引擎",
};

export const SOURCE_NAME_LABELS = {
  auto: "免费自动链 (Bird → 公开源)",
  bird: "X Cookie (Bird)",
  bird_cli: "X Cookie (Bird)",
  syndication: "X 公开源 (免Cookie)",
  rss: "自定义 RSS",
  twitterapi_io: "TwitterAPI.io",
  rapidapi: "RapidAPI",
  x_api: "X 官方 API",
  mock: "本地示例源",
};

export const ROUTES = {
  dash: { path: "/overview", title: "总览" },
  kols: { path: "/kols", title: "KOL 订阅" },
  timeline: { path: "/timeline", title: "K线时间线" },
  tools: { path: "/tools", title: "解析台" },
};

export function resolveRoute(pathname, hash = "") {
  const path = String(pathname || "/").replace(/\/+$/, "") || "/";
  const hashPath = String(hash || "")
    .replace(/^#/, "")
    .replace(/\/+$/, "") || "/";
  const normalizedHash = hashPath.startsWith("/") ? hashPath : `/${hashPath}`;
  if (path === "/kols" || path.startsWith("/kols/") || normalizedHash === "/kols" || normalizedHash.startsWith("/kols/")) return "kols";
  if (path === "/timeline" || path.startsWith("/timeline/") || normalizedHash === "/timeline" || normalizedHash.startsWith("/timeline/")) return "timeline";
  if (path === "/tools" || path.startsWith("/tools/") || normalizedHash === "/tools" || normalizedHash.startsWith("/tools/")) return "tools";
  if (path.startsWith("/symbol/") || normalizedHash.startsWith("/symbol/")) return "timeline";
  return "dash";
}

export function parseSymbolFromLocation(pathname, hash = "", search = "") {
  const path = String(pathname || "");
  const pathMatch = path.match(/^\/(?:timeline|symbol)\/([^/?#]+)/i);
  if (pathMatch) return decodeURIComponent(pathMatch[1]);
  const hashMatch = String(hash || "").replace(/^#/, "").match(/^\/?(?:timeline|symbol)\/([^/?#]+)/i);
  if (hashMatch) return decodeURIComponent(hashMatch[1]);
  try {
    return new URLSearchParams(String(search || "").replace(/^\?/, "")).get("symbol");
  } catch (_) {
    return null;
  }
}

export function pathForTab(tab, options = {}) {
  if (tab === "timeline" && options.symbol) return `/timeline/${encodeURIComponent(options.symbol)}`;
  return (ROUTES[tab] || ROUTES.dash).path;
}

export function isNonTradeSymbol(symbol) {
  const value = String(symbol || "").trim().toUpperCase();
  return !value || ["UNKNOWN", "N/A", "NONE", "NULL"].includes(value);
}

export function displaySymbol(symbol) {
  return isNonTradeSymbol(symbol) ? "N/A" : String(symbol || "—");
}

export function fmt(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    if (!Number.isFinite(value)) return "—";
    if (Number.isInteger(value)) return String(value);
    if (Math.abs(value) >= 1000) return value.toFixed(2).replace(/\.?0+$/, "");
    return value.toFixed(4).replace(/\.?0+$/, "");
  }
  return String(value);
}

export function fmtPrice(value) {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  if (Math.abs(num) >= 1000) return num.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (Math.abs(num) >= 1) return num.toFixed(2).replace(/\.?0+$/, "");
  return num.toFixed(4).replace(/\.?0+$/, "");
}

export function fmtUsd(value) {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  const sign = num > 0 ? "+" : num < 0 ? "-" : "";
  return `${sign}$${Math.abs(num).toFixed(2)}`;
}

export function fmtPct(value, signed = true) {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  const sign = signed && num > 0 ? "+" : "";
  return `${sign}${num.toFixed(2).replace(/\.?0+$/, "")}%`;
}

export function fmtConfidence(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return "—";
  return `${Math.round(num * 100)}%`;
}

export function dirToken(value) {
  const token = String(value ?? "").replace(/^Direction\./i, "").toLowerCase();
  return ["long", "short", "flat", "unknown"].includes(token) ? token : "unknown";
}

export function dirLabel(value) {
  const token = dirToken(value);
  return { long: "看多", short: "看空", flat: "观望", unknown: "中性" }[token];
}

export function stateLabel(value) {
  return STATE_LABELS[value] || value || "未知";
}

export function actionLabel(value) {
  return ACTION_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function positionStateLabel(value) {
  return POSITION_STATE_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function tradeStatusLabel(value) {
  return TRADE_STATUS_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function signalTypeLabel(value) {
  return SIGNAL_TYPE_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function analyzerLabel(value) {
  return ANALYZER_LABELS[String(value || "").toLowerCase()] || value || "—";
}

export function twitterSourceLabel(source) {
  return SOURCE_NAME_LABELS[String(source || "").toLowerCase()] || source || "—";
}

export function cleanReason(text) {
  if (!text) return "";
  return String(text)
    .replace(/[;；]\s*replacement_post=\S+/gi, "")
    .replace(/\breplacement_post=\S+/gi, "")
    .trim();
}

export function sourceLabel(source) {
  const value = String(source || "");
  if (!value || value === "unknown" || value === "unavailable") return "";
  if (value.startsWith("binance_bstock")) return "bStock";
  if (value.startsWith("binance")) return "Binance";
  if (value.startsWith("okx")) return "OKX";
  if (value.startsWith("yfinance")) return "Yahoo";
  if (value === "sample_fallback") return "示例";
  if (value.includes("disk_cache")) return "缓存";
  return value.replace(/_/g, " ");
}

export function timeText(value, timezone = "Asia/Shanghai", short = false) {
  if (!value) return "—";
  const raw = String(value);
  const normalized = /(?:Z|[+-]\d\d:\d\d)$/.test(raw) ? raw : `${raw.replace(" ", "T")}Z`;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return raw.replace("T", " ").slice(0, 19);
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: short ? undefined : "2-digit",
  }).formatToParts(date).reduce((out, part) => ({ ...out, [part.type]: part.value }), {});
  return `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}${short ? "" : `:${parts.second}`}`;
}

export function compactTime(value, timezone = "Asia/Shanghai") {
  const full = timeText(value, timezone, true);
  if (!full || full === "—") return "—";
  return full.slice(5);
}

export function postUrl(post) {
  const url = String(post?.url || "").trim();
  return /^https?:\/\//i.test(url) ? url : "";
}

export function quoteUsable(quote) {
  return Boolean(quote?.is_live && !quote?.stale && quote?.price != null);
}

export function entryDisplay(signal) {
  if (!signal) return "—";
  if (signal.entry_price_low != null && signal.entry_price_high != null) {
    return `${fmtPrice(signal.entry_price_low)}–${fmtPrice(signal.entry_price_high)}`;
  }
  if (signal.entry_price != null) return fmtPrice(signal.entry_price);
  if (signal.trigger_price != null) return fmtPrice(signal.trigger_price);
  return "—";
}

export function priceDeltaPct(currentPrice, refPrice) {
  const cur = Number(currentPrice);
  const ref = Number(refPrice);
  if (!Number.isFinite(cur) || !Number.isFinite(ref) || ref <= 0) return null;
  return ((cur - ref) / ref) * 100;
}

export function kolInitials(username, displayName = "") {
  const src = (displayName || username || "?").replace(/^@/, "").trim();
  if (!src) return "?";
  if (/[\u4e00-\u9fa5]/.test(src[0])) return src.slice(0, 2);
  return src.slice(0, 2).toUpperCase();
}

export function parseHandlePreview(raw) {
  const value = String(raw || "").trim();
  if (!value) return "";
  const urlMatch = value.match(/^(?:https?:\/\/)?(?:www\.|mobile\.)?(?:x\.com|twitter\.com)\/([^/?#]+)/i);
  const candidate = (urlMatch ? urlMatch[1] : value).replace(/^@+/, "").split(/[/?#]/)[0].trim();
  return candidate;
}

export function classNames(...values) {
  return values.filter(Boolean).join(" ");
}
