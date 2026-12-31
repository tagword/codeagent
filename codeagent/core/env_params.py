"""环境变量参数注册表 —— 配置页「全部参数」区块的唯一事实源。

为什么单独建一个注册表：
  `_env_chat_specs` / MCP / 语音 等旧区块各自维护 key→默认值，参数散落各处，
  大量 `CODEAGENT_*` / `SEED_*` 只能手改 `config/env`，终端用户看不到。
  这里把「有哪些参数、怎么显示、属于哪一组」集中成一份，前后端共用。

关键约束（见 docs/ENV_PARAMS_UI.md）：
  - 新增/修改参数只改这里，不要在 handler / JS 里另写一份 key 清单
  - `type == "secret"` 的参数：GET 返回 `MASK`，POST 传 `MASK` 表示不覆盖
  - `group` 只有 user（终端用户常用）/ system（系统与调试，默认折叠）两组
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


@dataclass(frozen=True)
class EnvParam:
    key: str
    group: Group
    label: str
    desc: str
    default: str = ""
    type: ParamType = "str"
    restart: bool = False  # True：改动后需重启服务才完全生效


def _p(
    key: str,
    group: Group,
    label: str,
    desc: str,
    default: str = "",
    type: ParamType = "str",
    restart: bool = False,
) -> EnvParam:
    return EnvParam(key=key, group=group, label=label, desc=desc,
                    default=default, type=type, restart=restart)


def _u(key: str, label: str, desc: str, default: str = "",
       type: ParamType = "str", restart: bool = False) -> EnvParam:
    return _p(key, "user", label, desc, default, type, restart)


def _s(key: str, label: str, desc: str, default: str = "",
       type: ParamType = "str", restart: bool = False) -> EnvParam:
    return _p(key, "system", label, desc, default, type, restart)


PARAMS: list[EnvParam] = [
    # ───────── 模块总开关（system 组）─────────
    _s("CODEAGENT_ENV_PARAMS_SHOW_ALL", "显示环境变量参数面板",
       "1=显示配置页「环境变量参数」模块（含系统与调试参数开关）；留空/0=整个模块对终端用户隐藏。需在 config/env 里配置", "", "bool"),
    # ───────── A 组 · 终端用户参数（group=user）─────────
    _u("CODEAGENT_CHAT_MAX_TOOL_ROUNDS_DEFAULT", "每轮最大工具调用次数",
       "单轮对话里 Agent 最多连续调用工具的轮次", "16", "int"),
    _u("CODEAGENT_CHAT_AUTO_CONTINUE_ON_LIMIT", "工具轮次触顶自动续接",
       "工具轮次用完后自动接着下一段继续做（1=开 / 0=关）", "0", "bool"),
    _u("CODEAGENT_CHAT_AUTO_CONTINUE_MAX_SEGMENTS", "自动续接最大段数",
       "自动续接最多跑到第几段（0=不限）", "4", "int"),
    _u("CODEAGENT_CHAT_MAX_TOKENS", "单次最大输出 tokens",
       "LLM 单次响应最多输出的 token 数", "8192", "int"),
    _u("CODEAGENT_LLM_CONTEXT_SIZE", "上下文预算",
       "上下文窗口 token 预算，留空按模型默认", "", "int"),
    _u("CODEAGENT_CHAT_USER_ROUNDS", "保留最近用户轮数",
       "喂给模型的历史用户轮数", "12", "int"),
    _u("CODEAGENT_CONTEXT_COMPACT", "启用上下文压缩",
       "上下文超阈值时自动摘要压缩（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_CONTEXT_COMPACT_MIN_TOKENS", "压缩触发阈值",
       "上下文超过多少 token 时触发压缩", "30000", "int"),
    _u("CODEAGENT_LLM_PROJECTION_AUDIT", "每轮对话快照开关",
       "是否把每轮发给模型的完整消息存快照（调试用）", "0", "bool"),
    _u("CODEAGENT_LLM_PROJECTION_AUDIT_MAX_DAYS", "快照保留天数",
       "快照保留多久后清理（0=不限）", "30", "int"),
    _u("CODEAGENT_VOICE_DUPLEX_ENABLED", "全双工语音对话",
       "语音对话支持边说边听（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_VOICEPRINT_PROVIDER", "声纹引擎",
       "auto=自动（火山优先，回退本地）/ volc=火山 / campplus=本地", "auto", "str"),
    _u("CODEAGENT_VOICEPRINT_THRESHOLD", "声纹判定阈值",
       "0-1，越大越严格；留空用引擎默认（火山 0.5 / 本地 0.42）", "", "str"),
    _u("CODEAGENT_VOICE_RECORD_DIR", "说话录音保存目录",
       "语音对话音频保存路径", "~/.codeagent/recordings", "str"),
    _u("VOLC_ASR_APPID", "火山 ASR AppID",
       "火山一句话识别（语音转写）AppID", "", "str"),
    _u("VOLC_ASR_API_KEY", "火山 ASR API Key",
       "火山一句话识别（语音转写）密钥", "", "secret"),
    _u("VOLC_ASR_RESOURCE_ID", "火山 ASR Resource ID",
       "火山一句话识别资源 ID", "", "str"),
    _u("CODEAGENT_ATTACHMENTS_MAX_COUNT", "单条消息最多附件",
       "一条消息最多附带几个文件", "8", "int"),
    _u("CODEAGENT_ATTACHMENTS_MAX_BYTES", "单文件大小上限",
       "单个附件最大字节数（默认 20MB）", "20971520", "int"),
    _u("CODEAGENT_ATTACHMENTS_DIR_MAX_FILES", "目录批次图片上限",
       "一次最多读取目录里的多少张图片", "32", "int"),
    _u("CODEAGENT_MEDIA_MAX_BYTES", "音视频附件上限",
       "音频/视频附件最大字节数（默认 100MB）", "104857600", "int"),
    _u("CODEAGENT_SKILLS_AUTO", "按 query 动态选 skill",
       "每轮按用户问题自动注入相关 skill（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_SKILLS_TOP_K", "每轮注入 skill 数",
       "自动选择时最多注入几个 skill", "3", "int"),
    _u("SEED_MCP_ENABLED", "MCP 总开关",
       "启用 MCP 外部工具（1=开 / 0=关）", "1", "bool", True),
    _u("SEED_MCP_REGISTER_TOOLS", "注册 MCP 工具",
       "把 MCP 工具注册进工具列表", "1", "bool", True),
    _u("SEED_MCP_CALL_TIMEOUT", "MCP 调用超时（秒）",
       "单次 MCP 工具调用超时时间", "120", "int"),
    _u("SEED_LSP_ENABLED", "LSP 工具开关",
       "启用代码符号 / 诊断类 LSP 工具", "1", "bool"),
    _u("SEED_HOOKS_ENABLED", "Hooks 开关",
       "启用钩子（工具执行前后自动动作）", "1", "bool"),
    _u("SEED_SAFETY_AUDIT_LOG", "安全审计日志",
       "记录危险操作审计日志", "1", "bool"),
    _u("SEED_SAFETY_BASH_ALLOWED_DIRS", "bash 允许目录",
       "bash 命令只允许在这些目录内执行（冒号分隔，留空不限）", "", "str"),
    _u("SEED_SAFETY_BASH_BLOCKED", "bash 拦截模式",
       "命中即拦截的命令模式（逗号分隔）", "", "str"),
    _u("CODEAGENT_DIARY", "启用日记",
       "Agent 记录每日工作日记（1=开 / 0=关）", "1", "bool"),
    _u("CODEAGENT_DIARY_KEEP_DAYS", "日记保留天数",
       "日记保留多少天", "7", "int"),
    _u("CODEAGENT_PUBLIC_BASE_URL", "对外 URL 前缀",
       "图生视频等需要外部访问的绝对地址前缀", "", "str"),
    _u("CODEAGENT_WEBUI_COOKIE_SECURE", "Cookie Secure 标记",
       "HTTPS 反向代理时设为 1，Cookie 仅走加密连接", "", "bool"),

    # ───────── B 组 · 系统与调试参数（group=system）─────────
    # 路径 / 身份 / 端口
    _s("CODEAGENT_HOME", "数据根目录", "CodeAgent 数据根目录", "~/.codeagent", "str", True),
    _s("CODEAGENT_PROJECT_ROOT", "项目根目录", "默认项目根目录", "", "str", True),
    _s("CODEAGENT_AGENT_ID", "Agent ID", "当前进程的 Agent 标识", "", "str", True),
    _s("CODEAGENT_PORT", "服务端口", "主服务监听端口", "", "int", True),
    _s("CODEAGENT_WEBUI_PORT", "WebUI 端口", "Web 界面监听端口", "", "int", True),
    _s("CODEAGENT_WEBUI_TOKEN", "WebUI 访问 token", "Web 界面登录口令", "", "secret", True),
    _s("CODEAGENT_WEBUI_WS_QUERY_TOKEN", "WebUI WS query token",
       "允许通过 URL query 传 token 跑 WebSocket（调试用）", "", "secret", True),
    _s("CODEAGENT_A2A_HOST", "A2A 监听地址", "Agent2Agent 服务监听地址", "", "str", True),
    _s("CODEAGENT_A2A_BASE_URL", "A2A 对外地址", "其他 Agent 访问本 Agent 的基础 URL", "", "str"),
    _s("CODEAGENT_WEBHOOK_SECRET", "Webhook 密钥", "Webhook 签名校验密钥", "", "secret"),

    # 调试开关
    _s("CODEAGENT_LOG_LEVEL", "日志级别", "DEBUG / INFO / WARNING / ERROR", "", "str"),
    _s("CODEAGENT_SKIP_FOLDER_PICKER", "跳过目录选择器", "1=启动时不弹目录选择", "", "bool"),
    _s("CODEAGENT_AGENT_TOOLS_NO_CACHE", "工具列表不缓存", "每次重新构造工具列表（调试用）", "", "bool"),
    _s("CODEAGENT_AGENT_TOOLS_MODE", "工具模式", "Agent 工具集模式", "", "str"),
    _s("CODEAGENT_ORCHESTRATOR_AUTO_SPLIT", "编排器自动拆分", "复杂任务自动拆给子任务", "", "bool"),
    _s("CODEAGENT_SESSION_CALL_DISABLED", "禁用会话互调", "关闭 session_message 工具", "", "bool"),
    _s("CODEAGENT_SELF_HEALING_ENABLED", "自愈开关", "异常自愈守护（1=开 / 0=关）", "", "bool"),
    _s("CODEAGENT_WATCHDOG_INTERVAL", "看门狗间隔（秒）", "健康检查轮询间隔", "", "int"),
    _s("CODEAGENT_HEARTBEAT_TIMEOUT", "心跳超时（秒）", "多久没心跳判定卡死", "", "int"),
    _s("CODEAGENT_REPLY_TOOL_SUMMARY", "回复附工具摘要", "回复里附带本轮工具调用摘要", "", "bool"),
    _s("CODEAGENT_REPLY_TOOL_SUMMARY_DEEPSEEK", "工具摘要用 DeepSeek", "工具摘要交给 DeepSeek 生成", "", "bool"),

    # 压缩内部
    _s("CODEAGENT_CONTEXT_COMPACT_KEEP_USER_ROUNDS", "压缩保留用户轮数",
       "压缩后仍原样保留的最近用户轮数", "2", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_MID_LOOP", "循环中压缩",
       "工具循环中途也允许触发压缩", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_KEEP", "自适应保留",
       "按上下文占用动态调整保留轮数", "0", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_BASEURL", "摘要模型 BaseURL",
       "压缩摘要调用的 OpenAI 兼容地址", "", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_MODEL", "摘要模型",
       "压缩摘要使用的模型名", "", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_MAX_TOKENS", "摘要最大 tokens",
       "压缩摘要的输出上限", "4096", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_SUMMARIZER_PROMPT_FILE", "摘要提示词文件",
       "自定义压缩摘要提示词文件路径", "", "str"),
    _s("SEED_CONTEXT_COMPACT_MIN_ROUNDS", "最少压缩轮数",
       "对话少于这么多轮不触发压缩", "", "int"),
    _s("SEED_CONTEXT_COMPACT_WARN_RATIO", "压缩预警比例",
       "占用达到上下文比例时给出预警", "", "str"),

    # 压缩效果调试：A/B 开关（默认 1 = 当前行为；0 = 回退旧行为，用于对比）
    _s("CODEAGENT_CONTEXT_COMPACT_SAFE_UNITS", "安全压缩单元切分",
       "切点可落在单个 user 轮内部（assistant+tool 组不拆）；0=只按 user 轮切（旧行为）", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_PIN_USER_TEXT", "用户指令原文 pin",
       "被切走的用户原始指令原文保留进摘要块；0=不 pin（旧行为）", "1", "bool"),
    _s("CODEAGENT_CONTEXT_COMPACT_TIERED_BUDGET", "三级 token 预算",
       "normal/force/emergency 分档预算；0=只用 normal 单档（旧行为）", "1", "bool"),
    # 压缩效果调试：数值阈值 / 预算
    _s("CODEAGENT_CONTEXT_COMPACT_PIN_MAX_CHARS", "pin 指令字符上限",
       "用户原始指令 pin 进摘要的字符上限", "16000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_FORCE_RATIO", "force 档占用比例",
       "上下文占用达到该比例进入 force 档（0-1，默认 0.85）", "0.85", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_EMERGENCY_RATIO", "emergency 档占用比例",
       "上下文占用达到该比例进入 emergency 档（0-1，默认 0.95）", "0.95", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_TRIGGER_FACTOR", "自适应触发倍数",
       "触发 token ≥ 阈值×该倍数时少留一轮（需开自适应保留，默认 1.5）", "1.5", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_ADAPTIVE_TOOL_RATIO", "自适应工具占比阈值",
       "最近保留区工具消息字符占比达该值时少留一轮（默认 0.75）", "0.75", "str"),
    _s("CODEAGENT_CONTEXT_COMPACT_RECENT_TOKEN_BUDGET", "normal 档预算 tokens",
       "常规档保留区 token 预算", "20000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_FORCE_TOKEN_BUDGET", "force 档预算 tokens",
       "占用 ≥ FORCE_RATIO 时保留区 token 预算", "8000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_EMERGENCY_TOKEN_BUDGET", "emergency 档预算 tokens",
       "占用 ≥ EMERGENCY_RATIO 时保留区 token 预算", "2000", "int"),
    _s("CODEAGENT_CONTEXT_COMPACT_RECENT_MAX_CHARS", "保留区字符上限",
       "最近保留区投影字符上限", "120000", "int"),
    _s("SEED_CONTEXT_SUMMARIZER_MAX_INPUT", "摘要输入字符上限",
       "送摘要器的 transcript 字符上限", "120000", "int"),

    # WebUI 历史裁剪
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_MAX_CHARS", "历史最大字符数",
       "会话历史回传前裁剪到的字符上限", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_USER_BLOCKS", "历史用户块上限",
       "最多回传几个用户消息块", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_MAX_MESSAGES", "历史最大消息数",
       "最多回传多少条消息", "", "int"),
    _s("CODEAGENT_WEBUI_SESSION_HISTORY_REASONING_MAX_CHARS", "思考内容最大字符数",
       "回传历史里思考过程截断长度", "", "int"),

    # 媒体 / 生成 internal
    _s("CODEAGENT_IMAGE_GEN_PRESET_ID", "生图预设 ID", "image_generate 使用的预设", "", "str"),
    _s("CODEAGENT_MUSIC_GEN_PRESET_ID", "音乐生成预设 ID", "music_generate 使用的预设", "", "str"),
    _s("CODEAGENT_VIDEO_GEN_PRESET_ID", "视频生成预设 ID", "video_generate 使用的预设", "", "str"),
    _s("CODEAGENT_VISION_PRESET_ID", "视觉理解预设 ID", "图片理解使用的预设", "", "str"),
    _s("CODEAGENT_AUDIO_PRESET_ID", "音频预设 ID", "音频转写使用的预设", "", "str"),
    _s("CODEAGENT_IMAGE_DIR_ALLOWED_GLOB", "图目录允许后缀",
       "批量读图允许的扩展名（逗号分隔）", "", "str"),
    _s("CODEAGENT_TTS_API_KEY", "TTS API Key", "TTS 服务密钥", "", "secret"),
    _s("CODEAGENT_TTS_HOST", "TTS Host", "TTS 服务地址", "", "str"),
    _s("CODEAGENT_TTS_MODEL", "TTS 模型", "TTS 模型名", "", "str"),
    _s("CODEAGENT_TTS_VOICE_ID", "TTS 音色 ID", "默认 TTS 音色", "", "str"),
    _s("CODEAGENT_TTS_MAX_CHARS", "TTS 最大字符数", "单次合成文本上限", "", "int"),
    _s("CODEAGENT_TTS_TIMEOUT_SEC", "TTS 超时（秒）", "单次合成请求超时", "", "int"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_BASEURL", "输入摘要 BaseURL",
       "用户输入摘要模型地址", "", "str"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_MODEL", "输入摘要模型",
       "用户输入摘要模型名", "", "str"),
    _s("CODEAGENT_USER_INPUT_SUMMARY_MAX_INPUT_CHARS", "输入摘要最大字符数",
       "参与摘要的输入长度上限", "", "int"),

    # 声纹内部 / 浏览器
    _s("CODEAGENT_VOICEPRINT_DIR", "声纹数据目录", "声纹样本与索引目录", "", "str"),
    _s("CODEAGENT_VOICEPRINT_MODEL", "声纹模型路径", "本地 CAM++ 模型路径", "", "str"),
    _s("SEED_BROWSER_ALLOW_PRIVATE_URLS", "允许访问内网地址",
       "浏览器工具是否允许打开 127.0.0.1 等私有地址", "0", "bool"),
    _s("SEED_BROWSER_ALLOW_REMOTE_DEBUG", "允许远程调试",
       "浏览器工具是否允许连接 remote-debugging 端口", "0", "bool"),
    _s("SEED_BROWSER_UNHEALTHY_THRESHOLD", "浏览器不健康阈值",
       "连续失败多少次判定浏览器不可用", "", "int"),
    _s("SEED_BROWSER_CDP_UNHEALTHY_THRESHOLD", "CDP 不健康阈值",
       "CDP 连接连续失败多少次判定不可用", "", "int"),

    # Seed 协议细节
    _s("SEED_LLM_SEPARATE_REASONING", "分离 reasoning 字段",
       "请求体把 reasoning 内容单独传", "", "bool"),
    _s("SEED_LLM_CHAT_TEMPLATE_KWARGS", "chat template kwargs",
       "传给 chat template 的额外 JSON 参数", "", "str"),
    _s("SEED_LLM_EXTRA_BODY", "额外请求体",
       "合并进 LLM 请求的额外 JSON 字段", "", "str"),
    _s("SEED_LLM_NO_TOPK", "不下发 top_k", "请求体不带 top_k", "", "bool"),
    _s("SEED_LLM_NO_TOPP", "不下发 top_p", "请求体不带 top_p", "", "bool"),
    _s("SEED_LLM_INPUT_TOKEN_EST_DIVISOR", "输入 token 估算除数",
       "字符数 ÷ 该值 ≈ token 数", "", "int"),
    _s("SEED_LLM_CONTEXT_MARGIN", "上下文安全余量",
       "预留的 token 余量，避免超窗", "", "int"),
    _s("SEED_LLM_SEND_REASONING_CONTENT", "回传 reasoning 内容",
       "历史消息带上上一轮 reasoning 内容", "", "bool"),
    _s("SEED_LLM_HTTP_REFERER", "HTTP Referer", "调用 LLM 时的 Referer 头", "", "str"),
    _s("SEED_LLM_APP_TITLE", "App Title", "调用 LLM 时的 X-Title 头", "", "str"),
    _s("SEED_LLM_MAX_REQUEST_BODY_BYTES", "请求体大小上限",
       "单次 LLM 请求最大字节数", "", "int"),
    _s("SEED_ASSISTANT_TOOLCALL_PLACEHOLDER", "工具调用占位符",
       "历史里 assistant 工具调用占位文本", "", "str"),
    _s("SEED_ASSISTANT_TOOLCALL_PLACEHOLDER_DISABLE", "关闭工具调用占位符",
       "1=不写占位文本", "", "bool"),
    _s("SEED_SYSTEM_PROMPT", "系统提示词", "覆盖默认系统提示词", "", "str"),
    _s("SEED_PERSONA_MEMORY_MAX_CHARS", "人格记忆最大字符",
       "注入的人格记忆长度上限", "", "int"),
    _s("SEED_TOOL_OUTPUT_MAX_CHARS", "工具输出最大字符",
       "单个工具输出截断长度", "", "int"),
    _s("SEED_TOOL_ARTIFACTS", "工具产物落盘",
       "大段工具输出存成文件引用", "", "bool"),
    _s("SEED_TOOL_ARTIFACTS_MIN_CHARS", "产物落盘阈值",
       "输出超过多少字符才落盘", "", "int"),
    _s("SEED_FILE_READ_MAX_BYTES", "单文件读取上限",
       "file_read 一次最多读多少字节", "", "int"),

    # 会话标题
    _s("SEED_SESSION_TITLE_LLM", "会话标题用 LLM", "用模型生成会话标题", "", "bool"),
    _s("SEED_SESSION_TITLE_MODE", "会话标题模式", "标题生成策略", "", "str"),
    _s("SEED_SESSION_TITLE_MAX_CHARS", "标题最大字符数", "会话标题长度上限", "", "int"),
    _s("SEED_SESSION_TITLE_MAX_TOKENS", "标题最大 tokens", "生成标题的输出上限", "", "int"),

    # 记忆 / 经验注入
    _s("SEED_MEMORY_LOG", "记录记忆日志", "把关键事实写入长期记忆", "", "bool"),
    _s("SEED_MEMORY_INJECT", "注入记忆", "对话前注入长期记忆", "", "bool"),
    _s("SEED_MEMORY_INJECT_MAX_CHARS", "注入记忆最大字符", "注入记忆的长度上限", "", "int"),
    _s("SEED_MEMORY_INJECT_SESSION_ONLY", "仅本会话注入", "只注入当前会话的记忆", "", "bool"),
    _s("SEED_CRON_EXPERIENCE_SKIP_DUPLICATE", "定时经验去重",
       "定时任务跳过重复的经验条目", "", "bool"),
    _s("SEED_CRON_EXPERIENCE_TTL_SECONDS", "定时经验 TTL（秒）",
       "定时经验条目的有效期", "", "int"),

    # Cron / Webhook
    _s("SEED_CRON", "启用定时任务", "启用 cron 调度", "1", "bool", True),
    _s("SEED_CRON_TZ", "定时任务时区", "cron 表达式按此时区解析", "", "str", True),
    _s("SEED_WEBHOOK_DEDUP", "Webhook 去重", "重复投递只处理一次", "", "bool"),
    _s("SEED_WEBHOOK_DEDUP_TTL_SEC", "Webhook 去重 TTL（秒）",
       "去重记录保留时长", "", "int"),
    _s("SEED_WEBHOOK_DEDUP_MAX_KEYS", "Webhook 去重最大条数",
       "去重表最多保留多少 key", "", "int"),

    # Exec / Docker
    _s("SEED_EXEC_BACKEND", "执行后端", "local / docker", "", "str", True),
    _s("SEED_EXEC_DOCKER_IMAGE", "Docker 镜像", "执行命令用的容器镜像", "", "str", True),
    _s("SEED_EXEC_DOCKER_WORKDIR", "Docker 工作目录", "容器内挂载工作目录", "", "str", True),
    _s("SEED_EXEC_DOCKER_NETWORK", "Docker 网络", "容器网络模式", "", "str", True),
    _s("SEED_MCP_INIT_TIMEOUT", "MCP 初始化超时（秒）", "MCP server 启动握手超时", "", "int"),

    # 其他
    _s("SEED_SAFETY_REDACT_SECRETS", "脱敏密钥", "输出中隐藏密钥类字符串", "", "bool"),
    _s("SEED_SAFETY_REDACT_PII", "脱敏个人信息", "输出中隐藏手机号等 PII", "", "bool"),
    _s("SEED_SAFETY_BASH_TIMEOUT_MAX", "bash 最大超时（秒）",
       "bash 工具允许的最长超时", "", "int"),
    _s("SEED_LLM_PROJECTION_AUDIT_DIR", "快照目录",
       "投影审计快照存放目录", "", "str"),
    _s("SEED_AGENT_SESSIONS_DIR", "Agent 会话目录",
       "Agent 会话文件存放目录", "", "str"),
    _s("SEED_LLM_SESSIONS_DIR", "LLM 会话目录",
       "LLM 会话文件存放目录", "", "str"),
    _s("SEED_LLM_MAX_TOKENS", "内核最大输出 tokens",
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
