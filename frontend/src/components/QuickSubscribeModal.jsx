import { useEffect, useRef, useState } from "react";
import { LoaderCircle, UserPlus, X } from "lucide-react";
import { createKol } from "../api.js";
import { parseHandlePreview } from "../utils.js";

export default function QuickSubscribeModal({ open, onClose, onSubscribed, notify }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [tagsText, setTagsText] = useState("");
  const [weight, setWeight] = useState("1.0");
  const [fetchNow, setFetchNow] = useState(true);
  const [analyzeNow, setAnalyzeNow] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const inputRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    setError("");
    const timer = window.setTimeout(() => inputRef.current?.focus(), 20);
    const onKey = (event) => {
      if (event.key === "Escape" && !submitting) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, submitting, onClose]);

  if (!open) return null;

  const preview = parseHandlePreview(username);

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!username.trim() || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const tags = tagsText
        .split(/[,，\s]+/)
        .map((item) => item.trim())
        .filter(Boolean);
      const res = await createKol({
        username: username.trim(),
        display_name: displayName.trim(),
        weight: Math.min(5, Math.max(0.1, Number(weight) || 1.0)),
        enabled: true,
        tags,
        fetch_now: fetchNow,
        analyze: fetchNow && analyzeNow,
      });
      const handle = res.kol?.username || preview || username.trim();
      const fetchInfo = res.fetch;
      if (fetchInfo) {
        if (fetchInfo.feed_error) {
          notify?.({
            tone: "warning",
            title: `已订阅 @${handle}`,
            detail: `首次拉取未成功：${fetchInfo.feed_error}`,
          });
        } else if (fetchInfo.analysis_errors?.length) {
          notify?.({
            tone: "warning",
            title: `已订阅 @${handle} · 拉取 ${fetchInfo.fetched} 帖（+${fetchInfo.new_posts}）`,
            detail: `AI 解析受限：${fetchInfo.analysis_errors[0].error}`,
          });
        } else {
          notify?.({
            tone: "success",
            title: `已订阅 @${handle}`,
            detail: `拉取 ${fetchInfo.fetched} 帖 · 新增 ${fetchInfo.new_posts} 帖${fetchInfo.analyzed ? ` · 解析 ${fetchInfo.analyzed} 帖` : ""}`,
          });
        }
      } else {
        notify?.({ tone: "success", title: `已订阅 @${handle}` });
      }
      setUsername("");
      setDisplayName("");
      setTagsText("");
      setWeight("1.0");
      onSubscribed?.(res.kol);
      onClose();
    } catch (err) {
      setError(err.message || "订阅失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={() => !submitting && onClose()}>
      <div
        className="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-label="订阅推特 KOL"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal-head">
          <div className="modal-title">
            <UserPlus size={16} />
            <h3>订阅推特 KOL</h3>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={() => !submitting && onClose()}
            aria-label="关闭"
          >
            <X size={16} />
          </button>
        </div>

        <form className="modal-form" onSubmit={handleSubmit}>
          <label className="field-block">
            <span className="field-label">
              推特账号 / X 链接
              {preview ? <em className="handle-preview">@{preview}</em> : null}
            </span>
            <input
              ref={inputRef}
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="@xtony1314 或 https://x.com/handle"
              required
            />
          </label>

          <div className="modal-row-2">
            <label className="field-block">
              <span className="field-label">备注名</span>
              <input
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                placeholder="选填（自动同步昵称）"
              />
            </label>
            <label className="field-block">
              <span className="field-label">权重</span>
              <input
                type="number"
                step="0.1"
                min="0.1"
                max="5"
                value={weight}
                onChange={(event) => setWeight(event.target.value)}
              />
            </label>
          </div>

          <label className="field-block">
            <span className="field-label">标签</span>
            <input
              value={tagsText}
              onChange={(event) => setTagsText(event.target.value)}
              placeholder="美股, 加密, 波段（逗号分隔）"
            />
          </label>

          <div className="modal-checks">
            <label className="check-control">
              <input
                type="checkbox"
                checked={fetchNow}
                onChange={(event) => setFetchNow(event.target.checked)}
              />
              <span>立即拉取最新推文</span>
            </label>
            <label className="check-control">
              <input
                type="checkbox"
                checked={fetchNow && analyzeNow}
                disabled={!fetchNow}
                onChange={(event) => setAnalyzeNow(event.target.checked)}
              />
              <span>同步触发 AI 解析</span>
            </label>
          </div>

          {error ? <div className="error-banner">{error}</div> : null}

          <div className="modal-actions">
            <button
              type="button"
              className="button secondary"
              disabled={submitting}
              onClick={onClose}
            >
              取消
            </button>
            <button
              type="submit"
              className="button accent"
              disabled={submitting || !username.trim()}
            >
              {submitting ? <LoaderCircle size={14} className="spin" /> : <UserPlus size={14} />}
              {submitting ? "订阅中…" : "确认订阅"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
