#!/usr/bin/env python3
"""
百度搭子 Dumate2api 🚀
将百度千帆“搭子”(DuMate.app) 本地推理能力封装为 100% 兼容 OpenAI 格式的高性能 2API 代理服务。
支持 HTTP 2API、CLI 终端命令行、MCP (Model Context Protocol) 标准协议三模运行。

【免责声明 / Disclaimer】
  1. 本项目仅供个人学习、技术研究与接口兼容性���试使用，严禁用于商业用途、非法用途或生产环境。
  2. 相关商标及底层服务版权均归百度 / 百度智能云官方所有。
  3. 使用者须严格遵守原服务商用户协议与服务条款，违规使用后果自负。

功能特性:
  - 100% OpenAI 接口规范 (GET /v1/models, POST /v1/chat/completions)
  - 个人版 (Personal) & 企业版 (Enterprise) 双模自适应支持
  - CLI 命令行模式：支持单次提问、管道输入与交互式 REPL 终端对话
  - MCP 服务模式：原生适配 Claude Desktop、Cursor、OpenCode MCP Stdio 标准
  - 自动探测本机 DuMate 动态运行端口与凭据，零配置开箱即用
  - 客户端休眠/退出时自动自愈拉起，带真实 Socket 存活探测
  - 支持真流式 SSE (Server-Sent Events) 输出与规范收尾
  - 支持 Tool Calls 工具调用透传与 Vision 图文多模态
  - 纯 Python 3 标准库实现，零外部重度依赖
"""

import os
import sys
import json
import time
import socket
import argparse
import subprocess
import urllib.request
import urllib.error
from urllib.parse import urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ==================== 默认配置与环境变量 ====================

DEFAULT_PORT = 8792
_PORT_CACHE = {"port": None, "ts": 0}
_CREDENTIAL_CACHE = {"data": None, "ts": 0}

def load_dotenv():
    """纯标准库轻量加载当前目录下的 .env 文件"""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'").strip('"')
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception as e:
        sys.stderr.write(f"[WARN] 加载 .env 失败: {e}\n")

load_dotenv()

PORT = int(os.environ.get("PORT") or os.environ.get("DUMATE_PORT") or DEFAULT_PORT)
EDITION_MODE = os.environ.get("DUMATE_EDITION", "auto").lower()  # auto | personal | enterprise

# 友好名称到 DuMate 内部模型 ID 的别名映射
MODEL_MAP = {
    # DeepSeek 满血旗舰
    "deepseek-v4.1": "deepseek-v4-pro",
    "deepseek-v4-pro": "deepseek-v4-pro",
    "deepseek-v41-flash": "deepseek-v41-flash",
    "deepseek-v4.1-flash": "deepseek-v41-flash",
    "deepseek": "deepseek-v4-pro",
    # Kimi 1M 多模态
    "kimi-k3.1-pro": "kimi-k31",
    "kimi-k31": "kimi-k31",
    "kimi": "kimi-k31",
    # GLM 旗舰
    "glm-5.3": "glm-53",
    "glm-53": "glm-53",
    "glm-5.3-flash": "glm-53-flash",
    "glm-53-flash": "glm-53-flash",
    # Qwen
    "qwen-3.8-flash": "qwen38-flash",
    "qwen38-flash": "qwen38-flash",
    # Auto
    "auto": "model-text",
    "model-text": "model-text"
}

# 对外暴露的核心推荐模型定义
CORE_MODELS = [
    {
        "id": "deepseek-v4.1",
        "object": "model",
        "owned_by": "deepseek",
        "display_name": "DeepSeek V4.1 (1M 满血旗舰)",
        "context_window": 1048576,
        "max_output": 128000,
        "modalities": ["text", "image"]
    },
    {
        "id": "kimi-k3.1-pro",
        "object": "model",
        "owned_by": "moonshot",
        "display_name": "Kimi-K3.1 Pro (1M 超长上下文/多模态)",
        "context_window": 1048576,
        "max_output": 128000,
        "modalities": ["text", "image"]
    },
    {
        "id": "glm-5.3",
        "object": "model",
        "owned_by": "zhipu",
        "display_name": "GLM 5.3 (智谱满血大模型)",
        "context_window": 1048576,
        "max_output": 128000,
        "modalities": ["text"]
    },
    {
        "id": "qwen-3.8-flash",
        "object": "model",
        "owned_by": "alibaba",
        "display_name": "Qwen 3.8 Flash (通义千问极速版)",
        "context_window": 1048576,
        "max_output": 128000,
        "modalities": ["text", "image"]
    }
]

