#!/usr/bin/env bash
# 智能分仓平台 · 一键启动（在访达里双击）
#
# 每次双击都会：先关掉之前运行的平台（包括占用端口的旧进程），再检查环境、启动、打开浏览器。
# 启动后窗口里显示实时日志；关掉窗口不影响平台运行，再双击一次就是重启。
#
# 启动前检查：Python 环境与依赖（缺了自动安装）、初始模型与业务表格、页面是否需要重新构建。
# 运行期间 Mac 不会空闲休眠（平台停止后恢复）。
#
# 也可在终端里用：bash 一键启动.command [stop|status]
# 可选环境变量：FENCANG_PORT=8100  FENCANG_HOST=127.0.0.1（设 0.0.0.0 让局域网同事访问）  NO_OPEN=1  KEEP_AWAKE=0
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT}" || exit 1
# 双击时由「终端」启动，PATH 可能不含 Homebrew / Node 的目录
export PATH="/usr/local/bin:/opt/homebrew/bin:${PATH}"
# 固定 UTF-8：否则 bash 会把变量后紧跟的中文标点当成变量名的一部分
export LANG=zh_CN.UTF-8 LC_ALL=zh_CN.UTF-8

PORT="${FENCANG_PORT:-8100}"
HOST="${FENCANG_HOST:-127.0.0.1}"
PY="${ROOT}/venv/bin/python"
LOG_DIR="${ROOT}/workspace/logs"
LOG="${LOG_DIR}/server.log"
PID_FILE="${ROOT}/workspace/server.pid"
URL="http://127.0.0.1:${PORT}"
APP="service.app:create_app"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '  \033[31m✗\033[0m %s\n' "$*"; finish 1; }

# 双击运行时停在窗口里，方便看清结果
finish() {
  if [ -t 0 ] && [ "${INTERACTIVE:-0}" = "1" ]; then echo; read -r -p "按回车键关闭此窗口…" _; fi
  exit "${1:-0}"
}

port_pids() { lsof -t -iTCP:"${PORT}" -sTCP:LISTEN 2>/dev/null | sort -u; }

# 之前运行的本平台进程：pid 文件里的 + 任意端口上从本目录启动的
platform_pids() {
  {
    [ -f "${PID_FILE}" ] && cat "${PID_FILE}"
    pgrep -f "uvicorn ${APP} --factory --app-dir ${ROOT}" 2>/dev/null
  } | sort -u | while read -r p; do
    [ -n "${p}" ] && kill -0 "${p}" 2>/dev/null && ps -o command= -p "${p}" | grep -q "${APP}" && echo "${p}"
  done
}

training_running() { pgrep -f "offline/pipeline.py --run-dir" >/dev/null 2>&1; }

kill_wait() {
  local p
  for p in "$@"; do kill "${p}" 2>/dev/null; done
  for _ in $(seq 1 15); do
    local alive=""
    for p in "$@"; do kill -0 "${p}" 2>/dev/null && alive=1; done
    [ -z "${alive}" ] && return
    sleep 1
  done
  for p in "$@"; do kill -9 "${p}" 2>/dev/null; done
}

