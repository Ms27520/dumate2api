"""按模型钳制 max_tokens，并从上游 400 错误体自学习上限。

此前把客户端 max_tokens 原样透传：GLM 系上限 131072，客户端填 200000 会
400；DeepSeek 系允许 393216，统一压到 131072 又白砍。这里三级取值：

1. 自学习文件（最近一次 400 错误体声明的范围）
2. 模型目录声明的输出上限（`/v1/models` 的 limit.output）
3. 内置实测表 / 全局 `DUMATE_MAX_MAX_TOKENS`
"""

import json
import os
import re

DATA_DIR = os.environ.get("DUMATE_DATA_DIR") or os.path.join(os.getcwd(), "data")
TTL_SECONDS = 7 * 24 * 3600

# 实测输出上限（键用 models.dev 规范 ID 与上游 ID 都登记一份）
OUTPUT_CAPS = {
    "dm-auto-model/text.L0": 393216,
    "model-text": 393216,
    "dm-auto-model/mm.L0": 393216,
    "dm-auto-model/mm.L2": 393216,
    "dm-auto-model/text.L1": 2000000,
    "dm-auto-model/text.L2": 131072,
    "glm-5": 131072,
    "kimi-k3": 1048576,
    "kimi-k3.1-pro": 1048576,
    "kimi-k31": 1048576,
}

RANGE_PATTERNS = (
    re.compile(r"max_tokens range is \[1,\s*(\d+)\s*\]", re.I),
    re.compile(r"限制数值范围\[1,(\d+)\]"),
    re.compile(r"Range of max_tokens should be \[1,\s*(\d+)\s*\]", re.I),
)


def caps_file():
    override = os.environ.get("DUMATE_CAPS_FILE")
    if override:
        return override
    return os.path.join(DATA_DIR, "dumate-caps.json")


def load_caps():
    try:
        with open(caps_file(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return {}
    result = {}
    now = __import__("time").time()
    for model, entry in (data or {}).items():
        if isinstance(entry, dict):
            value = entry.get("cap")
            seen = entry.get("at") or 0
            if isinstance(value, int) and value > 0 and now - seen < TTL_SECONDS:
                result[model] = value
        elif isinstance(entry, int) and entry > 0:
            result[model] = entry
    return result


def save_caps(data):
    path = caps_file()
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        # 记不上限只影响下次钳制，不影响主流程
        pass


def parse_cap(text):
    source = str(text or "")
    for pattern in RANGE_PATTERNS:
        match = pattern.search(source)
        if match:
            return int(match.group(1))
    return None


def learn(model, error_text):
    """从 400 错误体学习上限；认不出返回 None。"""
    cap = parse_cap(error_text)
    if not cap or not model:
        return None
    data = load_caps()
    data[str(model)] = cap
    save_caps(data)
    return cap


def cap_of(model, catalog_caps=None):
    """取该模型的输出上限；都没有返回 None（不钳制）。"""
    model = str(model or "")
    learned = load_caps()
    if model in learned:
        return learned[model]
    if catalog_caps:
        for key in (model, model.lower()):
            value = catalog_caps.get(key)
            if value:
                return int(value)
    if model in OUTPUT_CAPS:
        return OUTPUT_CAPS[model]
    global_cap = int(os.environ.get("DUMATE_MAX_MAX_TOKENS") or 0)
    return global_cap or None


def clamp(model, max_tokens, catalog_caps=None):
    """把客户端 max_tokens 压到该模型上限内。返回 (值, 上限, 是否钳制)。"""
    cap = cap_of(model, catalog_caps)
    if not cap:
        return max_tokens, None, False
    try:
        value = int(max_tokens)
    except (TypeError, ValueError):
        return max_tokens, cap, False
    if value > cap:
        return cap, cap, True
    return value, cap, False