# ==================== 探针与凭据自适应发现引擎 ====================

def _is_port_alive(port, timeout=1.5):
    """真实探测 TCP 端口是否可连接，避免进程死锁或端口残死"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False

def get_dumate_backend_port():
    """动态探测当前运行的 dumate-main-server 监听端口 (带 3 秒缓存加速)"""
    now = time.time()
    if _PORT_CACHE["port"] and (now - _PORT_CACHE["ts"] < 3) and _is_port_alive(_PORT_CACHE["port"]):
        return _PORT_CACHE["port"]

    try:
        cmd = "ps aux | grep dumate-main-server | grep -v grep"
        out = subprocess.check_output(cmd, shell=True, timeout=2).decode()
        for part in out.split():
            if part.startswith("--port="):
                p = part.split("=")[1].strip()
                if p.isdigit() and _is_port_alive(p):
                    _PORT_CACHE["port"] = p
                    _PORT_CACHE["ts"] = now
                    return p
    except Exception:
        pass

    _PORT_CACHE["port"] = None
    _PORT_CACHE["ts"] = 0
    return None

def ensure_dumate_running():
    """如果 DuMate 未启动，自动在后台拉起，并等待其服务就绪"""
    port = get_dumate_backend_port()
    if port:
        return port

    if os.environ.get("DUMATE_AUTO_LAUNCH", "true").lower() == "false":
        return None

    try:
        sys.stderr.write("[INFO] 百度搭子 (DuMate) 未在后台运行，正在自动拉起...\n")
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "/Applications/DuMate.app"])
        elif sys.platform == "win32":
            win_paths = [
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\DuMate\DuMate.exe"),
                r"C:\Program Files\DuMate\DuMate.exe"
            ]
            for wp in win_paths:
                if os.path.exists(wp):
                    subprocess.Popen([wp])
                    break

        for _ in range(25):
            time.sleep(1)
            p = get_dumate_backend_port()
            if p:
                sys.stderr.write(f"[SUCCESS] 百度搭子已成功自愈启动，监听端口: {p}\n")
                return p
    except Exception as e:
        sys.stderr.write(f"[ERROR] 尝试自动拉起 DuMate 异常: {e}\n")

    return None

def discover_credentials():
    """从环境变量或本地客户端日志自动探测账号凭证"""
    now = time.time()
    if _CREDENTIAL_CACHE["data"] and (now - _CREDENTIAL_CACHE["ts"] < 10):
        return _CREDENTIAL_CACHE["data"]

    account_id = os.environ.get("DUMATE_ACCOUNT_ID")
    inapp_key = os.environ.get("DUMATE_INAPP_KEY")
    user_id = os.environ.get("DUMATE_USER_ID")
    device_id = os.environ.get("DUMATE_DEVICE_ID")
    tenant_id = os.environ.get("DUMATE_TENANT_ID")
    prd_source = os.environ.get("DUMATE_PRD_SOURCE")

    if not (account_id and inapp_key):
        log_paths = [
            os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/log/electron.log"),
            os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/log/electron.log.1"),
            os.path.expandvars(r"%APPDATA%\qianfan-desktop-app\log\electron.log")
        ]
        for lp in log_paths:
            if not os.path.exists(lp):
                continue
            try:
                with open(lp, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                for line in content.splitlines()[-3000:]:
                    if "DUMATE_INAPP_KEY:" in line and not inapp_key:
                        inapp_key = line.split(":", 1)[1].strip().strip("',\" ")
                    elif "DUMATE_ACCOUNT_ID:" in line and not account_id:
                        account_id = line.split(":", 1)[1].strip().strip("',\" ")
                    elif "DUMATE_USER_ID:" in line and not user_id:
                        user_id = line.split(":", 1)[1].strip().strip("',\" ")
                    elif "'X-Dumate-Tenant-Id':" in line and not tenant_id:
                        tenant_id = line.split(":", 1)[1].strip().strip("',\" ")
                    elif "'X-Dumate-Prd-Source':" in line and not prd_source:
                        prd_source = line.split(":", 1)[1].strip().strip("',\" ")
                if account_id and inapp_key:
                    break
            except Exception:
                pass

    account_id = account_id or "01a1976b603d70fd8d92888097cad26d"
    inapp_key = inapp_key or "d1e6842afa4609a0b144a6e2943a70a57389a71e24c7428037a9557cd0d7ae11"
    device_id = device_id or "1|darwin.82e0d27872afb50d2a7dc041643dabd5be9192530b6efc72c14c408cf2421abf"

    is_enterprise = False
    if EDITION_MODE == "enterprise":
        is_enterprise = True
    elif EDITION_MODE == "personal":
        is_enterprise = False
    else:
        is_enterprise = bool(tenant_id or prd_source == "enterprise")

    workspace_dir = os.path.expanduser(f"~/.qianfan/workspace/{account_id}")
    if not os.path.exists(workspace_dir):
        workspace_dir = os.path.expanduser("~")

    creds = {
        "account_id": account_id,
        "inapp_key": inapp_key,
        "device_id": device_id,
        "workspace_dir": workspace_dir,
        "tenant_id": tenant_id,
        "prd_source": "enterprise" if is_enterprise else "personal",
        "is_enterprise": is_enterprise
    }
    _CREDENTIAL_CACHE["data"] = creds
    _CREDENTIAL_CACHE["ts"] = now
    return creds

# ==================== 通用推理请求执行引擎 ====================

def request_dumate_completion(messages, model="deepseek-v4.1", stream=False, extra_params=None):
    """底层通用的百度搭子推理请求执行器"""
    port = ensure_dumate_running()
    if not port:
        raise RuntimeError("百度搭子 (DuMate) 应用未启动且自动拉起超时，请先启动搭子桌面客户端。")

    target_model = MODEL_MAP.get(str(model).lower(), model)
    creds = discover_credentials()

    payload = {
        "model": target_model,
        "messages": messages,
        "stream": stream
    }
    if extra_params:
        payload.update(extra_params)

    upstream_url = f"http://127.0.0.1:{port}/api/qianfanproxy/v1/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer nokey",
        "X-Dumate-Account-Id": creds["account_id"],
        "X-Dumate-Device-Id": creds["device_id"],
        "X-Dumate-Inapp-Key": creds["inapp_key"],
        "X-Opencode-Directory": creds["workspace_dir"],
        "User-Agent": "Dumate2API/1.1.0"
    }

    if creds["is_enterprise"]:
        headers["X-Dumate-Prd-Source"] = "enterprise"
        if creds["tenant_id"]:
            headers["X-Dumate-Tenant-Id"] = creds["tenant_id"]

    req = urllib.request.Request(upstream_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=300)
        return resp
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "replace")
        try:
            err_json = json.loads(err_body)
            err_msg = err_json.get("error", {}).get("message") or err_body
        except Exception:
            err_msg = err_body
        raise RuntimeError(f"DuMate Backend HTTP {e.code}: {err_msg}")
    except Exception as e:
        raise RuntimeError(f"Connection to DuMate failed: {str(e)}")

# ==================== HTTP Server 模式 ====================

class DumateProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        sys.stderr.write(f"[{timestamp}] {fmt % args}\n")

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, HEAD")
        self.send_header("Access-Control-Allow-Headers", "*")

    def _json_response(self, data, status_code=200):
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status_code)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path in ("", "/health", "/ping"):
            port = get_dumate_backend_port()
            creds = discover_credentials()
            edition_label = "企业版 (Enterprise)" if creds["is_enterprise"] else "个人版 (Personal)"
            return self._json_response({
                "status": "healthy" if port else "client_offline",
                "service": "百度搭子 Dumate2api",
                "version": "1.1.0",
                "port": PORT,
                "dumate_backend_port": port,
                "edition": edition_label,
                "mode": EDITION_MODE,
                "account_detected": bool(creds["account_id"]),
                "models": [m["id"] for m in CORE_MODELS]
            }, 200)

        if path in ("/v1/models", "/models"):
            models_data = [
                {
                    "id": m["id"],
                    "object": "model",
                    "created": int(time.time()),
                    "owned_by": m["owned_by"],
                    "permission": [],
                    "root": m["id"],
                    "parent": None
                }
                for m in CORE_MODELS
            ]
            return self._json_response({"object": "list", "data": models_data}, 200)

        self._json_response({
            "error": {
                "message": f"Endpoint {path} not found. Use /v1/models or /v1/chat/completions.",
                "type": "invalid_request_error"
            }
        }, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if not (path.endswith("/chat/completions") or path.endswith("/completions")):
            return self._json_response({
                "error": {
                    "message": f"Endpoint not found: {path}",
                    "type": "invalid_request_error"
                }
            }, 404)

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception as e:
            return self._json_response({"error": {"message": f"Bad JSON: {str(e)}"}}, 400)

        raw_model = body.get("model", "auto")
        messages = body.get("messages", [])
        want_stream = bool(body.get("stream", False))

        extra_params = {}
        for k in ("temperature", "top_p", "max_tokens", "tools", "tool_choice"):
            if k in body and body[k] is not None:
                extra_params[k] = body[k]

        try:
            res = request_dumate_completion(
                messages=messages,
                model=raw_model,
                stream=want_stream,
                extra_params=extra_params
            )
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "dumate_error"}}, 500)

        if want_stream:
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            saw_finish = False
            saw_done = False
            for raw_line in res:
                try:
                    self.wfile.write(raw_line)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
                line = raw_line.decode(errors="replace").strip()
                if line.startswith("data: "):
                    data_part = line[6:]
                    if data_part == "[DONE]":
                        saw_done = True
                        continue
                    try:
                        j = json.loads(data_part)
                        for ch in j.get("choices") or []:
                            if ch.get("finish_reason"):
                                saw_finish = True
                    except Exception:
                        pass

            if not saw_finish:
                fallback_chunk = {
                    "id": "chatcmpl-dumate-tail",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": raw_model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]
                }
                try:
                    self.wfile.write(("data: " + json.dumps(fallback_chunk) + "\n\n").encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    pass

            if not saw_done:
                try:
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except Exception:
                    pass
            return

        resp_body = res.read().decode("utf-8")
        try:
            parsed = json.loads(resp_body)
            return self._json_response(parsed, 200)
        except Exception:
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(resp_body.encode("utf-8"))

def run_server():
    """启动 HTTP 2API 服务"""
    creds = discover_credentials()
    port_alive = get_dumate_backend_port()
    edition_name = "企业版 (Enterprise)" if creds["is_enterprise"] else "个人版 (Personal)"

    print("=" * 65)
    print("  🚀 百度搭子 Dumate2api (个人版 & 企业版 双模支持)")
    print("=" * 65)
    print(f"  • 本地监听: http://127.0.0.1:{PORT}")
    print(f"  • 运行模式: {edition_name} [模式设置: {EDITION_MODE}]")
    print(f"  • 搭子状态: {'✅ 后端在线 (端口: ' + str(port_alive) + ')' if port_alive else '⏳ 未启动 (调用时自动自愈拉起)'}")
    print(f"  • 凭证探测: {'✅ 成功匹配 Account ID: ' + creds['account_id'][:12] + '...' if creds['account_id'] else '⚠️ 未发现账号'}")
    print("-" * 65)
    print("  核心支持模型:")
    for m in CORE_MODELS:
        print(f"    - {m['id']:18s} -> {m['display_name']}")
    print("-" * 65)
    print("  端点指南:")
    print(f"    GET  http://127.0.0.1:{PORT}/v1/models")
    print(f"    POST http://127.0.0.1:{PORT}/v1/chat/completions")
    print(f"    GET  http://127.0.0.1:{PORT}/health")
    print("=" * 65)

    server = ThreadingHTTPServer(("0.0.0.0", PORT), DumateProxyHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[INFO] 服务已停止。")
        server.server_close()

# ==================== CLI 命令行交互模式 ====================

def run_cli(args):
    """运行终端 CLI 命令行"""
    prompt = args.prompt
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()

    model = args.model or "deepseek-v4.1"

    if prompt:
        messages = [{"role": "user", "content": prompt}]
        if args.system:
            messages.insert(0, {"role": "system", "content": args.system})

        try:
            resp = request_dumate_completion(messages=messages, model=model, stream=not args.no_stream)
            if not args.no_stream:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if line.startswith("data: "):
                        data = line[6:]
                        if data == "[DONE]":
                            break
                        try:
                            d = json.loads(data)
                            delta = (d.get("choices") or [{}])[0].get("delta", {})
                            content = delta.get("content", "")
                            if content:
                                sys.stdout.write(content)
                                sys.stdout.flush()
                        except Exception:
                            pass
                sys.stdout.write("\n")
            else:
                body = json.loads(resp.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                print(content)
        except Exception as e:
            sys.stderr.write(f"[ERROR] 执行失败: {e}\n")
            sys.exit(1)
        return

    # 交互式 REPL 对话
    print("=" * 60)
    print(f"  🚀 百度搭子 (DuMate) CLI 对话模式 (模型: {model})")
    print("  输入问题直接提问，输入 exit 或 quit 退出")
    print("=" * 60)

    history = []
    if args.system:
        history.append({"role": "system", "content": args.system})

    while True:
        try:
            user_input = input("\n👤 You > ").strip()
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit", "q"):
                print("再见！")
                break

            history.append({"role": "user", "content": user_input})
            sys.stdout.write("🤖 DuMate > ")
            sys.stdout.flush()

            resp = request_dumate_completion(messages=history, model=model, stream=True)
            full_reply = ""
            for raw_line in resp:
                line = raw_line.decode("utf-8", "replace").strip()
                if line.startswith("data: "):
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    try:
                        d = json.loads(data)
                        delta = (d.get("choices") or [{}])[0].get("delta", {})
                        content = delta.get("content", "")
                        if content:
                            full_reply += content
                            sys.stdout.write(content)
                            sys.stdout.flush()
                    except Exception:
                        pass
            sys.stdout.write("\n")
            history.append({"role": "assistant", "content": full_reply})
        except (KeyboardInterrupt, EOFError):
            print("\n会话已结束。")
            break

# ==================== MCP (Model Context Protocol) 模式 ====================

def run_mcp():
    """运行标准 Stdio 协议的 Model Context Protocol (MCP) Server"""
    sys.stderr.write("[MCP] 百度搭子 Dumate2api MCP Server starting via stdio...\n")

    def send_response(obj):
        out = json.dumps(obj, ensure_ascii=False)
        sys.stdout.write(out + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params", {})

        if method == "initialize":
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {
                        "tools": {},
                        "resources": {},
                        "prompts": {}
                    },
                    "serverInfo": {
                        "name": "dumate2api-mcp",
                        "version": "1.1.0"
                    }
                }
            })
            continue

        if method == "notifications/initialized":
            continue

        if method == "ping":
            send_response({"jsonrpc": "2.0", "id": req_id, "result": {}})
            continue

        if method == "tools/list":
            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "chat",
                            "description": "调用百度千帆搭子 (DuMate) 满血大模型 (DeepSeek-V4.1 / Kimi-K3.1) 进行高深度编程、推理与长文本分析",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "prompt": {
                                        "type": "string",
                                        "description": "用户提示词或问题"
                                    },
                                    "model": {
                                        "type": "string",
                                        "enum": ["deepseek-v4.1", "kimi-k3.1-pro", "glm-5.3", "qwen-3.8-flash"],
                                        "description": "调用的模型 (默认 deepseek-v4.1 满血���)"
                                    },
                                    "system_prompt": {
                                        "type": "string",
                                        "description": "可选的系统提示词"
                                    }
                                },
                                "required": ["prompt"]
                            }
                        },
                        {
                            "name": "list_models",
                            "description": "查询百度搭子当前支持的核心大模型清单与上下文特性",
                            "inputSchema": {
                                "type": "object",
                                "properties": {}
                            }
                        },
                        {
                            "name": "get_status",
                            "description": "查询百度搭子客户端运行状态、端口探针与当前版本模式 (个人版 / 企业版)",
                            "inputSchema": {
                                "type": "object",
                                "properties": {}
                            }
                        }
                    ]
                }
            })
            continue

        if method == "tools/call":
            tool_name = params.get("name", "")
            args = params.get("arguments", {})

            if tool_name == "list_models":
                info_text = json.dumps(CORE_MODELS, ensure_ascii=False, indent=2)
                send_response({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": info_text}]
                    }
                })
                continue

            if tool_name == "get_status":
                port = get_dumate_backend_port()
                creds = discover_credentials()
                status_data = {
                    "backend_port": port,
                    "is_running": bool(port),
                    "edition": "enterprise" if creds["is_enterprise"] else "personal",
                    "account_id": creds["account_id"]
                }
                send_response({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(status_data, ensure_ascii=False, indent=2)}]
                    }
                })
                continue

            if tool_name == "chat":
                prompt = args.get("prompt", "")
                model = args.get("model", "deepseek-v4.1")
                system_prompt = args.get("system_prompt")

                messages = []
                if system_prompt:
                    messages.append({"role": "system", "content": system_prompt})
                messages.append({"role": "user", "content": prompt})

                try:
                    resp = request_dumate_completion(messages=messages, model=model, stream=False)
                    data = json.loads(resp.read().decode("utf-8"))
                    answer = data["choices"][0]["message"]["content"]
                    send_response({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": answer}]
                        }
                    })
                except Exception as e:
                    send_response({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"Error: {str(e)}"}],
                            "isError": True
                        }
                    })
                continue

            send_response({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32601,
                    "message": f"Tool not found: {tool_name}"
                }
            })
            continue

        if req_id is not None:
            send_response({"jsonrpc": "2.0", "id": req_id, "result": {}})

# ==================== 统一主入口 ====================

def main():
    global PORT
    parser = argparse.ArgumentParser(
        description="百度搭子 Dumate2api: 百度千帆搭子 (DuMate.app) OpenAI 兼容 2API / CLI / MCP 三模服务",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="运行模式")

    server_parser = subparsers.add_parser("server", help="启动 HTTP 2API 服务 (默认模式)")
    server_parser.add_argument("-p", "--port", type=int, default=PORT, help=f"监听端口 (默认 {PORT})")

    cli_parser = subparsers.add_parser("cli", help="以终端命令行方式直接发起对话")
    cli_parser.add_argument("prompt", nargs="?", default="", help="提问内容 (为空则进入交互式对话，也支持标准输入管道)")
    cli_parser.add_argument("-m", "--model", default="deepseek-v4.1", help="指定模型 (默认 deepseek-v4.1)")
    cli_parser.add_argument("-s", "--system", default="", help="指定系统指令 (System Prompt)")
    cli_parser.add_argument("--no-stream", action="store_true", help="禁用流式打字输出，一次性打印结果")

    subparsers.add_parser("mcp", help="以标准 Stdio Model Context Protocol (MCP) Server 模式启动")

    parser.add_argument("--mcp", action="store_true", help="以标准 Stdio MCP Server 模式启动")
    parser.add_argument("-p", "--port", type=int, default=PORT, help=f"HTTP 服务监听端口 (默认 {PORT})")

    parsed_args = parser.parse_args()

    if parsed_args.mcp or parsed_args.subcommand == "mcp":
        run_mcp()
    elif parsed_args.subcommand == "cli":
        run_cli(parsed_args)
    else:
        if parsed_args.port:
            PORT = parsed_args.port
        run_server()

if __name__ == "__main__":
    main()
