"""搭子工具端点（生图 / 改图 / TTS / 文生视频）。

这些接口挂在 `dumate-svc.baidu.com/gateway/v2/tools/dumate/*`，凭证是网页
token（企业版租户域 user_token / 个人版 app token），请求头必须带
`X-Appbuilder-From: openclaw`；企业版还要 `X-Dumate-Prd-Source: enterprise`
（实测缺这一头 401 `Incorrect API Key`）。

模块只做「请求形状 + 异步任务轮询 + 二进制下载」，token 由调用方注入，
不在这里建第二份凭证缓存。
"""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import net

GATEWAY_HOST = os.environ.get("DUMATE_GATEWAY_HOST") or "dumate-svc.baidu.com"
GATEWAY_BASE = f"https://{GATEWAY_HOST}/gateway"
HTTP_TIMEOUT = int(os.environ.get("DUMATE_MEDIA_HTTP_TIMEOUT") or 60)
POLL_TIMEOUT_MS = max(5000, int(os.environ.get("DUMATE_MEDIA_POLL_TIMEOUT_MS") or 120000))
POLL_INTERVAL_MS = max(500, int(os.environ.get("DUMATE_MEDIA_POLL_INTERVAL_MS") or 1500))
VIDEO_POLL_TIMEOUT_MS = max(30000, int(os.environ.get("DUMATE_MEDIA_VIDEO_POLL_TIMEOUT_MS") or 900000))
VIDEO_POLL_INTERVAL_MS = max(1000, int(os.environ.get("DUMATE_MEDIA_VIDEO_POLL_INTERVAL_MS") or 10000))

IMAGE_ENDPOINTS = {
    "dumate-image2.2": "/v2/tools/dumate/image_generate_v3/async",
    "dumate-image2.1": "/v2/tools/dumate/image_generate_v2/async",
    "dumate-image1.2": "/v2/tools/dumate/image_generate/async",
    "dumate-image0.1": "/beta/image/qianfan-image-v1",
}
DEFAULT_IMAGE_MODEL = "dumate-image2.2"
TTS_PATH = "/v2/tools/dumate/t2a_v2/sync"
DEFAULT_TTS_MODEL = "dumate-tts"
VIDEO_PATH = "/v2/tools/dumate/video_generate/async"
DEFAULT_VIDEO_MODEL = "dumate-video2.9"
VIDEO_MODELS = ("dumate-video2.9", "dumate-video3.0")

VOICE_MAP = {
    "alloy": "Chinese (Mandarin)_Gentle_Youth",
    "echo": "Chinese (Mandarin)_Radio_Host",
    "fable": "Chinese (Mandarin)_Gentle_Senior",
    "onyx": "Chinese (Mandarin)_Radio_Host",
    "nova": "Chinese (Mandarin)_Sweet_Lady",
    "shimmer": "Chinese (Mandarin)_Sweet_Lady",
}
DEFAULT_VOICE = "Chinese (Mandarin)_Sweet_Lady"
AUDIO_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "pcm": "audio/L16", "ogg": "audio/ogg"}


def _text_error(result):
    if not result:
        return "上游无响应"
    if result.get("error"):
        return result["error"]
    body = " ".join(str(result.get("raw") or "").split())
    return body[:200] if body else f"HTTP {result.get('status')}"


