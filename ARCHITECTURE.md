# Architecture

## 项目定位

CodeAgent 是 **seed 引擎的人格层**（Personality Layer），运行在 `seed-kernel` 之上。

```
┌─────────────────────────────────────────┐
│              CodeAgent                   │  ← 人格层（你在这里）
│  CLI · Web UI · Skills · Per-Agent cfg  │
├─────────────────────────────────────────┤
│             seed-kernel                  │  ← 引擎层
│  LLM 执行 · 工具系统 · 会话管理 · 记忆  │
├─────────────────────────────────────────┤
│           seed-toolbox                   │  ← 工具层
│  内置工具（搜索、文件、代码检查等）      │
└─────────────────────────────────────────┘
```

## 交付物

| 平台 | 产物 | 出处 |
|------|------|------|
| macOS | `.dmg` 桌面安装包 | `packaging/build_mac_dmg.sh` |
| Windows | `.exe` 单文件 | `packaging/CodeAgent.windows.spec` |
| Docker | 镜像 (`ghcr.io/tagword/codeagent`) | `Dockerfile` |

CI 在 tag push 时自动构建全部三个平台产物，Docker 镜像通过 GitHub Container Registry (GHCR) 分发。

### Docker 使用方式

```bash
# 拉取
docker pull ghcr.io/tagword/codeagent:latest

# 运行（挂载数据持久化）
docker run -d --name codeagent \
  -p 8765:8765 \
  -v ~/.codeagent:/root/.codeagent \
  ghcr.io/tagword/codeagent:latest

# 浏览器打开 http://localhost:8765
```

## 目录结构

```
codeagent/
│
├── codeagent/                  # 主代码包
│   ├── __init__.py             # 版本号
│   ├── cli/
│   │   └── main.py             # CLI 入口 (codeagent / codeagent-core)
│   │
│   ├── core/
│   │   ├── paths.py            # 路径管理（AGENT_HOME、项目路径等）
│   │   ├── team_config.py      # Team 配置解析
│   │   └── ...                 # 其他核心模块
│   │
│   ├── runtime/
│   │   ├── prompt_enrichment.py # 运行时 prompt 增强（注入技能、记忆等）
│   │   └── compact_summarizer_prompt.md
│   │
│   ├── server/
│   │   ├── app_factory.py      # Starlette/FastAPI 应用工厂
│   │   ├── webui_api_app.py    # WebUI API 装配壳（build_webui_api_app + re-export）
│   │   ├── webui_api_helpers.py # WebUI 纯 helper（env/路径/session 历史等，18 个）
│   │   ├── webui_handlers_*.py # 按域拆的 WebUI 路由（auth/agents/teams/sessions/...）
│   │   └── ...                 # 其他 API 模块
│   │
│   ├── web/
│   │   ├── auth_impl.py        # WebUI 认证（签名 cookie 签发/校验/中间件）
│   │   └── static/             # Web UI 前端（单页应用）
│   │       ├── body.html       # HTML 骨架
│   │       ├── *.css           # 样式文件
│   │       └── *.js            # JS 模块（按功能拆分）
│   │
│   ├── persona_defaults/       # 默认人格模板（每个新 Agent 的初始配置）
│   │   ├── agent.md
│   │   ├── identity.md
│   │   ├── soul.md
│   │   ├── memory.md
│   │   ├── skills.md
│   │   ├── tools.md
│   │   └── user.md
│   │
│   └── skills/
│       └── select.py           # 技能选择引擎（按触发条件匹配）
│
├── packaging/                  # 构建/打包脚本（macOS DMG 等）
├── assets/                     # 图标等资源
├── tests/                      # pytest 测试（认证、核心逻辑回归）
│
├── .codeagent/                 # 本地开发配置（不提交 Git）
│   ├── default/                # 默认 Agent 工作区
│   └── skills/                 # 项目级开发 skill
│
├── pyproject.toml              # 项目元数据、依赖、工具配置
├── CHANGELOG.md
├── CONTRIBUTING.md
├── README.md
└── ...                         # 其他配置文件
```

## 模块职责

### CLI (`codeagent/cli/main.py`)
- `codeagent` 命令入口
- 支持 `--serve` 启动 Web UI 模式
- 支持 `--version` 查看版本

### Server (`codeagent/server/`)
- Starlette/FastAPI 应用工厂 (`app_factory.py`)
- REST API 路由 (`webui_api_app.py` 装配 + `webui_handlers_*` 各域 + `webui_api_helpers` 纯函数)
  - 会话管理 (CRUD、历史)
  - Agent 管理 (CRUD、presets、sessions)
  - Team/Hub (CRUD、run、SSE)
  - 环境配置 (LLM、MCP、Git)
  - 健康检查
- WebSocket 连接管理
- Web UI 静态文件服务

### Web UI (`codeagent/web/static/`)
- 单页应用 (SPA)，纯 HTML/CSS/JS
- 无前端构建工具链，直接 serve 静态文件
- 模块按功能拆分（聊天、会话、配置、项目、文件浏览等）
- 通过 WebSocket + REST API 与服务端通信

### A2A 协议层 (`codeagent/server/a2a/`)
Agent-to-Agent 通信，让外部 agent 通过标准协议调用本 agent。

