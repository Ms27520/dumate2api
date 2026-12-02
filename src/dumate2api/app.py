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
  - OpenAI 接口规范 (GET /v1/models, POST /v1/chat/completions)
  - 个人版 (Personal) & 企业版 (Enterprise) 双模自适应支持
  - 模型能力元数据：modalities（text/image/video）、multimodal、上下文/输出上限
  - 工具端点：图像生成/改图、TTS、文生视频（搭子 gateway tools）
  - 按模型钳制 max_tokens，并从上游 400 错误体自学习上限
  - CLI 命令行模式：支持单次提问、管道输入与交互式 REPL 终端对话
  - MCP 服务模式：原生适配 Claude Desktop、Cursor、OpenCode MCP Stdio 标准
  - 自动探测本机 DuMate 动态运行端口与凭据，零配置开箱即用
  - 客户端休眠/退出时自动自愈拉起，带真实 Socket 存活探测
  - 支持真流式 SSE (Server-Sent Events) 输出与规范收尾
  - 支持 Tool Calls 工具调用透传与 Vision 图文多模态
  - uv 管理（pyproject.toml / uv.lock），企业版 cookie 解密依赖 cryptography
"""

import os
import re
import base64
import sys
import json
import glob
import time
import socket
import signal
import argparse
import subprocess
import uuid
from decimal import Decimal, InvalidOperation
import urllib.request
import urllib.error
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler

from . import caps, media, net, responses

VERSION = "1.5.0"

import logging
logger = logging.getLogger("dumate2api")

try:
    # 可选依赖：企业版「实时余额」要解密客户端 auth.json 的 cookie。
    # 未安装时退回客户端缓存，功能不中断。
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except Exception:  # pragma: no cover - 取决于部署环境
    AESGCM = None

# ==================== 默认配置与环境变量 ====================

DEFAULT_PORT = 8792
HOST = os.environ.get("DUMATE_HOST") or "127.0.0.1"
LOG_LEVEL = (os.environ.get("DUMATE_LOG_LEVEL") or "INFO").upper()
LOG_FILE = os.environ.get("DUMATE_LOG_FILE") or ""
LOG_ENCODING = os.environ.get("DUMATE_LOG_ENCODING") or "utf-8"
RUN_DIR = os.environ.get("DUMATE_RUN_DIR") or os.path.join(os.getcwd(), "data", "run")
LOG_DIR = os.environ.get("DUMATE_LOG_DIR") or os.path.join(os.getcwd(), "data", "logs")
_STATE_FILE = os.path.join(RUN_DIR, "dumate2api.json")
_RUNTIME_FILE = os.path.join(RUN_DIR, "dumate2api.runtime.json")

def _ensure_utf8_streams():
    """在日志/管道重定向时把 stdout/stderr 切到 UTF-8。

    Windows 控制台默认 GBK；后台运行把 stderr 重定向到文件后，Python 仍按
    本地 locale 编码写日志，结果就是 GBK 日志。终端（isatty）保持原编码，
    避免中文在控制台乱码；管道/文件、以及显式 DUMATE_LOG_ENCODING 时强制
    UTF-8。MCP 的 stdout 是管道，也必须走 UTF-8。
    """
    forced = bool(os.environ.get("DUMATE_LOG_ENCODING"))
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            encoding = (getattr(stream, "encoding", "") or "").lower().replace("_", "-")
            if encoding in ("utf-8", "utf8"):
                continue
            if not forced and stream.isatty():
                continue
            stream.reconfigure(encoding=LOG_ENCODING, errors="backslashreplace")
        except Exception:
            pass

def configure_logging():
    """统一日志：时间戳 + 级别 + 名称；后台运行的输出由 start 重定向到日志文件。

    重复调用是安全的（只补缺失的 handler，不重复添加）。
    """
    _ensure_utf8_streams()
    root = logging.getLogger()
    level = getattr(logging, LOG_LEVEL, logging.INFO)
    root.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    if not any(type(h) is logging.StreamHandler for h in root.handlers):
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(formatter)
        root.addHandler(stream)
    if LOG_FILE and not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        try:
            os.makedirs(os.path.dirname(LOG_FILE) or ".", exist_ok=True)
            file_handler = RotatingFileHandler(
                LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5, encoding=LOG_ENCODING
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except Exception as exc:
            root.warning("日志文件不可用，仅写 stderr: %s", exc)

_PORT_CACHE = {"port": None, "ts": 0}
_CREDENTIAL_CACHE = {"data": None, "ts": 0}

def load_dotenv():
    """轻量加载 .env：优先 $DUMATE_ENV_FILE，其次当前目录，最后项目根。"""
    candidates = [os.environ.get("DUMATE_ENV_FILE")]
    candidates.append(os.path.join(os.getcwd(), ".env"))
    candidates.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".env")))
    for env_path in (path for path in candidates if path):
        if not os.path.exists(env_path):
            continue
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
            return
        except Exception as e:
            logger.warning("加载 .env 失败: %s", e)

load_dotenv()

# .env 加载后重新读取（模块顶部早于 load_dotenv 的默认值在这里被覆盖）
HOST = os.environ.get("DUMATE_HOST") or HOST
LOG_LEVEL = (os.environ.get("DUMATE_LOG_LEVEL") or LOG_LEVEL).upper()
LOG_FILE = os.environ.get("DUMATE_LOG_FILE") or LOG_FILE
RUN_DIR = os.environ.get("DUMATE_RUN_DIR") or RUN_DIR
LOG_DIR = os.environ.get("DUMATE_LOG_DIR") or LOG_DIR
LOG_ENCODING = os.environ.get("DUMATE_LOG_ENCODING") or LOG_ENCODING
_STATE_FILE = os.path.join(RUN_DIR, "dumate2api.json")
_RUNTIME_FILE = os.path.join(RUN_DIR, "dumate2api.runtime.json")

PORT = int(os.environ.get("PORT") or os.environ.get("DUMATE_PORT") or DEFAULT_PORT)
EDITION_MODE = os.environ.get("DUMATE_EDITION", "auto").lower()  # auto | personal | enterprise

# 默认模型（必须是上游真实模型 ID，可通过环境变量覆盖）
DEFAULT_MODEL = os.environ.get("DUMATE_DEFAULT_MODEL") or "deepseek-v4-pro"
# /v1/models 结果缓存秒数（上游模型目录变化不频繁）
MODELS_TTL = int(os.environ.get("DUMATE_MODELS_TTL") or 30)

SERVICE_STARTED_AT = int(time.time())
_MODELS_CACHE = {"data": None, "ts": 0.0}

# DuMate 上游模型 ID -> models.dev 规范模型 ID（保留 4.1 / 5.3 这类版本号中的点）
_DEFAULT_MODEL_ID_MAP = {
    "glm-54": "glm-5.4",
    "qwen4-max": "qwen4-max",
    "kimi-k31": "kimi-k3.1-pro",
    "glm-53": "glm-5.3",
    "glm-53-flash": "glm-5.3-flash",
    "deepseek-v4-pro": "deepseek-v4-pro",
    "deepseek-v41-flash": "deepseek-v4.1-flash",
    "qwen38-flash": "qwen3.8-flash",
    "ernie-v55-flash-preview": "ernie-v5.5-flash-preview",
}

def _load_model_id_map():
    """默认映射 + 可选的 DUMATE_MODEL_ID_MAP JSON 覆盖（用于 upstream_id -> models.dev id）"""
    mapping = dict(_DEFAULT_MODEL_ID_MAP)
    raw = os.environ.get("DUMATE_MODEL_ID_MAP")
    if raw:
        try:
            override = json.loads(raw)
            if isinstance(override, dict):
                mapping.update({
                    str(k).strip(): str(v).strip()
                    for k, v in override.items()
                    if str(k).strip() and str(v).strip()
                })
        except Exception as e:
            logger.warning("DUMATE_MODEL_ID_MAP 解析失败: %s", e)
    return mapping

UPSTREAM_TO_CANONICAL = _load_model_id_map()
CANONICAL_TO_UPSTREAM = {v: k for k, v in UPSTREAM_TO_CANONICAL.items()}
# 动态映射的 canonical -> 原始上游 ID；清单刷新时填充，聊天请求据此反解
_DYNAMIC_REVERSE = {}

# 两个相邻数字；右侧必须是分隔符或结尾，避免把 `30b`、`0731` 当版本号
_DYNAMIC_PAIR_RE = re.compile(r"(?<![0-9])(\d)(\d)(?![0-9])")

def _dynamic_modelsdev_id(model_id):
    """把上游压掉的版本点补回来：glm-53 -> glm-5.3、deepseek-v41-flash -> v4.1。

    规则：两个相邻数字，右侧是 `-` 或结尾；左侧是 `v`/`-`，或左侧是字母且
    右侧是 `-`（qwen38-flash）。参数量（qwen3-30b）、日期（...-2024-11）
    不匹配；已经带点的 ID 原样返回。
    """
    if not model_id or re.search(r"\d\.\d", model_id):
        return model_id

    def repl(match):
        start, end = match.start(), match.end()
        left = model_id[start - 1] if start else ""
        right = model_id[end] if end < len(model_id) else ""
        if right not in ("-", ""):
            return match.group(0)
        if left not in ("-", "v", "V") and not left.isalpha():
            return match.group(0)
        # 排除日期尾段：2024-11 的左侧 `-` 前还是数字；08-2024 的右侧是 4 位年份
        if left == "-" and start >= 2 and model_id[start - 2].isdigit():
            return match.group(0)
        if right == "-" and model_id[end + 1:end + 5].isdigit():
            return match.group(0)
        return f"{match.group(1)}.{match.group(2)}"

    return _DYNAMIC_PAIR_RE.sub(repl, model_id)

def _canonical_model_id(upstream_id):
    """对外暴露 models.dev 规范 ID，聊天请求时再反解回 DuMate 上游 ID"""
    mapped = UPSTREAM_TO_CANONICAL.get(upstream_id)
    canonical = mapped or _dynamic_modelsdev_id(upstream_id)
    if canonical != upstream_id and canonical not in CANONICAL_TO_UPSTREAM:
        _DYNAMIC_REVERSE.setdefault(canonical, upstream_id)
    return canonical

def _upstream_model_id(model_id):
    return CANONICAL_TO_UPSTREAM.get(model_id) or _DYNAMIC_REVERSE.get(model_id) or model_id

# 本机 DuMate 请求必须绕过 HTTP(S)_PROXY，否则会被系统代理劫持
_LOCAL_OPENER = net.direct()

# 离线兜底：仅当无法连接 DuMate 后端时使用，正常情况一律实时读取上游目录
_FALLBACK_MODEL_SPECS = [
    # (models.dev ID, displayName, contextTokens, outputTokens, supportsImage)
    ("glm-5.4", "GLM-5.4", 1000000, 128000, True),
    ("qwen4-max", "Qwen-4 Max", 983000, 128000, True),
    ("kimi-k3.1-pro", "Kimi-K3.1 Pro", 1048576, 1048576, True),
    ("glm-5.3", "GLM-5.3", 1000000, 128000, False),
    ("glm-5.3-flash", "GLM-5.3 Flash", 1000000, 128000, True),
    ("deepseek-v4-pro", "DeepSeek-V4 Pro", 1000000, 384000, False),
    ("deepseek-v4.1-flash", "DeepSeek-V4.1 Flash", 1000000, 384000, True),
    ("qwen3.8-flash", "Qwen-3.8 Flash", 983000, 128000, True),
]

# ==================== 探针与凭据自适应发现引擎 ====================

def _is_port_alive(port, timeout=1.5):
    """真实探测 TCP 端口是否可连接，避免进程死锁或端口残死"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False