def request_json(token, method, path, body=None, timeout=HTTP_TIMEOUT, extra_headers=None):
    """带 token 的 JSON 请求。返回 {status,json,raw,error}，网络错误 status=0。"""
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        GATEWAY_BASE + path,
        data=payload,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Appbuilder-From": "openclaw",
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(extra_headers or {}),
        },
    )
    try:
        with net.system().open(request, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return {"status": exc.code, "json": json.loads(raw), "raw": raw}
        except Exception:
            return {"status": exc.code, "json": None, "raw": raw, "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"status": 0, "json": None, "raw": "", "error": str(exc)}
    try:
        return {"status": status, "json": json.loads(raw), "raw": raw}
    except Exception:
        return {"status": status, "json": None, "raw": raw, "error": raw[:200] or "非 JSON 响应"}


def download(url, timeout=HTTP_TIMEOUT):
    """下载图片/音频/视频。返回 {ok,buffer,content_type} 或 {ok:false,error}。"""
    try:
        with net.system().open(urllib.request.Request(url, method="GET"), timeout=timeout) as resp:
            return {
                "ok": True,
                "buffer": resp.read(),
                "content_type": resp.headers.get("Content-Type") or "",
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _sleep(ms):
    time.sleep(ms / 1000.0)


def normalize_image_model(name):
    raw = str(name or "").strip().removeprefix("dumate/")
    if raw in IMAGE_ENDPOINTS:
        return raw
    for key in IMAGE_ENDPOINTS:
        if key.lower() == raw.lower():
            return key
    return DEFAULT_IMAGE_MODEL


def normalize_video_model(name):
    raw = str(name or "").strip().removeprefix("dumate/")
    for key in VIDEO_MODELS:
        if key.lower() == raw.lower():
            return key
    return DEFAULT_VIDEO_MODEL


def build_image_payload(options=None):
    o = options or {}
    prompt = str(o.get("prompt") or "").strip()
    if not prompt:
        return {"error": "prompt 不能为空"}
    model = normalize_image_model(o.get("model"))
    try:
        count = int(o.get("n") or 1)
    except (TypeError, ValueError):
        count = 1
    payload = {
        "query": prompt,
        "model": model,
        "quality": "high" if str(o.get("quality") or "").lower() == "high" else "low",
        "maxImagesNum": min(4, max(1, count)),
    }
    size = str(o.get("size") or "").strip()
    if size and all(part.isdigit() for part in size.lower().split("x")) and size.count("x") == 1:
        payload["size"] = size
    else:
        payload["resolution"] = size.upper() if size.upper() in ("1K", "2K", "4K") else "2K"
        payload["aspectRatio"] = "1:1"
    image_urls = o.get("image_urls")
    if isinstance(image_urls, list) and image_urls:
        payload["imageUrls"] = image_urls
    return {"model": model, "path": IMAGE_ENDPOINTS[model], "payload": payload}


def build_tts_payload(options=None):
    o = options or {}
    text = str(o.get("input") or "").strip()
    if not text:
        return {"error": "input 不能为空"}
    fmt = str(o.get("response_format") or o.get("format") or "mp3").lower()
    if fmt not in AUDIO_TYPES:
        return {"error": f"不支持的 response_format: {fmt}"}
    try:
        speed = min(2.0, max(0.5, float(o.get("speed") or 1)))
    except (TypeError, ValueError):
        speed = 1.0
    voice_raw = str(o.get("voice") or "").strip()
    voice = VOICE_MAP.get(voice_raw.lower()) or voice_raw or DEFAULT_VOICE
    return {
        "format": fmt,
        "payload": {
            "model": str(o.get("model") or DEFAULT_TTS_MODEL).removeprefix("dumate/") or DEFAULT_TTS_MODEL,
            "text": text,
            "stream": False,
            "voice_setting": {"voice_id": voice, "speed": speed, "vol": 1, "pitch": 0},
            "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": fmt, "channel": 1},
            "subtitle_enable": False,
            "output_format": "url",
        },
    }


def build_video_payload(options=None):
    o = options or {}
    prompt = str(o.get("prompt") or "").strip()
    if not prompt:
        return {"error": "prompt 不能为空"}
    model = normalize_video_model(o.get("model"))
    return {
        "model": model,
        "path": VIDEO_PATH,
        "payload": {"query": prompt, "prompt": prompt, "model": model, "model_parameters": {"prompt": prompt}},
    }


def _task_id_of(response_json):
    if not isinstance(response_json, dict):
        return None
    data = response_json.get("data")
    return (
        (data or {}).get("task_id")
        if isinstance(data, dict)
        else None
    ) or response_json.get("task_id")


def _submit_ok(response):
    if response["status"] != 200 or not response.get("json"):
        return {"ok": False, "status": response["status"] or 502, "error": _text_error(response)}
    payload = response["json"]
    code = payload.get("code")
    if code is not None and str(code) != "0":
        return {"ok": False, "status": 400, "error": payload.get("message") or f"upstream code {code}"}
    task_id = _task_id_of(payload)
    if not task_id:
        return {"ok": False, "status": 502, "error": "上游未返回 task_id"}
    return {"ok": True, "task_id": task_id}


def poll_image(token, path, task_id, extra_headers=None):
    deadline = time.time() + POLL_TIMEOUT_MS / 1000.0
    last = None
    while time.time() < deadline:
        query = request_json(
            token, "GET", f"{path}?task_id={urllib.parse.quote(str(task_id))}", timeout=30, extra_headers=extra_headers
        )
        if query["status"] == 200 and query.get("json"):
            last = query["json"]
            urls = [u for u in (last.get("imageUrls") or []) if u]
            if urls:
                return {"ok": True, "urls": urls}
            status = str(last.get("status") or "").lower()
            if any(word in status for word in ("fail", "error", "reject")):
                return {"ok": False, "status": 400, "error": f"生图失败: {last.get('message') or status}"}
        _sleep(POLL_INTERVAL_MS)
    detail = json.dumps(last)[:120] if last else ""
    return {"ok": False, "status": 504, "error": f"生图超时（{POLL_TIMEOUT_MS // 1000}s）{detail}"}


def generate_image(token, options=None, extra_headers=None):
    built = build_image_payload(options)
    if built.get("error"):
        return {"ok": False, "status": 400, "error": built["error"]}
    model, path, payload = built["model"], built["path"], built["payload"]
    submit = _submit_ok(request_json(token, "POST", path, payload, extra_headers=extra_headers))
    if not submit["ok"]:
        return submit
    polled = poll_image(token, path, submit["task_id"], extra_headers)
    if not polled["ok"]:
        return polled
    urls = polled["urls"]
    if str((options or {}).get("response_format") or "url") == "b64_json":
        data = []
        for url in urls:
            got = download(url)
            if not got["ok"]:
                return {"ok": False, "status": 502, "error": f"下载图片失败: {got['error']}"}
            data.append({"b64_json": base64.b64encode(got["buffer"]).decode()})
        return {"ok": True, "model": model, "created": int(time.time()), "data": data}
    return {"ok": True, "model": model, "created": int(time.time()), "data": [{"url": u} for u in urls]}


def poll_video(token, path, task_id, extra_headers=None):
    deadline = time.time() + VIDEO_POLL_TIMEOUT_MS / 1000.0
    last = None
    while time.time() < deadline:
        query = request_json(
            token, "GET", f"{path}?task_id={urllib.parse.quote(str(task_id))}", timeout=30, extra_headers=extra_headers
        )
        if query["status"] == 200 and query.get("json"):
            last = query["json"]
            data = last.get("data") or last
            status = str(data.get("task_status") or last.get("task_status") or last.get("status") or "").lower()
            result = (data.get("task_result") or {}) if isinstance(data, dict) else {}
            raw_urls = result.get("videos") if isinstance(result, dict) else None
            if not isinstance(raw_urls, list):
                raw_urls = data.get("videoUrls") or []
            urls = [
                v if isinstance(v, str) else str((v or {}).get("url") or (v or {}).get("video_url") or "")
                for v in raw_urls
            ]
            urls = [u for u in urls if u]
            if urls:
                return {"ok": True, "urls": urls, "task_id": task_id}
            if status == "succeed":
                return {"ok": False, "status": 502, "error": "上游任务成功但没有返回视频地址", "task_id": task_id}
            if any(word in status for word in ("fail", "error", "reject")):
                return {
                    "ok": False,
                    "status": 400,
                    "error": f"视频生成失败: {data.get('task_status_msg') or last.get('message') or status}",
                    "task_id": task_id,
                }
        _sleep(VIDEO_POLL_INTERVAL_MS)
    detail = json.dumps(last)[:160] if last else ""
    return {
        "ok": False,
        "status": 504,
        "error": f"视频生成超时（{VIDEO_POLL_TIMEOUT_MS // 1000}s，任务仍在上游继续）{detail}",
        "task_id": task_id,
    }


def generate_video(token, options=None, extra_headers=None):
    built = build_video_payload(options)
    if built.get("error"):
        return {"ok": False, "status": 400, "error": built["error"]}
    model, path, payload = built["model"], built["path"], built["payload"]
    submit = _submit_ok(request_json(token, "POST", path, payload, timeout=HTTP_TIMEOUT, extra_headers=extra_headers))
    if not submit["ok"]:
        return submit
    polled = poll_video(token, path, submit["task_id"], extra_headers)
    if not polled["ok"]:
        return polled
    return {
        "ok": True,
        "model": model,
        "created": int(time.time()),
        "data": [{"url": u} for u in polled["urls"]],
        "task_id": submit["task_id"],
    }


def synthesize_speech(token, options=None, extra_headers=None):
    built = build_tts_payload(options)
    if built.get("error"):
        return {"ok": False, "status": 400, "error": built["error"]}
    fmt = built["format"]
    response = request_json(token, "POST", TTS_PATH, built["payload"], timeout=120, extra_headers=extra_headers)
    if response["status"] != 200 or not response.get("json"):
        return {"ok": False, "status": response["status"] or 502, "error": _text_error(response)}
    base = (response["json"].get("base_resp") or {})
    if int(base.get("status_code") or 0) != 0:
        return {"ok": False, "status": 400, "error": f"TTS 失败: {base.get('status_msg') or base.get('status_code')}"}
    audio = ((response["json"].get("data") or {}).get("audio"))
    if not audio:
        return {"ok": False, "status": 502, "error": "上游未返回音频"}
    audio = str(audio)
    if audio.startswith(("http://", "https://")):
        got = download(audio)
        if not got["ok"]:
            return {"ok": False, "status": 502, "error": f"下载音频失败: {got['error']}"}
        buffer = got["buffer"]
    elif all(ch in "0123456789abcdefABCDEF" for ch in audio) and len(audio) % 2 == 0:
        buffer = bytes.fromhex(audio)
    else:
        buffer = base64.b64decode(audio)
    if not buffer:
        return {"ok": False, "status": 502, "error": "音频内容为空"}
    return {"ok": True, "buffer": buffer, "content_type": AUDIO_TYPES[fmt], "format": fmt}