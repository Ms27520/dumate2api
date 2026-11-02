<div align="center">

# 百度搭子 Dumate2api 🚀

**将百度千帆“搭子”(DuMate.app) 本地推理能力转化为 100% 兼容 OpenAI 格式的高性能 2API 代理服务**

### 个人版 (Personal) & 企业版 (Enterprise) 双模自适应支持

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-brightgreen.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](https://www.docker.com/)
[![OpenAI Compatible](https://img.shields.io/badge/OpenAI-100%25%20Compatible-00A67E?logo=openai&logoColor=white)](https://platform.openai.com/)

[English](#english) | [中文说明](#中文说明)

</div>

---

## ⚠️ 免责声明 (Disclaimer)

1. **个人学习与研究使用**：本项目仅供个人技术研究、接口兼容性调试与学习交流使用，**严禁用于任何商业营利、非法用���或大规模生产环境**。
2. **版权与商标归属**：本项目涉及的“百度搭子”、“DuMate”、“百度千帆”及底层服务商标与版权均归其官方所有（百度 / 百度智能云）。本项目仅作为本地格式桥接适配中间件，不对官方客户端的稳定性、可用性及数据安全性作任何明示或暗示的保证。
3. **服务条款遵从**：使用者在调用相关接口与服务时，必须严格遵守原服务商的用户协议与服务条款（Terms of Service）。若因使用者自身的不当调用或超额请求引发账号风控、限制或法律责任，均由使用者本人独立承担，本项目作者概不负责。

---

<a name="中文说明"></a>
## 💡 为什么需要 百度搭子 Dumate2api？

**百度千帆“搭子”（DuMate.app）** 是一款广受欢迎的桌面智能开发助手，内置了**满血版 DeepSeek-V4.1 (1M 上下文)**、**Kimi-K3.1 Pro (1M 多模态视觉)** 等顶尖模型。但搭子客户端本身未直接提供通用 HTTP API，导致外部开源工具（如 **OpenCode、Cursor、Claude Code、NextChat、LibreChat、Continue、Dify**）无法直接接入。

**Dumate2api** 为解决这一痛点而生：
- 🏢 **个人版与企业版双模自适应**：自动识别普通千帆个人账号与百度智能云企业租户（Enterprise），自动注入 `X-Dumate-Tenant-Id`。
- 🔄 **自动探针与崩溃自愈**：DuMate 每次启动随机监听端口，本服务内置 Socket 存活探测与动态端口跟踪；当客户端退出时自动在后台唤醒拉起。
- ⚡ **零配���极速启动**：从本地环境与客户端日志自适应提取当前登录凭据，无须手动抓包或配置复杂的 Token。
- 🌊 **全协议兼容**：完美支持真流式 SSE (Server-Sent Events) 输出、规范的 `finish_reason` 收尾、原生 Tool Calls (Function Calling) 透传与 Vision 图文多模态。

---

## 🎯 核心精选模型

| 模型 ID | 对应搭子底层模型 | 上下文窗口 | 最大输出 | 特性与适用场景 |
|---|---|---|---|---|
| **`deepseek-v4.1`** (强烈推荐) | `deepseek-v4-pro` | **1,048,576 Tokens (1M)** | 128,000 | **DeepSeek 满血版**，超强代码能力与逻辑推理，1M 超长上下文，支持图文多模态 |
| **`kimi-k3.1-pro`** | `kimi-k31` | **1,048,576 Tokens (1M)** | 128,000 | Moonshot 原生 ITT 多模态视觉与百万级长文档理解 |
| **`glm-5.3`** | `glm-53` | **1,048,576 Tokens (1M)** | 128,000 | 智谱满血大模型，擅长复杂推理与中文文本生成 |
| **`qwen-3.8-flash`** | `qwen38-flash` | **1,048,576 Tokens (1M)** | 128,000 | 通义千问极速轻量版，秒级响应 |

---

## ⚡ 快速开始

### 方式 1：本地直接运行 (推荐)

无需安装第三方重度框架，纯 Python 3 原生标准库运行：

```bash
# 1. 克隆代码仓库
git clone https://github.com/Alphaxiaoteng/dumate2api.git
cd dumate2api

# 2. 启动服务���默认监听 http://127.0.0.1:8792）
python3 main.py
```

服务启动后，会自动探测正在运行的搭子应用，输出如下：
```text
=================================================================
  🚀 百度搭子 Dumate2api (个人版 & 企业版 双模支持)
=================================================================
  • 本地监听: http://127.0.0.1:8792
  • 运行模式: 个人版 (Personal) [模式设置: auto]
  • 搭子状态: ✅ 后端在线 (端口: 52710)
  • 凭证探测: ✅ 成功匹配 Account ID: 01a1976b603d...
-----------------------------------------------------------------
```

### 方式 2：macOS 后台守护自启 (LaunchAgent)

创建 `~/Library/LaunchAgents/com.user.dumate2api.plist`：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.user.dumate2api</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>/path/to/dumate2api/main.py</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
</dict>
</plist>
```

加载守护进程：
```bash
launchctl load ~/Library/LaunchAgents/com.user.dumate2api.plist
```

---

## 🛠️ 客户端接入指南

### 1. OpenCode

在你的 `~/.config/opencode/opencode.json` 中添加 Provider：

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
        "deepseek-v4.1": {
          "id": "deepseek-v4.1",
          "name": "DeepSeek V4.1 (1M)",
          "attachment": true,
          "reasoning": true,
          "tool_call": true,
          "limit": {
            "context": 1048576,
            "output": 128000
          },
          "modalities": {
            "input": ["text", "image"],
            "output": ["text"]
          }
        },
        "kimi-k3.1-pro": {
          "id": "kimi-k3.1-pro",
          "name": "Kimi-K3.1 Pro (1M)",
          "attachment": true,
          "reasoning": true,
          "tool_call": true,
          "limit": {
            "context": 1048576,
            "output": 128000
          },
          "modalities": {
            "input": ["text", "image"],
            "output": ["text"]
          }
        }
      }
    }
  }
}
```

### 2. Cursor / NextChat / Continue / Dify

- **API Base URL**: `http://127.0.0.1:8792/v1`
- **API Key**: 任意非空字符串（如 `dumate-local`）
- **Model Name**: `deepseek-v4.1` 或 `kimi-k3.1-pro`

---

## ⚙️ 环境变量选项

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `PORT` | `8792` | 本地代理服务监听端口 |
| `DUMATE_EDITION` | `auto` | 版本模式：`auto` (自动探测), `personal` (个人版), `enterprise` (企业版) |
| `DUMATE_AUTO_LAUNCH` | `true` | 当检测到搭子未运行时，是否自动在后台拉起客户端 |
| `DUMATE_ACCOUNT_ID` | 自动探测 | 手动指定千帆账号 ID (可选) |
| `DUMATE_INAPP_KEY` | 自动探测 | 手动指定搭子内部通信密钥 (可选) |
| `DUMATE_TENANT_ID` | 自动探测 | 企业版租户 ID (可选) |

---

<a name="english"></a>
## 🌐 English Overview

**百度搭子 Dumate2api** bridges the Baidu Qianfan "DuMate" desktop app to a 100% OpenAI-compatible API endpoint with support for both **Personal** and **Enterprise** editions.

### ⚠️ Disclaimer

1. **Personal & Educational Use Only**: This project is strictly intended for personal learning, interface compatibility testing, and research purposes. **Any commercial use, illegal activities, or production deployments are strictly prohibited.**
2. **Trademarks & Copyrights**: All trademarks, brand names, and copyrights (including "DuMate", "Qianfan", and "Baidu") belong to their respective owners (Baidu, Inc. / Baidu AI Cloud). This tool acts solely as a local protocol bridge/adapter and is not officially affiliated with or endorsed by Baidu.
3. **Compliance with Terms of Service**: Users must strictly comply with the Terms of Service of the respective platforms. The authors assume no liability for any account suspensions, disputes, or damages resulting from the use of this project.

### Key Highlights
- **Dual Edition Auto-Detection**: Seamlessly supports both personal accounts and enterprise tenants (`X-Dumate-Tenant-Id`).
- **Dynamic Port Tracking & Auto-Launch**: Watches the local `dumate-main-server` random port with TCP Socket keep-alives and auto-restarts the app when offline.
- **Full Capabilities**: Streaming (SSE), Native Tool Calls (Function Calling), Vision (Multimodal).
- **Zero Heavy Dependencies**: Pure Python 3 standard library implementation.

---

## 📄 License

本项目基于 [MIT 许可证](LICENSE) 开源。欢迎 Star 🌟 与 PR 贡献！