| 模块 | 职责 |
|------|------|
| `agent_card.py` | Agent Card 构建（`/.well-known/agent-card.json` 发现端点） |
| `handlers.py` | JSON-RPC 入口：`message/send`、`tasks/get`；统一 Bearer 认证 |
| `streaming.py` | `message/stream` SSE 流式响应 |
| `client.py` | 发送端客户端（发现 → 协商传输 → 调用） |
| `client_card.py` | 客户端侧 Agent Card 解析与传输协商 |
| `context.py` | contextId ↔ sessionId 映射、taskId 反查 |
| `auth.py` | Bearer 认证（复用 WebUI token） |
| `models.py` | A2A 数据模型（Task / Message / Part / Artifact） |

**认证设计**：
- 复用 `config/webui.token`（或 `CODEAGENT_WEBUI_TOKEN`），不引入第二套密钥
- 未配置 token 时放行（本机开发模式），此时 Agent Card **不声明** `security`
- 配置 token 时，Agent Card 声明 `bearer`，服务端用 `hmac.compare_digest` 校验
- 认证在 JSON-RPC 入口统一做，覆盖所有方法（含 SSE）

### Skills 引擎 (`codeagent/skills/select.py`)
- 技能发现：扫描 agent 级和项目级 skills
- 触发匹配：按用户输入匹配合适 skill
- 渐进式加载：skill 内容按需注入 system prompt

### Paths (`codeagent/core/paths.py`)
- 管理 AGENT_HOME、工作区路径、项目路径
- `.codeagent/{agent_id}/` 路径体系

## 关键设计决策

### 1. 人格层与引擎层分离
- 引擎逻辑 (`seed-kernel`) 与界面/配置层 (`codeagent`) 解耦
- 引擎可独立升级，不依赖 CodeAgent 的 Web UI 和 CLI

### 2. Markdown 即配置
- Agent 人格完全由 Markdown 文件定义（identity/soul/memory 等）
- 无数据库，无 YAML/JSON 配置文件
- 改文件即改行为，无需重启

### 3. 渐进式技能加载
- Skill 不全量注入 system prompt
- 按用户输入动态匹配 top-k 个
- 节省 token，控制上下文窗口

### 4. 单页无构建
- Web UI 纯静态文件，不依赖 npm/webpack
- 开发时改 JS/CSS/HTML 即刷新，无需构建步骤
- 部署时单目录复制即可

### 5. 项目级 `.codeagent/`
- 每个项目可独立配置 rules.md 和 skills
- 项目级技能自动发现，与 agent 级技能共存

### 6. WebUI 认证：无状态签名 cookie，按 token 派生 cookie 名
- 登录态是无状态 HMAC 签名 cookie（`{exp}.{sig}`），服务端不存 session
- cookie 名 `ca_webui_{sha256(token)[:8]}` 按 token 派生：
  - 同项目多端口/反代多 worker 共享同一 token → cookie 名相同 → 互验复用，不互踢
  - 不同项目同 host → cookie 名不同 → 互不覆盖，多实例可同时登录
  - 不按端口命名（历史教训：bad386b 引入 → 反代写/读端口来源不一致 401 → cb61efb 回退）
- 7 天 TTL + 半程滑动续期；HttpOnly + SameSite=Lax；Secure 由 `CODEAGENT_WEBUI_COOKIE_SECURE` 控制
- 旧固定名 `ca_webui` 仅读 fallback，登录后清除，保证老用户平滑升级

### 7. WebUI TOTP 登录（长 token 之外的第二入口）
- 实现：`codeagent/web/totp.py`（纯 stdlib：RFC 6238 / HMAC-SHA1 / 30s 步长 / 6 位码 / ±1 步窗口 / `hmac.compare_digest`），不引入硬依赖
- 接口：`POST /api/ui/auth` 保留 `{"token": "..."}`，新增 `{"totp": "123456"}`（等价语义：通过后签发的 cookie 与 token 登录完全一致，不另建 session 体系）；`GET /api/ui/auth/status` 返回 `totp_enabled`
- secret 位置：`config/totp.secret`（0600，与 `webui.token` 同级）；环境变量 `CODEAGENT_WEBUI_TOTP_SECRET` 优先覆盖；两者都无 → TOTP **关闭**（`totp_enabled=false`，前端隐藏入口），不影响长 token 登录
- 管理 CLI：`codeagent webui-token totp-init [--force]` / `totp-show`（打印 `otpauth://` URI 与 base32 secret；可选依赖 `qrcode` 有则渲染终端二维码，见 `pyproject.toml` 的 `[totp]` extra）
- **失败限速是前置条件**（6 位码仅 10^6 空间）：内存滑窗，15 分钟内失败 5 次 → 锁 15 分钟；锁定期间 `/api/ui/auth` 的 token 与 TOTP 两种入口一律 `429` + `{"detail":"too many attempts","retry_after":<秒>}` + `Retry-After` 头；成功即清零；未配置 TOTP / 缺字段不计入失败，无效 code 计入；全局计数（单用户内网，不信任 `X-Forwarded-For`）
- 重放防护：同一 time step 的码不重复接受
- 详见 `docs/webui-totp-login.md`

## 数据流

```
用户输入
    │
    ▼
CLI / Web UI
    │
    ▼
codeagent.runtime.prompt_enrichment
    │  ├─ 注入人格（identity/soul/memory）
    │  ├─ 注入匹配的技能
    │  └─ 注入项目上下文
    │
    ▼
seed-kernel (LLM 调用)
    │
    ├─ 工具调用 → seed-toolbox tools
    │              └─ 文件/搜索/代码检查等
    │
    └─ 回复 → Web UI / CLI 输出
```
