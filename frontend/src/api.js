async function request(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let detail = "";
    try {
      const body = await response.json();
      detail = body.detail || body.error || "";
    } catch (_) {
      detail = await response.text();
    }
    throw new Error(`${response.status}${detail ? ` · ${detail}` : ""}`);
  }
  return response.json();
}

const TIMELINE_CACHE_TTL_MS = 30_000;
const timelineCache = new Map();
const timelineInflight = new Map();

const overviewCache = new Map();
const overviewInflight = new Map();
let kolsCache = null;
let kolsInflight = null;
let symbolsCache = null;

function normKolKey(kol) {
  return String(kol || "").trim().replace(/^@+/, "").toLowerCase();
}

function timelineCacheKey(value) {
  return String(value || "").trim().toUpperCase();
}

function cachedTimelineRequest(key, loader) {
  const now = Date.now();
  const cached = timelineCache.get(key);
  if (cached && cached.expiresAt > now) return Promise.resolve(cached.value);

  const pending = timelineInflight.get(key);
  if (pending) return pending;

  const requestPromise = Promise.resolve()
    .then(loader)
    .then((value) => {
      timelineCache.set(key, { value, expiresAt: Date.now() + TIMELINE_CACHE_TTL_MS });
      return value;
    })
    .finally(() => timelineInflight.delete(key));
  timelineInflight.set(key, requestPromise);
  return requestPromise;
}

export const getJson = (url, options) => request(url, options);

