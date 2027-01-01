"""环境变量参数注册表 —— 配置页「全部参数」区块的唯一事实源。

为什么单独建一个注册表：
  `_env_chat_specs` / MCP / 语音 等旧区块各自维护 key→默认值，参数散落各处，
  大量 `CODEAGENT_*` / `SEED_*` 只能手改 `config/env`，终端用户看不到。
  这里把「有哪些参数、怎么显示、属于哪一组」集中成一份，前后端共用。

关键约束（见 docs/ENV_PARAMS_UI.md）：
  - 新增/修改参数只改这里，不要在 handler / JS 里另写一份 key 清单
  - `type == "secret"` 的参数：GET 返回 `MASK`，POST 传 `MASK` 表示不覆盖
  - `group` 只有 user（终端用户常用）/ system（系统与调试，默认折叠）两组
  - 组内再按 `category` 分小节（CATEGORIES 定义顺序即展示顺序）；每个参数必须属于
    同 group 下的某个 category，否则 test_env_params 会失败
  - 整个模块的可见性由 `CODEAGENT_ENV_PARAMS_SHOW_ALL` 控制：未设置（默认）= 配置页不渲染、
    `/api/ui/env/params` 返回 404，终端用户看不到；`CODEAGENT_ENV_PARAMS_SHOW_ALL=1` 才开放
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Group = Literal["user", "system"]
ParamType = Literal["str", "int", "bool", "secret"]

MASK = "******"

GROUPS: list[dict[str, str]] = [
    {"id": "user", "label": "终端用户参数", "desc": "日常使用与体验相关的参数（常用）"},
    {"id": "system", "label": "系统与调试参数", "desc": "路径 / 协议细节 / 内部调试开关，一般无需改动"},
]


CATEGORIES: list[dict[str, str]] = [
    # ── user 组 ──
    {"id": "chat", "group": "user", "label": "对话与轮次", "desc": "轮次上限、输出上限、上下文窗口、历史长度"},
    {"id": "compact", "group": "user", "label": "上下文压缩", "desc": "自动压缩总开关与触发阈值"},
    {"id": "audit", "group": "user", "label": "快照与审计", "desc": "每轮发给模型的提示词快照（调试用）"},
    {"id": "voice", "group": "user", "label": "语音与声纹", "desc": "语音对话、声纹识别、火山 ASR"},
    {"id": "attachments", "group": "user", "label": "附件与媒体", "desc": "附件数量与大小上限"},
    {"id": "tools", "group": "user", "label": "Skill / MCP / 工具", "desc": "skill 自动注入、MCP、LSP、Hooks"},
    {"id": "safety", "group": "user", "label": "安全", "desc": "审计日志与 bash 拦截规则"},
    {"id": "diary", "group": "user", "label": "工作日记", "desc": "Agent 每日工作日记"},
    {"id": "web", "group": "user", "label": "对外访问与 WebUI", "desc": "对外 URL、Cookie 安全标记"},
    # ── system 组 ──
    {"id": "runtime", "group": "system", "label": "路径 · 身份 · 端口", "desc": "数据目录、Agent 身份、服务端口、访问 token、A2A/Webhook 地址"},
    {"id": "flags", "group": "system", "label": "调试开关与运行模式", "desc": "日志级别、工具缓存、自愈看门狗、回复工具摘要"},
    {"id": "compact-policy", "group": "system", "label": "上下文压缩 · 策略", "desc": "保留轮数、摘要模型、A/B 对比开关"},
    {"id": "compact-budget", "group": "system", "label": "上下文压缩 · 阈值与预算", "desc": "分档预算、占用比例、字符上限"},
    {"id": "webui-history", "group": "system", "label": "WebUI 历史裁剪", "desc": "回传前端前的会话历史裁剪上限"},
    {"id": "media", "group": "system", "label": "媒体生成 · 语音 · 声纹", "desc": "生图/音乐/视频/视觉预设、TTS、输入摘要、声纹模型"},
    {"id": "browser", "group": "system", "label": "浏览器工具", "desc": "内网/远程调试白名单与不健康阈值"},
    {"id": "llm-wire", "group": "system", "label": "LLM 请求协议", "desc": "请求体字段、token 估算、HTTP 头"},
    {"id": "prompt", "group": "system", "label": "提示词与工具输出", "desc": "系统提示词、工具调用占位符、工具输出截断/落盘"},
    {"id": "title", "group": "system", "label": "会话标题", "desc": "标题生成方式与长度上限"},
    {"id": "memory", "group": "system", "label": "记忆与经验注入", "desc": "长期记忆注入、定时经验去重"},
    {"id": "cron", "group": "system", "label": "Cron 与 Webhook", "desc": "定时调度时区、Webhook 去重"},
    {"id": "exec", "group": "system", "label": "执行后端与 Docker", "desc": "exec 后端、容器镜像/网络、MCP 初始化超时"},
    {"id": "safety-internal", "group": "system", "label": "安全与脱敏", "desc": "密钥/PII 脱敏、bash 超时上限"},
]

CATEGORY_IDS: set[str] = {c["id"] for c in CATEGORIES}


@dataclass(frozen=True)
class EnvParam:
    key: str
    group: Group
    category: str
    label: str
    desc: str
    default: str = ""
    type: ParamType = "str"
    restart: bool = False  # True：改动后需重启服务才完全生效


def _p(
    key: str,
    category: str,
    group: Group,
    label: str,
    desc: str,
    default: str = "",
    type: ParamType = "str",
    restart: bool = False,
) -> EnvParam:
    return EnvParam(key=key, category=category, group=group, label=label, desc=desc,
                    default=default, type=type, restart=restart)


def _u(key: str, category: str, label: str, desc: str, default: str = "",
       type: ParamType = "str", restart: bool = False) -> EnvParam:
    return _p(key, category, "user", label, desc, default, type, restart)


def _s(key: str, category: str, label: str, desc: str, default: str = "",
       type: ParamType = "str", restart: bool = False) -> EnvParam:
    return _p(key, category, "system", label, desc, default, type, restart)


PARAMS: list[EnvParam] = [
    # ───────── 模块总开关（system 组）─────────
    _s("CODEAGENT_ENV_PARAMS_SHOW_ALL", "flags", "显示环境变量参数面板",
       "1=显示配置页「环境变量参数」模块（含系统与调试参数开关）；留空/0=整个模块对终端用户隐藏。需在 config/env 里配置", "", "bool"),
    # ───────── A 组 · 终端用户参数（group=user）─────────
    _u("CODEAGENT_CHAT_MAX_TOOL_ROUNDS_DEFAULT", "chat", "每轮最大工具调用次数",
       "单轮对话里 Agent 最多连续调用工具的轮次", "16", "int"),
    _u("CODEAGENT_CHAT_AUTO_CONTINUE_ON_LIMIT", "chat", "工具轮次触顶自动续接",
       "工具轮次用完后自动接着下一段继续做（1=开 / 0=关）", "0", "bool"),
    _u("CODEAGENT_CHAT_AUTO_CONTINUE_MAX_SEGMENTS", "chat", "自动续接最大段数",
       "自动续接最多跑到第几段（0=不限）", "4", "int"),
    _u("CODEAGENT_CHAT_MAX_TOKENS", "chat", "单次最大输出 tokens",
       "LLM 单次响应最多输出的 token 数", "8192", "int"),
    _u("CODEAGENT_LLM_CONTEXT_SIZE", "chat", "上下文预算",
       "上下文窗口 token 预算，留空按模型默认", "", "int"),
    _u("CODEAGENT_CHAT_USER_ROUNDS", "chat", "保留最近用户轮数",
       "喂给模型的历史用户轮数", "12", "int"),
    _u("CODEAGENT_CONTEXT_COMPACT", "compact", "启用上下文压缩",
       "上下文超阈值时自动摘要压缩（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_CONTEXT_COMPACT_MIN_TOKENS", "compact", "压缩触发阈值",
       "上下文超过多少 token 时触发压缩", "30000", "int"),
    _u("CODEAGENT_LLM_PROJECTION_AUDIT", "audit", "每轮对话快照开关",
       "是否把每轮发给模型的完整消息存快照（调试用）", "0", "bool"),
    _u("CODEAGENT_LLM_PROJECTION_AUDIT_MAX_DAYS", "audit", "快照保留天数",
       "快照保留多久后清理（0=不限）", "30", "int"),
    _u("CODEAGENT_VOICE_DUPLEX_ENABLED", "voice", "全双工语音对话",
       "语音对话支持边说边听（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_VOICEPRINT_PROVIDER", "voice", "声纹引擎",
       "auto=自动（火山优先，回退本地）/ volc=火山 / campplus=本地", "auto", "str"),
    _u("CODEAGENT_VOICEPRINT_THRESHOLD", "voice", "声纹判定阈值",
       "0-1，越大越严格；留空用引擎默认（火山 0.5 / 本地 0.42）", "", "str"),
    _u("CODEAGENT_VOICE_RECORD_DIR", "voice", "说话录音保存目录",
       "语音对话音频保存路径", "~/.codeagent/recordings", "str"),
    _u("VOLC_ASR_APPID", "voice", "火山 ASR AppID",
       "火山一句话识别（语音转写）AppID", "", "str"),
    _u("VOLC_ASR_API_KEY", "voice", "火山 ASR API Key",
       "火山一句话识别（语音转写）密钥", "", "secret"),
    _u("VOLC_ASR_RESOURCE_ID", "voice", "火山 ASR Resource ID",
       "火山一句话识别资源 ID", "", "str"),
    _u("CODEAGENT_ATTACHMENTS_MAX_COUNT", "attachments", "单条消息最多附件",
       "一条消息最多附带几个文件", "8", "int"),
    _u("CODEAGENT_ATTACHMENTS_MAX_BYTES", "attachments", "单文件大小上限",
       "单个附件最大字节数（默认 20MB）", "20971520", "int"),
    _u("CODEAGENT_ATTACHMENTS_DIR_MAX_FILES", "attachments", "目录批次图片上限",
       "一次最多读取目录里的多少张图片", "32", "int"),
    _u("CODEAGENT_MEDIA_MAX_BYTES", "attachments", "音视频附件上限",
       "音频/视频附件最大字节数（默认 100MB）", "104857600", "int"),
    _u("CODEAGENT_SKILLS_AUTO", "tools", "按 query 动态选 skill",
       "每轮按用户问题自动注入相关 skill（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_SKILLS_TOP_K", "tools", "每轮注入 skill 数",
       "自动选择时最多注入几个 skill", "3", "int"),
    _u("SEED_MCP_ENABLED", "tools", "MCP 总开关",
       "启用 MCP 外部工具（1=开 / 0=关）", "1", "bool", True),
    _u("SEED_MCP_REGISTER_TOOLS", "tools", "注册 MCP 工具",
       "把 MCP 工具注册进工具列表", "1", "bool", True),
    _u("SEED_MCP_CALL_TIMEOUT", "tools", "MCP 调用超时（秒）",
       "单次 MCP 工具调用超时时间", "120", "int"),
    _u("SEED_LSP_ENABLED", "tools", "LSP 工具开关",
       "启用代码符号 / 诊断类 LSP 工具", "1", "bool"),
    _u("SEED_HOOKS_ENABLED", "tools", "Hooks 开关",
       "启用钩子（工具执行前后自动动作）", "1", "bool"),
    _u("SEED_SAFETY_AUDIT_LOG", "safety", "安全审计日志",
       "记录危险操作审计日志", "1", "bool"),
    _u("SEED_SAFETY_BASH_ALLOWED_DIRS", "safety", "bash 允许目录",
       "bash 命令只允许在这些目录内执行（冒号分隔，留空不限）", "", "str"),
    _u("SEED_SAFETY_BASH_BLOCKED", "safety", "bash 拦截模式",
       "命中即拦截的命令模式（逗号分隔）", "", "str"),
    _u("CODEAGENT_DIARY", "diary", "启用日记",
       "Agent 记录每日工作日记（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_DIARY_KEEP_DAYS", "diary", "日记保留天数",
       "日记保留多少天", "7", "int"),
    _u("CODEAGENT_PUBLIC_BASE_URL", "web", "对外 URL 前缀",
       "图生视频等需要外部访问的绝对地址前缀", "", "str"),
    _u("CODEAGENT_WEBUI_COOKIE_SECURE", "web", "Cookie Secure 标记",
       "HTTPS 反向代理时设为 1，Cookie 仅走加密连接", "", "bool"),

    # ───────── B 组 · 系统与调试参数（group=system）─────────
    # 路径 / 身份 / 端口
    _s("CODEAGENT_HOME", "runtime", "数据根目录", "CodeAgent 数据根目录", "~/.codeagent", "str", True),
    _s("CODEAGENT_PROJECT_ROOT", "runtime", "项目根目录", "默认项目根目录", "", "str", True),
    _s("CODEAGENT_AGENT_ID", "runtime", "Agent ID", "当前进程的 Agent 标识", "", "str", True),
    _s("CODEAGENT_PORT", "runtime", "服务端口", "主服务监听端口", "", "int", True),
    _s("CODEAGENT_WEBUI_PORT", "runtime", "WebUI 端口", "Web 界面监听端口", "", "int", True),
    _s("CODEAGENT_WEBUI_TOKEN", "runtime", "WebUI 访问 token", "Web 界面登录口令", "", "secret", True),
    _s("CODEAGENT_WEBUI_WS_QUERY_TOKEN", "runtime", "WebUI WS query token",
       "允许通过 URL query 传 token 跑 WebSocket（调试用）", "", "secret", True),
    _s("CODEAGENT_A2A_HOST", "runtime", "A2A 监听地址", "Agent2Agent 服务监听地址", "", "str", True),
    _s("CODEAGENT_A2A_BASE_URL", "runtime", "A2A 对外地址", "其他 Agent 访问本 Agent 的基础 URL", "", "str"),
    _s("CODEAGENT_WEBHOOK_SECRET", "runtime", "Webhook 密钥", "Webhook 签名校验密钥", "", "secret"),

    # 调试开关
    _s("CODEAGENT_LOG_LEVEL", "flags", "日志级别", "DEBUG / INFO / WARNING / ERROR", "", "str"),
    _s("CODEAGENT_SKIP_FOLDER_PICKER", "flags", "跳过目录选择器", "1=启动时不弹目录选择", "", "bool"),
    _s("CODEAGENT_AGENT_TOOLS_NO_CACHE", "flags", "工具列表不缓存", "每次重新构造工具列表（调试用）", "", "bool"),
    _s("CODEAGENT_AGENT_TOOLS_MODE", "flags", "工具模式", "Agent 工具集模式", "", "str"),
    _s("CODEAGENT_ORCHESTRATOR_AUTO_SPLIT", "flags", "编排器自动拆分", "复杂任务自动拆给子任务", "", "bool"),
    _s("CODEAGENT_SESSION_CALL_DISABLED", "flags", "禁用会话互调", "关闭 session_message 工具", "", "bool"),
    _s("CODEAGENT_SELF_HEALING_ENABLED", "flags", "自愈开关", "异常自愈守护（1=开 / 0=关）", "", "bool"),
    _s("CODEAGENT_WATCHDOG_INTERVAL", "flags", "看门狗间隔（秒）", "健康检查轮询间隔", "", "int"),
    _s("CODEAGENT_HEARTBEAT_TIMEOUT", "flags", "心跳超时（秒）", "多久没心跳判定卡死", "", "int"),
    _s("CODEAGENT_REPLY_TOOL_SUMMARY", "flags", "回复附工具摘要", "回复里附带本轮工具调用摘要", "", "bool"),
    _s("CODEAGENT_REPLY_TOOL_SUMMARY_DEEPSEEK", "flags", "工具摘要用 DeepSeek", "工具摘要交给 DeepSeek 生成", "", "bool"),

    # 压缩内部
    _s("CODEAGENT_CONTEXT_COMPACT_KEEP_USER_ROUNDS", "compact-policy", "压缩保留用户轮数",
       "压缩后仍原样保留的最近用户轮数", "2", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_MID_LOOP", "compact-policy", "循环中压缩",
       "工具循环中途也允许触发压缩", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_KEEP", "compact-policy", "自适应保留",
       "按上下文占用动态调整保留轮数", "0", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_BASEURL", "compact-policy", "摘要模型 BaseURL",
       "压缩摘要调用的 OpenAI 兼容地址", "", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_MODEL", "compact-policy", "摘要模型",
       "压缩摘要使用的模型名", "", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_MAX_TOKENS", "compact-policy", "摘要最大 tokens",
       "压缩摘要的输出上限", "4096", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_PROMPT_FILE", "compact-policy", "摘要提示词文件",
       "自定义压缩摘要提示词文件路径", "", "str"),
    _s("SEED_CONTEXT_COMPACT_MIN_ROUNDS", "compact-policy", "最少压缩轮数",
       "对话少于这么多轮不触发压缩", "", "int"),
    _s("SEED_CONTEXT_COMPACT_WARN_RATIO", "compact-policy", "压缩预警比例",
       "占用达到上下文比例时给出预警", "", "str"),

    # 压缩效果调试：A/B 开关（默认 1 = 当前行为；0 = 回退旧行为，用于对比）
    _s("CODEAGENT_CONTEXT_COMPACT_SAFE_UNITS", "compact-policy", "安全压缩单元切分",
       "切点可落在单个 user 轮内部（assistant+tool 组不拆）；0=只按 user 轮切（旧行为）", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_PIN_USER_TEXT", "compact-policy", "用户指令原文 pin",
       "被切走的用户原始指令原文保留进摘要块；0=不 pin（旧行为）", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_TIERED_BUDGET", "compact-policy", "三级 token 预算",
       "normal/force/emergency 分档预算；0=只用 normal 单档（旧行为）", "1", "bool"),
    # 压缩效果调试：数值阈值 / 预算
    _s("CODEAGENT_CONTEXT_COMPACT_PIN_MAX_CHARS", "compact-budget", "pin 指令字符上限",
       "用户原始指令 pin 进摘要的字符上限", "16000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_FORCE_RATIO", "compact-budget", "force 档占用比例",
       "上下文占用达到该比例进入 force 档（0-1，默认 0.85）", "0.85", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_EMERGENCY_RATIO", "compact-budget", "emergency 档占用比例",
       "上下文占用达到该比例进入 emergency 档（0-1，默认 0.95）", "0.95", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_TRIGGER_FACTOR", "compact-budget", "自适应触发倍数",
       "触发 token ≥ 阈值×该倍数时少留一轮（需开自适应保留，默认 1.5）", "1.5", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_TOOL_RATIO", "compact-budget", "自适应工具占比阈值",
       "最近保留区工具消息字符占比达该值时少留一轮（默认 0.75）", "0.75", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_RECENT_TOKEN_BUDGET", "compact-budget", "normal 档预算 tokens",
       "常规档保留区 token 预算", "20000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_FORCE_TOKEN_BUDGET", "compact-budget", "force 档预算 tokens",
       "占用 ≥ FORCE_RATIO 时保留区 token 预算", "8000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_EMERGENCY_TOKEN_BUDGET", "compact-budget", "emergency 档预算 tokens",
       "占用 ≥ EMERGENCY_RATIO 时保留区 token 预算", "2000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_RECENT_MAX_CHARS", "compact-budget", "保留区字符上限",
       "最近保留区投影字符上限", "120000", "int"),
    _s("SEED_CONTEXT_SUMMARIZER_MAX_INPUT", "compact-budget", "摘要输入字符上限",
       "送摘要器的 transcript 字符上限", "120000", "int"),

    # WebUI 历史裁剪
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_MAX_CHARS", "webui-history", "历史最大字符数",
       "会话历史回传前裁剪到的字符上限", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_USER_BLOCKS", "webui-history", "历史用户块上限",
       "最多回传几个用户消息块", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_MAX_MESSAGES", "webui-history", "历史最大消息数",
       "最多回传多少条消息", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_REASONING_MAX_CHARS", "webui-history", "思考内容最大字符数",
       "回传历史里思考过程截断长度", "", "int"),

    # 媒体 / 生成 internal
    _s("CODEAGENT_IMAGE_GEN_PRESET_ID", "media", "生图预设 ID", "image_generate 使用的预设", "", "str"),
    _s("CODEAGENT_MUSIC_GEN_PRESET_ID", "media", "音乐生成预设 ID", "music_generate 使用的预设", "", "str"),
    _s("CODEAGENT_VIDEO_GEN_PRESET_ID", "media", "视频生成预设 ID", "video_generate 使用的预设", "", "str"),
    _s("CODEAGENT_VISION_PRESET_ID", "media", "视觉理解预设 ID", "图片理解使用的预设", "", "str"),
    _s("CODEAGENT_AUDIO_PRESET_ID", "media", "音频预设 ID", "音频转写使用的预设", "", "str"),
    _s("CODEAGENT_IMAGE_DIR_ALLOWED_GLOB", "media", "图目录允许后缀",
       "批量读图允许的扩展名（逗号分隔）", "", "str"),
    _s("CODEAGENT_TTS_API_KEY", "media", "TTS API Key", "TTS 服务密钥", "", "secret"),
    _s("CODEAGENT_TTS_HOST", "media", "TTS Host", "TTS 服务地址", "", "str"),
    _s("CODEAGENT_TTS_MODEL", "media", "TTS 模型", "TTS 模型名", "", "str"),
    _s("CODEAGENT_TTS_VOICE_ID", "media", "TTS 音色 ID", "默认 TTS 音色", "", "str"),
    _s("CODEAGENT_TTS_MAX_CHARS", "media", "TTS 最大字符数", "单次合成文本上限", "", "int"),
    _s("CODEAGENT_TTS_TIMEOUT_SEC", "media", "TTS 超时（秒）", "单次合成请求超时", "", "int"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_BASEURL", "media", "输入摘要 BaseURL",
       "用户输入摘要模型地址", "", "str"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_MODEL", "media", "输入摘要模型",
       "用户输入摘要模型名", "", "str"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_MAX_INPUT_CHARS", "media", "输入摘要最大字符数",
       "参与摘要的输入长度上限", "", "int"),

    # 声纹内部 / 浏览器
    _s("CODEAGENT_VOICEPRINT_DIR", "media", "声纹数据目录", "声纹样本与索引目录", "", "str"),
    _s("CODEAGENT_VOICEPRINT_MODEL", "media", "声纹模型路径", "本地 CAM++ 模型路径", "", "str"),
    _s("SEED_BROWSER_ALLOW_PRIVATE_URLS", "browser", "允许访问内网地址",
       "浏览器工具是否允许打开 127.0.0.1 等私有地址", "0", "bool"),
    _s("SEED_BROWSER_ALLOW_REMOTE_DEBUG", "browser", "允许远程调试",
       "浏览器工具是否允许连接 remote-debugging 端口", "0", "bool"),
    _s("SEED_BROWSER_UNHEALTHY_THRESHOLD", "browser", "浏览器不健康阈值",
       "连续失败多少次判定浏览器不可用", "", "int"),
    _s("SEED_BROWSER_CDP_UNHEALTHY_THRESHOLD", "browser", "CDP 不健康阈值",
       "CDP 连接连续失败多少次判定不可用", "", "int"),

    # Seed 协议细节
    _s("SEED_LLM_SEPARATE_REASONING", "llm-wire", "分离 reasoning 字段",
       "请求体把 reasoning 内容单独传", "", "bool"),
    _s("SEED_LLM_CHAT_TEMPLATE_KWARGS", "llm-wire", "chat template kwargs",
       "传给 chat template 的额外 JSON 参数", "", "str"),
    _s("SEED_LLM_EXTRA_BODY", "llm-wire", "额外请求体",
       "合并进 LLM 请求的额外 JSON 字段", "", "str"),
    _s("SEED_LLM_NO_TOPK", "llm-wire", "不下发 top_k", "请求体不带 top_k", "", "bool"),
    _s("SEED_LLM_NO_TOPP", "llm-wire", "不下发 top_p", "请求体不带 top_p", "", "bool"),
    _s("SEED_LLM_INPUT_TOKEN_EST_DIVISOR", "llm-wire", "输入 token 估算除数",
       "字符数 ÷ 该值 ≈ token 数", "", "int"),
    _s("SEED_LLM_CONTEXT_MARGIN", "llm-wire", "上下文安全余量",
       "预留的 token 余量，避免超窗", "", "int"),
    _s("SEED_LLM_SEND_REASONING_CONTENT", "llm-wire", "回传 reasoning 内容",
       "历史消息带上上一轮 reasoning 内容", "", "bool"),
    _s("SEED_LLM_HTTP_REFERER", "llm-wire", "HTTP Referer", "调用 LLM 时的 Referer 头", "", "str"),
    _s("SEED_LLM_APP_TITLE", "llm-wire", "App Title", "调用 LLM 时的 X-Title 头", "", "str"),
    _s("SEED_LLM_MAX_REQUEST_BODY_BYTES", "llm-wire", "请求体大小上限",
       "单次 LLM 请求最大字节数", "", "int"),
    _s("SEED_ASSISTANT_TOOLCALL_PLACEHOLDER", "prompt", "工具调用占位符",
       "历史里 assistant 工具调用占位文本", "", "str"),
    _s("SEED_ASSISTANT_TOOLCALL_PLACEHOLDER_DISABLE", "prompt", "关闭工具调用占位符",
       "1=不写占位文本", "", "bool"),
    _s("SEED_SYSTEM_PROMPT", "prompt", "系统提示词", "覆盖默认系统提示词", "", "str"),
    _s("SEED_PERSONA_MEMORY_MAX_CHARS", "prompt", "人格记忆最大字符",
       "注入的人格记忆长度上限", "", "int"),
    _s("SEED_TOOL_OUTPUT_MAX_CHARS", "prompt", "工具输出最大字符",
       "单个工具输出截断长度", "", "int"),
    _s("SEED_TOOL_ARTIFACTS", "prompt", "工具产物落盘",
       "大段工具输出存成文件引用", "", "bool"),
    _s("SEED_TOOL_ARTIFACTS_MIN_CHARS", "prompt", "产物落盘阈值",
       "输出超过多少字符才落盘", "", "int"),
    _s("SEED_FILE_READ_MAX_BYTES", "prompt", "单文件读取上限",
       "file_read 一次最多读多少字节", "", "int"),

    # 会话标题
    _s("SEED_SESSION_TITLE_LLM", "title", "会话标题用 LLM", "用模型生成会话标题", "", "bool"),
    _s("SEED_SESSION_TITLE_MODE", "title", "会话标题模式", "标题生成策略", "", "str"),
    _s("SEED_SESSION_TITLE_MAX_CHARS", "title", "标题最大字符数", "会话标题长度上限", "", "int"),
    _s("SEED_SESSION_TITLE_MAX_TOKENS", "title", "标题最大 tokens", "生成标题的输出上限", "", "int"),

    # 记忆 / 经验注入
    _s("SEED_MEMORY_LOG", "memory", "记录记忆日志", "把关键事实写入长期记忆", "", "bool"),
    _s("SEED_MEMORY_INJECT", "memory", "注入记忆", "对话前注入长期记忆", "", "bool"),
    _s("SEED_MEMORY_INJECT_MAX_CHARS", "memory", "注入记忆最大字符", "注入记忆的长度上限", "", "int"),
    _s("SEED_MEMORY_INJECT_SESSION_ONLY", "memory", "仅本会话注入", "只注入当前会话的记忆", "", "bool"),
    _s("SEED_CRON_EXPERIENCE_SKIP_DUPLICATE", "memory", "定时经验去重",
       "定时任务跳过重复的经验条目", "", "bool"),
    _s("SEED_CRON_EXPERIENCE_TTL_SECONDS", "memory", "定时经验 TTL（秒）",
       "定时经验条目的有效期", "", "int"),

    # Cron / Webhook
    _s("SEED_CRON", "cron", "启用定时任务", "启用 cron 调度", "1", "bool", True),
    _s("SEED_CRON_TZ", "cron", "定时任务时区", "cron 表达式按此时区解析", "", "str", True),
    _s("SEED_WEBHOOK_DEDUP", "cron", "Webhook 去重", "重复投递只处理一次", "", "bool"),
    _s("SEED_WEBHOOK_DEDUP_TTL_SEC", "cron", "Webhook 去重 TTL（秒）",
       "去重记录保留时长", "", "int"),
    _s("SEED_WEBHOOK_DEDUP_MAX_KEYS", "cron", "Webhook 去重最大条数",
       "去重表最多保留多少 key", "", "int"),

    # Exec / Docker
    _s("SEED_EXEC_BACKEND", "exec", "执行后端", "local / docker", "", "str", True),
    _s("SEED_EXEC_DOCKER_IMAGE", "exec", "Docker 镜像", "执行命令用的容器镜像", "", "str", True),
    _s("SEED_EXEC_DOCKER_WORKDIR", "exec", "Docker 工作目录", "容器内挂载工作目录", "", "str", True),
    _s("SEED_EXEC_DOCKER_NETWORK", "exec", "Docker 网络", "容器网络模式", "", "str", True),
    _s("SEED_MCP_INIT_TIMEOUT", "exec", "MCP 初始化超时（秒）", "MCP server 启动握手超时", "", "int"),

    # 其他
    _s("SEED_SAFETY_REDACT_SECRETS", "safety-internal", "脱敏密钥", "输出中隐藏密钥类字符串", "", "bool"),
    _s("SEED_SAFETY_REDACT_PII", "safety-internal", "脱敏个人信息", "输出中隐藏手机号等 PII", "", "bool"),
    _s("SEED_SAFETY_BASH_TIMEOUT_MAX", "safety-internal", "bash 最大超时（秒）",
       "bash 工具允许的最长超时", "", "int"),
    _s("SEED_LLM_PROJECTION_AUDIT_DIR", "runtime", "快照目录",
       "投影审计快照存放目录", "", "str"),
    _s("SEED_AGENT_SESSIONS_DIR", "runtime", "Agent 会话目录",
       "Agent 会话文件存放目录", "", "str"),
    _s("SEED_LLM_SESSIONS_DIR", "runtime", "LLM 会话目录",
       "LLM 会话文件存放目录", "", "str"),
    _s("SEED_LLM_MAX_TOKENS", "llm-wire", "内核最大输出 tokens",
       "Seed 内核层默认的最大输出 tokens", "", "int"),
]

PARAMS_BY_KEY: dict[str, EnvParam] = {p.key: p for p in PARAMS}

ENV_PARAMS_SHOW_ALL = "CODEAGENT_ENV_PARAMS_SHOW_ALL"
_TRUTHY = ("1", "true", "yes", "on")


def env_params_module_enabled(raw: str | None) -> bool:
    """整个「环境变量参数」模块是否对终端用户可见（默认隐藏）。"""
    return str(raw or "").strip().lower() in _TRUTHY


def get_param(key: str) -> EnvParam | None:
    return PARAMS_BY_KEY.get(key)


def mask_value(param: EnvParam, value: str) -> str:
    """secret 参数：有值返回掩码，未设置返回空串（空串=清空，掩码=保持不变）。"""
    if param.type == "secret":
        return MASK if value else ""
    return value


def params_payload(values: dict[str, str]) -> list[dict]:
    """把 ``{key: 当前生效值}`` 组装成 API 返回的 params 列表。"""
    out: list[dict] = []
    for p in PARAMS:
        out.append({
            "key": p.key,
            "group": p.group,
            "category": p.category,
            "label": p.label,
            "desc": p.desc,
            "default": p.default,
            "type": p.type,
            "restart": p.restart,
            "value": mask_value(p, values.get(p.key, p.default)),
        })
    return out


def coerce_value(param: EnvParam, raw) -> str:
    """把 POST 传来的值规范成写入 env 的字符串；非法值抛 ValueError。"""
    if isinstance(raw, bool):
        s = "1" if raw else "0"
    elif raw is None:
        s = ""
    else:
        s = str(raw).strip()
    if param.type == "bool":
        low = s.lower()
        if low in ("1", "true", "on", "yes"):
            return "1"
        if low in ("0", "false", "off", "no", ""):
            return "0"
        raise ValueError(f"{param.key} 需要布尔值（1/0）")
    if param.type == "int":
        if s == "":
            return ""
        try:
            return str(int(s))
        except ValueError:
            raise ValueError(f"{param.key} 需要整数") from None
    return s
