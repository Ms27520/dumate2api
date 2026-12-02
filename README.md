<div align="center">

# 百度搭子 Dumate2api 🚀

**将百度千帆“搭子”(DuMate.app) 本地推理能力转化为 100% OpenAI 兼容的极速 2API 代理服务**

### 个人版 (Personal) & 企业版 (Enterprise) 双模自适应支持

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-brightgreen.svg)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-managed-261230.svg)](https://docs.astral.sh/uv/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![OpenAI Compatible](https://img.shields.io/badge/OpenAI-100%25%20Compatible-00A67E?logo=openai&logoColor=white)](https://platform.openai.com/)

[English](#english) | [中文说明](#中文说明)

</div>

<!-- Schema.org JSON-LD for AI Search & GEO Optimization -->
```json
{
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  "name": "百度搭子 Dumate2api",
  "alternateName": "Dumate2API",
  "description": "High-performance OpenAI-compatible 2API bridge for Baidu Qianfan DuMate desktop app with Personal and Enterprise dual-edition auto-detection.",
  "applicationCategory": "DeveloperApplication",
  "operatingSystem": "Cross-platform (macOS, Windows, Docker)",
  "offers": { "@type": "Offer", "price": "0", "priceCurrency": "USD" },
  "keywords": "百度搭子, DuMate, Dumate2api, 百度千帆, DeepSeek-V4.1, Kimi-K3.1, 百度智能云, OpenAI API, 2API, OpenCode, Cursor"
}
```

---

<a name="中文说明"></a>
## ⚡ 10 秒快速开始

无需手动抓包或配置复杂 Key，本地运行搭子客户端后即可一键自适应启动：

```bash
git clone https://github.com/Ms27520/dumate2api.git
cd dumate2api

# 安装依赖（uv 会创建 .venv，包含企业版 cookie 解密所需的 cryptography）
uv sync

# 启动服务 (默认监听 http://127.0.0.1:8792，自动探测个人版/企业版与动态端口)
uv run dumate2api server
```

终端将自动侦测并展示就绪状态：
```text
  • 本地监听: http://127.0.0.1:8792
  • 运行模式: 个人版 / 企业版 (自动识别)
  • 搭子状态: ✅ 后端在线 (端口: 52710) | 断开时 headless 自愈（不弹窗）
```

> WSL 与 Windows 共用同一目录时，`.venv` 不能跨系统复用（Windows 的 uv 会生成
> `Scripts/python.exe`，WSL 里会报 `Input/output error`）。在 WSL 中改用独立环境：
> `UV_PROJECT_ENVIRONMENT=.venv-wsl uv sync`，之后同样加这个前缀运行命令。

绑定地址与后台运行：

```bash
# 前台：指定绑定 IP（默认 0.0.0.0；只给本机用可写 127.0.0.1）
uv run dumate2api server --host 127.0.0.1 --port 8792

# 后台：start / status / stop / restart（日志默认 data/logs/server.log）
uv run dumate2api start --host 0.0.0.0 --port 8792
uv run dumate2api status --json
uv run dumate2api restart
uv run dumate2api stop
```

后台模式的运行时状态在 `DUMATE_RUN_DIR`（默认 `data/run`）：`dumate2api.runtime.json`
由真正 bind 端口的服务进程写入，`status`/`stop` 以它为准（不再使用容易记录成
`uv run ... start` 包装进程的 `.pid`）。`start` 会检查实例锁与端口，已运行/正在启动
时直接拒绝；前台 `server` 启动日志也会提示对应的 `start/status/stop/restart` 命令。
日志在 `DUMATE_LOG_DIR`
（默认 `data/logs`）；日志级别由 `DUMATE_LOG_LEVEL` 控制，前台也可用
`DUMATE_LOG_FILE` 同时写文件。日志与管道输出统一 UTF-8（`DUMATE_LOG_ENCODING` 可覆盖）：
Windows 控制台自身仍按本地编码显示，但写入文件/重定向/后台日志始终是 UTF-8；
之前写入的 GBK 旧日志不会被自动转换，需要删除或另存。

项目结构（uv / src layout）：

```text
pyproject.toml / uv.lock     uv 管理的依赖与环境
src/dumate2api/app.py        HTTP / CLI / MCP 服务与桌面链路
src/dumate2api/media.py      生图 / TTS / 视频工具端点
src/dumate2api/caps.py       max_tokens 钳制与上游 400 自学习
src/dumate2api/net.py        本机直连 / 系统代理 opener
tests/                       pytest 单元测试（uv run pytest）
```

---

## 🎯 模型列表（实时同步 + models.dev 规范 ID）

`GET /v1/models` 直接读取 DuMate 客户端当前账号的模型目录（企业版走 `GET /global/model/list`），
并把上游被压掉的版本号恢复成 models.dev 的规范写法（`glm-53` → `glm-5.3`、
`deepseek-v41-flash` → `deepseek-v4.1-flash`）。返回的 `id` 可直接用于
`POST /v1/chat/completions`，代理会自动反解回 DuMate 上游真实 ID。

```bash
curl -s http://127.0.0.1:8792/v1/models | python3 -m json.tool
```

| DuMate 上游 ID | 对外（models.dev）ID |
|---|---|
| `glm-54` | `glm-5.4` |
| `glm-53` | `glm-5.3` |
| `glm-53-flash` | `glm-5.3-flash` |
| `kimi-k31` | `kimi-k3.1-pro` |
| `qwen4-max` | `qwen4-max` |
| `qwen38-flash` | `qwen3.8-flash` |
| `deepseek-v4-pro` | `deepseek-v4-pro` |
| `deepseek-v41-flash` | `deepseek-v4.1-flash` |

客户端目录不可用时，服务会回退到网关模型目录或内置静态列表，保证 `/v1/models` 始终可用。
需要覆盖映射（例如适配 models.dev 的别名）时设置 `DUMATE_MODEL_ID_MAP`。

> **models.dev 覆盖提示**：`glm-5.3`、`glm-5.3-flash`、`kimi-k3.1-pro`、`qwen3.8-flash`、
> `qwen4-max`、`deepseek-v4-pro` 可按原厂条目匹配；`deepseek-v4.1-flash` 在原厂 `deepseek`
> 名下暂无独立条目，可用 `DUMATE_MODEL_ID_MAP='{"deepseek-v41-flash":"deepseek-flash"}'`
> 映射到 models.dev 的 “DeepSeek V4.1 Flash 1017”；`glm-5.4` 在 `zhipuai` 名下暂无条目，
> 目前只能使用返回的上下文参数或手动补全。

## 🧠 模型能力（图像 / 视频 / 文件）

`GET /v1/models` 把账号目录与网关清单合并，保留上游真实 `modalities`：

- `modalities.input`：`text` / `image` / `video`（账号目录只给「是否懂图」，视频能力从网关清单补齐）
- `multimodal` / `attachment`：输入含 image/video/audio/pdf 时为 `true`
- `limit`、`context_window`、`max_output`：上下文与输出上限

`POST /v1/chat/completions` 原样透传消息内容，因此 OpenAI 标准 `image_url`
（data URI 实测可用）会被上游识别；`reasoning_effort`、`thinking`、`stop`、
`presence_penalty`、`frequency_penalty`、`seed`、`parallel_tool_calls` 也一并透传。

### 工具端点（搭子 gateway tools）

凭证走网页 token：企业版 `{租户域}/api/dumate-enterprise/app/v1/user_token`
（自动带 `X-Dumate-Prd-Source: enterprise`），个人版 `www.dumate.cn/api/dumate/app/token/get`。

| 端点 | 说明 |
|---|---|
| `POST /v1/images/generations` | 生图/改图：`dumate-image2.2/2.1/1.2/0.1`，支持 `size`、`n`、`image_urls`、`response_format=b64_json` |
| `POST /v1/audio/speech` | TTS：`dumate-tts`，OpenAI 音色名自动映射中文 voice_id，支持 mp3/wav/pcm/ogg |
| `POST /v1/responses` | Codex / OpenAI Responses API（流式 + 工具调用），翻译到 chat completions |
| `POST /v1/videos/generations` | 文生视频：`dumate-video2.9/3.0`，异步轮询；超时返回 504 + `task_id` |

```bash
curl -s -X POST http://127.0.0.1:8792/v1/audio/speech \
  -H 'Content-Type: application/json' \
  -d '{"model":"dumate-tts","input":"你好","voice":"alloy","response_format":"mp3"}' \
  -o out.mp3

curl -s -X POST http://127.0.0.1:8792/v1/images/generations \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"一个红色方块","size":"1K","quality":"low"}' | python3 -m json.tool
```

**未覆盖的能力**：搭子当前没有 PDF/文件输入槽，也没有音频输入；`/v1/files/upload`
与 ASR 属于千问/WorkBuddy 通道，不在本代理范围内。视频生成耗时分钟级，默认轮询
上限 15 分钟，可用 `DUMATE_MEDIA_VIDEO_POLL_TIMEOUT_MS` 调整。

### max_tokens 钳制

按模型上限自动压 `max_tokens`（优先自学习值，其次 `/v1/models` 的 `limit.output`，
最后内置实测表）；撞到 400 且错误体声明范围时写入
`DUMATE_DATA_DIR/dumate-caps.json`（7 天 TTL），下一次自动生效。

## 🧩 Codex 桌面 / CLI 适配（Responses API）

Codex 0.155+ 只支持 `wire_api = "responses"`（`chat` 已移除），本项目提供
`POST /v1/responses`：把 Responses 请求翻译成搭子的 chat completions，再把
SSE 翻译回 `response.created` / `output_text.delta` /
`function_call_arguments.delta` / `response.completed` 等事件，支持工具调用
（`function_call` / `function_call_output` / 自由格式 `custom_tool_call`）。

cc-switch 新建 **Codex** 供应商（不要建在 Oh My Pi 等其它应用下）：

```toml
model_provider = "dumate"
model = "glm-5.4"
model_reasoning_effort = "high"
disable_response_storage = true

[model_providers.dumate]
name = "DuMate"
base_url = "http://127.0.0.1:8792/v1"
wire_api = "responses"
requires_openai_auth = false
experimental_bearer_token = "dumate-local"
```

注意：

- Codex 桌面开了 `runCodexInWindowsSubsystemForLinux = true` 时读 **WSL** 的
  `~/.codex/config.toml`；cc-switch 的 `codexConfigDir` 也指向该路径。确认改的是同一份。
- 代理必须常驻；`http://127.0.0.1:8792` 在 Windows 与 WSL 之间不是同一个 localhost，
  服务跑在 WSL 就用 WSL 地址、跑在 Windows 就用 Windows 地址。
- 模型要出现在 Codex 的模型目录里（cc-switch 的「模型目录」/`model_catalog_json`），
  否则选择器里可能没有该模型。

已用 Codex CLI 0.170 实测：普通问答与 `function_call` / `function_call_output`
工具往返均正常（`codex exec` 退出码 0）。首次运行会出现
`Model metadata for ... not found` 警告——那是 Codex 本地模型目录缺失，不影响调用，
在 cc-switch 的模型目录里补上该模型即可消除。

```bash
curl --noproxy '*' -N -X POST http://127.0.0.1:8792/v1/responses \
  -H 'Content-Type: application/json' \
  -d '{"model":"glm-5.4","input":"只回答 ok","stream":true}'
```

## 💰 余额查询（CNY）

官方换算：**1 CNY = 1000 Credits**。余额接口统一返回 CNY，同时保留原始积分与高精度字符串：

- 数值字段：`remaining` / `total` / `used`（CNY，JSON number）
- 高精度字段：`remaining_str` / `total_str` / `used_str`（十进制字符串，避免浮点误差）
- 原始积分：`remaining_credits` / `total_credits` / `used_credits`
- 端点：
  - `GET /v1/user/balance`：通用余额模板格式（`is_active` / `balance` / `balance_str`）
  - `GET /v1/usage`：Sub2API 模板格式（`remaining` / `quota.limit` / `quota.used` / `unit: "CNY"`）

```bash
curl -s http://127.0.0.1:8792/v1/user/balance
curl -s http://127.0.0.1:8792/v1/usage
```

在 cc-switch 的供应商卡片里打开「用量查询」：

- **推荐**：模板选 **Sub2API**，Base URL 填 `http://127.0.0.1:8792/v1`；
  它会读取 `/v1/usage`，按 `CNY` 显示剩余/已用/总量。
- 或选 **通用余额查询**（General），它请求 `/v1/user/balance`；该模板固定按 USD 显示单位，
  只建议看数值，不建议用它的单位。
- 官方「余额查询」模板只按地址识别 DeepSeek/OpenRouter 等厂商，本地地址需要用上面两种模板。

`1 CNY = 1000 Credits` 可通过 `DUMATE_CREDITS_PER_CNY` 覆盖；客户端未运行时仍会读取最近一次本地缓存的余额。缓存时间由 `DUMATE_BALANCE_TTL` 控制（默认 15 秒）。

**企业版余额的来源与限制**：企业版没有可用的「个人版积分明细」接口，余额/今日消耗来自
`GET /users/{uid}/info`。服务会优先用本机 `auth.json` 的 cookie **直连租户域**取实时值
（由 `uv sync` 安装 `cryptography`；未安装或解密失败时退回客户端缓存）。因此：

- 实时模式每次查询直连一次 `/info`（约 0.3~1 秒）。接口本身仍有 `DUMATE_BALANCE_TTL` 的短缓存；
  `?refresh=1` 会同时绕过余额缓存和实时请求的 5 秒复用，强制取最新值。
- 实时请求失败（断网、cookie 过期、未装 `cryptography`）时自动退回客户端缓存并退避 60 秒，
  不拖慢查询；响应里 `source` 会是 `cache`，并带 `stale` / `age_seconds` / `live_error`，
  可直接看出数据有多旧、为什么没实时。
- **客户端缓存只在它自己刷新 `/info` 时更新**（打开窗口/会话变化），不会因为代理轮询而变新；
  要拿最新余额必须走实时模式。若手动安装依赖，请确保 `cryptography` 已装（`uv sync` 会自动带上）
  （未安装时启动后会打印一次明确的 WARN，而不是静默变旧）。
- **查不到缓存时只报总量，绝不用个人版已用去反推余额**（那会把 25000 − 47.05 算成
  24952.95 的假余额）。此时 `source` 为 `log`，`remaining` / `used` 如实为空。
- `GET /v1/user/balance?refresh=1` / `GET /v1/usage?refresh=1` 强制刷新。
- `?raw=1` 返回原始 Credits（`unit: "Credits"`）；默认按 CNY 返回。
- 身份优先从 `auth.json` 读取：`userId`（`X-Dumate-Account-Id`）与 `bceAccountId`
  （`X-Appbuilder-Dumate-Account-Id`）是两个不同的值，混用会查不到缓存。

---

## 🏢 个人版与企业版双模支持

服务通过 `DUMATE_EDITION` ��境变量实现全自动环境适配：

- **`auto` (默认)**：自动扫描本地客户端日志，智能识别当前登录态并自动挂载企业租户 ID。
- **`personal`**：锁定个人千帆轻量通道。
- **`enterprise`**：锁定百度智能云企业专属通道，自动注入 `X-Dumate-Tenant-Id` 与 `X-Dumate-Prd-Source`。

---

## 🔌 客户端一键配置

### 1. OpenCode (`~/.config/opencode/opencode.json`)
```json
{
  "provider": {
    "dumate": {
      "name": "DuMate (搭子)",
      "npm": "@ai-sdk/openai-compatible",
      "options": {
        "apiKey": "dumate-local",
        "baseURL": "http://127.0.0.1:8792/v1"
      },
      "models": {
        "glm-5.4": {
          "id": "glm-5.4",
          "name": "GLM-5.4 (1M)",
          "attachment": true,
          "reasoning": true,
          "tool_call": true,
          "limit": { "context": 1000000, "output": 128000 },
          "modalities": { "input": ["text", "image", "video"], "output": ["text"] }
        }
      }
    }
  }
}
```

### 2. Cursor / NextChat / Claude Code / Dify
- **Base URL**: `http://127.0.0.1:8792/v1`
- **API Key**: 任意非空字符串（如 `dumate-local`）
- **Model**: `/v1/models` 返回的任意 ID（如 `deepseek-v4-pro`、`glm-5.4`）

### 3. CLI 终端命令行交互模式
```bash
# 单次快速提问 (默认调用 deepseek-v4-pro)
uv run dumate2api cli "请用 Python 写一个红黑树"

# 管道输入调用
git diff | uv run dumate2api cli "请帮我 review 这段改动"

# 启动交互式 REPL 对话
uv run dumate2api cli
```

### 4. MCP (Model Context Protocol) 模式 (Claude Desktop / Cursor / OpenCode)
在 `claude_desktop_config.json` 或 OpenCode MCP 设置中添加：
```json
{
  "mcpServers": {
    "dumate": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/dumate2api", "dumate2api", "--mcp"]
    }
  }
}
```
提供工具：`chat` (DeepSeek/Kimi 满血推理), `list_models` (可用模型列表), `get_status` (搭子连接状态与版本探测)。

---

## ❓ 常见问题 FAQ (GEO Direct Answer)

**Q: 百度搭子每次重启端口都会随机改变，Dumate2api 如何保持稳定？**  
A: Dumate2api 内置进程跟踪与真实 TCP Socket 存活探测，每 3 秒动态探测并缓存有效端口。
检测到后端离线时，默认用 `DUMATE_AUTO_LAUNCH=headless` 直接拉起 `dumate-main-server`
（无窗口，不打断操作）；只有显式设置 `=gui` 才会打开 DuMate 客户端窗口，`=false` 则完全
不自动拉起。对外始终暴露固定的 `8792` 端口。

**Q: 个人版和企业版需要手动区分配置吗？**  
A: 不需要。默认 `DUMATE_EDITION=auto` 模式会自动读取当前客户端活跃的会话租户状态，无论你在搭子中使用个人账号还是企业组织账号，均可全自动无感桥接。

---

## ⚠️ 免责声明 (Disclaimer)

1. **仅供个人学习与研究**：本项目仅供个人技术研究、接口兼容性测试与学习交流使用，**严禁用于任何商业营利、非法用途或大规模生产环境**。
2. **知识产权归属**：涉及的“百度搭子”、“DuMate”、“百度千帆���等商标及服务版权归百度官方所有。本项目仅做本地网络格式转换，不对官方客户端的稳定性及数据安全性作任何保证。
3. **遵守服务协议**：使用者须严格遵守原服务商用户协议与服务条款，若因个人不当调用导致账号风控或限制，均由使用者本人独立承担。

---

<a name="english"></a>
## 🌐 English Overview

**百度搭子 Dumate2api** bridges the Baidu Qianfan "DuMate" desktop app to a 100% OpenAI-compatible API endpoint with support for both **Personal** and **Enterprise** editions.

### ⚡ 10-Second Quick Start
```bash
git clone https://github.com/Ms27520/dumate2api.git && cd dumate2api
uv run dumate2api server
```

### 🎯 Models
`GET /v1/models` proxies the live model catalog from the DuMate client (`GET /global/model/list`),
so every returned `id` can be used directly as the `model` field. No aliases, no hidden models.

### 🏢 Dual Edition Auto-Detection
Seamlessly detects personal accounts and enterprise tenants (`X-Dumate-Tenant-Id`) with automatic crash self-healing.

### 🔌 Client Integration
- **Base URL**: `http://127.0.0.1:8792/v1`
- **CLI Mode**: `uv run dumate2api cli "Review this commit"`
- **MCP Server**: `uv run dumate2api server --mcp` (compatible with Claude Desktop, Cursor, OpenCode)
- **Endpoints**: `GET /v1/models`, `POST /v1/chat/completions`, `POST /v1/responses`, `POST /v1/images/generations`, `POST /v1/audio/speech`, `POST /v1/videos/generations`, `GET /v1/user/balance`, `GET /v1/usage`, `GET /health`

### ⚠️ Disclaimer
Strictly for personal research and educational testing. Not affiliated with Baidu, Inc. Commercial use is prohibited.

---

## 📄 License
Released under the [MIT License](LICENSE).