export const postJson = (url, body) =>
  request(url, {
    method: "POST",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

export const patchJson = (url, body) =>
  request(url, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

export const deleteJson = (url) =>
  request(url, { method: "DELETE" });

export const getHealth = () => getJson("/api/health");

/**
 * Synchronously return cached overview for instant 0ms KOL tab switching.
 * Falls back to an optimistic client-side slice of the "all" snapshot so
 * even a never-clicked KOL responds on frame 0 while revalidating in bg.
 */
export function peekOverview(kol = "") {
  const key = normKolKey(kol);
  if (overviewCache.has(key)) return overviewCache.get(key);
  if (!key) return null;

  const all = overviewCache.get("");
  if (!all) return null;

  const match = (u) => normKolKey(u) === key;
  const signals = (all.signals || []).filter((s) => match(s.kol_username));
  const posts = (all.posts || []).filter((p) => match(p.author_username));
  const notes = (all.notes || []).filter((n) => match(n.kol_username));
  const trades = (all.trades || []).filter((t) => match(t.kol_username));
  const kolStats = (all.kol_stats || []).filter((s) => match(s.kol));
  const rosterRow = (all.kols || []).find((k) => match(k.username)) || {};
  const postIdSet = new Set(posts.map((p) => String(p.id)));
  const pendingPostIds = (all.pending_post_ids || []).filter((id) => postIdSet.has(String(id)));
  const signalStates = {};
  for (const s of signals) {
    signalStates[s.state] = (signalStates[s.state] || 0) + 1;
  }

  return {
    ...all,
    active_filter_kol: kol,
    counts: {
      posts: rosterRow.posts_count ?? posts.length,
      signals: rosterRow.signals_count ?? signals.length,
      notes: rosterRow.notes_count ?? notes.length,
      trades: trades.length,
      open_trades: trades.filter((t) => t.status === "open").length,
      pending_posts: rosterRow.pending_count ?? pendingPostIds.length,
      signal_states: signalStates,
      waiting_signals: signalStates.waiting_entry || 0,
      ready_signals: signalStates.ready || 0,
    },
    posts,
    signals,
    notes,
    trades,
    kol_stats: kolStats,
    pending_post_ids: pendingPostIds,
    _optimistic: true,
  };
}

export const getOverview = (kol = "", postLimit = 80) => {
  const key = normKolKey(kol);
  const inflightKey = `${key}:${postLimit}`;
  if (overviewInflight.has(inflightKey)) return overviewInflight.get(inflightKey);

  const params = new URLSearchParams();
  if (kol) params.set("kol", kol);
  if (postLimit) params.set("post_limit", String(postLimit));
  const qs = params.toString();

  const promise = getJson(`/api/overview${qs ? `?${qs}` : ""}`)
    .then((data) => {
      overviewCache.set(key, data);
      if (Array.isArray(data?.kols)) {
        kolsCache = {
          ...(kolsCache || {}),
          kols: data.kols,
          total: data.kols.length,
          enabled: data.kols.filter((k) => k.enabled).length,
        };
      }
      return data;
    })
    .finally(() => overviewInflight.delete(inflightKey));
  overviewInflight.set(inflightKey, promise);
  return promise;
};

export function prefetchOverview(kol = "") {
  const key = normKolKey(kol);
  if (overviewCache.has(key) || overviewInflight.has(`${key}:80`)) return;
  getOverview(kol, 80).catch(() => {});
}

export function invalidateOverviewCache() {
  overviewCache.clear();
}

export function peekKols() {
  if (kolsCache) return kolsCache;
  const all = overviewCache.get("");
  if (all?.kols) {
    return {
      kols: all.kols,
      total: all.kols.length,
      enabled: all.kols.filter((k) => k.enabled).length,
      feed_ready: true,
      feed_error: "",
    };
  }
  return null;
}

export const getKols = () => {
  if (kolsInflight) return kolsInflight;
  kolsInflight = getJson("/api/kols")
    .then((data) => {
      kolsCache = data;
      return data;
    })
    .finally(() => {
      kolsInflight = null;
    });
  return kolsInflight;
};

export function prefetchKols() {
  if (kolsInflight) return;
  getKols().catch(() => {});
}

export const getSymbols = () => {
  if (symbolsCache) return Promise.resolve(symbolsCache);
  return getJson("/api/symbols").then((data) => {
    symbolsCache = data.symbols || [];
    return symbolsCache;
  });
};

export const createKol = (payload) =>
  postJson("/api/kols", payload).then((res) => {
    invalidateOverviewCache();
    kolsCache = null;
    return res;
  });

export const updateKol = (username, payload) =>
  patchJson(`/api/kols/${encodeURIComponent(username)}`, payload).then((res) => {
    invalidateOverviewCache();
    kolsCache = null;
    return res;
  });

export const deleteKol = (username) =>
  deleteJson(`/api/kols/${encodeURIComponent(username)}`).then((res) => {
    invalidateOverviewCache();
    kolsCache = null;
    return res;
  });

export const fetchKol = (
  username,
  { limit = 20, analyze = false, maxAnalyze = 3, background = false } = {},
) =>
  postJson(
    `/api/kols/${encodeURIComponent(username)}/fetch?limit=${encodeURIComponent(limit)}&analyze=${analyze}&max_analyze=${encodeURIComponent(maxAnalyze)}&background=${background}`,
  );

export const syncKols = (
  payload = { analyze: false, max_analyze: 3, settle: true, background: false },
) => postJson("/api/kols/sync", payload);

export const runPipeline = ({
  skipFetch = false,
  maxAnalyze = 5,
  settle = true,
  background = false,
} = {}) =>
  postJson(
    `/api/run?skip_fetch=${skipFetch}&max_analyze=${encodeURIComponent(maxAnalyze)}&settle=${settle}&background=${background}`,
  );

export const analyzePost = (postId, { force = false } = {}) =>
  postJson(`/api/posts/${encodeURIComponent(postId)}/analyze?force=${force}`);

export const getSymbol = (symbol) =>
  getJson(`/api/symbol/${encodeURIComponent(symbol)}`);

export const getKlines = (symbol, interval, { includeQuote = true } = {}) => {
  const limit = interval === "1m" ? 500 : interval === "5m" || interval === "15m" ? 400 : 300;
  return getJson(
    `/api/klines/${encodeURIComponent(symbol)}?interval=${encodeURIComponent(interval)}&limit=${limit}&markers=true&include_quote=${includeQuote}`,
  );
};

export function peekTimelineSnapshot(symbol) {
  const entry = timelineCache.get(`symbol:${timelineCacheKey(symbol)}`);
  return entry ? entry.value : null;
}

export function peekTimelineKlines(symbol, interval) {
  const entry = timelineCache.get(
    `klines:${timelineCacheKey(symbol)}:${String(interval || "").trim().toLowerCase()}`,
  );
  return entry ? entry.value : null;
}

export const getTimelineSnapshot = (symbol) => {
  const key = `symbol:${timelineCacheKey(symbol)}`;
  return cachedTimelineRequest(key, () => getSymbol(symbol));
};

export const getTimelineKlines = (symbol, interval) => {
  const key = `klines:${timelineCacheKey(symbol)}:${String(interval || "").trim().toLowerCase()}`;
  return cachedTimelineRequest(key, () => getKlines(symbol, interval, { includeQuote: false }));
};

export function prefetchTimeline(symbol, interval = "15m") {
  if (!symbol) return;
  getTimelineSnapshot(symbol).catch(() => {});
  getTimelineKlines(symbol, interval).catch(() => {});
}
