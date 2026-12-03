// 接口封装：登录态走 HttpOnly Cookie；错误统一转成可读文案；未登录时通知外层回到登录页。
export class ApiError extends Error {
  constructor(message, status, details) { super(message); this.status = status; this.details = details || []; }
}

export const authEvents = new EventTarget();   // "unauthorized"：会话过期或被停用

async function request(method, path, body, params, raw) {
  const url = new URL(path, window.location.origin);
  Object.entries(params || {}).forEach(([k, v]) => v != null && v !== "" && url.searchParams.set(k, v));
  const init = { method, credentials: "same-origin", headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  let res;
  try { res = await fetch(url, init); } catch { throw new ApiError("无法连接服务，请检查网络后重试", 0); }
  if (raw && res.ok) return res;
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    if (res.status === 401 && !path.endsWith("/auth/login")) authEvents.dispatchEvent(new Event("unauthorized"));
    const d = data && data.detail;
    if (Array.isArray(d)) throw new ApiError("填写内容有误：" + d.map((x) => `${(x.loc || []).slice(-1)[0]} ${x.msg}`).join("；"), res.status);
    if (d && typeof d === "object") throw new ApiError(d.message || "操作失败", res.status, d.errors);
    throw new ApiError(d || `操作失败（${res.status}）`, res.status);
  }
  return data;
}

