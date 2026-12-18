// 基础组件：按钮、表单项、抽屉、弹窗、提示、空状态、骨架屏。样式见 styles/app.css。
import { cloneElement, createContext, isValidElement, useContext, useEffect, useId, useRef, useState } from "react";

export function Button({ kind = "", loading, children, disabled, size, ...rest }) {
  const cls = ["btn", kind, size].filter(Boolean).join(" ");
  return (
    <button type="button" className={cls} disabled={disabled || loading} aria-busy={loading || undefined} {...rest}>
      {loading && <span className="spin" aria-hidden="true" />}
      {children}
    </button>
  );
}

// 单个输入控件时把 label 关联到控件（读屏、点击标签聚焦）；控件组（按钮组、多个输入）用 role=group 命名
export function Field({ label, required, error, hint, children }) {
  const id = useId();
  const single = isValidElement(children) && ["input", "select", "textarea"].includes(children.type);
  const describedBy = error ? `${id}-err` : hint ? `${id}-hint` : undefined;
  const control = single
    ? cloneElement(children, { id, "aria-invalid": error ? true : undefined, "aria-describedby": describedBy, "aria-required": required || undefined })
    : <div role="group" aria-labelledby={`${id}-label`}>{children}</div>;
  return (
    <div className={"field" + (error ? " error" : "")}>
      <label id={`${id}-label`} htmlFor={single ? id : undefined}>
        {label}
        {required && <span className="req" aria-hidden="true">*</span>}
      </label>
      {control}
      {hint && !error && <span className="hint" id={`${id}-hint`}>{hint}</span>}
      {error && <span className="field-error" role="alert" id={`${id}-err`}>{error}</span>}
    </div>
  );
}

function useEscape(onClose) {
  useEffect(() => {
    const h = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
}

function useFocusFirst(ref) {
  useEffect(() => {
    const el = ref.current?.querySelector("input,select,textarea,button:not(.close)");
    el?.focus();
  }, [ref]);
}

export function Drawer({ title, onClose, footer, children }) {
  const ref = useRef(null);
  useEscape(onClose);
  useFocusFirst(ref);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <div className="ov-head">
          <h2>{title}</h2>
          <Button kind="link" className="btn link close" onClick={onClose} aria-label="关闭">关闭</Button>
        </div>
        <div className="ov-body">{children}</div>
        {footer && <div className="ov-foot">{footer}</div>}
      </aside>
    </div>
  );
}

// size：缺省 520 / wide 720 / xl 1040（多步骤的配置类弹窗）
export function Modal({ title, onClose, footer, children, wide, size, head }) {
  const ref = useRef(null);
  useEscape(onClose);
  useFocusFirst(ref);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={"modal" + (wide ? " wide" : "") + (size ? ` ${size}` : "")} role="dialog" aria-modal="true" aria-label={title} ref={ref}>
        <div className="ov-head">
          <h2>{title}</h2>
          <Button kind="link" className="btn link close" onClick={onClose} aria-label="关闭">关闭</Button>
        </div>
        {head}
        <div className="ov-body">{children}</div>
        {footer && <div className="ov-foot">{footer}</div>}
      </div>
    </div>
  );
}

export function Notice({ tone = "info", title, items, children }) {
  const icon = { info: "i", warning: "!", danger: "×", success: "✓" }[tone];
  return (
    <div className={`notice ${tone}`} role={tone === "danger" ? "alert" : "status"}>
      <span className="icon" aria-hidden="true">{icon}</span>
      <div>
        {title && <b className="notice-title">{title}</b>}
        {items && items.length > 0 && <ul>{items.map((x, i) => <li key={i}>{x}</li>)}</ul>}
        {children}
      </div>
    </div>
  );
}

export function Empty({ title, desc, action }) {
  return (
    <div className="empty">
      <b>{title}</b>
      {desc && <span>{desc}</span>}
      {action && <div>{action}</div>}
    </div>
  );
}