stop_previous() {
  local pids
  pids="$(platform_pids | tr '\n' ' ')"
  if [ -n "${pids// /}" ]; then
    if training_running; then
      warn "有模型训练正在进行，重启会让这次训练失败（需在「模型」页重新发起）"
      read -r -p "  仍要重启吗？输入 y 确认：" a
      [ "${a}" = "y" ] || { echo "  已取消，平台保持运行：${URL}"; finish 0; }
    fi
    # shellcheck disable=SC2086
    kill_wait ${pids}
    mkdir -p "${LOG_DIR}"; printf '===== %s 停止（进程 %s）=====\n' "$(date '+%F %T')" "${pids% }" >> "${LOG}"
    ok "已关闭之前运行的平台（进程 ${pids% }）"
  fi
  rm -f "${PID_FILE}"
  # 端口仍被占用：多半是从别处启动的旧实例，确认后关掉
  pids="$(port_pids | tr '\n' ' ')"
  if [ -n "${pids// /}" ]; then
    local p
    for p in ${pids}; do
      warn "端口 ${PORT} 被占用：进程 ${p}  $(ps -o command= -p "${p}" | cut -c1-100)"
    done
    if for p in ${pids}; do ps -o command= -p "${p}"; done | grep -q "${APP}"; then
      kill_wait ${pids}; ok "已关闭占用端口的旧平台进程"
    else
      read -r -p "  这不是本平台的进程，要关掉它吗？输入 y 确认（否则请换端口 FENCANG_PORT=8200）：" a
      [ "${a}" = "y" ] || die "端口 ${PORT} 被占用，未启动"
      kill_wait ${pids}; ok "已关闭占用端口的进程"
    fi
  fi
}

check_python() {
  if [ ! -x "${PY}" ]; then
    warn "没有找到 venv/，正在按 requirements.txt 创建（首次约 3 分钟）"
    local base
    base="$(command -v python3.13 || ls /opt/anaconda3/bin/python3.13 2>/dev/null || true)"
    [ -n "${base}" ] || die "需要 Python 3.13（模型按 3.13 + scikit-learn 1.9.0 训练），请先安装后重试"
    "${base}" -m venv "${ROOT}/venv" || die "创建 venv 失败"
    "${PY}" -m pip install -q -r requirements.txt || die "安装依赖失败，见上方报错"
  fi
  if ! "${PY}" -c "import fastapi, uvicorn, sqlalchemy, sklearn, pandas, multipart" 2>/dev/null; then
    warn "依赖不完整，正在补装"
    "${PY}" -m pip install -q -r requirements.txt || die "安装依赖失败，见上方报错"
  fi
  local skv
  skv="$("${PY}" -c "import sklearn; print(sklearn.__version__)")"
  [ "${skv}" = "1.9.0" ] || warn "scikit-learn 是 ${skv}，训练模型时是 1.9.0，计算结果可能有偏差"
  ok "Python 环境（$("${PY}" -c 'import platform; print(platform.python_version())')，scikit-learn ${skv}）"
}

