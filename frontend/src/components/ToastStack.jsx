import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import { classNames } from "../utils.js";

const ICONS = {
  success: CheckCircle2,
  warning: CircleAlert,
  danger: CircleAlert,
  info: Info,
};

export default function ToastStack({ toasts = [], onDismiss }) {
  if (!toasts.length) return null;
  return (
    <div className="toast-stack" role="status" aria-live="polite">
      {toasts.map((toast) => {
        const Icon = ICONS[toast.tone] || Info;
        return (
          <div className={classNames("toast-item", toast.tone || "info")} key={toast.id}>
            <Icon size={15} className="toast-icon" />
            <div className="toast-body">
              <strong>{toast.title}</strong>
              {toast.detail ? <span>{toast.detail}</span> : null}
            </div>
            <button
              type="button"
              className="toast-close"
              onClick={() => onDismiss(toast.id)}
              aria-label="关闭通知"
            >
              <X size={13} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
