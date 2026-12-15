import { useEffect } from "react";
import { ExternalLink, X } from "lucide-react";

export default function ImageLightbox({ src, onClose }) {
  useEffect(() => {
    if (!src) return undefined;
    const onKey = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [src, onClose]);

  if (!src) return null;
  return (
    <div className="lightbox-backdrop" onClick={onClose} role="dialog" aria-modal="true" aria-label="原图预览">
      <div className="lightbox-bar" onClick={(event) => event.stopPropagation()}>
        <a href={src} target="_blank" rel="noreferrer" className="button secondary">
          <ExternalLink size={14} />原图
        </a>
        <button type="button" className="icon-button" onClick={onClose} aria-label="关闭预览">
          <X size={18} />
        </button>
      </div>
      <img src={src} alt="" className="lightbox-img" onClick={(event) => event.stopPropagation()} />
    </div>
  );
}