const C = "/api/v1/config";
export const api = {
  // 登录
  login: (username, password) => request("POST", "/api/v1/auth/login", { username, password }),
  logout: () => request("POST", "/api/v1/auth/logout"),
  me: () => request("GET", "/api/v1/auth/me"),
  changePassword: (old_password, new_password) => request("POST", "/api/v1/auth/password", { old_password, new_password }),
  // 大盘与计算记录
  dashboard: () => request("GET", "/api/v1/dashboard"),
  tasks: (params) => request("GET", "/api/v1/tasks", undefined, params),
  task: (id) => request("GET", `/api/v1/tasks/${id}`),
  taskCompare: (id) => request("GET", `/api/v1/tasks/${id}/compare`),
  taskOptions: () => request("GET", "/api/v1/tasks/options"),
  upload: (file, options) => { const f = new FormData(); f.append("file", file); f.append("options", JSON.stringify(options)); return request("POST", "/api/v1/tasks", f); },
  downloadUrl: (id) => `/api/v1/tasks/${id}/download`,
  // 模型
  models: () => request("GET", "/api/v1/models/overview"),
  modelInitial: () => request("GET", "/api/v1/models/initial"),
  modelPrepare: () => request("GET", "/api/v1/models/prepare"),
  modelCheck: (body) => request("POST", "/api/v1/models/check", body),
  modelDatasets: () => request("GET", "/api/v1/models/datasets"),
  modelScan: (force = false) => request("POST", "/api/v1/models/datasets/scan", { force }),
  modelStart: (body) => request("POST", "/api/v1/models/runs", body),
  modelRun: (id) => request("GET", `/api/v1/models/runs/${id}`),
  modelLog: (id, step) => request("GET", `/api/v1/models/runs/${id}/log`, undefined, { step }),
  modelCancel: (id) => request("POST", `/api/v1/models/runs/${id}/cancel`),
  modelDelete: (id) => request("DELETE", `/api/v1/models/runs/${id}`),
  modelPublish: (id, basis) => request("POST", `/api/v1/models/runs/${id}/publish`, { basis }),
  backtestPrepare: (model) => request("GET", "/api/v1/models/backtest/prepare", undefined, { model }),
  backtestCheck: (body) => request("POST", "/api/v1/models/backtest/check", body),
  backtestStart: (body) => request("POST", "/api/v1/models/backtests", body),
  backtests: (model) => request("GET", "/api/v1/models/backtests", undefined, { model }),
  backtest: (id) => request("GET", `/api/v1/models/backtests/${id}`),
  backtestLog: (id) => request("GET", `/api/v1/models/backtests/${id}/log`),
  backtestCancel: (id) => request("POST", `/api/v1/models/backtests/${id}/cancel`),
  backtestDelete: (id) => request("DELETE", `/api/v1/models/backtests/${id}`),
  modelRestore: (basis) => request("POST", "/api/v1/models/restore-initial", { basis }),
  // 对外服务
  integrationOverview: () => request("GET", "/api/v1/integration/overview"),
  clients: (kind) => request("GET", "/api/v1/integration/clients", undefined, { kind }),
  createClient: (body) => request("POST", "/api/v1/integration/clients", body),
  putClient: (id, body) => request("PUT", `/api/v1/integration/clients/${id}`, body),
  resetClient: (id) => request("POST", `/api/v1/integration/clients/${id}/reset`),
  deleteClient: (id) => request("DELETE", `/api/v1/integration/clients/${id}`),
  apiRequests: () => request("GET", "/api/v1/integration/requests"),
  repush: (id) => request("POST", `/api/v1/integration/requests/${id}/repush`),
  endpoints: () => request("GET", "/api/v1/integration/endpoints"),
  putEndpoint: (key, body) => request("PUT", `/api/v1/integration/endpoints/${key}`, body),
  addEndpoint: (body) => request("POST", "/api/v1/integration/endpoints", body),
  deleteEndpoint: (key) => request("DELETE", `/api/v1/integration/endpoints/${key}`),
  testEndpoint: (key) => request("POST", `/api/v1/integration/endpoints/${key}/test`),
  mcp: () => request("GET", "/api/v1/integration/mcp"),
  putMcp: (body) => request("PUT", "/api/v1/integration/mcp", body),
  integrationLogs: (params) => request("GET", "/api/v1/integration/logs", undefined, params),
  // 系统管理
  adminMeta: () => request("GET", "/api/v1/admin/meta"),
  users: () => request("GET", "/api/v1/admin/users"),
  createUser: (body) => request("POST", "/api/v1/admin/users", body),
  updateUser: (id, body) => request("PUT", `/api/v1/admin/users/${id}`, body),
  roles: () => request("GET", "/api/v1/admin/roles"),
  putRole: (name, body) => request("PUT", `/api/v1/admin/roles/${encodeURIComponent(name)}`, body),
  deleteRole: (name) => request("DELETE", `/api/v1/admin/roles/${encodeURIComponent(name)}`),
  // 配置中心
  meta: () => request("GET", `${C}/meta`),
  draft: () => request("GET", `${C}/draft`),
  references: (wh) => request("GET", `${C}/references/${encodeURIComponent(wh)}`),
  preview: (on, source) => request("GET", `${C}/preview`, undefined, { on, source }),
  versions: () => request("GET", `${C}/versions`),
  audit: () => request("GET", `${C}/audit`),
  putWarehouse: (name, body) => request("PUT", `${C}/draft/warehouses/${encodeURIComponent(name)}`, body),
  deleteWarehouse: (name, basis) => request("DELETE", `${C}/draft/warehouses/${encodeURIComponent(name)}`, undefined, { basis }),
  addStatus: (body) => request("POST", `${C}/draft/status-changes`, body),
  deleteStatus: (id) => request("DELETE", `${C}/draft/status-changes/${id}`),
  estimateCoverage: (body) => request("POST", `${C}/draft/coverage-changes/estimate`, body),
  addCoverage: (body) => request("POST", `${C}/draft/coverage-changes`, body),
  putCoverage: (id, body) => request("PUT", `${C}/draft/coverage-changes/${id}`, body),
  absorbCoverage: (id, body) => request("POST", `${C}/draft/coverage-changes/${id}/absorbed`, body),
  deleteCoverage: (id) => request("DELETE", `${C}/draft/coverage-changes/${id}`),
  putCoverageRow: (id, body) => request("PUT", `${C}/draft/coverage/${id}`, body),
  deleteCoverageRow: (id) => request("DELETE", `${C}/draft/coverage/${id}`),
  putMergeRule: (key, body) => request("PUT", `${C}/draft/merge-rules/${encodeURIComponent(key)}`, body),
  deleteMergeRule: (key) => request("DELETE", `${C}/draft/merge-rules/${encodeURIComponent(key)}`),
  putSupplierRule: (key, body) => request("PUT", `${C}/draft/supplier-rules/${encodeURIComponent(key)}`, body),
  deleteSupplierRule: (key) => request("DELETE", `${C}/draft/supplier-rules/${encodeURIComponent(key)}`),
  putQflFallback: (body) => request("PUT", `${C}/draft/qfl-fallback`, body),
  putRatioFallback: (body) => request("PUT", `${C}/draft/ratio-fallback`, body),
  putOrderColumns: (body) => request("PUT", `${C}/draft/order-columns`, body),
  putLead: (body) => request("PUT", `${C}/draft/lead-months`, body),
  publish: (note) => request("POST", `${C}/publish`, { note }),
  discard: () => request("POST", `${C}/discard`),
  pause: (wh, reason) => request("POST", `${C}/emergency/pause`, { wh, reason }),
  resume: (wh, reason) => request("POST", `${C}/emergency/resume`, { wh, reason }),
  switchFallback: (on, reason) => request("POST", `${C}/emergency/fallback`, { on, reason }),
};

export const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
export const pct = (x, d = 1) => (x == null ? "—" : `${(x * 100).toFixed(d)}%`);
export const num = (x) => (x == null ? "—" : Number(x).toLocaleString("zh-CN"));
export const wan = (x) => (x == null ? "—" : x >= 10000 ? `${(x / 10000).toFixed(x >= 1e6 ? 0 : 1)} 万` : num(x));
export const dt = (s) => (s ? String(s).replace("T", " ").slice(0, 16) : "—");
