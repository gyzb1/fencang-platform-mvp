#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对外服务：开放接口（签名、幂等、查询）、结果推送（本机临时接收端）、MCP 服务。

  ./venv/bin/python tests/service/test_integration.py      # 含一次真实计算，约 40 秒
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pandas as pd

PROD = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROD))
sys.path.insert(0, str(Path(__file__).parent))

from service.integration import security as sec   # noqa: E402
from test_config_api import client, ok           # noqa: E402

GOLDEN = PROD / "tests" / "golden" / "inputs" / "20260917-135753-e90a4b" / "upload.csv"
RECEIVED = []


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        RECEIVED.append({"auth": self.headers.get("Authorization"),
                         "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *a):
        pass


def signed(c, method, path, app_key, secret, body=None, ts=None):
    raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
    ts = str(int(ts or time.time()))
    h = {"X-App-Key": app_key, "X-Timestamp": ts, "X-Signature": sec.sign(secret, method, path, ts, raw),
         "Content-Type": "application/json"}
    return c.request(method, path, content=raw or None, headers=h)


def test_all():
    import os
    os.environ["TEST_PUSH_TOKEN"] = "push-secret-1"
    srv = HTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = client()
    I = "/api/v1/integration"

    # 调用方：权限校验、新建返回一次性密钥
    assert c.post(f"{I}/clients", json={"kind": "api", "name": "海鼎", "scopes": []}).status_code == 422
    r = ok(c.post(f"{I}/clients", json={"kind": "api", "name": "海鼎", "scopes": ["submit", "query"]}))
    ak, secret, cid = r["credential"]["app_key"], r["credential"]["secret"], r["client"]["id"]
    assert secret not in json.dumps(ok(c.get(f"{I}/clients")))       # 密钥只在新建时返回一次

    # 外部接口：配置推送地址，密钥走环境变量
    eps = {e["key"]: e for e in ok(c.get(f"{I}/endpoints"))["items"]}
    assert set(eps) == {"result_push", "capacity"} and not eps["result_push"]["enabled"]
    url = f"http://127.0.0.1:{srv.server_port}/receive"
    base = {k: eps["result_push"][k] for k in ("name", "purpose", "method", "timeout_sec", "note")}
    assert c.put(f"{I}/endpoints/result_push", json={**base, "url": url, "enabled": True, "auth_type": "bearer", "retries": 1}).status_code == 422
    e = ok(c.put(f"{I}/endpoints/result_push", json={**base, "url": url, "enabled": True, "auth_type": "bearer",
                                                      "secret_env": "TEST_PUSH_TOKEN", "retries": 1}))
    assert e["secret"] == {"needed": True, "set": True}
    t = ok(c.post(f"{I}/endpoints/result_push/test"))
    assert t["ok"] and RECEIVED[-1]["auth"] == "Bearer push-secret-1" and RECEIVED[-1]["body"]["test"]

    # 开放接口：签名错 / 过期 / 缺字段 / 成功 / 幂等
    lines = pd.read_csv(GOLDEN, encoding="gb18030", dtype=str).fillna("").to_dict("records")
    body = {"request_id": "HD-0001", "order_lines": lines, "callback_tag": "批次A"}
    P = "/open/v1/allocation-tasks"
    assert signed(c, "POST", P, ak, "wrong", body).status_code == 401
    assert signed(c, "POST", P, ak, secret, body, ts=time.time() - 900).status_code == 401
    bad = signed(c, "POST", P, ak, secret, {"request_id": "HD-x", "order_lines": [{"订单编号": "F1"}]})
    assert bad.status_code == 400 and bad.json()["errors"][0]["line"] == 1
    r1 = signed(c, "POST", P, ak, secret, body)
    assert r1.status_code == 202, r1.text
    no = r1.json()["task_id"]
    r2 = signed(c, "POST", P, ak, secret, body)
    assert r2.status_code == 200 and r2.json()["task_id"] == no and r2.json()["duplicate"]

    for _ in range(90):
        q = signed(c, "GET", f"{P}/{no}", ak, secret).json()
        if q["status"] != "计算中":
            break
        time.sleep(1)
    assert q["status"] == "已完成", q
    for _ in range(20):                 # 推送在后台线程
        if any(x["body"].get("task_id") == no for x in RECEIVED):
            break
        time.sleep(0.5)
    pushed = next(x["body"] for x in RECEIVED if x["body"].get("task_id") == no)
    assert pushed["request_id"] == "HD-0001" and pushed["callback_tag"] == "批次A" and pushed["order_summary"] and pushed["sccp_detail"]
    full = signed(c, "GET", f"{P}/{no}?with_result=true".split("?")[0], ak, secret)   # 签名只含路径
    assert full.status_code == 200
    reqs = ok(c.get(f"{I}/requests"))["items"]
    assert reqs[0]["push_status"] == "已推送" and reqs[0]["task_no"] == no
    tasks = ok(c.get("/api/v1/tasks", params={"source": "接口"}))
    assert tasks["total"] == 1 and tasks["items"][0]["created_by"] == "海鼎"

    # 停用 / 重置后旧密钥失效
    ok(c.put(f"{I}/clients/{cid}", json={"name": "海鼎", "scopes": ["query"], "enabled": True}))
    assert signed(c, "POST", P, ak, secret, {**body, "request_id": "HD-2"}).status_code == 403
    new = ok(c.post(f"{I}/clients/{cid}/reset"))["credential"]["secret"]
    assert signed(c, "GET", f"{P}/{no}", ak, secret).status_code == 401
    assert signed(c, "GET", f"{P}/{no}", ak, new).status_code == 200

    # MCP：令牌、服务开关、工具开关
    tok = ok(c.post(f"{I}/clients", json={"kind": "mcp", "name": "业务助手", "scopes": []}))["credential"]["token"]
    H = {"Authorization": f"Bearer {tok}"}
    rpc = lambda m, p=None, i=1: c.post("/mcp", headers=H, json={"jsonrpc": "2.0", "id": i, "method": m, "params": p or {}})
    assert rpc("initialize").status_code == 503                         # 服务默认关闭
    ok(c.put(f"{I}/mcp", json={"enabled": True, "tools": ["list_tasks", "get_task", "platform_summary", "warehouse_status", "model_info"]}))
    assert c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert c.post("/mcp", headers=H, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = [x["name"] for x in rpc("tools/list").json()["result"]["tools"]]
    assert "submit_allocation" not in names and "get_task" in names
    g = rpc("tools/call", {"name": "get_task", "arguments": {"task_id": no}}).json()["result"]
    assert not g["isError"] and g["structuredContent"]["status"] == "已完成"
    s = rpc("tools/call", {"name": "submit_allocation", "arguments": {}}).json()
    assert s["error"]["code"] == -32602
    w = rpc("tools/call", {"name": "warehouse_status", "arguments": {}}).json()["result"]["structuredContent"]
    assert [x["name"] for x in w["warehouses"]][:2] == ["嘉定", "奉贤"]

    logs = ok(c.get(f"{I}/logs"))
    dirs = {x["direction"] for x in logs["items"]}
    assert dirs == {"入站", "出站", "MCP"}, dirs
    ov = ok(c.get(f"{I}/overview"))
    assert ov["api_clients"] == 1 and ov["mcp_clients"] == 1 and ov["mcp"]["enabled"]
    srv.shutdown()


if __name__ == "__main__":
    test_all()
    print("✓ 对外服务（开放接口签名 / 幂等 / 推送 / MCP）")