def _app_log_files():
    """返回本机 DuMate 客户端日志候选路径 (Windows / macOS / WSL 下访问 Windows 盘)"""
    candidates = [
        os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/log/desktop-main/Main.log"),
        os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/log/electron.log"),
        os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/log/electron.log.1"),
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        base = os.path.join(appdata, "qianfan-desktop-app", "log")
        candidates.append(os.path.join(base, "desktop-main", "Main.log"))
        candidates.append(os.path.join(base, "electron.log"))
    if os.path.isdir("/mnt/c/Users"):
        for log_dir in glob.glob("/mnt/c/Users/*/AppData/Roaming/qianfan-desktop-app/log"):
            candidates.append(os.path.join(log_dir, "desktop-main", "Main.log"))
            candidates.append(os.path.join(log_dir, "electron.log"))

    seen, out = set(), []
    for p in candidates:
        rp = os.path.normpath(p)
        if rp not in seen and os.path.isfile(rp):
            seen.add(rp)
            out.append(rp)
    return out

def _app_data_dir():
    """DuMate 桌面客户端 auth.json 所在目录（Windows / macOS / WSL 访问 Windows 盘）"""
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(os.path.join(appdata, "qianfan-desktop-app"))
    candidates.append(os.path.expanduser("~/Library/Application Support/qianfan-desktop-app"))
    if os.path.isdir("/mnt/c/Users"):
        candidates.extend(glob.glob("/mnt/c/Users/*/AppData/Roaming/qianfan-desktop-app"))
    for d in candidates:
        if os.path.isfile(os.path.join(d, "auth.json")):
            return d
    return None

def _read_desktop_auth():
    """读 auth.json 的账号身份（不解密 cookie）。

    日志里的 DUMATE_ACCOUNT_ID 是 bceAccountId，而 X-Dumate-Account-Id 是
    userId；企业版 /users/{uid}/info 必须用 userId。两者混用会让缓存查询
    落空，进而用「个人版已用」去减「企业版总量」，算出 24952.95 这种假余额。
    auth.json 是唯一同时给出两个 ID 的地方，所以优先用它。
    """
    d = _app_data_dir()
    if not d:
        return None
    try:
        with open(os.path.join(d, "auth.json"), "r", encoding="utf-8") as f:
            auth = json.load(f)
    except Exception:
        return None
    profiles = auth.get("accountProfiles") or []
    active = next(
        (p for p in profiles if p and p.get("profileId") == auth.get("activeProfileId")),
        None,
    )
    if not active and profiles:
        active = max(profiles, key=lambda p: p.get("lastLogin") or 0)
    active = active or {}
    login_type = str(active.get("loginType") or "")
    provider = str(auth.get("activeProviderType") or "")
    return {
        "user_id": str(active.get("bceUserId") or ""),
        "bce_account_id": str(active.get("bceAccountId") or ""),
        "display_name": str(active.get("displayName") or ""),
        "tenant_name": str(active.get("tenantName") or ""),
        "enterprise_base_url": str(
            auth.get("enterpriseApiBaseUrl") or active.get("enterpriseApiBaseUrl") or ""
        ),
        "is_enterprise": login_type == "enterprise" or provider == "enterprise",
    }

LIVE_TIMEOUT = float(os.environ.get("DUMATE_LIVE_TIMEOUT") or 3)
LIVE_BACKOFF = float(os.environ.get("DUMATE_LIVE_BACKOFF") or 60)
LIVE_TTL = float(os.environ.get("DUMATE_LIVE_TTL") or 5)
_LIVE_INFO = {"data": None, "ts": 0.0, "fail_at": 0.0, "key": "", "error": ""}
_LIVE_WARNED = {}

def _warn_once(key, message):
    if key in _LIVE_WARNED:
        return
    _LIVE_WARNED[key] = True
    logger.warning("%s", message.rstrip())

def _desktop_cookie_string():
    """解密 auth.json 的 cookies，拼成 Cookie 头。

    排布（与 Node 版 auth-import 实测一致）：[12B iv][16B authTag][ciphertext]，
    AES-256-GCM，密钥是同目录的 32B `.cookie-key`。tag 在前，而 Python 的
    AESGCM 需要 ciphertext||tag，所以要重排。
    """
    if AESGCM is None:
        return None
    d = _app_data_dir()
    if not d:
        return None
    try:
        with open(os.path.join(d, "auth.json"), "r", encoding="utf-8") as f:
            auth = json.load(f)
        with open(os.path.join(d, ".cookie-key"), "rb") as f:
            key = f.read()
        raw = base64.b64decode(auth.get("cookies") or "")
        if len(key) != 32 or len(raw) < 12 + 16 + 1:
            return None
        plain = AESGCM(key).decrypt(raw[:12], raw[28:] + raw[12:28], None)
        cookies = json.loads(plain.decode("utf-8"))
    except Exception:
        return None
    parts = []
    for c in cookies or []:
        if isinstance(c, dict) and c.get("name") and c.get("value") is not None:
            parts.append(f"{c['name']}={c['value']}")
    return "; ".join(parts) or None

def _live_info_headers(cookie, base):
    return {
        "Cookie": cookie,
        "Accept": "application/json",
        "X-Dumate-Client-Type": "web",
        "Origin": base,
        "Referer": f"{base}/",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    }

def _read_live_info(opener, cookie, url, base):
    req = urllib.request.Request(url, headers=_live_info_headers(cookie, base), method="GET")
    with opener.open(req, timeout=LIVE_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if not isinstance(data, dict) or not isinstance(data.get("userCredits"), dict):
        raise ValueError("响应缺少 userCredits")
    return data

def _fetch_live_enterprise_info(creds, force=False):
    """直接请求企业版 /users/{uid}/info，拿到**实时**余额与今日消耗。

    本地 dumate-main-server 只暴露个人版 /api/dumate/points/*，企业版
    /api/dumate-enterprise/* 是 Electron 前端带 cookie 直接打的，没有后端代理。
    所以这里用本机 auth.json 的 cookie 直连租户域；失败时由调用方退回缓存。

    先走系统代理，再退直连：企业内网常常只能经代理访问，而 Windows 原生
    没设 HTTP(S)_PROXY 的环境只能直连。force=True 跳过 5s/60s 缓存，
    供 `?refresh=1` 使用。
    """
    if not creds.get("is_enterprise"):
        return None
    if AESGCM is None:
        _warn_once(
            "no-cryptography",
            "[WARN] 未安装 cryptography，无法实时查询企业版余额，将退回客户端缓存"
            "（pip install cryptography 后可获取最新余额）\n",
        )
        return None
    base = str(creds.get("enterprise_base_url") or "").rstrip("/")
    uid = str(creds.get("user_id") or "")
    if not base or not uid:
        return None
    now = time.time()
    cache_key = f"{base}|{uid}"
    if not force:
        if (_LIVE_INFO["key"] == cache_key
                and _LIVE_INFO["data"] is not None
                and now - _LIVE_INFO["ts"] < LIVE_TTL):
            return _LIVE_INFO["data"]
        if _LIVE_INFO["key"] == cache_key and now - _LIVE_INFO["fail_at"] < LIVE_BACKOFF:
            return None
    cookie = _desktop_cookie_string()
    if not cookie:
        _LIVE_INFO.update({"key": cache_key, "fail_at": time.time(), "error": "cookie-unavailable"})
        _warn_once(
            f"cookie:{cache_key}",
            "[WARN] 无法解密客户端 auth.json cookie，实时余额不可用；"
            "请确认 DuMate 客户端已登录并重新打开一次\n",
        )
        return None
    url = f"{base}/api/dumate-enterprise/app/users/{uid}/info"
    errors = []
    for label, opener in (
        ("system-proxy", urllib.request.build_opener()),
        ("direct", _LOCAL_OPENER),
    ):
        try:
            data = _read_live_info(opener, cookie, url, base)
        except Exception as e:
            errors.append(f"{label}: {e}")
            continue
        _LIVE_INFO.update({"data": data, "ts": time.time(), "fail_at": 0.0,
                           "key": cache_key, "error": ""})
        return data
    error = "; ".join(errors) or "unknown"
    _LIVE_INFO.update({"key": cache_key, "fail_at": time.time(), "error": error})
    _warn_once(
        f"live-error:{error}",
        f"[WARN] 企业版实时余额请求失败，暂时退回客户端缓存: {error}\n",
    )
    return None

def _read_log_tail(path, max_bytes=131072):
    """只读取日志末尾，避免大日志整文件加载"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", "ignore")
    except Exception:
        return ""

def _discover_port_from_log():
    """从客户端日志中解析最近一次启动的 API 监听端口"""
    for lp in _app_log_files():
        text = _read_log_tail(lp, max_bytes=8 * 1024 * 1024)
        if not text:
            continue
        ports = re.findall(r'"Port":(\d+)', text)
        ports += re.findall(r'API service is now running at 127\.0\.0\.1:(\d+)', text)
        for p in reversed(ports):
            if _is_port_alive(p):
                return p
    return None

def _port_from_command_line(text):
    for m in re.finditer(r"-{1,2}port[= ](\d+)", text):
        p = m.group(1)
        if _is_port_alive(p):
            return p
    return None

def _powershell_exe():
    """WSL 下优先用完整路径，避免 PATH 里没有 powershell.exe"""
    full = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    return full if os.path.isfile(full) else "powershell.exe"

def _discover_port_from_windows_process():
    """Windows 原生环境没有 ps，使用 wmic / PowerShell 读取命令行"""
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    commands = []
    try:
        out = subprocess.check_output(
            ["wmic", "process", "where", "name='dumate-main-server.exe'",
             "get", "CommandLine", "/value"],
            timeout=3, stderr=subprocess.DEVNULL, creationflags=creationflags
        ).decode("utf-8", "ignore")
        commands += [
            line.split("CommandLine=", 1)[1]
            for line in out.splitlines() if line.startswith("CommandLine=")
        ]
    except Exception:
        pass
    if not commands:
        try:
            out = subprocess.check_output(
                [_powershell_exe(), "-NoProfile", "-NonInteractive", "-Command",
                 "Get-CimInstance Win32_Process -Filter \"Name='dumate-main-server.exe'\" "
                 "| ForEach-Object { $_.CommandLine }"],
                timeout=5, stderr=subprocess.DEVNULL, creationflags=creationflags
            ).decode("utf-8", "ignore")
            commands += [line.strip() for line in out.splitlines() if line.strip()]
        except Exception:
            pass
    for command in commands:
        port = _port_from_command_line(command)
        if port:
            return port
    return None

def _discover_port_from_netstat():
    """按进程 PID 找监听端口（WSL 下也能查 Windows 进程）"""
    script = (
        "$p = Get-Process dumate-main-server -ErrorAction SilentlyContinue | "
        "Select-Object -ExpandProperty Id; "
        "if ($p) { Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
        "Where-Object { $p -contains $_.OwningProcess } | "
        "Select-Object -ExpandProperty LocalPort -Unique }"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        out = subprocess.check_output(
            [_powershell_exe(), "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=5, stderr=subprocess.DEVNULL, creationflags=creationflags
        ).decode("utf-8", "ignore")
        for line in out.splitlines():
            p = line.strip()
            if p.isdigit() and _is_port_alive(p):
                return p
    except Exception:
        pass
    return None

def _discover_port_from_process():
    """按平台选择进程探测方式；Windows / WSL 下都查 Windows 进程"""
    if sys.platform == "win32" or os.path.isfile("/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"):
        return _discover_port_from_windows_process() or _discover_port_from_netstat()
    try:
        out = subprocess.check_output(
            "ps aux | grep dumate-main-server | grep -v grep",
            shell=True, timeout=2, stderr=subprocess.DEVNULL
        ).decode()
        return _port_from_command_line(out)
    except Exception:
        return None

def get_dumate_backend_port():
    """动态探测当前运行的 dumate-main-server 监听端口 (带 3 秒缓存加速)"""
    now = time.time()
    env_port = os.environ.get("DUMATE_BACKEND_PORT", "").strip()
    if env_port.isdigit() and _is_port_alive(env_port):
        return env_port

    if _PORT_CACHE["port"] and (now - _PORT_CACHE["ts"] < 3) and _is_port_alive(_PORT_CACHE["port"]):
        return _PORT_CACHE["port"]

    p = _discover_port_from_process()
    if p:
        _PORT_CACHE["port"] = p
        _PORT_CACHE["ts"] = now
        return p

    p = _discover_port_from_log()
    if p:
        _PORT_CACHE["port"] = p
        _PORT_CACHE["ts"] = now
        return p

    _PORT_CACHE["port"] = None
    _PORT_CACHE["ts"] = 0
    return None

_LAUNCH_STATE = {"ts": 0.0, "error": ""}

def _auto_launch_mode():
    """headless（默认，不弹窗）/ gui（显式打开客户端）/ off。"""
    raw = (os.environ.get("DUMATE_AUTO_LAUNCH") or "headless").strip().lower()
    if raw in ("false", "0", "off", "no", "disable", "disabled"):
        return "off"
    if raw in ("gui", "window", "app", "desktop"):
        return "gui"
    return "headless"

def _backend_launch_paths():
    """返回 (install_root, backend_exe, config_yml) 候选，找不到返回空列表。"""
    roots = []
    override = os.environ.get("DUMATE_INSTALL_DIR")
    if override:
        roots.append(override)
    if sys.platform == "win32":
        for env_name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(env_name)
            if base:
                roots.append(os.path.join(base, "Programs", "DuMate") if env_name == "LOCALAPPDATA"
                             else os.path.join(base, "DuMate"))
        roots.extend([r"C:\Program Files\DuMate", r"D:\Programs\dumute\DuMate"])
        exe_name = "dumate-main-server.exe"
    elif sys.platform == "darwin":
        roots.extend([
            "/Applications/DuMate.app/Contents/Resources",
            os.path.expanduser("~/Applications/DuMate.app/Contents/Resources"),
        ])
        exe_name = "dumate-main-server"
    else:
        return []

    paths = []
    for root in dict.fromkeys(roots):
        if sys.platform == "win32":
            exe = os.path.join(root, "resources", "extra-resource", "backend", "bin", exe_name)
            cfg = os.path.join(root, "resources", "config", "desktop-main", "config.yml")
        else:
            exe = os.path.join(root, "extra-resource", "backend", "bin", exe_name)
            cfg = os.path.join(root, "config", "desktop-main", "config.yml")
        if os.path.exists(exe):
            paths.append((root, exe, cfg if os.path.exists(cfg) else ""))
    return paths

def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]

def _headless_login_env(creds):
    """standalone / enterprise 后端启动所需的登录上下文（不打开 GUI）。"""
    env = dict(os.environ)
    env["DUMATE_LOGIN_MODE"] = "enterprise" if creds.get("is_enterprise") else "standalone"
    if creds.get("user_id"):
        env["DUMATE_LOGIN_USER_ID"] = creds["user_id"]
    if creds.get("display_name"):
        env["DUMATE_LOGIN_USER_NAME"] = creds["display_name"]
    if creds.get("bce_account_id"):
        env["DUMATE_LOGIN_BCE_ACCOUNT_ID"] = creds["bce_account_id"]
    if creds.get("is_enterprise"):
        tenant_id = creds.get("tenant_id") or os.environ.get("DUMATE_TENANT_ID") or ""
        if tenant_id:
            env["DUMATE_LOGIN_TENANT_ID"] = tenant_id
        if creds.get("tenant_name"):
            env["DUMATE_ENTERPRISE_NAME"] = creds["tenant_name"]
        if creds.get("enterprise_base_url"):
            env["DUMATE_ENTERPRISE_APP_BASE_URL"] = creds["enterprise_base_url"]
        env.setdefault("DUMATE_DEPLOYMENT_MODE", "public")
    return env

def _start_headless_backend(creds):
    """直接拉起 dumate-main-server（无窗口），返回监听端口。"""
    paths = _backend_launch_paths()
    if not paths:
        logger.warning(
            "未找到 dumate-main-server（可用 DUMATE_INSTALL_DIR 指定安装目录）；"
            "不会自动打开 GUI，可设置 DUMATE_AUTO_LAUNCH=gui 或手动启动客户端"
        )
        return None
    root, exe, cfg = paths[0]
    port = _free_port()
    args = [exe, "-port", str(port)]
    if cfg:
        args[1:1] = ["-c", cfg]
    kwargs = {
        "cwd": root or os.getcwd(),
        "env": _headless_login_env(creds),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(args, **kwargs)
    except Exception as exc:
        logger.error("无窗口拉起 backend 失败: %s", exc)
        return None
    for _ in range(40):
        time.sleep(0.5)
        if _is_port_alive(port):
            _PORT_CACHE["port"] = str(port)
            _PORT_CACHE["ts"] = time.time()
            logger.info("百度搭子 backend 已无窗口启动，端口: %s", port)
            return str(port)
    logger.warning("backend 已拉起但端口 %s 未就绪", port)
    return None

def _start_gui_backend():
    """仅在显式 DUMATE_AUTO_LAUNCH=gui 时打开客户端窗口。"""
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "/Applications/DuMate.app"])
    elif sys.platform == "win32":
        for wp in (
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\DuMate\DuMate.exe"),
            r"C:\Program Files\DuMate\DuMate.exe",
        ):
            if os.path.exists(wp):
                subprocess.Popen([wp])
                break

def ensure_dumate_running():
    """客户端/后端未启动时按模式自愈；默认 headless，不打开 GUI。"""
    port = get_dumate_backend_port()
    if port:
        return port

    mode = _auto_launch_mode()
    if mode == "off":
        return None
    now = time.time()
    if _LAUNCH_STATE["ts"] and now - _LAUNCH_STATE["ts"] < 60:
        return None

    creds = discover_credentials()
    if mode == "headless":
        if sys.platform not in ("win32", "darwin"):
            logger.warning(
                "当前平台不支持无窗口启动 backend（Linux/WSL）；请手动启动客户端，"
                "或设置 DUMATE_AUTO_LAUNCH=gui"
            )
            _LAUNCH_STATE.update({"ts": now, "error": "unsupported-platform"})
            return None
        logger.info("后端未运行，尝试无窗口启动（不会弹出客户端窗口）...")
        port = _start_headless_backend(creds)
        if port:
            return port
        _LAUNCH_STATE.update({"ts": now, "error": "headless-failed"})
        return None

    # gui：保留旧行为，但只在显式要求时执行
    try:
        logger.info("后端未运行，按 DUMATE_AUTO_LAUNCH=gui 打开客户端窗口...")
        _start_gui_backend()
        for _ in range(25):
            time.sleep(1)
            port = get_dumate_backend_port()
            if port:
                logger.info("百度搭子已成功自愈启动，监听端口: %s", port)
                return port
    except Exception as e:
        logger.error("尝试自动拉起 DuMate 异常: %s", e)
    _LAUNCH_STATE.update({"ts": now, "error": "gui-failed"})
    return None

def discover_credentials():
    """从环境变量或本地客户端日志自动探测账号凭证"""
    now = time.time()
    if _CREDENTIAL_CACHE["data"] and (now - _CREDENTIAL_CACHE["ts"] < 10):
        return _CREDENTIAL_CACHE["data"]

    auth = _read_desktop_auth() or {}
    # 两个 ID 不要混：
    #   bce_account_id = 控制台账号 ID（日志里的 DUMATE_ACCOUNT_ID）
    #   user_id        = 用户 ID（日志请求头 X-Dumate-Account-Id、auth.json bceUserId）
    # 企业版 /users/{uid}/info 必须用 user_id；以前把 bceAccountId 当 userId
    # 会查不到缓存，继而用个人版已用（47.05）去减企业版总量（25000），
    # 得到 24952.95 这种假余额。
    bce_account_id = os.environ.get("DUMATE_ACCOUNT_ID") or auth.get("bce_account_id") or ""
    inapp_key = os.environ.get("DUMATE_INAPP_KEY")
    user_id = os.environ.get("DUMATE_USER_ID") or auth.get("user_id") or ""
    device_id = os.environ.get("DUMATE_DEVICE_ID")
    tenant_id = os.environ.get("DUMATE_TENANT_ID")
    prd_source = os.environ.get("DUMATE_PRD_SOURCE")
    tenant_name = auth.get("tenant_name") or ""
    display_name = auth.get("display_name") or ""
    enterprise_base_url = (
        os.environ.get("DUMATE_ENTERPRISE_APP_BASE_URL")
        or auth.get("enterprise_base_url")
        or ""
    )

    # device_id / tenant_id 不在 auth.json 里，必须从日志补；因此不能只因为
    # inapp_key+user_id 已从 auth.json 拿到就跳过日志扫描，否则会退回作者
    # 机器的 darwin 设备指纹，企业版也拿不到 tenant_id。
    if not (inapp_key and user_id and device_id and tenant_id):
        for lp in _app_log_files():
            content = _read_log_tail(lp, max_bytes=4 * 1024 * 1024)
            if not content:
                continue
            for line in reversed(content.splitlines()[-8000:]):
                if not inapp_key:
                    m = re.search(r"DUMATE_INAPP_KEY:\s*['\"]?([0-9a-fA-F]{16,})", line) \
                        or re.search(r"X-Dumate-Inapp-Key:\[([^\]]+)\]", line)
                    if m and not m.group(1).startswith("<"):
                        inapp_key = m.group(1).strip()
                if not bce_account_id:
                    m = re.search(r"DUMATE_ACCOUNT_ID:\s*['\"]?([0-9a-fA-F]{16,})", line) \
                        or re.search(r"X-Appbuilder-Dumate-Account-Id:\[([^\]]+)\]", line)
                    if m and not m.group(1).startswith("<"):
                        bce_account_id = m.group(1).strip()
                if not user_id:
                    m = re.search(r"DUMATE_USER_ID:\s*['\"]?([0-9a-zA-Z]+)", line) \
                        or re.search(r"X-Dumate-Account-Id:\[([^\]]+)\]", line)
                    if m and not m.group(1).startswith("<"):
                        user_id = m.group(1).strip()
                if not device_id:
                    m = re.search(r"X-Dumate-Device-Id:\[([^\]]+)\]", line)
                    if m and not m.group(1).startswith("<"):
                        device_id = m.group(1).strip()
                if not tenant_id:
                    m = re.search(r"'X-Dumate-Tenant-Id':\s*'([^']+)'", line) \
                        or re.search(r"X-Dumate-Tenant-Id:\[([^\]]+)\]", line) \
                        or re.search(r"TenantID:([0-9a-fA-F-]{16,})", line)
                    if m and not m.group(1).startswith("<"):
                        tenant_id = m.group(1).strip()
                if not prd_source:
                    m = re.search(r"'X-Dumate-Prd-Source':\s*'([^']+)'", line) \
                        or re.search(r"X-Dumate-Prd-Source:\[([^\]]+)\]", line)
                    if m:
                        prd_source = m.group(1).strip()
                    elif "LoginMode:enterprise" in line:
                        prd_source = "enterprise"
            if inapp_key and user_id:
                break

    account_id = user_id or bce_account_id or "01a1976b603d70fd8d92888097cad26d"
    inapp_key = inapp_key or "d1e6842afa4609a0b144a6e2943a70a57389a71e24c7428037a9557cd0d7ae11"
    device_id = device_id or "1|darwin.82e0d27872afb50d2a7dc041643dabd5be9192530b6efc72c14c408cf2421abf"

    is_enterprise = False
    if EDITION_MODE == "enterprise":
        is_enterprise = True
    elif EDITION_MODE == "personal":
        is_enterprise = False
    else:
        is_enterprise = bool(auth.get("is_enterprise") or tenant_id or prd_source == "enterprise")

    workspace_dir = os.path.expanduser(f"~/.qianfan/workspace/{user_id or account_id}")
    if not os.path.exists(workspace_dir):
        workspace_dir = os.path.expanduser("~")

    creds = {
        "account_id": account_id,
        "user_id": user_id or account_id,
        "bce_account_id": bce_account_id,
        "inapp_key": inapp_key,
        "device_id": device_id,
        "workspace_dir": workspace_dir,
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "enterprise_base_url": enterprise_base_url,
        "prd_source": "enterprise" if is_enterprise else "personal",
        "is_enterprise": is_enterprise,
        "display_name": display_name,
    }
    _CREDENTIAL_CACHE["data"] = creds
    _CREDENTIAL_CACHE["ts"] = now
    return creds

# ==================== 模型目录实时同步 ====================

def _dumate_headers(creds):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": "Bearer nokey",
        # X-Dumate-Account-Id 是 userId（不是控制台 bceAccountId）
        "X-Dumate-Account-Id": creds.get("user_id") or creds["account_id"],
        "X-Dumate-Device-Id": creds["device_id"],
        "X-Dumate-Inapp-Key": creds["inapp_key"],
        "X-Opencode-Directory": creds["workspace_dir"],
        "User-Agent": f"Dumate2API/{VERSION}"
    }
    if creds.get("bce_account_id"):
        headers["X-Appbuilder-Dumate-Account-Id"] = creds["bce_account_id"]
    if creds["is_enterprise"]:
        headers["X-Dumate-Prd-Source"] = "enterprise"
        if creds["tenant_id"]:
            headers["X-Dumate-Tenant-Id"] = creds["tenant_id"]
    return headers

def _http_json(url, headers, timeout=5):
    req = urllib.request.Request(url, headers=headers, method="GET")
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))

def _modalities_of(upstream, vision=False):
    """上游 modalities 优先（含 video/pdf/audio），否则按视觉标记构造。"""
    raw = (upstream or {}).get("modalities")
    if isinstance(raw, dict) and isinstance(raw.get("input"), list) and raw["input"]:
        result = {key: list(value) for key, value in raw.items() if isinstance(value, list)}
        result.setdefault("output", ["text"])
        result.setdefault("tool_result", ["text"])
        return result
    return {
        "input": ["text"] + (["image"] if vision else []),
        "output": ["text"],
        "tool_result": ["text"],
    }

def _model_entry(model_id, name, context_tokens, output_tokens, vision, description="", thinking="never", upstream=None):
    modalities = _modalities_of(upstream, bool(vision))
    multimodal = any(mod in ("image", "video", "audio", "pdf") for mod in modalities.get("input") or [])
    entry = {
        "id": model_id,
        "object": "model",
        "created": SERVICE_STARTED_AT,
        "owned_by": "dumate",
        "name": name or model_id,
        "description": description or "",
        "modalities": modalities,
        "multimodal": multimodal,
        "attachment": multimodal,
        "capabilities": {
            "tool_call": True,
            "reasoning": thinking not in (None, "", "never", "disabled")
        }
    }
    limit = {}
    if context_tokens:
        limit["input"] = int(context_tokens)
        entry["context_window"] = int(context_tokens)
    if output_tokens:
        limit["output"] = int(output_tokens)
        entry["max_output"] = int(output_tokens)
    if limit:
        entry["limit"] = limit
    return entry

def _normalize_curated(models, gateway_map=None):
    """DuMate /global/model/list 返回账号真实可见模型；模态从网关清单补齐。"""
    gateway_map = gateway_map or {}
    out, seen = [], set()
    for m in models:
        raw_id = m.get("modelID") or m.get("modelKey") or m.get("id")
        if not raw_id:
            continue
        model_id = _canonical_model_id(raw_id)
        if model_id in seen:
            continue
        if m.get("accessStatus") not in (None, "", "normal", "enabled", "available"):
            continue
        if m.get("protocol") and m.get("protocol") != "openai_chat_completions":
            continue
        seen.add(model_id)
        upstream = gateway_map.get(raw_id) or {}
        out.append(_model_entry(
            model_id,
            m.get("displayName") or m.get("modelName") or model_id,
            m.get("contextTokens") or m.get("contextWindow"),
            m.get("outputTokens") or m.get("maxOutput"),
            bool(m.get("supportsImageUnderstanding")),
            m.get("description") or "",
            m.get("thinkingMode") or "never",
            upstream
        ))
    return out

def _normalize_gateway(data):
    """网关 /apis/v1/models 已是 OpenAI 结构，补齐 multimodal/上下文字段后透传。"""
    out, seen = [], set()
    for m in data:
        raw_id = m.get("id")
        if not raw_id:
            continue
        model_id = _canonical_model_id(raw_id)
        if model_id in seen:
            continue
        seen.add(model_id)
        entry = dict(m)
        entry["id"] = model_id
        entry["object"] = entry.get("object") or "model"
        entry["created"] = entry.get("created") or SERVICE_STARTED_AT
        entry["owned_by"] = entry.get("owned_by") or "dumate"
        entry["name"] = entry.get("name") or model_id
        modalities = _modalities_of(m)
        entry["modalities"] = modalities
        entry["multimodal"] = any(
            mod in ("image", "video", "audio", "pdf") for mod in modalities.get("input") or []
        )
        entry["attachment"] = entry["multimodal"]
        limit = dict(entry.get("limit") or {})
        if limit.get("input") and "context_window" not in entry:
            entry["context_window"] = limit["input"]
        if limit.get("output") and "max_output" not in entry:
            entry["max_output"] = limit["output"]
        if limit:
            entry["limit"] = limit
        out.append(entry)
    return out

def _fallback_models():
    return [
        _model_entry(mid, name, ctx, out, vision)
        for mid, name, ctx, out, vision in _FALLBACK_MODEL_SPECS
    ]

def catalog_caps():
    """模型 ID → 输出上限，供 max_tokens 钳制取用（含 GW 清单的 limit）。"""
    try:
        return {
            model["id"]: (model.get("limit") or {}).get("output")
            for model in get_available_models()
            if (model.get("limit") or {}).get("output")
        }
    except Exception:
        return {}

def get_available_models(force_refresh=False):
    """实时读取 DuMate 当前账号可用模型目录；离线时回退到网关目录/静态兜底"""
    now = time.time()
    if not force_refresh and _MODELS_CACHE["data"] and (now - _MODELS_CACHE["ts"] < MODELS_TTL):
        return _MODELS_CACHE["data"]

    models = []
    port = get_dumate_backend_port()
    if port:
        headers = _dumate_headers(discover_credentials())
        # 网关清单带完整 modalities（text/image/video）；账号目录只给
        # supportsImageUnderstanding，必须合并才不丢视频/PDF 能力。
        gateway_map = {}
        try:
            payload = _http_json(f"http://127.0.0.1:{port}/api/qianfanproxy/apis/v1/models", headers)
            for entry in payload.get("data") or []:
                if entry.get("id"):
                    gateway_map[entry["id"]] = entry
        except Exception as e:
            logger.warning("读取网关模型目录失败: %s", e)
        if gateway_map:
            for path in ("/global/model/list", "/global/model/personal/list"):
                try:
                    payload = _http_json(f"http://127.0.0.1:{port}{path}", headers)
                    models.extend(_normalize_curated(payload.get("models") or [], gateway_map))
                except Exception as e:
                    if path == "/global/model/list":
                        logger.warning("读取 %s 失败: %s", path, e)
        if models:
            seen = set()
            models = [m for m in models if not (m["id"] in seen or seen.add(m["id"]))]
        if not models and gateway_map:
            models = _normalize_gateway(list(gateway_map.values()))

    if not models:
        models = _MODELS_CACHE["data"] or _fallback_models()

    _MODELS_CACHE["data"] = models
    _MODELS_CACHE["ts"] = now
    return models

# ==================== 余额 / 积分查询 ====================

BALANCE_TTL = int(os.environ.get("DUMATE_BALANCE_TTL") or 15)
try:
    CREDITS_PER_CNY = Decimal(os.environ.get("DUMATE_CREDITS_PER_CNY") or "1000")
    if CREDITS_PER_CNY <= 0:
        raise ValueError("must be positive")
except (InvalidOperation, ValueError):
    CREDITS_PER_CNY = Decimal("1000")
_BALANCE_CACHE = {"data": None, "ts": 0.0}

def _app_cache_files(include_f=False):
    """DuMate Electron 缓存文件 (含完整 userCredits 响应)

    include_f=False 时只返回 data_*（约 5MB，0.1s）；f_* 是单独缓存的响应体，
    数量多、读取慢（百来个文件 2s+），只在 data_* 找不到新鲜结果时才扫。
    """
    dirs = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        dirs.append(os.path.join(appdata, "qianfan-desktop-app", "Cache", "Cache_Data"))
    dirs.append(os.path.expanduser("~/Library/Application Support/qianfan-desktop-app/Cache/Cache_Data"))
    if os.path.isdir("/mnt/c/Users"):
        dirs.extend(glob.glob("/mnt/c/Users/*/AppData/Roaming/qianfan-desktop-app/Cache/Cache_Data"))
    files = []
    for d in dirs:
        # data_* 是简单缓存；f_* 是单独缓存的响应体，/users/{uid}/info 也可能落在那里
        files.extend(glob.glob(os.path.join(d, "data_*")))
        if include_f:
            cutoff = time.time() - 3600
            for f in glob.glob(os.path.join(d, "f_*")):
                try:
                    if os.path.getmtime(f) >= cutoff and os.path.getsize(f) <= 8 * 1024 * 1024:
                        files.append(f)
                except Exception:
                    pass
    return sorted(set(files))

_CACHED_INFO = {"key": "", "data": None, "ts": 0.0}

def _read_cached_user_info(user_id, bce_account_id=None, force=False):
    """从 Electron 缓存中读最近的 /users/{uid}/info 响应（含 remainingCredits）

    同时接受 userId 与 bceAccountId 作为匹配键：企业版响应对象里两个字段都有，
    而调用方可能只拿到其中一个。按 (credits.updatedAt, 文件 mtime) 取最新，
    data_* 里的结果如果比 f_* 旧（应用把新响应单独落到 f_*），会再扫一遍 f_*。
    结果缓存 8 秒，避免每次余额轮询都把几十 MB 缓存重读一遍。
    """
    cache_key = f"{user_id}|{bce_account_id}"
    now = time.time()
    if not force and _CACHED_INFO["data"] is not None \
            and _CACHED_INFO["key"] == cache_key and now - _CACHED_INFO["ts"] < 8:
        return _CACHED_INFO["data"]
    needles = []
    if user_id:
        needles.append(f'"userId":"{user_id}"')
    if bce_account_id and bce_account_id != user_id:
        needles.append(f'"bceAccountId":"{bce_account_id}"')
    if not needles:
        return None
    def scan(files):
        found, found_ts, found_mtime = None, -1, 0.0
        for path in files:
            try:
                if os.path.getsize(path) > 16 * 1024 * 1024:
                    continue
                with open(path, "rb") as f:
                    text = f.read(16 * 1024 * 1024).decode("utf-8", "ignore")
            except Exception:
                continue
            for needle in needles:
                start = 0
                while True:
                    i = text.find(needle, start)
                    if i < 0:
                        break
                    j = text.rfind("{", max(0, i - 512), i)
                    if j >= 0:
                        try:
                            obj, _ = json.JSONDecoder().raw_decode(text[j:])
                            credits = obj.get("userCredits") if isinstance(obj, dict) else None
                            if isinstance(credits, dict):
                                ts = credits.get("updatedAt") or 0
                                try:
                                    mtime = os.path.getmtime(path)
                                except Exception:
                                    mtime = 0.0
                                if (ts, mtime) > (found_ts, found_mtime):
                                    found, found_ts, found_mtime = obj, ts, mtime
                        except Exception:
                            pass
                    start = i + 1
        return found, found_ts, found_mtime

    # 先扫 data_*（约 0.1s）。如果它的最新一条已经比较旧（mtime 超过 60s），
    # 或带 force，再扫 f_* 单独缓存的响应体，选更新的那条。
    best, best_ts, best_mtime = scan(_app_cache_files(False))
    if force or best is None or now - best_mtime > 60:
        alt, alt_ts, alt_mtime = scan(_app_cache_files(True))
        if alt is not None and (alt_ts, alt_mtime) > (best_ts, best_mtime):
            best, best_ts, best_mtime = alt, alt_ts, alt_mtime
    _CACHED_INFO.update({"key": cache_key, "data": best, "ts": now})
    return best

def _read_total_credits_from_log():
    """主进程日志里的用户信息被截断，但 totalCredits 在截断点之前"""
    for lp in _app_log_files():
        text = _read_log_tail(lp, max_bytes=4 * 1024 * 1024)
        vals = re.findall(r'"userCredits":\{"totalCredits":(-?[0-9.]+)', text)
        if vals:
            try:
                return float(vals[-1])
            except Exception:
                pass
    return None

def _fetch_consumed_credits(port, headers, now):
    path = f"/api/dumate/points/records/usageByQuery?startAt=1&endAt={int(now)}&page=1&limit=1"
    data = _http_json(f"http://127.0.0.1:{port}{path}", headers, timeout=8)
    value = data.get("consumedCredits")
    return float(value) if value is not None else None

def _credit_decimal(value):
    """Credits 固定 6 位小数，先转 Decimal 去掉浮点尾巴"""
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.000001"))
    except (InvalidOperation, ValueError):
        return None

def _cny_decimal(value):
    credits = _credit_decimal(value)
    return None if credits is None else credits / CREDITS_PER_CNY

def _decimal_text(value):
    """高精度十进制字符串，不用科学计数法"""
    if value is None:
        return None
    try:
        return format(value.normalize(), "f")
    except Exception:
        return str(value)

def get_dumate_balance(force_refresh=False):
    """读取当前账号的 DuMate 余额；接口输出 CNY，积分字段一并保留"""
    now = time.time()
    if not force_refresh and _BALANCE_CACHE["data"] and (now - _BALANCE_CACHE["ts"] < BALANCE_TTL):
        return _BALANCE_CACHE["data"]

    creds = discover_credentials()
    user_id = creds.get("user_id") or creds["account_id"]
    bce_account_id = creds.get("bce_account_id") or ""
    is_enterprise = bool(creds.get("is_enterprise"))
    # 企业版优先**实时**直连租户域（解密本机 auth.json cookie）。失败才退回
    # 客户端缓存；缓存里有余额时不再探测后端端口，避免每次查询都跑一次
    # 3 秒的 PowerShell/wmic 进程查询。
    info = None
    info_source = ""
    if is_enterprise:
        info = _fetch_live_enterprise_info(creds, force=force_refresh)
        if info is not None:
            info_source = "live"
    if info is None:
        info = _read_cached_user_info(user_id, bce_account_id, force=force_refresh)
        if info is not None:
            info_source = "cache"
    total = used = remaining = updated_at = None
    has_credits = None
    consume = {}
    if info:
        credits = info.get("userCredits") or {}
        total = credits.get("totalCredits")
        used = credits.get("usedCredits")
        remaining = credits.get("remainingCredits")
        updated_at = credits.get("updatedAt")
        has_credits = (info.get("tenantQuota") or {}).get("hasCredits")
        consume = info.get("consume") or {}

    has_remaining = None
    usage_used = None
    if info is None or (total is None and used is None and remaining is None):
        port = get_dumate_backend_port()
        if port:
            headers = _dumate_headers(creds)
            try:
                payload = _http_json(f"http://127.0.0.1:{port}/api/dumate/points/remaining", headers, timeout=8)
                has_remaining = bool(payload.get("hasRemainingPoints"))
            except Exception as e:
                logger.warning("读取积分剩余状态失败: %s", e)
            # **企业版绝不能拿个人版的 usageByQuery 当已用**：它只返回个人版
            # 记录（实测 47.05），而企业版真实已用是 1178.02；混用会算出
            # 25000 - 47.05 = 24952.95 这种假余额。
            if not is_enterprise:
                try:
                    usage_used = _fetch_consumed_credits(port, headers, now)
                except Exception as e:
                    logger.warning("读取积分使用记录失败: %s", e)
    if info is not None and remaining is not None:
        # 缓存已给余额，hasRemainingPoints 只是冗余的布尔状态
        has_remaining = remaining > 0

    if total is None:
        total = _read_total_credits_from_log()

    unlimited = total == -1
    if total is not None and total >= 0:
        # 企业版没有可用的个人版 usage 端点；缺失就如实留空，不反推。
        if used is None and usage_used is not None and not is_enterprise:
            used = usage_used
        if remaining is None and used is not None and not is_enterprise:
            remaining = max(0.0, float(total) - float(used))
    elif unlimited:
        if used is None and usage_used is not None and not is_enterprise:
            used = usage_used
        remaining = None

    is_active = True
    if has_remaining is False or has_credits is False:
        is_active = False
    if remaining is not None and remaining <= 0 and not unlimited:
        is_active = False

    available = any(v is not None for v in (total, used, remaining, has_remaining))
    if not available:
        is_active = False
    result = {
        "available": available,
        "is_active": is_active,
        "unlimited": unlimited,
        "plan_name": f"DuMate{' (Unlimited)' if unlimited else ''}",
        "unit": "CNY",
        "currency": "CNY",
        "unit_raw": "Credits",
        "credits_per_cny": float(CREDITS_PER_CNY),
        "edition": "enterprise" if is_enterprise else "personal",
        # 企业版只用客户端缓存里的 /users/{uid}/info；log 表示只拿到总量，
        # 绝不冒充成「总量 - 个人版已用」的完整余额。
        "source": info_source or ("log" if total is not None else ("remaining" if has_remaining is not None else "none"))
    }
    if creds.get("tenant_name"):
        result["tenant_name"] = creds["tenant_name"]
    if is_enterprise and not info:
        _warn_once(
            "no-enterprise-info",
            "[WARN] 企业版余额未拿到实时响应或客户端 /users/{uid}/info 缓存；"
            "不以个人版用量推算（请打开 DuMate 客户端刷新一次）\n",
        )

    # 通用货币余额（CNY） + 高精度字符串 + 原始积分字段
    for prefix, credits in (
        ("remaining", None if unlimited else remaining),
        ("total", None if unlimited else total),
        ("used", used),
    ):
        cny = _cny_decimal(credits)
        if cny is not None:
            result[prefix] = float(cny)
            result[prefix + "_str"] = _decimal_text(cny)
        raw = _credit_decimal(credits)
        if raw is not None:
            result[prefix + "_credits"] = float(raw)
            result["unit_raw"] = 'Credits'

    for prefix, credits in (
        ("today", consume.get("todayCredits")),
        ("month", consume.get("monthCredits")),
    ):
        raw = _credit_decimal(credits)
        if raw is not None:
            result[prefix + "_credits"] = float(raw)
            result["unit_raw"] = 'Credits'
        cny = _cny_decimal(credits)
        if cny is not None:
            result[prefix + "_cost"] = float(cny)
            result[prefix + "_cost_str"] = _decimal_text(cny)
    for key, value in (
        ("today_calls", consume.get("todayCallCount")),
        ("updated_at", updated_at),
    ):
        if value is not None:
            result[key] = value

    # 新鲜度：updatedAt 是上游「积分最后一次变化」时间，老账号不动也可能很旧；
    # 因此用 source 判断是否实时，另外暴露 age_seconds 供客户端判断缓存多旧。
    if updated_at:
        try:
            age = int(max(0, now - float(updated_at)))
        except (TypeError, ValueError):
            age = None
        if age is not None:
            result["age_seconds"] = age
            result["stale"] = info_source != "live" and age > 300
    elif info_source != "live":
        result["stale"] = True
    if info_source == "cache" and is_enterprise and _LIVE_INFO.get("error"):
        result["live_error"] = _LIVE_INFO["error"]

    _BALANCE_CACHE["data"] = result
    _BALANCE_CACHE["ts"] = now
    return result

# ==================== 网页 token / 工具端点凭证 ====================

_WEB_TOKEN_CACHE = {}

def _parse_expiry(value):
    """expiredAt 支持 epoch 秒/毫秒与 ISO 8601（含小数点后纳秒）。"""
    if value is None or value == "":
        return 0.0
    try:
        number = float(value)
        return number / 1000.0 if number > 1e12 else number
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime
        text = str(value).strip().replace("Z", "+00:00")
        return datetime.fromisoformat(text).timestamp()
    except Exception:
        return 0.0

def _web_base(creds):
    base = (creds.get("enterprise_base_url") if creds.get("is_enterprise") else "") or ""
    base = str(base).rstrip("/")
    if base:
        return base
    return str(os.environ.get("DUMATE_WEB_BASE") or "https://www.dumate.cn").rstrip("/")

def get_web_token(creds, force=False):
    """取网页 token：企业版走租户域 user_token，个人版走 app token。

    媒体/工具端点只认网页 token（桌面 qianfanproxy 不代理这些路径）。
    token 约 1 小时有效，提前 5 分钟刷新；失败时抛 RuntimeError 让接口
    返回可读错误，而不是静默 401。
    """
    if AESGCM is None:
        raise RuntimeError("工具端点需要网页 token：请安装 cryptography（uv sync）后重试")
    cookie = _desktop_cookie_string()
    if not cookie:
        raise RuntimeError("无法解密客户端 auth.json cookie；请确认 DuMate 已登录（企业版需租户账号）")
    base = _web_base(creds)
    is_enterprise = bool(creds.get("is_enterprise"))
    edition = "enterprise" if is_enterprise else "personal"
    cache_key = f"{base}|{creds.get('user_id') or ''}|{edition}"
    now = time.time()
    cached = _WEB_TOKEN_CACHE.get(cache_key)
    if not force and cached and cached["expire_at"] - 300 > now:
        return cached["token"]
    if is_enterprise:
        url = f"{base}/api/dumate-enterprise/app/v1/user_token"
        referer = f"{base}/"
    else:
        url = f"{base}/api/dumate/app/token/get"
        referer = f"{base}/app"
    headers = {
        "Cookie": cookie,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "X-Dumate-Client-Type": "web",
        "Origin": base,
        "Referer": referer,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    }
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with net.open_with_fallback(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"取网页 token 失败（HTTP {exc.code}）: {body[:200]}")
    except Exception as exc:
        raise RuntimeError(f"取网页 token 失败: {exc}")
    result = payload.get("result") if isinstance(payload, dict) else None
    token = (payload or {}).get("token") or (result or {}).get("token")
    expire_raw = (payload or {}).get("expiredAt") or (payload or {}).get("expired_at") \
        or (result or {}).get("expiredAt") or (result or {}).get("expired_at")
    if not token:
        raise RuntimeError(f"上游未返回 token: {str(payload)[:200]}")
    _WEB_TOKEN_CACHE[cache_key] = {
        "token": token,
        "expire_at": _parse_expiry(expire_raw) or (now + 3300),
    }
    return token

def media_auth():
    """网页 token + 企业版特有请求头。"""
    creds = discover_credentials()
    token = get_web_token(creds)
    extra = {"X-Dumate-Prd-Source": "enterprise"} if creds.get("is_enterprise") else {}
    return token, extra

# ==================== 通用推理请求执行引擎 ====================

def request_dumate_completion(messages, model=None, stream=False, extra_params=None):
    """底层通用的百度搭子推理请求执行器"""
    port = ensure_dumate_running()
    if not port:
        raise RuntimeError("百度搭子 (DuMate) 应用未启动且自动拉起超时，请先启动搭子桌面客户端。")

    model_id = model or DEFAULT_MODEL
    target_model = _upstream_model_id(model_id)
    creds = discover_credentials()

    payload = {
        "model": target_model,
        "messages": messages,
        "stream": stream
    }
    if extra_params:
        extra_params = dict(extra_params)
        if "max_tokens" in extra_params and extra_params["max_tokens"] is not None:
            clamped, _cap, clamped_flag = caps.clamp(
                model_id, extra_params["max_tokens"], catalog_caps()
            )
            if clamped_flag:
                extra_params["max_tokens"] = clamped
        payload.update(extra_params)

    upstream_url = f"http://127.0.0.1:{port}/api/qianfanproxy/v1/chat/completions"
    headers = _dumate_headers(creds)

    req = urllib.request.Request(upstream_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        resp = _LOCAL_OPENER.open(req, timeout=300)
        return resp
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "replace")
        if e.code == 400:
            # 上游会在错误体里声明 max_tokens 范围，学到后下一次自动钳制
            caps.learn(model_id, err_body)
        try:
            err_json = json.loads(err_body)
            err_msg = err_json.get("error", {}).get("message") or err_body
        except Exception:
            err_msg = err_body
        raise RuntimeError(f"DuMate Backend HTTP {e.code}: {err_msg}")
    except Exception as e:
        logger.warning("连接 DuMate 后端失败: %s (model=%s, url=%s)", e, model_id, upstream_url)
        raise RuntimeError(f"Connection to DuMate failed: {str(e)}")

# ==================== HTTP Server 模式 ====================

class DumateProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        logging.getLogger("dumate2api.access").info("%s - %s", self.address_string(), fmt % args)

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
                "version": VERSION,
                "host": HOST,
                "port": PORT,
                "dumate_backend_port": port,
                "edition": edition_label,
                "mode": EDITION_MODE,
                "account_detected": bool(creds["account_id"]),
                "balance_live": AESGCM is not None and bool(creds.get("enterprise_base_url")),
                "media": AESGCM is not None,
                "media_endpoints": ["/v1/images/generations", "/v1/audio/speech", "/v1/videos/generations"],
                "models": [m["id"] for m in get_available_models()]
            }, 200)

        if path in ("/v1/models", "/models"):
            return self._json_response({"object": "list", "data": get_available_models()}, 200)

        if path in ("/balance", "/v1/balance", "/user/balance", "/v1/user/balance"):
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            logger.debug("Balance query: %s", query)
            raw = 'raw' in query
            balance = get_dumate_balance(force_refresh=('refresh' in query))
            if not balance.get("available"):
                return self._json_response({
                    "is_active": False,
                    "error": "无法读取 DuMate 积分余额（客户端未运行或尚未生成用户信息缓存）"
                }, 503)
            data = dict(balance)
            data.pop("available", None)
            remaining = balance.get("remaining")
            if remaining is not None and remaining >= 0:
                data["balance"] = remaining
                data["balance_str"] = balance.get("remaining_str")
            data["is_active"] = balance.get("is_active", True)
            if raw:
                data["balance"] = balance.get("remaining_credits")
                data["remaining"] = balance.get("remaining_credits")
                data["balance_str"] = str(balance.get("remaining_credits"))
                data["remaining_str"] = str(balance.get("remaining_credits"))
                data["unit"] = balance.get("unit_raw")
            return self._json_response(data, 200)

        if path in ("/usage", "/v1/usage"):
            query = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            raw = 'raw' in query
            balance = get_dumate_balance(force_refresh=('refresh' in query))
            if not balance.get("available"):
                return self._json_response({
                    "isValid": False,
                    "status": "无法读取 DuMate 余额（客户端未运行或尚未生成用户信息缓存）",
                    "unit": "CNY"
                }, 200)
            quota = {"unit": "CNY"}
            total = balance.get("total")
            used = balance.get("used")
            if total is not None and total > 0:
                quota["limit"] = total
                quota["limit_str"] = balance.get("total_str")
                if used is not None:
                    quota["used"] = used
                    quota["used_str"] = balance.get("used_str")
            data = {
                "isValid": balance.get("is_active", True),
                "unit": "CNY",
                "planName": balance.get("plan_name"),
                "quota": quota
            }
            remaining = balance.get("remaining")
            if remaining is not None and remaining >= 0:
                data["remaining"] = remaining
                data["remaining_str"] = balance.get("remaining_str")
            
            if raw:
                data["remaining"] = balance.get("remaining_credits")
                data["remaining_str"] = str(balance.get("remaining_credits"))
                data["unit"] = balance.get("unit_raw")
            return self._json_response(data, 200)

        self._json_response({
            "error": {
                "message": f"Endpoint {path} not found. Use /v1/models, /v1/chat/completions, /v1/usage or /v1/user/balance.",
                "type": "invalid_request_error"
            }
        }, 404)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception as e:
            self._json_response({"error": {"message": f"Bad JSON: {str(e)}"}}, 400)
            return None

    def _send_bytes(self, data, content_type):
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _media_error(self, result):
        status = int(result.get("status") or 502)
        return self._json_response({
            "error": {"message": result.get("error") or "上游错误", "type": "api_error"}
        }, status if 400 <= status < 600 else 502)

    def _handle_image(self, body):
        try:
            token, extra = media_auth()
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "upstream_error"}}, 503)
        try:
            result = media.generate_image(token, body, extra)
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "api_error"}}, 502)
        if not result.get("ok"):
            return self._media_error(result)
        return self._json_response({"created": result["created"], "data": result["data"]}, 200)

    def _handle_video(self, body):
        try:
            token, extra = media_auth()
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "upstream_error"}}, 503)
        try:
            result = media.generate_video(token, body, extra)
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "api_error"}}, 502)
        if not result.get("ok"):
            payload = {"error": {"message": result.get("error") or "上游错误", "type": "api_error"}}
            if result.get("task_id"):
                payload["task_id"] = result["task_id"]
            status = int(result.get("status") or 502)
            return self._json_response(payload, status if 400 <= status < 600 else 502)
        return self._json_response(result, 200)

    def _handle_speech(self, body):
        try:
            token, extra = media_auth()
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "upstream_error"}}, 503)
        try:
            result = media.synthesize_speech(token, body, extra)
        except Exception as e:
            return self._json_response({"error": {"message": str(e), "type": "api_error"}}, 502)
        if not result.get("ok"):
            return self._media_error(result)
        return self._send_bytes(result["buffer"], result.get("content_type") or "audio/mpeg")

    def _write_sse(self, kind, payload):
        try:
            self.wfile.write(
                f"event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            )
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError):
            return False

    def _handle_responses(self, body):
        stream = bool(body.get("stream"))
        model = body.get("model") or DEFAULT_MODEL
        try:
            model, chat_request = responses.responses_to_chat(body, stream, catalog_caps())
            extra = {
                key: value for key, value in chat_request.items()
                if key not in ("model", "messages", "stream")
            }
            upstream = request_dumate_completion(
                messages=chat_request["messages"],
                model=model,
                stream=stream,
                extra_params=extra,
            )
        except Exception as e:
            if stream:
                writer = responses.ResponsesStream(model)
                self._start_sse()
                for kind, payload in writer.events((), error=str(e)):
                    if not self._write_sse(kind, payload):
                        return
                return
            return self._json_response({"error": {"message": str(e), "type": "upstream_error"}}, 502)

        if not stream:
            try:
                raw = upstream.read().decode("utf-8", "replace")
                chat = json.loads(raw)
            except Exception as e:
                return self._json_response({"error": {"message": f"上游响应解析失败: {e}", "type": "upstream_error"}}, 502)
            if isinstance(chat, dict) and chat.get("error"):
                return self._json_response(chat, 502)
            return self._json_response(responses.openai_to_response(chat, model), 200)

        self._start_sse()
        writer = responses.ResponsesStream(model)
        try:
            for kind, payload in writer.events(upstream):
                if not self._write_sse(kind, payload):
                    return
        finally:
            try:
                upstream.close()
            except Exception:
                pass

    def _start_sse(self):
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        media_route = None
        if path in ("/v1/responses", "/responses"):
            media_route = self._handle_responses
        elif path in ("/v1/images/generations", "/images/generations"):
            media_route = self._handle_image
        elif path in ("/v1/videos/generations", "/videos/generations"):
            media_route = self._handle_video
        elif path in ("/v1/audio/speech", "/audio/speech"):
            media_route = self._handle_speech

        if media_route is None and not (
            path.endswith("/chat/completions") or path.endswith("/completions")
        ):
            return self._json_response({
                "error": {
                    "message": f"Endpoint not found: {path}",
                    "type": "invalid_request_error"
                }
            }, 404)

        body = self._read_json_body()
        if body is None:
            return
        if media_route is not None:
            return media_route(body)

        raw_model = body.get("model") or DEFAULT_MODEL
        messages = body.get("messages", [])
        want_stream = bool(body.get("stream", False))

        extra_params = {}
        for k in (
            "temperature", "top_p", "max_tokens", "tools", "tool_choice",
            "stop", "presence_penalty", "frequency_penalty", "seed",
            "parallel_tool_calls", "reasoning_effort", "thinking",
        ):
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
                    self.wfile.write(f"data: {json.dumps(fallback_chunk)}\n\n".encode("utf-8"))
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

def _display_host():
    return "127.0.0.1" if HOST in ("", "0.0.0.0", "::") else HOST

def run_server():
    """启动 HTTP 2API 服务"""
    configure_logging()
    lock_path, lock_owner = _acquire_instance_lock(PORT, HOST)
    if not lock_path:
        logger.error("端口 %s 已有实例在启动或运行（pid %s）", PORT, lock_owner or "unknown")
        logger.info("查看后台状态: uv run dumate2api status；停止: uv run dumate2api stop；或换 --port")
        return 1
    creds = discover_credentials()
    port_alive = get_dumate_backend_port()
    edition_name = "企业版 (Enterprise)" if creds["is_enterprise"] else "个人版 (Personal)"
    creds_ok = bool(creds['account_id'])
    if creds_ok:
        creds_info = f"""✅ 成功匹配 Account ID: {creds['account_id'][:12]}... （{creds['tenant_name']} / {creds['display_name']}）"""
    else:
        creds_info = "⚠️ 未发现账号"
    backend_status = (
        f"✅ 后端在线 (端口: {port_alive})" if port_alive
        else "⏳ 未启动 (调用时自动自愈拉起)"
    )

    logger.info("=" * 65)
    logger.info("  🚀 百度搭子 Dumate2api (个人版 & 企业版 双模支持)")
    logger.info("=" * 65)
    logger.info("  • 监听地址: http://%s:%s", _display_host(), PORT)
    logger.info("  • 绑定 IP: %s", HOST)
    logger.info("  • 运行模式: %s [模式设置: %s]", edition_name, EDITION_MODE)
    logger.info("  • 搭子状态: %s", backend_status)
    logger.info("  • 凭证探测: %s", creds_info)
    if creds["is_enterprise"]:
        live_ok = AESGCM is not None and bool(creds.get("enterprise_base_url"))
        live_text = "✅ 可用 (直连租户域)" if live_ok else "⚠️ 不可用，仅客户端缓存 (pip install cryptography)"
        logger.info("  • 实时余额: %s", live_text)
    logger.info("-" * 65)
    models = get_available_models()
    logger.info("  可用模型 (%s):", len(models))
    for m in models:
        logger.info("    - %-24s %s", m["id"], m.get("name") or "")
    logger.info("-" * 65)
    logger.info("  接口清单:")
    base_url = f"http://{_display_host()}:{PORT}"
    for method, path, note in (
        ("GET", "/v1/models", ""),
        ("POST", "/v1/chat/completions", ""),
        ("POST", "/v1/responses", "(Codex / Responses API)"),
        ("GET", "/v1/user/balance", ""),
        ("GET", "/v1/usage", ""),
        ("POST", "/v1/images/generations", ""),
        ("POST", "/v1/audio/speech", ""),
        ("POST", "/v1/videos/generations", ""),
        ("GET", "/health", ""),
    ):
        logger.info("    %-4s %s%s %s", method, base_url, path, note)
    logger.info("=" * 65)

    try:
        server = ThreadingHTTPServer((HOST, PORT), DumateProxyHandler)
    except OSError as exc:
        logger.error("监听 %s:%s 失败: %s", HOST, PORT, exc)
        logger.info("查看后台状态: uv run dumate2api status")
        logger.info("停止已有实例: uv run dumate2api stop（或换一个 --port）")
        _release_instance_lock(lock_path)
        return 1

    runtime_file = os.environ.get("DUMATE_RUNTIME_FILE") or ""
    instance_id = os.environ.get("DUMATE_INSTANCE_ID") or ""
    if runtime_file:
        try:
            os.makedirs(os.path.dirname(runtime_file) or ".", exist_ok=True)
            runtime = {
                "pid": os.getpid(),
                "host": HOST,
                "port": int(PORT),
                "instance": instance_id,
                "started_at": int(time.time()),
            }
            tmp = f"{runtime_file}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(runtime, handle, ensure_ascii=False, indent=1)
            os.replace(tmp, runtime_file)
        except Exception as exc:
            logger.warning("写入运行状态失败: %s", exc)

    logger.info("服务已启动: %s", base_url)
    logger.info("后台运行: uv run dumate2api start --host %s --port %s", HOST, PORT)
    logger.info("状态/停止/重启: uv run dumate2api status | stop | restart")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("服务已停止")
    finally:
        server.server_close()
        if runtime_file:
            try:
                os.remove(runtime_file)
            except Exception:
                pass
        _release_instance_lock(lock_path)

# ==================== CLI 命令行交互模式 ====================

def run_cli(args):
    """运行终端 CLI 命令行"""
    prompt = args.prompt
    if not prompt and not sys.stdin.isatty():
        prompt = sys.stdin.read().strip()

    model = args.model or DEFAULT_MODEL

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
            logger.error("执行失败: %s", e)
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
    logger.info("百度搭子 Dumate2api MCP Server starting via stdio...")

    def send_response(obj):
        out = json.dumps(obj, ensure_ascii=False)
        sys.stdout.write(f"{out}\n")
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
                        "version": VERSION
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
                            "description": "调用百度千帆搭子 (DuMate) 进行高深度编程、推理与长文本分析",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "prompt": {
                                        "type": "string",
                                        "description": "用户提示词或问题"
                                    },
                                    "model": {
                                        "type": "string",
                                        "description": f"上游真实模型 ID，先用 list_models 查询 (默认 {DEFAULT_MODEL})"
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
                            "description": "实时查询当前 DuMate 账号可用的模型清单与上下文特性",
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
                info_text = json.dumps(get_available_models(), ensure_ascii=False, indent=2)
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
                    "account_id": creds["account_id"],
                    "models": [m["id"] for m in get_available_models()]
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
                model = args.get("model") or DEFAULT_MODEL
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

# ==================== 后台运行管理 ====================

def _lock_path(port):
    return os.path.join(RUN_DIR, f"server-{int(port)}.lock")

def _read_lock_info(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = handle.read().strip()
    except Exception:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    try:
        return {"pid": int(raw)}
    except Exception:
        return {}

def _read_lock_pid(path):
    info = _read_lock_info(path)
    try:
        return int(info.get("pid"))
    except (TypeError, ValueError):
        return None

def _instance_lock_owner(port):
    """返回仍然存活的启动/运行实例 PID；顺手清掉崩溃留下的死锁。"""
    path = _lock_path(port)
    pid = _read_lock_pid(path)
    if pid and _pid_alive(pid):
        return pid
    if pid is not None:
        try:
            os.remove(path)
        except Exception:
            pass
    return None

def _scan_instance_locks():
    """当前仍然存活的实例锁（供没有 state/runtime 的前台实例使用）。"""
    found = []
    try:
        files = glob.glob(os.path.join(RUN_DIR, "server-*.lock"))
    except Exception:
        return found
    for path in files:
        try:
            port = int(os.path.basename(path)[len("server-"):-len(".lock")])
        except Exception:
            continue
        lock_info = _read_lock_info(path)
        pid = lock_info.get("pid")
        if pid and _pid_alive(pid):
            found.append({
                "port": lock_info.get("port") or port,
                "pid": pid,
                "host": lock_info.get("host") or HOST,
            })
        elif pid is not None:
            try:
                os.remove(path)
            except Exception:
                pass
    return found

def _acquire_instance_lock(port, host=HOST):
    """O_EXCL 原子抢占端口启动锁，避免两个实例同时 boot。"""
    os.makedirs(RUN_DIR, exist_ok=True)
    path = _lock_path(port)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "host": host, "port": int(port)}, handle)
            return path, None
        except FileExistsError:
            owner = _read_lock_pid(path)
            if owner and _pid_alive(owner):
                return None, owner
            try:
                os.remove(path)
            except Exception:
                return None, owner
    return None, _read_lock_pid(path)

def _release_instance_lock(path):
    if not path:
        return
    try:
        if _read_lock_pid(path) == os.getpid():
            os.remove(path)
    except Exception:
        pass

def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

def _read_state():
    return _read_json(_STATE_FILE)

def _read_runtime():
    return _read_json(_RUNTIME_FILE)

def _write_state(state):
    os.makedirs(RUN_DIR, exist_ok=True)
    tmp = f"{_STATE_FILE}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, _STATE_FILE)

def _clear_state():
    legacy_pid = os.path.join(RUN_DIR, "dumate2api.pid")
    for path in (_STATE_FILE, _RUNTIME_FILE, legacy_pid):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except Exception:
            pass

def _pid_alive(pid):
    """只探测，绝不发送信号。

    Windows 上 ``os.kill(pid, 0)`` 不是 POSIX 的“空信号”：CPython 会走
    TerminateProcess，等于直接把目标进程杀掉。这里改用
    OpenProcess + GetExitCodeProcess，避免 status/start 把自己刚拉起的
    服务或锁持有者杀掉。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            ERROR_ACCESS_DENIED = 5
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return ctypes.get_last_error() == ERROR_ACCESS_DENIED
            try:
                code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False

def _port_in_use(host, port, timeout=0.6):
    target = "127.0.0.1" if str(host) in ("", "0.0.0.0", "::") else str(host)
    try:
        with socket.create_connection((target, int(port)), timeout=timeout):
            return True
    except Exception:
        return False

def _daemon_info():
    """以服务进程自己写的 runtime 为准，state 只是 start 的副本。

    旧实现混用 pid 文件，会拿到 `uv run ... start` 的包装进程；现在
    state/runtime 都记录真正 bind 端口后的进程 PID。
    """
    state = _read_state()
    runtime = _read_runtime()
    pid = None
    source = runtime
    for candidate in (runtime.get("pid"), state.get("pid")):
        if candidate and _pid_alive(candidate):
            pid = int(candidate)
            source = runtime if candidate == runtime.get("pid") else state
            break
    host = source.get("host") or state.get("host") or HOST
    port = source.get("port") or state.get("port") or PORT
    log = state.get("log") or ""
    if not pid:
        for lock in _scan_instance_locks():
            pid = lock["pid"]
            port = lock["port"]
            host = lock.get("host") or host
            source = {}
            break
    listening = _port_in_use(host, port)
    return {
        "running": bool(pid),
        "pid": pid,
        "host": host,
        "port": int(port),
        "log": log,
        "listening": listening,
        "instance": source.get("instance") or state.get("instance") or "",
    }

def _tail(path, limit=2000):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        return data[-limit:].decode("utf-8", "replace")
    except Exception:
        return ""

def _detach_kwargs():
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}

def start_daemon(host, port, log_file=None):
    info = _daemon_info()
    if info["running"]:
        if int(info["port"]) == int(port):
            print(f"已在运行: pid {info['pid']}，{info['host']}:{info['port']}")
            print("查看/重启/停止: uv run dumate2api status | restart | stop")
        else:
            print(f"已有实例在运行: pid {info['pid']}，{info['host']}:{info['port']}")
            print("同一时刻只管理一个后台实例；先 stop，或使用该端口")
        return 0
    lock_owner = _instance_lock_owner(port)
    if lock_owner:
        print(f"端口 {port} 已有实例在启动或运行（pid {lock_owner}）")
        print("先执行 uv run dumate2api status / stop，或换一个 --port")
        return 1
    if _port_in_use(host, port):
        print(f"端口 {host}:{port} 已在监听（可能是前台 server 或其它进程）")
        print("先执行 uv run dumate2api status / stop，或换一个 --port")
        return 1

    log_path = log_file or os.environ.get("DUMATE_LOG_FILE") \
        or os.path.join(LOG_DIR, "server.log")
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    os.makedirs(RUN_DIR, exist_ok=True)
    _clear_state()
    instance_id = uuid.uuid4().hex
    cmd = [sys.executable, "-m", "dumate2api", "server",
           "--host", str(host), "--port", str(port)]
    env = dict(os.environ)
    env["DUMATE_RUNTIME_FILE"] = _RUNTIME_FILE
    env["DUMATE_INSTANCE_ID"] = instance_id
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("DUMATE_LOG_ENCODING", LOG_ENCODING)
    env.pop("DUMATE_LOG_FILE", None)
    env.pop("DUMATE_PID_FILE", None)
    env["DUMATE_HOST"] = str(host)
    try:
        log_handle = open(log_path, "ab", buffering=0)
        process = subprocess.Popen(
            cmd,
            cwd=os.getcwd(),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            **_detach_kwargs(),
        )
    except Exception as exc:
        print(f"启动失败: {exc}")
        return 1
    finally:
        try:
            log_handle.close()
        except Exception:
            pass

    runtime = {}
    deadline = time.time() + 45
    while time.time() < deadline:
        runtime = _read_runtime()
        if runtime.get("instance") == instance_id and _pid_alive(runtime.get("pid")):
            break
        if process.poll() is not None:
            break
        time.sleep(0.25)

    if runtime.get("instance") == instance_id and _pid_alive(runtime.get("pid")):
        pid = int(runtime["pid"])
        host = runtime.get("host") or host
        port = runtime.get("port") or port
        listening = _port_in_use(host, port)
    elif process.poll() is None and _port_in_use(host, port):
        # 兼容没有写 runtime 的旧版本；仍以能 bind 端口的服务进程为准
        pid = process.pid
        listening = True
    else:
        if process.poll() is None:
            process.terminate()
        _clear_state()
        print(f"启动失败（进程未就绪），日志: {log_path}")
        tail = _tail(log_path).strip()
        if tail:
            print(tail)
        return 1

    _write_state({
        "pid": pid,
        "host": host,
        "port": int(port),
        "log": log_path,
        "instance": instance_id,
        "started_at": int(time.time()),
        "listening": listening,
    })
    print(f"已启动: pid {pid}，监听 {host}:{port}")
    print(f"日志: {log_path}")
    print("状态/停止/重启: uv run dumate2api status | stop | restart")
    return 0

def stop_daemon():
    info = _daemon_info()
    if not info["running"]:
        if info["listening"]:
            _clear_state()
            print(f"端口 {info['host']}:{info['port']} 已在监听，但未找到服务 PID")
            print("可能是前台 server 或其它进程，请手动停止，或换端口后重新 start")
            return 1
        _clear_state()
        print("未运行")
        return 0
    pid = info["pid"]
    try:
        os.kill(int(pid), signal.SIGTERM)
    except Exception as exc:
        print(f"停止失败: {exc}")
        return 1
    deadline = time.time() + 10
    while time.time() < deadline and _pid_alive(pid):
        time.sleep(0.2)
    if _pid_alive(pid):
        try:
            os.kill(int(pid), getattr(signal, "SIGKILL", signal.SIGTERM))
        except Exception:
            pass
        time.sleep(0.3)
    try:
        os.remove(_lock_path(info["port"]))
    except Exception:
        pass
    _clear_state()
    print(f"已停止: pid {pid}")
    return 0

def restart_daemon(host=None, port=None, log_file=None):
    info = _daemon_info()
    if info["running"]:
        stop_daemon()
    host = host or info.get("host") or HOST
    port = port or info.get("port") or PORT
    log_file = log_file or info.get("log")
    return start_daemon(host, port, log_file)

def status_daemon(as_json=False):
    info = _daemon_info()
    info["running"] = bool(info["running"])
    if as_json:
        print(json.dumps(info, ensure_ascii=False))
    elif info["running"]:
        print(f"运行中: pid {info['pid']}，{info['host']}:{info['port']}")
        if not info["listening"]:
            print("警告: 进程存在但端口未监听（可能正在启动或异常）")
        if info["log"]:
            print(f"日志: {info['log']}")
    elif info["listening"]:
        print(f"端口 {info['host']}:{info['port']} 在监听，但未找到服务 PID")
        print("可能是前台 server 或其它进程")
    else:
        print("未运行")
    return 0 if info["running"] else 1

# ==================== 统一主入口 ====================

def main():
    global PORT, HOST
    _ensure_utf8_streams()
    configure_logging()
    parser = argparse.ArgumentParser(
        description="百度搭子 Dumate2api: 百度千帆搭子 (DuMate.app) OpenAI 兼容 2API / CLI / MCP 三模服务",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="运行模式")

    server_parser = subparsers.add_parser("server", help="前台启动 HTTP 2API 服务")
    server_parser.add_argument("-H", "--host", default=HOST, help=f"绑定 IP (默认 {HOST})")
    server_parser.add_argument("-p", "--port", type=int, default=PORT, help=f"监听端口 (默认 {PORT})")

    start_parser = subparsers.add_parser("start", help="后台启动 HTTP 服务")
    start_parser.add_argument("-H", "--host", default=HOST, help=f"绑定 IP (默认 {HOST})")
    start_parser.add_argument("-p", "--port", type=int, default=PORT, help=f"监听端口 (默认 {PORT})")
    start_parser.add_argument("--log-file", default=None, help="日志文件（默认 data/logs/server.log）")

    subparsers.add_parser("stop", help="停止后台服务")
    restart_parser = subparsers.add_parser("restart", help="重启后台服务")
    restart_parser.add_argument("-H", "--host", default=None, help="沿用上次或默认绑定 IP")
    restart_parser.add_argument("-p", "--port", type=int, default=None, help="沿用上次或默认端口")
    restart_parser.add_argument("--log-file", default=None, help="沿用上次或默认日志文件")
    status_parser = subparsers.add_parser("status", help="查看后台服务状态")
    status_parser.add_argument("--json", action="store_true", help="输出 JSON")

    cli_parser = subparsers.add_parser("cli", help="以终端命令行方式直接发起对话")
    cli_parser.add_argument("prompt", nargs="?", default="", help="提问内容 (为空则进入交互式对话，也支持标准输入管道)")
    cli_parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"指定模型 ID (默认 {DEFAULT_MODEL})")
    cli_parser.add_argument("-s", "--system", default="", help="指定系统指令 (System Prompt)")
    cli_parser.add_argument("--no-stream", action="store_true", help="禁用流式打字输出，一次性打印结果")

    subparsers.add_parser("mcp", help="以标准 Stdio Model Context Protocol (MCP) Server 模式启动")

    parser.add_argument("--mcp", action="store_true", help="以标准 Stdio MCP Server 模式启动")
    parser.add_argument("-H", "--host", default=HOST, help=f"HTTP 服务绑定 IP (默认 {HOST})")
    parser.add_argument("-p", "--port", type=int, default=PORT, help=f"HTTP 服务监听端口 (默认 {PORT})")

    parsed_args = parser.parse_args()

    if parsed_args.mcp or parsed_args.subcommand == "mcp":
        run_mcp()
    elif parsed_args.subcommand == "cli":
        run_cli(parsed_args)
    elif parsed_args.subcommand == "start":
        return start_daemon(parsed_args.host, parsed_args.port, parsed_args.log_file)
    elif parsed_args.subcommand == "stop":
        return stop_daemon()
    elif parsed_args.subcommand == "restart":
        return restart_daemon(parsed_args.host, parsed_args.port, parsed_args.log_file)
    elif parsed_args.subcommand == "status":
        return status_daemon(parsed_args.json)
    else:
        HOST = parsed_args.host
        PORT = parsed_args.port
        return run_server()

if __name__ == "__main__":
    main()
