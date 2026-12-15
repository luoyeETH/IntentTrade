import { Fragment, useCallback, useEffect, useState } from "react";
import {
  Check,
  CircleAlert,
  ExternalLink,
  Filter,
  LoaderCircle,
  Pencil,
  RefreshCw,
  Sparkles,
  Trash2,
  UserPlus,
  X,
} from "lucide-react";
import {
  createKol,
  deleteKol,
  fetchKol,
  getKols,
  runPipeline,
  syncKols,
  updateKol,
} from "../api.js";
import {
  classNames,
  compactTime,
  fmtUsd,
  kolInitials,
  parseHandlePreview,
  twitterSourceLabel,
} from "../utils.js";

function WinBar({ wins = 0, losses = 0 }) {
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

export default function KolManagerPage({
  health,
  onRefreshHealth,
  onSelectKol,
  notify,
  refreshVersion = 0,
}) {
  const [kols, setKols] = useState([]);
  const [loading, setLoading] = useState(true);
  const [meta, setMeta] = useState({});

  const [newHandle, setNewHandle] = useState("");
  const [newName, setNewName] = useState("");
  const [newTags, setNewTags] = useState("");
  const [fetchOnAdd, setFetchOnAdd] = useState(true);
  const [adding, setAdding] = useState(false);

  const [syncingAll, setSyncingAll] = useState(false);
  const [analyzingQueue, setAnalyzingQueue] = useState(false);
  const [fetchingUser, setFetchingUser] = useState("");
  const [togglingUser, setTogglingUser] = useState("");
  const [confirmDelete, setConfirmDelete] = useState("");

  const [editingUser, setEditingUser] = useState("");
  const [editDraft, setEditDraft] = useState({ display_name: "", weight: "1.0", tags: "", notes: "" });
  const [savingEdit, setSavingEdit] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const data = await getKols();
      setKols(data.kols || []);
      setMeta({
        total: data.total ?? 0,
        enabled: data.enabled ?? 0,
        source: data.source || "",
        feedReady: data.feed_ready !== false,
        feedError: data.feed_error || "",
      });
    } catch (err) {
      if (!silent) notify?.({ tone: "danger", title: "加载订阅列表失败", detail: err.message });
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => { load(); }, [load, refreshVersion]);

  const hasLiveWork = kols.some(
    (item) => item.last_fetch_status === "fetching" || (item.pending_count || 0) > 0,
  );
  useEffect(() => {
    if (!hasLiveWork) return undefined;
    const timer = window.setInterval(() => {
      load(true);
      onRefreshHealth?.();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [hasLiveWork, load, onRefreshHealth]);

  const handleAdd = async (event) => {
    event.preventDefault();
    if (!newHandle.trim() || adding) return;
    setAdding(true);
    try {
      const tags = newTags
        .split(/[,，\s]+/)
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await createKol({
        username: newHandle.trim(),
        display_name: newName.trim(),
        weight: 1.0,
        enabled: true,
        tags,
        fetch_now: fetchOnAdd,
        analyze: false,
        background: true,
      });
      const handle = res.kol?.username || parseHandlePreview(newHandle);
      notify?.({
        tone: "success",
        title: `已订阅 @${handle}`,
        detail: fetchOnAdd ? "正在后台拉取推文并逐条 AI 解析" : undefined,
      });
      setNewHandle("");
      setNewName("");
      setNewTags("");
      onRefreshHealth?.();
      if (handle && onSelectKol) {
        onSelectKol(handle);
      } else {
        await load(true);
      }
    } catch (err) {
      notify?.({ tone: "danger", title: "订阅失败", detail: err.message });
    } finally {
      setAdding(false);
    }
  };

  const handleToggle = async (kol) => {
    if (togglingUser) return;
    setTogglingUser(kol.username);
    try {
      await updateKol(kol.username, { enabled: !kol.enabled });
      setKols((curr) =>
        curr.map((item) => (item.username === kol.username ? { ...item, enabled: !kol.enabled } : item)),
      );
      onRefreshHealth?.();
      notify?.({
        tone: "info",
        title: `@${kol.username} ${!kol.enabled ? "已恢复监控" : "已暂停监控"}`,
      });
    } catch (err) {
      notify?.({ tone: "danger", title: "更新状态失败", detail: err.message });
    } finally {
      setTogglingUser("");
    }
  };

  const handleFetchOne = async (kol) => {
    if (fetchingUser) return;
    setFetchingUser(kol.username);
    try {
      await fetchKol(kol.username, { limit: 20, analyze: false, background: true });
      setKols((curr) =>
        curr.map((item) =>
          item.username === kol.username ? { ...item, last_fetch_status: "fetching" } : item,
        ),
      );
      notify?.({
        tone: "info",
        title: `正在拉取 @${kol.username}`,
        detail: "后台获取最新推文后将自动逐条解析",
      });
      onRefreshHealth?.();
    } catch (err) {
      notify?.({ tone: "danger", title: `@${kol.username} 拉取失败`, detail: err.message });
      await load(true);
    } finally {
      setFetchingUser("");
    }
  };

  const handleSyncAll = async (analyze = false) => {
    if (syncingAll) return;
    setSyncingAll(true);
    try {
      const res = await syncKols({ analyze, max_analyze: analyze ? 5 : 0, settle: true });
      if (res.analysis_error) {
        notify?.({
          tone: "warning",
          title: `推文刷新完成（拉取 ${res.total_fetched} · 新增 ${res.total_new_posts}）`,
          detail: `AI 解析受限：${res.analysis_error}`,
        });
      } else if (res.feed_error && !res.ok) {
        notify?.({ tone: "danger", title: "拉取失败", detail: res.feed_error });
      } else {
        const parts = [`拉取 ${res.total_fetched} 帖`, `新增 ${res.total_new_posts} 帖`];
        if (analyze) parts.push(`解析 ${res.analyzed} 帖`, `信号 +${res.structured_signals}`);
        notify?.({
          tone: res.feed_error ? "warning" : "success",
          title: analyze ? "全部同步与解析完成" : "全部推特刷新完成",
          detail: res.feed_error ? `${parts.join(" · ")} · 部分异常：${res.feed_error}` : parts.join(" · "),
        });
      }
      await load(true);
      onRefreshHealth?.();
    } catch (err) {
      notify?.({ tone: "danger", title: "同步失败", detail: err.message });
    } finally {
      setSyncingAll(false);
    }
  };

  const handleAnalyzeQueue = async () => {
    if (analyzingQueue) return;
    setAnalyzingQueue(true);
    try {
      const res = await runPipeline({ skipFetch: true, maxAnalyze: 5, settle: true });
      if (res.analysis_error) {
        notify?.({ tone: "warning", title: "AI 解析未完成", detail: res.analysis_error });
      } else {
        notify?.({
          tone: "success",
          title: "队列解析完成",
          detail: `解析 ${res.analyses} 帖 · 新信号 ${res.structured_signals} · 待处理 ${res.pending_analyses}`,
        });
      }
      await load(true);
      onRefreshHealth?.();
    } catch (err) {
      notify?.({ tone: "danger", title: "解析请求失败", detail: err.message });
    } finally {
      setAnalyzingQueue(false);
    }
  };

  const startEdit = (kol) => {
    setEditingUser(kol.username);
    setConfirmDelete("");
    setEditDraft({
      display_name: kol.display_name || "",
      weight: String(kol.weight ?? 1.0),
      tags: (kol.tags || []).join(", "),
      notes: kol.notes || "",
    });
  };

  const saveEdit = async (username) => {
    setSavingEdit(true);
    try {
      const tags = editDraft.tags
        .split(/[,，\s]+/)
        .map((t) => t.trim())
        .filter(Boolean);
      await updateKol(username, {
        display_name: editDraft.display_name,
        weight: Math.min(5, Math.max(0.1, Number(editDraft.weight) || 1.0)),
        tags,
        notes: editDraft.notes,
      });
      setEditingUser("");
      await load(true);
      notify?.({ tone: "success", title: `@${username} 配置已保存` });
    } catch (err) {
      notify?.({ tone: "danger", title: "保存失败", detail: err.message });
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDelete = async (username) => {
    try {
      await deleteKol(username);
      setConfirmDelete("");
      setKols((curr) => curr.filter((item) => item.username !== username));
      onRefreshHealth?.();
      notify?.({ tone: "info", title: `已取消订阅 @${username}` });
    } catch (err) {
      notify?.({ tone: "danger", title: "移除失败", detail: err.message });
    }
  };

  const handlePreview = parseHandlePreview(newHandle);
  const pendingTotal = health?.pending_analyses ?? kols.reduce((sum, item) => sum + (item.pending_count || 0), 0);
  const enabledCount = kols.filter((item) => item.enabled).length;

  return (
    <div className="kol-hub">
      <section className="subscribe-bar-section">
        <form className="subscribe-bar" onSubmit={handleAdd}>
          <div className="subscribe-input-wrap">
            <UserPlus size={15} className="subscribe-lead-icon" />
            <input
              className="subscribe-handle-input"
              value={newHandle}
              onChange={(event) => setNewHandle(event.target.value)}
              placeholder="输入推特账号或链接（@username / x.com/handle）"
            />
            {handlePreview ? <span className="handle-chip">@{handlePreview}</span> : null}
          </div>
          <input
            className="subscribe-sub-input"
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            placeholder="备注名"
          />
          <input
            className="subscribe-sub-input"
            value={newTags}
            onChange={(event) => setNewTags(event.target.value)}
            placeholder="标签（美股,加密）"
          />
          <label className="check-control">
            <input
              type="checkbox"
              checked={fetchOnAdd}
              onChange={(event) => setFetchOnAdd(event.target.checked)}
            />
            <span>立即拉取</span>
          </label>
          <button
            type="submit"
            className="button accent"
            disabled={adding || !newHandle.trim()}
          >
            {adding ? <LoaderCircle size={14} className="spin" /> : <UserPlus size={14} />}
            {adding ? "订阅中…" : "订阅 KOL"}
          </button>
        </form>
      </section>

      <section className="telemetry-strip">
        <div className="telemetry-metrics">
          <span className="telemetry-item">
            <span className={classNames("status-dot", meta.feedReady ? "success" : "danger")} />
            <em>源</em>
            <strong>{twitterSourceLabel(health?.source || meta.source)}</strong>
          </span>
          <span className="telemetry-item">
            <em>监控</em>
            <strong>{enabledCount} / {kols.length}</strong>
          </span>
          <span className="telemetry-item">
            <em>轮询</em>
            <strong>{health?.poll_interval_seconds ? `${health.poll_interval_seconds}s` : "—"}</strong>
          </span>
          <span className="telemetry-item">
            <em>周期</em>
            <strong>#{health?.poller?.fetch_cycles ?? 0}</strong>
          </span>
          <span className="telemetry-item">
            <em>待解析</em>
            <strong className={pendingTotal > 0 ? "tone-warn" : ""}>{pendingTotal}</strong>
          </span>
          <span className="telemetry-item">
            <em>模型</em>
            <strong>{health?.llm_model || "—"}</strong>
          </span>
        </div>

        <div className="telemetry-actions">
          <button
            type="button"
            className="button primary"
            disabled={syncingAll || enabledCount === 0}
            onClick={() => handleSyncAll(false)}
          >
            <RefreshCw size={13} className={syncingAll ? "spin" : ""} />
            刷新全部推特
          </button>
          <button
            type="button"
            className="button secondary"
            disabled={syncingAll || enabledCount === 0}
            onClick={() => handleSyncAll(true)}
          >
            <Sparkles size={13} />
            拉取并解析
          </button>
          <button
            type="button"
            className={classNames("button secondary", pendingTotal > 0 && "warn-ghost")}
            disabled={analyzingQueue || pendingTotal === 0}
            onClick={handleAnalyzeQueue}
          >
            {analyzingQueue ? <LoaderCircle size={13} className="spin" /> : <Sparkles size={13} />}
            解析队列{pendingTotal > 0 ? ` (${pendingTotal})` : ""}
          </button>
        </div>
      </section>

      {meta.feedError ? (
        <div className="error-banner">
          <CircleAlert size={15} />
          <span>{meta.feedError}</span>
        </div>
      ) : null}

      <section className="content-section">
        <div className="section-bar">
          <div className="section-bar-left">
            <h2>已订阅 KOL</h2>
            <span className="count-pill">{kols.length}</span>
          </div>
          <span className="section-count">
            {health?.poller?.last_fetch_finished_at
              ? `上次自动拉取 ${compactTime(health.poller.last_fetch_finished_at, health?.timezone)}`
              : ""}
          </span>
        </div>

        {loading && !kols.length ? (
          <div className="loading-line">
            <LoaderCircle className="spin" size={16} />
            加载订阅列表…
          </div>
        ) : (
          <div className="table-frame">
            <table className="kol-table">
              <thead>
                <tr>
                  <th>KOL</th>
                  <th>监控</th>
                  <th>权重</th>
                  <th>归档 / 信号</th>
                  <th>胜率 / 盈亏</th>
                  <th>同步状态</th>
                  <th className="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                {kols.length ? kols.map((kol) => {
                  const isEditing = editingUser === kol.username;
                  const isFetching = fetchingUser === kol.username || kol.last_fetch_status === "fetching";
                  const isDeleting = confirmDelete === kol.username;
                  const pnlClass = kol.total_pnl_usd > 0 ? "tone-good" : kol.total_pnl_usd < 0 ? "tone-bad" : "";
                  const syncTone =
                    kol.last_fetch_status === "ok" || kol.last_fetch_status === "fetching"
                      ? "success"
                      : kol.last_fetch_status === "empty"
                        ? "warning"
                        : kol.last_fetch_status === "error"
                          ? "danger"
                          : "neutral";
                  return (
                    <Fragment key={kol.username}>
                      <tr className={classNames(!kol.enabled && "muted-row")}>
                        <td data-label="KOL">
                          <div className="kol-identity">
                            <span className={classNames("kol-avatar", kol.enabled && "active")}>
                              {kolInitials(kol.username, kol.display_name)}
                            </span>
                            <div className="kol-id-meta">
                              <div className="kol-name-row">
                                <strong>{kol.display_name || `@${kol.username}`}</strong>
                                <a
                                  href={kol.profile_url || `https://x.com/${kol.username}`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="kol-handle-link mono"
                                >
                                  @{kol.username}
                                  <ExternalLink size={11} />
                                </a>
                              </div>
                              {(kol.tags?.length || kol.notes) ? (
                                <div className="kol-tag-row">
                                  {(kol.tags || []).map((tag) => (
                                    <span className="micro-tag" key={tag}>{tag}</span>
                                  ))}
                                  {kol.notes ? <span className="kol-note-text">{kol.notes}</span> : null}
                                </div>
                              ) : null}
                            </div>
                          </div>
                        </td>

                        <td data-label="监控">
                          <button
                            type="button"
                            role="switch"
                            aria-checked={!!kol.enabled}
                            aria-label={`切换 @${kol.username} 监控状态`}
                            disabled={togglingUser === kol.username}
                            className={classNames("switch-toggle", kol.enabled && "on")}
                            onClick={() => handleToggle(kol)}
                          >
                            <span className="switch-thumb" />
                          </button>
                        </td>

                        <td data-label="权重" className="mono">
                          {Number(kol.weight || 1).toFixed(1)}x
                        </td>

                        <td data-label="归档 / 信号">
                          <div className="kol-counts-cell mono">
                            <strong>{kol.posts_count}</strong>
                            <span>帖</span>
                            <em>·</em>
                            <strong className={kol.signals_count > 0 ? "tone-good" : ""}>{kol.signals_count}</strong>
                            <span>信号</span>
                            {kol.pending_count > 0 ? (
                              <>
                                <em>·</em>
                                <strong className="tone-warn">{kol.pending_count}</strong>
                                <span className="tone-warn">待析</span>
                              </>
                            ) : null}
                          </div>
                          {kol.latest_post_at ? (
                            <small>最新 {compactTime(kol.latest_post_at, health?.timezone)}</small>
                          ) : null}
                        </td>

                        <td data-label="胜率 / 盈亏">
                          <div className="kol-perf-cell">
                            <div className="kol-perf-top mono">
                              <span>{kol.closed_trades > 0 ? `${(kol.win_rate * 100).toFixed(1)}%` : "—"}</span>
                              <strong className={pnlClass}>
                                {kol.closed_trades > 0 ? fmtUsd(kol.total_pnl_usd) : "—"}
                              </strong>
                            </div>
                            <WinBar wins={kol.wins} losses={kol.losses} />
                            <small className="mono">
                              {kol.closed_trades > 0
                                ? `${kol.wins}胜 ${kol.losses}负${kol.open_trades ? ` · ${kol.open_trades}持仓` : ""}`
                                : kol.open_trades > 0
                                  ? `${kol.open_trades} 持仓中`
                                  : "暂无成交"}
                            </small>
                          </div>
                        </td>

                        <td data-label="同步状态">
                          <div className="sync-status-cell" title={kol.last_fetch_error || ""}>
                            {kol.last_fetch_status === "fetching" ? (
                              <LoaderCircle size={12} className="spin tone-good" />
                            ) : (
                              <span className={classNames("status-dot", syncTone)} />
                            )}
                            <span>
                              {kol.last_fetch_status === "fetching"
                                ? "拉取中"
                                : kol.last_fetch_status === "ok"
                                  ? "正常"
                                  : kol.last_fetch_status === "empty"
                                    ? "时间线为空"
                                    : kol.last_fetch_status === "error"
                                      ? "异常"
                                      : "待首次拉取"}
                            </span>
                            {kol.last_fetch_status === "ok" && kol.last_fetch_new_count > 0 ? (
                              <em className="tone-good mono">+{kol.last_fetch_new_count}</em>
                            ) : null}
                          </div>
                          {kol.last_fetch_status === "fetching" ? (
                            <small className="tone-good">后台获取推文中…</small>
                          ) : kol.last_fetch_status === "error" && kol.last_fetch_error ? (
                            <small className="tone-bad">{kol.last_fetch_error.slice(0, 64)}</small>
                          ) : kol.last_fetch_status === "empty" ? (
                            <small className="tone-warn">0 条公开推文（可能已锁推/清空）</small>
                          ) : kol.last_fetched_at ? (
                            <small className="mono">{compactTime(kol.last_fetched_at, health?.timezone)}</small>
                          ) : null}
                        </td>

                        <td data-label="操作" className="col-actions">
                          <div className="row-actions">
                            <button
                              type="button"
                              className="mini-action"
                              disabled={isFetching}
                              onClick={() => handleFetchOne(kol)}
                              title="后台拉取该 KOL 最新推文"
                            >
                              <RefreshCw size={12} className={isFetching ? "spin" : ""} />
                              {isFetching ? "拉取中" : "刷新"}
                            </button>
                            <button
                              type="button"
                              className="mini-action"
                              onClick={() => onSelectKol?.(kol.username)}
                              title="在总览中查看该 KOL"
                            >
                              <Filter size={12} />
                              查看
                            </button>
                            <button
                              type="button"
                              className="icon-button"
                              onClick={() => (isEditing ? setEditingUser("") : startEdit(kol))}
                              title="编辑"
                              aria-label={`编辑 @${kol.username}`}
                            >
                              <Pencil size={13} />
                            </button>
                            {isDeleting ? (
                              <span className="inline-confirm">
                                <button
                                  type="button"
                                  className="mini-action danger"
                                  onClick={() => handleDelete(kol.username)}
                                >
                                  确认移除
                                </button>
                                <button
                                  type="button"
                                  className="icon-button"
                                  onClick={() => setConfirmDelete("")}
                                  aria-label="取消"
                                >
                                  <X size={13} />
                                </button>
                              </span>
                            ) : (
                              <button
                                type="button"
                                className="icon-button danger-hover"
                                onClick={() => setConfirmDelete(kol.username)}
                                title="取消订阅"
                                aria-label={`取消订阅 @${kol.username}`}
                              >
                                <Trash2 size={13} />
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>

                      {isEditing ? (
                        <tr className="inline-edit-row">
                          <td colSpan={7}>
                            <div className="inline-edit-form">
                              <label>
                                <span>备注名</span>
                                <input
                                  value={editDraft.display_name}
                                  onChange={(e) => setEditDraft((d) => ({ ...d, display_name: e.target.value }))}
                                />
                              </label>
                              <label>
                                <span>权重</span>
                                <input
                                  type="number"
                                  step="0.1"
                                  min="0.1"
                                  max="5"
                                  className="narrow-input"
                                  value={editDraft.weight}
                                  onChange={(e) => setEditDraft((d) => ({ ...d, weight: e.target.value }))}
                                />
                              </label>
                              <label>
                                <span>标签</span>
                                <input
                                  value={editDraft.tags}
                                  onChange={(e) => setEditDraft((d) => ({ ...d, tags: e.target.value }))}
                                  placeholder="美股, 加密"
                                />
                              </label>
                              <label className="grow">
                                <span>备注</span>
                                <input
                                  value={editDraft.notes}
                                  onChange={(e) => setEditDraft((d) => ({ ...d, notes: e.target.value }))}
                                  placeholder="策略风格 / 关注板块"
                                />
                              </label>
                              <div className="inline-edit-actions">
                                <button
                                  type="button"
                                  className="button accent"
                                  disabled={savingEdit}
                                  onClick={() => saveEdit(kol.username)}
                                >
                                  <Check size={13} />保存
                                </button>
                                <button
                                  type="button"
                                  className="button secondary"
                                  disabled={savingEdit}
                                  onClick={() => setEditingUser("")}
                                >
                                  取消
                                </button>
                              </div>
                            </div>
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                }) : (
                  <tr>
                    <td colSpan={7}>
                      <div className="empty-state">
                        <span>暂无订阅 KOL，请在上方输入推特账号添加</span>
                      </div>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