export function SkeletonRows({ rows = 4, cols = 5 }) {
  return (
    <div className="card-body stack" aria-busy="true" aria-label="加载中">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="row" style={{ flexWrap: "nowrap" }}>
          {Array.from({ length: cols }).map((__, j) => <div key={j} className="skeleton" style={{ flex: 1 }} />)}
        </div>
      ))}
    </div>
  );
}

export function LoadError({ error, onRetry }) {
  return (
    <div className="card-body">
      <Notice tone="danger" title="加载失败">
        <span>{error}</span>
        <div style={{ marginTop: 8 }}><Button onClick={onRetry}>重新加载</Button></div>
      </Notice>
    </div>
  );
}

const STATUS_TONE = { 筹备: "", 爬坡: "primary", 正常: "success", 迁出中: "warning", 停止分货: "danger", 关闭: "" };
export function StatusTag({ status, paused }) {
  if (paused) return <span className="tag danger">应急暂停</span>;
  return <span className={`tag ${STATUS_TONE[status] ?? ""}`}>{status}</span>;
}

// 问号提示：hover 显示解释（用于指标名、冷门字段）
export function Hint({ text }) {
  return (
    <span className="qhint" tabIndex={0} aria-label={text}>
      <span className="qhint-mark" aria-hidden="true">?</span>
      <span className="qhint-pop" role="tooltip">{text}</span>
    </span>
  );
}

// 自定义下拉：替代原生 select，始终向下弹、列表限高，避免 Chrome 原生下拉在底部向上弹且占满屏幕
export function Select({ value, onChange, options, ariaLabel, width = 140, style }) {
  const ref = useRef(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const h = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const label = options.find((o) => o.value === value)?.label ?? options[0]?.label ?? "";
  return (
    <div className="sel" ref={ref} style={{ width, ...style }}>
      <button type="button" className="sel-trigger" aria-haspopup="listbox" aria-expanded={open} aria-label={ariaLabel}
        onClick={() => setOpen((v) => !v)}>
        <span className="sel-label">{label}</span>
      </button>
      {open && (
        <div className="sel-menu" role="listbox" aria-label={ariaLabel}>
          {options.map((o) => (
            <button key={o.value} type="button" role="option" aria-selected={o.value === value}
              className={"sel-opt" + (o.value === value ? " on" : "")}
              disabled={o.disabled}
              onClick={() => { onChange(o.value); setOpen(false); }}>
              {o.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------- Toast ----------
const ToastCtx = createContext(() => {});
export function ToastHost({ children }) {
  const [items, setItems] = useState([]);
  const push = (text, tone = "success") => {
    const id = Math.random();
    setItems((x) => [...x, { id, text, tone }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), tone === "error" ? 5000 : 3000);
  };
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toast-host" aria-live="polite">
        {items.map((t) => <div key={t.id} className={`toast ${t.tone}`}>{t.text}</div>)}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

// ---------- 带依据的确认弹窗：所有改配置的操作都要写依据 ----------
export function BasisModal({ title, desc, impact, confirmText, danger, onClose, onConfirm }) {
  const [basis, setBasis] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!basis.trim()) { setErr("请填写依据，例如“业务 11-03 邮件通知，发起人：张三”"); return; }
    setBusy(true);
    try { await onConfirm(basis.trim()); onClose(); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal title={title} onClose={onClose} footer={<>
      <Button onClick={onClose}>取消</Button>
      <Button kind={danger ? "danger" : "primary"} loading={busy} onClick={submit}>{confirmText}</Button>
    </>}>
      <div className="stack">
        {desc && <p style={{ margin: 0 }}>{desc}</p>}
        {impact}
        <Field label="依据" required error={err}>
          <textarea className="textarea" value={basis} onChange={(e) => setBasis(e.target.value)}
            placeholder="业务通知的时间、发起人或文件编号" />
        </Field>
      </div>
    </Modal>
  );
}
