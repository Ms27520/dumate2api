<div align="center">

# 百度搭子 Dumate2api 🚀

**将百度千帆“搭子”(DuMate.app) 本地推理能力转化为 100% OpenAI 兼容的极速 2API 代理服务**

### 个人版 (Personal) & 企业版 (Enterprise) 双模自适应支持

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-brightgreen.svg)](https://www.python.org/)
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
git clone https://github.com/Alphaxiaoteng/dumate2api.git
cd dumate2api

# 启动服务 (默认监听 http://127.0.0.1:8792，自动探测个人版/企业版与动态端口)
python3 main.py
```

终端将自动侦测并展示就绪状态：
```text
  • 本地监听: http://127.0.0.1:8792
  • 运行模式: 个人版 / 企业版 (自动识别)
  • 搭子状态: ✅ 后端在线 (端口: 52710) | 断开时自动自愈拉起
```

---

## 🎯 核心精选模型

| 模型 ID | 对应搭子底层 | 上下文窗口 | 最大输出 | 核心优势与适用场景 |
|---|---|---|---|---|
| **`deepseek-v4.1`** (强烈推荐) | `deepseek-v4-pro` | **1,048,576 (1M)** | 128,000 | **DeepSeek 满血版**，超强代码能力与数学逻辑，支持图文多模态 |
| **`kimi-k3.1-pro`** | `kimi-k31` | **1,048,576 (1M)** | 128,000 | 原生 ITT 多模态视觉，超长文档精准溯源 |
| **`glm-5.3`** | `glm-53` | **1,048,576 (1M)** | 128,000 | 智谱满血大模型，复杂推理与长文本创作 |
| **`qwen-3.8-flash`** | `qwen38-flash` | **1,048,576 (1M)** | 128,000 | 通义千问极速版，秒级响应 |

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
        "deepseek-v4.1": {
          "id": "deepseek-v4.1",
          "name": "DeepSeek V4.1 (1M)",
          "attachment": true,
          "reasoning": true,
          "tool_call": true,
          "limit": { "context": 1048576, "output": 128000 },
          "modalities": { "input": ["text", "image"], "output": ["text"] }
        },
        "kimi-k3.1-pro": {
          "id": "kimi-k3.1-pro",
          "name": "Kimi-K3.1 Pro (1M)",
          "attachment": true,
          "reasoning": true,
          "tool_call": true,
          "limit": { "context": 1048576, "output": 128000 },
          "modalities": { "input": ["text", "image"], "output": ["text"] }
        }
      }
    }
  }
}
```

### 2. Cursor / NextChat / Claude Code / Dify
- **Base URL**: `http://127.0.0.1:8792/v1`
- **API Key**: 任意非空字符串（如 `dumate-local`）
- **Model**: `deepseek-v4.1` 或 `kimi-k3.1-pro`

### 3. CLI 终端命令行交互模式
```bash
# 单次快速提问 (默��调用 DeepSeek V4.1 满血版)
python3 main.py cli "请用 Python 写一个红黑树"

# 管道输入调用
git diff | python3 main.py cli "请帮我 review 这段改动"

# 启动交互式 REPL 对话
python3 main.py cli
```

### 4. MCP (Model Context Protocol) 模式 (Claude Desktop / Cursor / OpenCode)
在 `claude_desktop_config.json` 或 OpenCode MCP 设置中添加：
```json
{
  "mcpServers": {
    "dumate": {
      "command": "python3",
      "args": ["/path/to/dumate2api/main.py", "--mcp"]
    }
  }
}
```
提供工具：`chat` (DeepSeek/Kimi 满血推理), `list_models` (可用模型列表), `get_status` (搭子连接状态与版本探测)。

---

## ❓ 常见问题 FAQ (GEO Direct Answer)

**Q: 百度搭子每次重启端口都会随机改变，Dumate2api 如何保持稳定？**  
A: Dumate2api 内置进程跟踪与真实 TCP Socket 存活探测，每 3 秒动态探测并缓存有效端口；当检测到搭子离线或端口关闭时，自动在后台重新唤醒拉起 `/Applications/DuMate.app`，对外始终暴露固定的 `8792` 端口，客户端永不掉线。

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
git clone https://github.com/Alphaxiaoteng/dumate2api.git && cd dumate2api
python3 main.py
```

### 🎯 Key Models
- **`deepseek-v4.1`**: 1M context, full-power DeepSeek reasoning and coding with vision support.
- **`kimi-k3.1-pro`**: 1M context, native ITT multimodal vision and long-document retrieval.
- **`glm-5.3`**: Full-power Zhipu model for complex logic and Chinese generation.

### 🏢 Dual Edition Auto-Detection
Seamlessly detects personal accounts and enterprise tenants (`X-Dumate-Tenant-Id`) with automatic crash self-healing.

### 🔌 Client Integration
- **Base URL**: `http://127.0.0.1:8792/v1`
- **CLI Mode**: `python3 main.py cli "Review this commit"`
- **MCP Server**: `python3 main.py --mcp` (compatible with Claude Desktop, Cursor, OpenCode)
- **Endpoints**: `GET /v1/models`, `POST /v1/chat/completions`, `GET /health`

### ⚠️ Disclaimer
Strictly for personal research and educational testing. Not affiliated with Baidu, Inc. Commercial use is prohibited.

---

## 📄 License
Released under the [MIT License](LICENSE).