check_files() {
  local miss=() f
  for f in models/initial/model_gb.pkl models/initial/model_feat_cols.pkl models/initial/warehouse_monthly.pkl \
           models/initial/inventory_current_snapshot.pkl data/最新起分量.xls data/品牌分类.csv \
           data/品类生产周期.csv data/地区仓对应关系.csv; do
    [ -e "${f}" ] || miss+=("${f}")
  done
  [ ${#miss[@]} -eq 0 ] || die "缺少平台必需的文件：${miss[*]}"
  ok "初始模型与业务表格"
  local n
  n="$(ls data/*销售明细*.data 2>/dev/null | wc -l | tr -d ' ')"
  if [ "${n}" -eq 0 ]; then
    warn "data/ 里没有销售明细原始数据：计算不受影响，但「模型」页无法训练"
  else
    ok "原始数据（销售明细 ${n} 个文件，训练用）"
  fi
}

check_web() {
  local need=""
  if [ ! -f web/dist/index.html ]; then
    need="还没有构建过"
  elif [ -n "$(find web/src web/index.html web/package.json -newer web/dist/index.html -print -quit 2>/dev/null)" ]; then
    need="代码有改动"
  fi
  if [ -z "${need}" ]; then ok "页面（已是最新构建）"; return; fi
  command -v npm >/dev/null || die "页面${need}，需要重新构建，但没有找到 npm（请安装 Node.js）"
  warn "页面${need}，正在构建"
  if [ ! -d web/node_modules ]; then
    (cd web && npm ci --silent) || die "安装页面依赖失败"
  fi
  (cd web && npm run build --silent >/dev/null) || die "页面构建失败，可在 web/ 下运行 npm run build 查看报错"
  ok "页面构建完成"
}

start() {
  echo "启动智能分仓平台  ${ROOT}"
  stop_previous
  check_python
  check_files
  check_web

  mkdir -p "${LOG_DIR}"
  if [ -f "${LOG}" ] && [ "$(stat -f%z "${LOG}")" -gt 52428800 ]; then mv "${LOG}" "${LOG}.1"; fi
  printf '\n===== %s 启动  %s:%s =====\n' "$(date '+%F %T')" "${HOST}" "${PORT}" >> "${LOG}"

  # nohup + 新会话：关掉终端窗口不会带走平台
  nohup "${PY}" -m uvicorn "${APP}" --factory --app-dir "${ROOT}" --host "${HOST}" --port "${PORT}" >> "${LOG}" 2>&1 < /dev/null &
  local p=$!
  disown "${p}" 2>/dev/null
  echo "${p}" > "${PID_FILE}"
  if [ "${KEEP_AWAKE:-1}" = "1" ] && command -v caffeinate >/dev/null; then
    nohup caffeinate -i -w "${p}" >/dev/null 2>&1 < /dev/null &
    disown $! 2>/dev/null
  fi

  printf '  … 等待服务就绪'
  local code=""
  for _ in $(seq 1 60); do
    if ! kill -0 "${p}" 2>/dev/null; then
      echo; rm -f "${PID_FILE}"
      echo "----- 最近日志 -----"; tail -n 30 "${LOG}"
      die "平台启动失败，完整日志：${LOG}"
    fi
    code="$(curl -s -o /dev/null -w '%{http_code}' "${URL}/" 2>/dev/null)"
    [ "${code}" = "200" ] && break
    printf '.'; sleep 1
  done
  echo
  [ "${code}" = "200" ] || die "60 秒内平台没有响应，日志：${LOG}"

  ok "已启动（进程 ${p}）：${URL}"
  [ "${HOST}" = "0.0.0.0" ] && ok "局域网访问：http://$(ipconfig getifaddr en0 2>/dev/null || echo '本机IP'):${PORT}"
  ok "管理员账号 moguolong（首次启动的随机密码见 workspace/initial_admin.txt）"
  [ "${NO_OPEN:-0}" = "1" ] || open "${URL}"

  if [ -t 1 ] && [ "${INTERACTIVE:-0}" = "1" ]; then
    echo
    echo "  下面是实时日志。关掉此窗口不影响平台运行；再次双击即重启。"
    echo "  ------------------------------------------------------------"
    tail -n 0 -f "${LOG}"
  fi
}

stop() {
  local pids
  pids="$(platform_pids | tr '\n' ' ')"
  if [ -z "${pids// /}" ]; then echo "平台没有在运行"; rm -f "${PID_FILE}"; return; fi
  if training_running; then
    warn "有模型训练正在进行，停止会让这次训练失败"
    read -r -p "  仍要停止吗？输入 y 确认：" a
    [ "${a}" = "y" ] || { echo "已取消"; return 1; }
  fi
  # shellcheck disable=SC2086
  kill_wait ${pids}
  rm -f "${PID_FILE}"
  printf '===== %s 停止 =====\n' "$(date '+%F %T')" >> "${LOG}"
  ok "已停止"
}

status() {
  local p
  p="$(platform_pids | head -1)"
  if [ -z "${p}" ]; then echo "平台没有在运行"; return 1; fi
  ok "运行中（进程 ${p}，已运行 $(ps -o etime= -p "${p}" | tr -d ' ')）：${URL}"
  training_running && ok "有模型训练正在进行"
  echo "  日志：${LOG}"
}

case "${1:-}" in
  "")      INTERACTIVE=1; start ;;     # 双击
  start)   start ;;
  stop)    stop ;;
  status)  status ;;
  *)       sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
