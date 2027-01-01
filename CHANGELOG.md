# Changelog

## 1.2.34 (2027-01-01)

- **feat(webui)：TOTP 6 位动态码登录（长 token 之外的第二入口）**
  - 新增 `codeagent/web/totp.py`：RFC 6238 纯 stdlib 实现（HMAC-SHA1 / 30s / 6 位 / ±1 步窗口 / `hmac.compare_digest`）
  - secret 存 `config/totp.secret`（0600），环境变量 `CODEAGENT_WEBUI_TOTP_SECRET` 覆盖；未配置 → TOTP 关闭，不影响长 token 登录
  - `POST /api/ui/auth` 保留 `{"token": ...}`，新增 `{"totp": "123456"}`（签发与 token 登录完全相同的 cookie）；`GET /api/ui/auth/status` 增 `totp_enabled`
  - **失败限速（TOTP 可用性的前置条件）**：15 分钟内失败 5 次 → 锁 15 分钟，`429` + `Retry-After`，token / TOTP 两入口共用计数，成功即清零；同一 time step 的码只接受一次（重放防护）
  - 登录页新增 6 位码入口（`one-time-code`，窄屏适配，未配置 TOTP 时隐藏）
  - CLI：`codeagent webui-token totp-init [--force]` / `totp-show`（打印 `otpauth://` URI + secret；可选 extra `[totp]` = `qrcode` 渲染终端二维码）
  - 安全加固：非 ASCII 数字 / 非 ASCII cookie / 非 ASCII webhook 签名头此前会让 `hmac.compare_digest` 抛 `TypeError`（500）——统一改为 ASCII 校验 + bytes 比较，走正常 401/False 路径并计入限速
  - 文档：`docs/webui-totp-login.md`、`ARCHITECTURE.md` §7
  - 测试：`tests/test_totp.py` + `tests/test_auth_routes.py` 等，全套 1095 passed / 1 skipped，ruff 干净

## 1.2.33 (2026-12-31)

- **feat(env-params)：全局参数按类别分组展示**
  - 注册表新增 `category` 字段 + `CATEGORIES` 分类表（user 组 9 类 / system 组 14 类），150 项参数全部归类
  - 配置页面板每组内按类别渲染为可折叠 `details` 小节（标题带条目数 + 一句话说明）；user 组默认展开、system 组默认折叠，搜索命中自动展开
  - `GET /api/ui/env/params` 增返回 `categories`；参数行增加 `category` 字段
  - 补测试：分类合法性（无空分类 / 无跨组串类）+ 接口返回 + 前端渲染

## 1.2.32 (2026-12-31)

- **feat(compact)：压缩效果调试参数进配置页面板（系统与调试参数组）**
  - 3 个 A/B 开关（默认 1 = 当前行为）：`CODEAGENT_CONTEXT_COMPACT_SAFE_UNITS` / `_PIN_USER_TEXT` / `_TIERED_BUDGET`
  - 数值阈值：`_PIN_MAX_CHARS` / `_FORCE_RATIO` / `_EMERGENCY_RATIO` / `_ADAPTIVE_TRIGGER_FACTOR` / `_ADAPTIVE_TOOL_RATIO`
  - 补登已有但面板缺失的 5 项：三档 `*_TOKEN_BUDGET`、`_RECENT_MAX_CHARS`、`SEED_CONTEXT_SUMMARIZER_MAX_INPUT`
  - 依赖 `seed-kernel>=1.0.37`

## 1.2.31 (2026-12-31)

- **chore(lint)：ruff 基线 8 → 0（无行为变更）**
  - `packaging/package_launcher.py` / `prepare_bundle_tools.py`：`contextlib.suppress`、去掉未用变量、
    去掉空 f-string、`open(devnull)` 保留打开态并加 noqa；`tests/test_voice_mode.py` import 排序

## 1.2.30 (2026-12-31)

- **fix(compact)：工具循环前不再 strip 临时字段**（`_source_idx`、`_auto_continue_nudge`）
  - 涉及 Web UI `chat_turn`、CLI `cli/main.py`；否则 mid-loop 压缩找不到持久化锚点、续跑 nudge 会被误判成用户指令
- **fix(compact)：CLI 与 `runtime/llm_worker` 补齐 `on_compact` 回调** — mid-loop 压缩结果写回 `chat_sess.messages`

## 1.2.29 (2026-12-31)

- **fix(todo)：未分类会话待办可见**
  - WebUI `api_projects_todos_list` 不再对未分类返回空列表，改查 `__unassigned__` 桶
  - `auto_continue.get_pending_todos` 不再因 project_id 为空提前返回空，未分类会话的待办也能驱动续跑

## 1.2.28 (2026-12-31)

- **修复运行时提示里的路径基准用错根目录**（`$AGENT_STATE` / `$DOCS` / `$SCRIPTS` 等）
  - `_codeagent_vars_dict` 此前固定用 `Path.cwd()`，在项目工作区 ≠ 进程 cwd 的会话里
    显示的路径与 `state_write(scope="agent")` 实际写入位置不一致
  - 改为 `_workspace_root(agent_id, project_id)`：项目 registry path 优先，否则 cwd
    （与 state 工具同一来源 `seed.core.project_state.project_root`）
  - rules 读取、`$WORKSPACE`、persona hash（缓存失效）同步按项目根目录
  - `fresh_system_prompt` / `get_cached_system_prompt` 增加 `project_id`，三个调用点（chat_turn / llm_worker / cli）传入

## 1.2.27 (2026-12-31)

- compact 注入的项目内 agent 工作状态改走 `seed.core.project_state.read_agent_state`（路径公式单一来源）

## 1.2.26 (2026-12-31)

- **compact 注入补回「项目内 agent 工作状态」这一层**：注入块同时含
  - `## 当前项目状态`（项目共享：`projects-data/<pid>/state/`）
  - `## 本 Agent 在该项目的工作状态（.codeagent/<agent_id>/state.md）`（各 agent 独立）
  - 缺省时给提示行而非跳过
- 两层设计：同项目多 agent 协作时，项目状态共享、agent 工作状态互不覆盖

## 1.2.25 (2026-12-31)

### compact 后注入的状态改为「项目级」

- `compact_state.inject_state_into_system(api_msgs, agent_id, project_id="", session_id="")`：
  不再读 agent 级 `state.md`，改读 **项目级会话状态**
  （`seed.core.project_state.compose_state_text` → 本会话分片 + 同项目其它会话摘要）
- 本项目暂无状态时注入一行提示（用 `state_write` 记录、`state_read`/`state_list` 读），
  而不是静默跳过
- 调用点补传 `project_id` / `session_id`：`chat_turn.py`（3 处 compact 注入）、`llm_worker.py`
- `compact_summarizer_prompt.md` 的 Continuation pointers 由 `state.md ($AGENT_STATE)` 改成项目状态
  （`state_read` / `state_write`）
- 依赖下限：`seed-kernel>=1.0.31`、`seed-toolbox[code]>=1.0.18`

## 1.2.24 (2026-12-31)

### 会话归档 + 调用完成通知

- **会话归档**：`session_list` 新增 `include_archived` 参数（默认隐藏已归档，行内带 `archived` 标记）；
  新增 `archive_session` runtime 方法（软删除，只改 registry 的 `archived` 标记，历史保留）
- **调用完成通知（inbox）**：`session_message` 每次结束（done/error/timeout/cancelled）向发起方会话写一条
  `agents/<id>/session_calls/inbox/<caller_session_id>.jsonl`（call_id/target/status/rounds/total_tokens/
  duration_ms/reply_preview，上限 200 行），用 `session_inbox` 工具读取（替代记 call_id 轮询）
- 依赖下限：`seed-toolbox[code]>=1.0.17`

## 1.2.23 (2026-12-31)

### 过程观测：per-call trace + 上下文预算读数 + agent description

- **per-call trace**：`session_message` 调用的过程事件写到
  `agents/<id>/session_calls/traces/<call_id>.jsonl`（run_started / tool_start(工具名, 轮次) /
  context_usage / context_compact / finished(status, rounds, total_tokens, duration_ms)），
  每次调用上限 300 条（`MAX_TRACE_LINES`）
- **上下文预算读数**：`session_list` 每行新增 `context_tokens`（prompt/peak 较大值）、
  `context_limit`、`context_pct`、`compact_min_tokens` —— 一眼看出会话的上下文占用率
- **`list_agents` description**：磁盘注册的 agent 从 `persona/identity.md` 首行（跳过 markdown 标题）
  提取一句话描述填入 `AgentHandle.metadata["description"]`
- 依赖下限：`seed-toolbox[code]>=1.0.16`

## 1.2.22 (2026-12-31)

### 会话间消息最小闭环：结果契约 + 幂等 key

- **结果契约**（`result_contract="default"`）：注入目标的消息末尾附 `[结果契约]`，
  要求回复以四字段 JSON 块结尾 `{files_changed, verified, artifacts, unfinished}`；
  契约从**完整回复**解析（reply 截断前）→ payload 新增 `structured` / `contract_ok` / `contract_error`
- **幂等 key**（`idempotency_key`）：同 key 同目标不重复执行——还在跑就续等，跑完直接复用结果
  （`idempotent_replay=true`）；同 key 换目标 → `rejected / idempotency_conflict`
- 防环/深度（`MAX_DEPTH=2` + `session_call_chain`）已有，本轮补测试覆盖说明
- 依赖下限：`seed-kernel>=1.0.29`、`seed-toolbox>=1.0.15`

## 1.2.21 (2026-12-31)

### 自主新建项目与会话（project_create / session_create）

`session_message` 过去只能指向已存在的 `(project_id, session_id)`，Agent 无法自己开新会话/新项目。现在补齐：

- `project_create(name, path="")` → `seed.core.proj_reg.create_project`（非空、≤120 字校验）
- `session_create(project_id="", title="")` → `uuid4().hex` 作 session_id，
  落空会话文件（`load_or_create_chat_session` + `persist_chat_session`）并注册进项目 registry，
  **立刻出现在 `session_list`**，随后即可 `session_message`

### 后端

- `codeagent/runtime/session_call.py`：新增 `create_project` / `create_session`
  （校验：空名 → `empty_name`，超长 → `name_too_long`，项目不存在 → `project_not_found`）
- `codeagent/runtime/session_bus.py`：`CodeAgentSessionBus.create_project` / `create_session` 适配
- 依赖下限：`seed-kernel>=1.0.28`、`seed-toolbox[code]>=1.0.14`
- 文档：`docs/session-messaging.md` §6.5

## 1.2.20 (2026-12-31)

### LLM preset 多能力（capabilities）

**一个模型一份配置，可同时支持多个能力**（chat / vision / image / audio / speech / music / video_gen），
解除原来 `use_type` 单值互斥；老数据（只有 `use_type` 或单个 `supports_*`）继续可用。
**只勾了什么能力，就只算什么能力**——不再隐式补 `chat`，徽标也只显示实际勾选的能力。

### 后端

- `seed-model-providers`：新增 `CAPABILITY_FLAGS` / `normalize_capabilities` / `preset_capabilities`；
  `materialize_preset_from_form` 输出 `capabilities` 数组 + 多个 `supports_*`；
  优先级 显式 `capabilities` > `use_type` > 目录推断 > chat；`use_type` 保留为兼容主用途（优先非 chat 能力）
- `seed`：`llm_presets.save_presets` 保留 `capabilities` 列表并按能力回写 `supports_*`（含 `supports_video_gen`）；
  `_cfg_capabilities` 不再隐式补 `chat`
- `seed-tools`：`resolve_capability_preset` 支持 capabilities 列表，并在「活动上下文 → 环境变量」之后
  增加第 3 级兜底：读 `config/default_presets.json` 的对应能力槽位（配置页「默认模型」行写入）
- `codeagent`：`preset_supports_vision` / `preset_supports_audio` 识别 `capabilities` 列表；
  `vision_models` / `audio_models` 兜底读 `default_preset_ids` 槽位；
  `speech_synth` 优先选勾了 `speech` 能力的 preset（对话默认次之）；
  `default_presets` 新增 `slot_capability()` / `capability_slot()`（槽位 `image_gen` ↔ 能力 `image`）
- `POST /api/ui/llm/presets/default`：**一次只设一个槽位**（去掉早期 `extra_slots` 批量展开）；
  `use_type` 接受能力 key（`image` → `image_gen`）；返回 `default_preset_ids`

### 前端

- 「多模型预设」改为**平铺列表**（多能力 preset 只出现一次）；顶部新增**「默认模型」行**：
  对话 / 识图 / 生图 / 语音 / 音乐 / 视频 各一个下拉（只列支持该能力的 preset，空 = 未配置）
- 卡片去掉「设为默认」按钮；能力徽标只显示实际勾选的能力，命中该能力默认的标「默认 ·」
- 表单「用途」单选 → 「能力（可多选）」chips（`.preset-cap-chip`）；模型下拉列出供应商全部模型，不再按用途过滤
- 各多模态下拉（chat / vision / image / audio / music / video_gen）统一走 `presetSupportsCapability(p, cap)`；
  `ModelStackState.getEffectiveModel` 增加第 3 级兜底：服务端 `default_preset_ids`

### 测试

- `codeagent/tests/test_preset_support.py`：capabilities 列表判定 + 槽位↔能力映射 + 默认槽位端点（单槽位写入/清空/未知槽位 400）+ speech 优先
- `seed-model-providers/tests/test_model_providers.py`：多能力 materialize / 规范化用例
- `seed-tools/tests/test_preset_helpers.py`：默认槽位兜底与优先级（5 例）

### 依赖（多能力 preset 需要全链路新版本）

- `seed-kernel>=1.0.27`（原 `>=1.0.26`）：`save_presets` 写 `capabilities` 列表、不再隐式补 `chat`
- `seed-model-providers>=1.0.6`（原 `>=1.0.5`）：`normalize_capabilities` / 多能力 materialize
- `seed-toolbox[code]>=1.0.13`（原 `>=1.0.12`）：`resolve_capability_preset` 支持 capabilities + 默认槽位兜底

## 1.2.19 (2026-12-29)

### 依赖（避开 seed-kernel 1.0.25 的 bash 丢失回归）

- `seed-kernel>=1.0.26`（原 `>=1.0.25`）：1.0.25 的 agent_tools 分层改动会让**没有
  tools.json / 只有 acquired.allow 的 agent 丢失 bash、file_write、file_edit 等能力工具**；
  1.0.26 把「能力工具」与「写/副作用工具」拆表修复，无 tools.json 时能力工具仍进 innate
- `seed-toolbox[code]>=1.0.12`（原 `>=1.0.10`）：同步把 seed-kernel 下限提到 1.0.26
- `seed-model-providers>=1.0.5`（不变）

## 1.2.18 (2026-12-29)

### 依赖（补上依赖库版本下限）

- `seed-kernel>=1.0.25`（此前无下限）：本版用到的 session-bus 注入点 / `chat_ctx` /
  中途压缩孤儿修复 / projection_audit 保留策略 / agent_tools 分层判定
- `seed-toolbox[code]>=1.0.10`（原 `>=1.0.9`）：`session_list/message/status/cancel` 会话间消息工具
- `seed-model-providers>=1.0.5`（不变，已是最新）
- 先发布上游再发本包：seed-kernel v1.0.25、seed-toolbox v1.0.10

## 1.2.17 (2026-12-29)

### 新增

- **用户说话录音本地保存（WebUI，默认关闭）**
  - 配置页「语音」fieldset 新增复选框「保存我的说话录音」`#voiceRecordChk`（状态记 `localStorage oa_save_voice_audio`）
  - 全双工 / 长按语音输入识别时顺带上报音频：`POST /api/audio/record` 落盘 `~/.codeagent/recordings/YYYY-MM-DD/HHMMSS-mmm.wav`（目录可用 `CODEAGENT_VOICE_RECORD_DIR` 覆盖），
    识别出文本后 `POST /api/audio/record-text` 补写同名 `.txt` sidecar；`GET /api/audio/record` 返回目录与今日段数
  - 新模块：`codeagent/core/voice_recording.py`、`codeagent/server/audio_record_api.py`、`codeagent/web/static/06i-voice-record.js`、`01g-tts-voice-link.js`（朗读面板「去语音设置」跳转）
  - 测试：`tests/test_voice_recording.py`（6 项）+ `tests/test_voice_record.js`

### 新增

- **「环境变量参数（全量）」模块默认对终端用户隐藏，由 `config/env` 里的 `CODEAGENT_ENV_PARAMS_SHOW_ALL` 控制**
  - 未设置 / 为 0：配置页不渲染该模块（`<fieldset id="fieldsetEnvParams" hidden>`），`GET/POST /api/ui/env/params` 返回 404（不暴露模块存在）
  - 设为 `1`（`~/.codeagent/config/env`）：模块开放，前端拿到 200 后显示
  - 新增注册表常量 `CODEAGENT_ENV_PARAMS_SHOW_ALL`（system 组）+ `env_params_module_enabled()` 判定 helper
  - 可见时仍默认只显示 35 项终端用户参数，右上角「显示全部参数」开关打开后才显示系统与调试参数
  - 测试：`tests/test_env_params.py` 新增默认 404 / env 文件开启 200 / helper 真假值 / 前端静态契约 4 项；Playwright 拦截 404 验证模块保持隐藏
### 新增

- **环境变量参数面板默认只显示终端用户参数，新增「显示全部参数」开关**
  - 配置页「环境变量参数」区块右上角新增开关（`#btnEnvParamsShowAll` / `#chkEnvParamsShowAll`）：默认关闭，只显示 35 项终端用户参数；
    打开后才显示 101 项系统与调试参数（路径、协议细节、内部调试开关）
  - 开关状态记 `localStorage`（`ca.envParams.showAll`），刷新后保持；状态栏文案随开关切换（隐藏时提示已隐藏项数）
  - 搜索框搜索时同样跳过隐藏组，避免「搜到了却看不见」
  - 系统组由默认折叠的 `<details>` 改为普通容器 `#envParamsSystemGroup`（默认 `display:none`）
  - 测试：`tests/test_env_params.py` 新增 `test_system_params_hidden_behind_showall_toggle`；Playwright E2E 验证默认隐藏 / 开关显示 / 刷新保持 / 无 console error

- **配置页补齐声纹锁参数：声纹引擎（火山 / 本地 / 自动）+ 判定阈值**
  - 之前这两项只能手改 env 文件（`CODEAGENT_VOICEPRINT_PROVIDER` / `CODEAGENT_VOICEPRINT_THRESHOLD`），配置页看不到也改不了
  - `codeagent/core/env.py` 新增两个 key；`_env_chat_specs()` 加入两项（`GET/POST /api/ui/env/chat` 可读写，保存即生效）
  - 配置页「聊天与会话」表单新增「语音声纹锁」两行：引擎下拉（自动 / 火山 / 本地 CAM++）+ 阈值输入（0-1，留空用引擎默认 0.5 / 0.42），
    右侧提示当前生效引擎 / 是否已注册 / 阈值（读 `/api/audio/voiceprint`）
  - `11e-env-config.js` 回填、校验（阈值超范围报错）、保存后刷新提示
  - 测试：`tests/test_env_chat.py` 增 specs 覆盖；新增 `tests/test_voiceprint_config_ui.py`（4 项静态契约）；全量 985 passed / 1 skipped

- **声纹锁升级：火山引擎声纹引擎 + 一次调用完成「识别 + 声纹比对」**
  - 背景：火山声纹比对比内嵌在大模型流式 ASR（`bigmodel_async`）里，返回
    `utterances[].attributes.voiceprint_matches[].similarity`；注册走管理 API `UpdateVoiceprint`
    （需要公网可拉的 `AudioUrl`，5~30s）
  - 新增 `codeagent/core/voiceprint_volc.py`：`register_voiceprint` / `delete_voiceprint` /
    `recognize`（流式发 PCM，取最终包最高相似度与文本）；资源 `volc.bigasr.sauc.duration`
  - 新增 `codeagent/core/voiceprint_service.py`：provider 选择（`CODEAGENT_VOICEPRINT_PROVIDER`
    = auto|volc|campplus，auto 规则：已注册档案的引擎 > 火山 > 本地 CAM++）、单主人档案、
    阈值分引擎（volc 0.5 / campplus 0.42，`CODEAGENT_VOICEPRINT_THRESHOLD` 统一覆盖）、
    `enroll` / `verify` / `recognize_with_lock` / `clear`（清除时同步删远端声纹）
  - 路由：新增 `POST /api/audio/voiceprint/transcribe`（一步返回 `{text, match, score, threshold, reason}`）；
    新增公开 `GET /api/audio/voiceprint/enroll-audio/{token}`（注册期一次性公网音频 URL，300s 过期，
    URL 由请求 `X-Forwarded-*` 或 `CODEAGENT_PUBLIC_BASE_URL` 推导）；`enroll`/`verify`/`status`/`clear` 改走 service
  - 前端：`06h-voice-lock.js` 新增 `transcribe()` 与 provider 文案；`06e-voice-duplex.js` 声纹锁开启时
    走合并接口（省一次 ASR 调用），不匹配/太短/未注册/失败一律 fail-closed 忽略
  - `volc_asr.transcribe_long`：长音频分片逻辑下沉到 core，`audio_api._transcribe_volc_long` 改为委托
  - 实测（火山，8.6s 注册音频）：同人 0.9152（返回文本）/ 异人 0.1051（文本置空）；注册 6s 录音（前端 6 秒，火山下限 5 秒）
  - 测试：新增 `tests/test_voiceprint_volc.py` 20 项、`tests/test_voice_lock.js` +transcribe 8 断言；
    全量 980 passed / 1 skipped；ruff 通过

### 新增

- **声纹锁：全双工语音只听主人声音（本地 CAM++ 声纹）**
  - 背景：火山声纹只有管理接口（注册/查询/删除）无比对/识别接口，本地用 CAM++ ONNX 完成比对
  - 新增 `codeagent/core/voiceprint.py`：80 维 Kaldi fbank + CMN → CAM++（28MB ONNX，192 维 embedding）
    → 余弦相似度；档案 `~/.codeagent/voiceprint/owner.json`（0600）；模型
    `~/.codeagent/models/voiceprint/campplus_cn.onnx`
  - 寄存器：`CODEAGENT_VOICEPRINT_MODEL` / `CODEAGENT_VOICEPRINT_DIR` /
    `CODEAGENT_VOICEPRINT_THRESHOLD`（默认 0.42；官方示例 0.31；实测同人 0.60 / 异人 0.02~0.09）
  - 路由：`GET|DELETE /api/audio/voiceprint`、`POST /api/audio/voiceprint/enroll`（3~30s）、
    `POST /api/audio/voiceprint/verify`（<0.6s 判 too_short）
  - 前端：新增 `06h-voice-lock.js` + `06h-voice-lock.css`；朗读面板新增「声纹锁」复选框、
    「录制我的声纹（5 秒）」/「清除声纹」按钮与状态提示；`06e-voice-duplex.js` 的
    `transcribeAndSend` 在送 ASR 之前先做声纹校验，不匹配/太短/校验失败一律忽略（fail-closed）
  - 测试：`tests/test_voiceprint.py` 14 项、`tests/test_voice_lock.js` 25 项；全量 960 passed / 1 skipped

### 新增

- **全双工语音对话开关 `CODEAGENT_VOICE_DUPLEX_ENABLED`（默认 `1`）**
  - `codeagent/core/env.py` 新增 key；`webui_api_helpers._env_chat_specs()` 加入（设置页可读写）
  - `06e-voice-duplex.js`：启动时读 `/api/ui/env/chat`，为 `0` 时隐藏 dock 的 `#duplexBtn` 并退出当前会话；
    `window.__voiceDuplex.setEnabled/isEnabled`；监听 `ca:duplex-enabled-changed` 即时生效
  - 设置页「聊天与会话」新增复选框 `#duplexEnabledChk`，保存后派发 `ca:duplex-enabled-changed`
  - 测试：`tests/test_voice_duplex.js` 新增 D7（5 断言）；全量 942 passed / 1 skipped

### 改进

- **团队运行成本可观测：run 级 usage 聚合**
  - `codeagent/server/team_engine.py`：新增 `_run_usage_total()`，在 run 结束（done/failed）、
    手动停止（cancel）、watchdog 判超时（sweep_stale_runs）时写入 `run.usage = {prompt_tokens, completion_tokens, total_tokens}`
  - `create_run` 初始化 `usage` 零值，API/UI 无需再逐 step 求和
  - `codeagent/web/static/25-teams-panel.js`：`_runUsageTotal` 优先读 `run.usage`，老数据回退逐 step 求和
  - 测试：`tests/test_team_engine.py` +4（聚合/容错/真实执行写入/取消写入）、`tests/test_team_panel_usage.js` +2 断言

- **拆分 `webui_api_app.py`（377 → 78 行）—— 纯 helper 抽到 `webui_api_helpers.py`**
  - 18 个无 app 依赖的纯函数（`_parse_env_file` / `_safe_under` / `_resolve_project_id` /
    `_session_history_json_for_session` / `_llm_probe_response` 等）搬进 `codeagent/server/webui_api_helpers.py`
  - `webui_api_app.py` 只留 `build_webui_api_app` + re-export（既有 `from ...webui_api_app import _xxx` 路径不变）
  - 路由表逐条比对：91 条 path+methods 完全一致
  - 测试：`tests/test_archive_probe.py` 两处 `mod.asyncio` 桩改指 `webui_api_helpers`；全量 937 passed / 1 skipped

- **团队运行面板展示 token 用量**
  - `codeagent/web/static/25-teams-panel.js`：步骤头显示 `21.2k tok`（悬停看 输入/输出/模型），
    运行状态行显示整次运行合计；Markdown 导出每步带 `· N tokens`
  - `codeagent/web/static/25-teams-panel.css`：`.team-step__usage` / `.team-run-usage`
  - 测试：`tests/test_team_panel_usage.js`（静态契约 + `_fmtTokens` / `_runUsageTotal` / `_stepUsageHtml` 行为）

### 修复

- **自动续跑分段耗尽静默停止 + 设置页轮次上限不生效**
  - `codeagent/server/chat_turn.py`：轮次预算回退链补上产品别名 `CODEAGENT_CHAT_MAX_TOOL_ROUNDS_DEFAULT`
    （原只认 `SEED_MAX_TOOL_ROUNDS`，与设置页写入的 key 不同名，seed_bridge 同后缀桥接不到 → 填 16 仍跑 24）
  - 段数上限用完且最后一段仍停在 `max_tool_rounds` 时置 `auto_continue_exhausted=True` 并打 warning；
    返回值、`run_finished` WS 事件（`04-ws-connect.js`）均透出该字段，前端 toast 提示「任务可能未完成」
  - `01-theme.css` 新增 `--warning` 变量（亮/暗两套）
  - 测试：`tests/test_auto_continue_wiring.py` +4（17 passed）

- **团队 agent-loop 成员步骤不再丢 usage（成本统计为空）**
  - 根因：`LLMWorker.run` 调 `run_llm_tool_loop` 时没有 `begin_usage_accumulation()`，每轮 `record_round_usage` 无处可记
    → `meta` 无 `usage_summary` → `LLMWorkerHandle` / `run_member_step_meta` 的 usage 恒为 `{}`
  - `codeagent/runtime/llm_worker.py`：工具循环外包 `begin/end_usage_accumulation`，成功后写入 `out_meta["usage_summary"]`
  - `codeagent/server/team_engine.py`：`add_step` 初始化 `usage: {}`；agent-loop 成员改走 `run_member_step_meta(use_agent_loop=True)`
    （原 `run_member_step` 只返回字符串，`_run_member` 解包 `(output, usage)` 会 ValueError）
  - `codeagent/server/team_worker.py`：`run_member_step_meta` 支持 `use_agent_loop`
  - 实测：b-form 团队 agent-loop 步骤 usage = `{prompt_tokens: 21179, completion_tokens: 67, total_tokens: 21246}`
  - 测试：`tests/test_team_engine.py` 更新 agent-loop usage 用例；全量 913 passed / 1 skipped

### 改进

- **LLM 投影快照（`sessions/_audit/`）加保留策略，并可在 Web UI 管理**
  - 配置：`SEED_LLM_PROJECTION_AUDIT_MAX_DAYS`（最长保留天数，默认 30，0=不限）；产品别名 `CODEAGENT_LLM_PROJECTION_AUDIT_MAX_DAYS`
    （**不再有「每会话保留份数」上限**，只按天数控制）
  - `seed/core/projection_audit.py`：`prune_projection_audit` / `prune_projection_audit_root` / `prune_projection_audit_all`，
    按 mtime 过期清理，同步重写 `index.jsonl`（`_seq` 不回退）；每次写入后每 20 次机会式清理
  - 删除会话时一并清理其 `_audit/<session>/` 目录（`delete_stored_session`）
  - Web UI：设置 → 「对话快照（LLM 投影审计）」面板（`11i-projection-audit.js`），显示现有会话数/份数/占用，
    可改保留天数并「保存策略」或「立即清理」
  - API：`GET/POST /api/ui/projection-audit`、`POST /api/ui/projection-audit/prune`
  - 测试：`seed/tests/test_projection_audit.py` 新增 6 项（按天数/不限/dry-run/根目录遍历/无份数上限/env 解析）、
    `codeagent/tests/test_projection_audit_api.py` 3 项
  - 一次性清理：38G 快照 → 510M（264 会话，保留 1812 份）

- **朗读（TTS）新增火山引擎「豆包语音合成 2.0」提供方（与 MiniMax 并存，按音色/模型自动路由）**
  - 新增 `codeagent/core/volc_tts.py`：V3 单向流式 HTTP `POST /api/v3/tts/unidirectional`，`X-Api-Key` 复用 `VOLC_ASR_API_KEY`
    （或 `VOLC_TTS_API_KEY`）、`X-Api-Resource-Id: seed-tts-2.0`；解析 chunked JSON 块（`code 0 / 20000000` 为成功）拼 base64 音频 → mp3
  - `POST /api/tts`：`voice_id` 以 `_bigtts` 结尾 或 `model` 以 `seed-` 开头 → 火山；MiniMax 未配置且火山已配置 → 火山；其余仍走 MiniMax
  - `GET /api/ui/tts/options` 新增 `providers[]`（MiniMax + 火山，音色/模型分组）与 `volc_configured`；前端朗读面板按提供方分组渲染
  - 测试：`tests/test_volc_tts.py` 15 项（块解析/解码/错误码/路由/成功合成）

- **全双工语音：打断改为「先识别、再判定」——没内容的噪声不打断，无意义的语气词忽略后继续播**
  - 声学命中只当**候选打断**：`speaking` 暂停播报（`StreamTts.pause()/resume()` + `audioEl` / `speechSynthesis` 兜底），
    继续录这一段；`thinking` 不立即取消本轮。识别结果回来再决定
  - 判定 `duplexIsMeaningful()`：空 / 纯标点 / 只有语气词拟声词（嗯、啊、咳咳、哈哈…）/ 单个非指令字 → 忽略，
    恢复原状态继续播报/思考（不再发消息、不再打断）；有实际指令内容 → `cancelCurrentRun()` + 当新一句发送
  - 候选段被 VAD 判为短噪声（discard）或识别失败 → 同样忽略并恢复
  - `speakFloor` 阈值加上限 `bargeMaxRms=0.12`：环境很吵（引擎轰鸣把噪声底抬高）时也不会要求"喊"才能打断
  - 测试：`tests/test_voice_duplex.js` 新增 D6（meaningful 判定 + 候选结构契约）；`check-voice-duplex-ui.py`
    新增「候选打断 → 语气词忽略并继续播 → 有内容才发送」两条链路（mobile/desktop）
- **全双工语音回复改为口语化（为"听"而写）**
  - `06-chat.js` 在 `origin==='duplex'` 轮次带 `voice_mode: true` 发 `/api/chat`
  - `api_chat` → `run_chat_turn(voice_mode=...)`：本轮 system 尾部追加 `VOICE_MODE_SUFFIX`
    （口语短句、禁 Markdown/列表/表格/代码块/路径/URL、3~5 句、问话结尾）；只进本轮 projection，不落历史，打字轮次不受影响
  - 测试：`tests/test_voice_mode.py`（指令内容 + 注入点 + HTTP 字段链路）、`tests/test_voice_duplex.js`（前端发送 `voice_mode`）

- **输入框打字与全双工语音区分开（不再混用朗读）**
  - 每轮记录来源 `origin`：`submitChatMessage` 捕获 `window.__chatSubmitOrigin`（06e 置 `'duplex'`）→ `window.__chatTurnOrigin`；
    04-ws-connect 的 `ca:run-started` / `ca:run-finished` / `ca:text-delta` 与 06-chat POST 路径都带上 `origin`
  - 输入框打字 → 只出文字：`06f-auto-speak.js` 缺省改为**关闭**（checkbox 文案改为「打字回复自动朗读（默认关；全双工自带播报）」），想听再勾选
  - 全双工（`origin='duplex'`）→ 由 06e 自己流式播报；`06e` 的三个事件处理器遇到 `origin==='typed'` 直接忽略，打字轮次不再被全双工接管/朗读
  - 测试：`tests/test_auto_speak.js` 改为缺省关 + 新增 `origin=duplex` 让位 / `origin=typed` 朗读断言；`tests/test_voice_duplex.js` 新增来源区分契约断言

- **全双工语音：思考中也能直接说话插话，打断不再只靠按钮**
  - `thinking` 状态检测到持续说话（`thinkBargeMs` 500ms，此时还没播报、不受回声消除限制）→
    `cancelCurrentRun()` 取消当前轮（`stopActiveChat` + 作废回调），把正在录的这段作为新的一句发送
  - 打断入口：`speaking` / `thinking` 都显示「打断」按钮，且**点状态条任意位置**也能打断（大触摸区，驾驶友好）
  - `echoCancellation` 只在浏览器明确上报 `false` 时才禁用语音打断（部分浏览器不上报但实际开着 AEC）
  - 状态文案如实区分：可语音打断时「直接开口说话可打断」，否则提示「点「打断」插话」
  - 测试：`tests/test_voice_duplex.js` 新增思考打断 / 打断入口 / AEC 判定断言

- **全双工语音不再截断句子（听完整一句再发）**
  - 尾静音阈值 `endSilenceMs` 800ms → 1600ms，句中停顿不再被切成两条
  - 新增续说合并窗口 `mergeWaitMs`（900ms）：识别结果先进 `pendingText`，窗口内再开口则合并为同一句，窗口结束才自动发送
  - `transcribing` / `thinking` 期间麦克风继续采集：用户接着说的话不再被静默丢弃，本轮回答播完后自动发出
  - 测试：`tests/test_voice_duplex.js` 新增「1.2s 停顿不断句」「续说窗口存在」断言

- **全双工语音改为流式播报（边生成边念，不等全文）**
  - 新增 `codeagent/web/static/06g-stream-tts.js`（`StreamTts.create`）：按句切分 WS `text_delta` 的累计全文，
    每切出一句立即 `POST /api/tts` 并排队播放（预取 2 片，按序播）；`finish()` 冲掉最后未成句的剩余文本；
    单片合成失败回退浏览器 speechSynthesis，不影响后续片
  - `04-ws-connect.js`：`text_delta` 分发 `ca:text-delta` 窗口事件（`{sessionId, text}`）
  - `06e-voice-duplex.js`：`thinking` 阶段即接入 `StreamTts`（首句一到就开播 → 状态切 `speaking` → 播完回聆听）；
    打断 / 结束 / 新一轮 / 自动续跑都会 `stop()`；若本轮无 delta（同步路径）仍走原整段 `speakReply()` 兜底
  - 首字出声延迟从「生成全文 + 全文合成」降为「首句生成 + 首句合成」
  - 测试：`tests/test_stream_tts.js`（切片规则 + 控制器顺序播放/中断/失败回退 + 契约）；
    `check-voice-duplex-ui.py` 新增流式状态机检查（thinking→speaking→回收音循环）

### 新增

- **助手回复自动朗读（WebUI，协作开发免打字）**
  - 新模块 `codeagent/web/static/06f-auto-speak.js`：助手回复完成（`ca:run-finished`）后自动朗读最后一条回复，
    复用既有 `toggleBubbleTts()`（`/api/tts` 缓存 + 浏览器 speechSynthesis 兜底 + 气泡播放态）
  - 「朗读」面板新增「回复完成后自动朗读（免打字）」复选框（`#ttsAutoSpeakChk`，localStorage `oa_tts_auto_speak`，缺省开启）
  - 取消的轮次不播报；新一轮开始（`ca:run-started`）取消待播并停止当前朗读；全双工语音运行时让位（由 duplex 自己朗读）
  - `03g-bubble-tts.js` 的 `appendBubbleTtsBar()` 在气泡列上记录 `_ttsRawText` / `_ttsBtn`
  - 测试：`tests/test_auto_speak.js`、`.codeagent/default/scripts/check-auto-speak-ui.py`（Playwright 拦截 `/api/tts`）

- **全双工语音对话（WebUI，免手 / 行驶场景）**
  - 输入框 dock 新增「语音对话」按钮（`#duplexBtn`）：点一次进入连续对话，之后全程免手——
    VAD 自动断句（尾静音 800ms）→ 火山一句话识别 → 自动发送 → 等回答完成 → MiniMax TTS 自动朗读 → 继续聆听
  - 新模块 `codeagent/web/static/06e-voice-duplex.js` + `06e-voice-duplex.css`：自适应噪声底 + 前摇（避免吞字）+
    单句超长自动切句（25s）；播放期保留前摇并做回声消除下的打断检测（用户说话即停播转入下一句）；
    输入框上方语音 HUD（与输入框同宽、桌面封顶 560px）：电平波形 + 两行文案（状态 / 你说·播报·提示）+
    「打断 / 结束」按钮（打断仅朗读时出现，结束为弱化文字按钮）
  - 衔接：`04-ws-connect.js` 的 `run_finished`/`run_started` 与 `06-chat.js` 的同步 POST 返回都派发
    `ca:run-finished` / `ca:run-started` 事件（按当前会话过滤），语音对话据此朗读最终回复；
    自动续跑时停掉上段朗读回到思考态
  - 复用既有 `/api/audio/transcribe`（火山）与 `/api/tts`（MiniMax，浏览器 speechSynthesis 兜底），无后端改动
  - 测试：`tests/test_voice_duplex.js`（VAD 状态机 / 截断 / 状态文案 / 结构契约）

- **长按输入框语音输入（WebUI，手机端免弹键盘）**
  - 未聚焦时按住输入框 ≥420ms 开始录音（不弹键盘），松开即识别并直接发送；短按仍唤起键盘
  - 浏览器端 WebAudio 采集 16k/16bit/单声道 PCM → `POST /api/audio/transcribe` → 火山引擎一句话识别（`bigmodel_nostream`）→ 文本回填
  - 新增 `codeagent/core/volc_asr.py`（火山 v3 二进制协议 + 一次性识别），凭据读 `config/env`：`VOLC_ASR_API_KEY`（或 `VOLC_ASR_APPID`+`VOLC_ASR_ACCESS_KEY`）
  - `audio_api` 入参改为 `{audio_base64, sample_rate=16000, language=zh-CN}`；未配置凭据 503、识别失败 502、超长 413
  - 语音输入界面：输入框 dock 新增麦克风按钮（按住说话，可发现）；录音时居中浮层显示 12 段实时电平波形 + 计时 +
    提示（触屏「松开发送 · 上滑取消」/ 桌面「松开发送 · Esc 取消」），上滑进入红色取消态，识别中切进度条；
    按钮/浮层全部走主题 token，浅色深色一致；触屏占位符改为「输入消息，或按住麦克风说话」
  - 长按语音仅限未激活输入框（键盘未弹出）：触屏点进输入框后键盘弹出，长按恢复为系统文本选择；识别完成直接发送消息
  - 语音识别接入模型配置：配置页「音频」分类改名「语音识别」，`/api/audio/transcribe` 优先用选中的 `audio_llm_id` preset
    （PCM 包 WAV → OpenAI 兼容 `/audio/transcriptions`），未选时回落到火山一句话识别
  - 测试：`tests/test_volc_asr.py`、`tests/test_audio_api.py`、`tests/test_voice_input.js`（含浮层辅助函数与结构契约）

- **会话间消息（session_message）：让一个会话给另一个会话发消息并等它回复**
  - 新工具 `session_list` / `session_message` / `session_status` / `session_cancel`（同一 agent、任意 project，含未分类）
  - 执行载体是目标会话自己的 `run_chat_turn`：复用其历史/规则/工作区，WS 可见、可停止、可压缩、持久化
  - 返回结构化结果：`status(done|error|timeout|running|cancelled|busy|rejected)` + `reply` + `tools_used` + `rounds`
    + `usage` + `duration_ms` + `incomplete` + `call_id`；`wait_seconds` 超时不打断目标（`keep`）或 `on_timeout=cancel`
  - 安全约束：`chat_ctx` 识别调用方、`session_call_chain` 防环（self / cycle / 深度 2）、并发上限、目标忙返回 `busy`、
    嵌套 turn 用 `contextvars.copy_context()` 隔离（避免外层上下文被 finally 清空）、`CODEAGENT_SESSION_CALL_DISABLED` kill switch
  - 新增模块：`seed/integrations/session_bus.py`、`seed_tools/session_tools.py`、`codeagent/runtime/{session_scope,session_call,session_bus}.py`
  - 测试：`tests/test_session_messaging.py`（24）、`seed/tests/test_session_bus.py`（4）
  - 设计文档：`docs/session-messaging.md`

### 修复

- **未分类会话收不到 WS 实时事件（流式输出 / 运行状态 / 停止反馈）**
  - 现象：在「未分类」项目的会话里发消息，回复文本、运行中指示、工具轨迹都不实时刷新，只有 POST 返回后刷新页面才看到
  - 根因：前端在未分类项目下用 `project_id=__unassigned__` 注册 WS，后端 `chat_turn` 广播用的是归一化后的 `project_id=""`
    → `_memkey` 两侧不一致（`aid::__unassigned__::sid` vs `aid::sid`），事件全被丢弃
  - 修复：`app_factory.normalize_session_project_id()` 统一 `__unassigned__ → ""`，
    WS 注册、广播、`_resolve_session_project_id` 三处共用同一函数
  - 回归测试：`tests/test_ws_unassigned_project_id.py`

- **长会话中途压缩后 WS 报错 `Messages with role 'tool' must be a response to a preceding message with 'tool_calls'`**
  - 现象：对话跑到中途（触发 mid-loop 上下文压缩）后，下一次请求持续 400，会话卡死
  - 根因（两处叠加）：
    1. mid-loop 压缩后 `api_msgs` 被重建成 `[sys]+recent`，长度变了，原 `n_before_llm` 索引失效 →
       `merge_llm_tail_into_full` 把本轮已落盘的消息又追加一遍，历史整段重复
    2. 压缩切点落在 `tool` 消息上（`persist_compact_summary` 直接写在边界消息）→ 下次投影以无主
       `tool` 消息开头；旧 `_clean_orphaned_tool_results` 只看「该 id 在全局是否存在」，
       重复副本里恰好有同 id 的 assistant 调用 → 孤儿 tool 漏过清洗
  - 修复（seed `agent_runtime.py` + `chat_turn.py`）：
    - `trim_already_persisted_tail`：按消息身份（role / tool_call_id / tool_calls / content）裁掉
      与已落盘尾部重叠的 tail；mid-loop 持久化路径同样调用
    - `persist_compact_summary` / 投影：边界若为 `tool` 回退到发起调用的 `assistant`，投影开头残留的
      无主 `tool` 一律剔除
    - `_clean_orphaned_tool_results` / `_clean_orphaned_tool_calls`：改为「只看紧邻的连续 tool 块」，
      不再用全局 id 集合
  - 存量修复：`.codeagent/default/scripts/repair_session_dups.py` 扫描并清理 65 个受影响会话（去重重复块 + 把 `_compact_summary`
    从 tool 挪回 assistant，原文件留 `.bak-predupfix`）
  - 回归测试：`seed/tests/test_orphan_tool_and_tail_merge.py`（8 项）

## 1.2.16 (2026-12-11)

### 修复

- **WebUI「+ 新建项目」按钮点击无反应**
  - 现象：点击按钮无任何反应，控制台无报错
  - 根因（三处跨文件局部变量泄漏叠加，全部被 `catch` 静默吞掉）：
    1. `05c-dialog.js` 的 `initWebUiSessionsPanels` 引用 `05b-session-list.js` 里
       `initWebUiSessions` 的局部 `const fs / sidebar` → `ReferenceError`，
       被外层 `catch (_) {}` 吞掉 → 按钮绑定整段跳过
    2. `05d-project-create.js` 的 `_updateProjectSourceFields` /
       `_updateProjectRemotePreview` 定义在 `_bindNewProjectDialogForm` 内部，
       但 `05c` 在绑定前就调用 → `ReferenceError`
    3. `_bindNewProjectDialogForm` 引用 `dialog / closeDialog / onSubmit / inpPath`，
       这些是 `05c` 的局部变量，跨函数不可见 → `ReferenceError`
  - 修复：
    - `05c`：自行 `getElementById` 取 `fieldsetChatSessions` / `chatSidebar`；
      `catch (_) {}` 改为 `console.error` 留痕
    - `05d`：`_updateProjectSourceFields` / `_updateProjectRemotePreview` /
      `_applyPreset` / `_loadProjectDefaults` 提升为顶层函数；
      `_bindNewProjectDialogForm` 对 `dialog / closeDialog / onSubmit / inpPath` 加兜底
    - `05c` 调用 `_bindNewProjectDialogForm` 时显式传入 `dialog / closeDialog / onSubmit`
  - 回归测试：`test_webui_no_cross_file_local_variable_leak`、
    `test_webui_dialog_init_does_not_swallow_errors`

- **WS 广播缺 `project_id`，导致跨项目会话事件串台/丢失**
  - `run_chat_turn` 的所有 `broadcast_fn` 调用补 `project_id`
  - cron 路径 `_cron_broadcast` 在 payload 缺 `project_id` 时回退到 job 的 `project_id`
  - `a2a/streaming.py` 的 `_EventBridge.__call__` 增加可选第 4 参（签名兼容，
    否则 `TypeError` 被 `suppress` 吞掉 → SSE 静默无输出）
  - 回归测试：`test_event_bridge_accepts_project_id_kwarg`

## 1.2.15 (2026-12-06)

### Persona

- 新 Agent 初始化模板 `persona_defaults/agent.md` 补入两条硬规则：
  - **用户输入必校验**：所有用户输入/参数接口必须转义、校验或参数化查询
  - **用户不可见标识禁止作为输入项**：DB 主键 / OpenID / 租户 ID / 外部平台 uid 等系统内部标识
    禁止出现在用户输入界面，只能来自登录态 / URL 上下文 / 扫码 / 授权回调 / 服务端查询 / 系统生成

## 1.2.14 (2026-11-27)

### 构建 / CI

- Windows 打包 Stage 步骤改用 `pip install ast-grep-cli==0.40.3` 预装并复用本地二进制，
  不再从 GitHub Releases 下载 15MB zip（CI runner 实测 ~100KB/s，单步耗时 20 分钟+）
- workflow 增加 `concurrency` + `cancel-in-progress`：连续发版时新 run 取消被取代的旧 run，
  避免多个 Windows 任务并发下载工具链互相抢带宽
- Windows eslint 安装增加 npm 缓存

## 1.2.13 (2026-11-25)

### 依赖

- `seed-model-providers>=1.0.5`：OpenAI Responses 协议的 reasoning 回显修复
  （reasoning item 紧邻 function_call 时不再被服务端拒绝）
- `seed-kernel>=1.0.24`：Responses 协议新增「剥离 reasoning item 后重试一次」降级路径

## 1.2.12 (2026-11-25)

### 修复

- **Windows CI 构建「Stage bundled tools」步骤超时被杀**（v1.2.8 ~ v1.2.11 连续失败）
  - 现象：步骤状态 `in_progress` / `conclusion=None`（被 GitHub kill），后续步骤全部 pending
  - 根因：CI runner 从 GitHub / nodejs.org 的下载速率实测仅 **~110KB/s**
    （ast-grep Windows asset 6.6MB 耗时 60s）。ast-grep(15MB) + node(30MB+) 等
    在 `timeout-minutes: 15` 内下不完 → job 被 kill，表现为「卡死」
  - 修复：
    - `_download_with_timeout` 默认超时 120s → **600s**（慢网络下 120s 必然中途失败）
    - 下载过程输出进度（每 10MB / 30s 一次），可区分「慢但在前进」与「真挂死」
    - workflow Stage 步骤 `timeout-minutes` 15 → **45**
  - 验证：本地实测 ast-grep Windows asset 下载成功（6.6MB / 59.6s，zip 校验有效）

## 1.2.11 (2026-11-25)

### 新增

- **支持 OpenAI Responses API 协议的模型**（provider「OpenAI (Responses 协议)」）
  - Web UI「环境与 LLM」预设新增 provider 选项，端点为 `POST {base_url}/responses`
    （内置 gpt-5.1 / gpt-5 / gpt-5-mini / gpt-5-codex / o4-mini / o3）
  - provider 下拉与模型列表由后端 catalog 驱动，新增 provider 自动出现，无需手工配置
  - 高级模式可指向兼容 Responses 协议的第三方端点（如 `https://gw.example.com/v1`）

### 修复 / 调整

- **推理强度下拉新增两档**：`关闭(none)` / `极简(minimal)` —— OpenAI Responses 协议的
  `reasoning.effort` 独有档位（合法值 `none|minimal|low|medium|high|xhigh`）
  - DeepSeek / MiniMax 等既有协议的档位行为不变
  - 选项文案标注适用协议，避免误选

### 依赖

- 协议实现依赖 `seed-kernel>=1.0.22` 与 `seed-model-providers>=1.0.4`

### 测试

- 新增 `tests/test_webui_responses_provider.py`（8 项）：catalog 可见性、preset 表单物化
  （含非法模型回退默认）、高级模式自定义 base_url、协议解析

## 1.2.10 (2026-11-25)

### 修复

- **WS 广播缺 `project_id` 导致跨项目事件串台/丢失**：`run_chat_turn` 的 `broadcast_fn` 调用不带
  `project_id`，而 WS 注册表 key 是 `(agent_id, session_id, project_id)` 三元组
  - 多项目下同名 session 事件串台；cron 侧不带 `project_id` 时事件全发到空 project key，
    前端注册的 key 不匹配 → 事件全部丢失（运行状态/流式输出不更新）
  - 修复：`chat_turn.py` 9 处调用统一补 `project_id`；`app_factory.py` cron 路径用 `_cron_broadcast`
    包装，payload 缺 `project_id` 时回退 job 的 `project_id`；`a2a/streaming.py` 的 `_EventBridge.__call__`
    增加可选第 4 参（签名不兼容会 TypeError 被 suppress 吞掉 → SSE 静默无输出）
  - 新增回归测试 `test_event_bridge_accepts_project_id_kwarg`
- **WebUI 白屏：05a~05e / 09a~09f / 11a~11d 前端碎片被截断**：单文件 `node --check` 报
  `Unexpected end of input`，拼装后 bundle 语法可过但存在截断错位（Git 面板、Cron 面板）
- **项目技能面板覆盖 Agent 技能函数**：`13c-skills-panel.js` 顶层 `deleteSkill` / `toggleSkillEnabled`
  与 `13a-skills.js` 同名，拼接后后者覆盖前者 → Agent 页删技能打到项目作用域。
  修复：面板内改名 `panelDeleteSkill` / `panelToggleSkillEnabled`
  - 新增回归测试 `test_no_duplicate_toplevel_functions_in_bundle`（顶层重复函数为 0）
- **刷新后「执行中」指示丢失**：running 快照 sid 未带 project 段
- **停止提示重复出现两条「⏳ 正在完成本轮回答…」**：后端 WS 广播与前端 POST 返回两条路径都提示。
  修复：收敛为唯一出口（WS `chat_stop_requested` handler），前端仅在 `cancelled=false` 时提示
  - 新增回归测试 `test_stop_prompt_has_single_source`

### 测试

- 新增 `tests/test_server_init.py`、`tests/test_a2a_streaming.py` 回归用例，全量 830 passed
- bundle `node --check` OK；顶层重复函数 0；Playwright 冒烟 pageerrors/console_errors/failed_requests 全空

## 1.2.9 (2026-11-25)

### 新增

- **WebUI 支持 KaTeX 数学公式渲染**：消息中的 `$...$` / `$$...$$` 渲染为数学公式，
  字体文件本地打包（不依赖 CDN，离线可用），新增 `tests/test_katex_math.py`（7 项）

### 修复

- **跨项目会话上下文串台**：同一 session 在不同项目间切换时，历史消息会串到别的项目。
  根因是本地 `_memkey` 覆盖绕过了 seed 根的会话键生成逻辑
  - 撤掉本地 `_memkey` 覆盖，统一改用 seed 根实现
  - 新增守卫测试，禁止绕过 `codeagent._memkey` 直接导入 seed 版本（防止问题复发）
  - 新增 `tests/test_session_project_isolation.py`（8 项）
- **切换会话后滚动位置错位**：切换会话（非筛选/搜索）后 chat log 不停在底部。三处叠加根因：
  1. 历史渲染后只写一次 `scrollTop`，图片/mermaid/字体/抽屉后续增高把视口留在半空
  2. `log.innerHTML=''` 触发 scroll 归零事件，旧会话分页状态仍在 → 用旧 block index 拉更早记录
  3. 旧 history/分页请求晚于下次切换返回，结果被插进别的会话
  - 修复：会话代次 `_historyLoadSeq` 校验所有异步回填；切换时重置分页状态；
    渲染后 `scrollLogForce()` + `pinLogBottomFor()` rAF 持续钉底，用户输入（wheel/touchmove/keydown/pointerdown）立即取消

## 1.2.8 (2026-10-22)

### 修复

- **A2A 服务端认证缺失（安全缺陷）**：Agent Card 声明了 `security: [{bearer: []}]`，
  客户端也会发送 `Authorization: Bearer`，但**服务端从未校验** —— 任何人（含伪造 token）
  都能调用 `/a2a` 让 agent 执行任意任务。实测：无 token / 伪造 token 均返回 HTTP 200
  - 新增 `a2a/auth.py`：复用 WebUI token，`hmac.compare_digest` 常量时间比较
  - 认证在 JSON-RPC 入口统一校验，覆盖 `message/send`、`tasks/get`、`message/stream`
  - 未配置 token 时放行（本机开发模式），此时 Agent Card **不再声明** security
    —— 声明与实现保持一致，避免客户端带 token 而服务端不校验

### 文档

- `ARCHITECTURE.md` 新增「A2A 协议层」章节（模块职责 + 认证设计）

### 测试

- 新增 `tests/test_a2a_auth.py`（11 项）：未配置放行 / 无 token 拒绝 / 错误 token 拒绝 /
  非 Bearer 方案拒绝 / 正确 token 通过 / 大小写不敏感 / Card 声明与实现一致
- 反向验证：禁用认证拦截后精确挂 3 项
- 修正 `test_a2a.py` 的认证隔离（原先会读真实 `config/webui.token` 导致用例全挂）

## 1.2.7 (2026-10-22)

### 修复

- **`self_reflect` 单槽覆盖导致反思静默丢失**（依赖 `seed-toolbox` 1.0.9）
  - `task_id="self_reflect"` 硬编码 → 所有 agent/session 写同一文件互相覆盖。
    实测：default 的全局反思被 agent0 的 newshub 日报任务覆盖，且无备份可恢复
  - 现在写前归档上一份到 `memory/reflections/`（保留 30 份），
    `self_reflect.md` 仍是最新一份（审计契约不变）

### 变更

- 依赖下限提升至 `seed-toolbox[code]>=1.0.9`

## 1.2.6 (2026-10-22)

### 变更

- **`seed-toolbox` 依赖加版本下限 `>=1.0.8`**（1.2.5 遗漏）
  - 1.2.5 虽已修复 `apply_patch`，但依赖未加下限，升级时 pip 可能保留旧版
    seed-toolbox，导致修复不生效——实测复现：装 1.2.5 却拿到 seed-toolbox 1.0.6
  - 现在强制 `>=1.0.8`，安装即获得 `apply_patch` 修复

## 1.2.5 (2026-10-22)

### 修复

- **`apply_patch` 会静默损坏文件**（依赖 `seed-toolbox` 1.0.8）
  - 上下文不匹配时不做校验，直接把内容写到声明行号处并报 `APPLIED` 成功。
    实测：声称第 1 行是 `XXX`（实际 `AAA`），仍把第 3 行 `CCC` 改成 `DDD`
  - 现在逐行严格校验上下文与删除行，不匹配即失败并报出行号 + 期望/实际内容，
    文件保持原样
  - 同时修复：无法创建新文件（`--- /dev/null`）、hunk 头行数不校验
    （`@@ -1,99` 实际 3 行也照打）

## 1.2.4 (2026-10-22)

### 新增

- **A2A 客户端** `codeagent/server/a2a/client.py` + `client_card.py`
  - 此前与服务端对等的「主动调用外部 Agent」能力缺失，只能手撸脚本直接 POST，
    跳过发现、硬编码 URL、假设对方支持 JSONRPC 与流式——对方一换地址/传输即失效
  - 现按规范走完整流程：Well-Known 发现 → 读 `supportedInterfaces` 协商传输 →
    按名片声明的 URL/认证/流式能力调用，**不允许跳过发现**
  - `AgentCard.select_interface()` 找不到本端支持的传输时直接报错，不猜测
- **`a2a` 工具** `seed_tools/a2a.py`（toolbox，分类 `agent`）
  - 分层：协议实现留宿主，工具层只做参数校验与格式化输出，延迟导入避免
    `seed-tools` 反向依赖宿主
  - `action`: `send` / `stream` / `get` / `cancel` / `discover`
  - token 走 `CODEAGENT_A2A_TOKEN` 环境变量，不硬编码
- **Agent Card 声明 `supportedInterfaces`**（规范 8.3.1），标准客户端可据此协商

### 修复

- **流式输出重复**（`流流式流式成功流式成功`）
  - 服务端按规范发 `append: true` 增量片段 + 结束时发 `append: false` 全量快照，
    客户端一律拼接导致内容重复
  - `StreamEvent` 新增 `append` 字段，按语义处理（增量拼接 / 全量覆盖）
- **A2A 上下文解析统一入口** `codeagent/server/a2a/context.py`
  - 原 `contextId` 解析逻辑在 `handlers.py` / `streaming.py` 各写一份，且只做
    `msg.context_id or new_id("ctx")`。两处漂移风险 + 无法扩展，抽成单一模块
    （`resolve()` / `record_task()` / `context_id_for_task()`），不碰 LLM、不碰存储层
- **只传 `taskId` 续聊时上下文断裂**（A2A 规范 3.4 MUST）
  - 此前服务端只认 `contextId`，客户端按规范只传上一次的 `taskId` 时，
    会被当成全新对话（新 `ctx` → 新 session），历史全丢
  - 现在：无 `contextId` 且有 `taskId` → 从 Task 反查 `contextId`；
    反查不到则记 warn 并新建（不静默复用同名上下文，避免串话）
  - `Task.metadata.inferredFromTask` 暴露是否走了反查，便于调用方排查
- **`contextId` / `taskId` 不匹配未拒绝**（规范 3.4 MUST）
  - 两者同时给出但归属不同时必须报 `-32602 Invalid params`，此前直接采信
    `contextId`，等于接受了一个属于别人的 `taskId`
- **`tasks/get` 只传 `id` 时报 `contextId is required`**
  - 规范允许仅凭 `taskId` 查询，现在同样走反查路径
- **`projectId` 丢失导致 A2A 会话落入「未分类」**
  - 支持 A2A 原生 `Message.metadata.projectId`（优先于
    `configuration.projectId`，后者保留向后兼容）
  - `Task.metadata` / `tasks/get` 回传 `projectId`，调用方可对账
- **不存在的 `projectId` 导致会话静默丢失**（严重）
  - `persist_chat_session` 注册会话依赖 registry 外键，项目不存在会抛
    `IntegrityError`，而 `chat_turn` 内持久化异常被吞掉 → 会话凭空消失
  - A2A 是外部入口、`projectId` 不可信，现在入口处校验：不存在则降级为
    未分类并记 warn，宁可归错类也不丢会话

### 测试

- `tests/test_a2a_tool.py` +16：append 语义（增量拼接 / 全量覆盖）、参数校验、
  token 解析、工具注册。含**反向验证**——注入错误逻辑后测试精确复现
  `流流式流式成功流式成功`，还原后全绿
- `tests/test_a2a.py` +14（共 23 项）：projectId 三层优先级、taskId 反查、
  mismatch 拒绝、`tasks/get` 反查、未知 projectId 降级
- 新增真实存储 E2E 脚本 `.codeagent/default/scripts/test-a2a-context-e2e.py`
  （隔离 `SEED_PROJECT_ROOT`）：覆盖登记幂等、反查、mismatch、自动生成、
  projectId 降级 6 组断言。首轮跑挂暴露了「registry 用 `session.name` 做索引」
  的真实行为——手工 `Session(id=..., name=...)` 不一致时反查必失，
  脚本已改为走 `load_or_create_chat_session` 与线上同路径
- 全量 800 passed


- **A2A 上下文解析统一入口** `codeagent/server/a2a/context.py`
  - 原 `contextId` 解析逻辑在 `handlers.py` / `streaming.py` 各写一份，且只做
    `msg.context_id or new_id("ctx")`。两处漂移风险 + 无法扩展，抽成单一模块
    （`resolve()` / `record_task()` / `context_id_for_task()`），不碰 LLM、不碰存储层

### 修复

- **只传 `taskId` 续聊时上下文断裂**（A2A 规范 3.4 MUST）
  - 此前服务端只认 `contextId`，客户端按规范只传上一次的 `taskId` 时，
    会被当成全新对话（新 `ctx` → 新 session），历史全丢
  - 现在：无 `contextId` 且有 `taskId` → 从 Task 反查 `contextId`；
    反查不到则记 warn 并新建（不静默复用同名上下文，避免串话）
  - `Task.metadata.inferredFromTask` 暴露是否走了反查，便于调用方排查
- **`contextId` / `taskId` 不匹配未拒绝**（规范 3.4 MUST）
  - 两者同时给出但归属不同时必须报 `-32602 Invalid params`，此前直接采信
    `contextId`，等于接受了一个属于别人的 `taskId`
- **`tasks/get` 只传 `id` 时报 `contextId is required`**
  - 规范允许仅凭 `taskId` 查询，现在同样走反查路径
- **`projectId` 丢失导致 A2A 会话落入「未分类」**
  - 支持 A2A 原生 `Message.metadata.projectId`（优先于
    `configuration.projectId`，后者保留向后兼容）
  - `Task.metadata` / `tasks/get` 回传 `projectId`，调用方可对账
- **不存在的 `projectId` 导致会话静默丢失**（严重）
  - `persist_chat_session` 注册会话依赖 registry 外键，项目不存在会抛
    `IntegrityError`，而 `chat_turn` 内持久化异常被吞掉 → 会话凭空消失
  - A2A 是外部入口、`projectId` 不可信，现在入口处校验：不存在则降级为
    未分类并记 warn，宁可归错类也不丢会话

### 测试

- 单测 +14 项（`tests/test_a2a.py` 共 23 项）：projectId 三层优先级、
  taskId 反查、mismatch 拒绝、`tasks/get` 反查、未知 projectId 降级
- 新增真实存储 E2E 脚本 `.codeagent/default/scripts/test-a2a-context-e2e.py`
  （隔离 `SEED_PROJECT_ROOT`）：覆盖登记幂等、反查、mismatch、自动生成、
  projectId 降级 6 组断言。首轮跑挂暴露了「registry 用 `session.name` 做索引」
  的真实行为——手工 `Session(id=..., name=...)` 不一致时反查必失，
  脚本已改为走 `load_or_create_chat_session` 与线上同路径

## 1.2.3 (2026-10-21)

### 修复

- **明确待办优先级：项目 todo 优先于 task.md 计划**
  - 此前 `get_pending_all` 依赖 `list(a.items) + list(b.items)` 的**书写顺序**
    隐式保证 todo 在前，从未作为规则表达；去重时若 plan 项与 todo 项文本相同，
    保留的恰是 todo（因先入 seen），但这属于巧合而非设计
  - 新增 `_sort_by_priority()`：显式定义优先级并加文档表格说明理由
    （todo 是当前任务亲手记的待办，粒度细、时效强；task.md 是项目级计划，
    粒度粗、可能过时）
  - `build_continue_nudge()` 改为按优先级**分组输出**：
    「优先处理（当前任务待办）」在前，「项目计划（task.md）」在后，
    让模型明确先后顺序，而非两类混在一起无从取舍

### 测试

- 新增 6 项测试锁定优先级：顺序、同级稳定、去重保留 todo、
  nudge 分组顺序、仅 todo 时不出现计划分组、仅计划时正常渲染
- 验证：临时倒序 `_sort_by_priority` 后 3 项测试失败，恢复后全绿

## 1.2.2 (2026-10-21)

### 修复

- **撞满工具轮次后静默停止**（v1.2.0 回归，严重）
  - v1.2.0 新增「pending todo 驱动续跑」时，把 pending 检查塞进了
    `if _stop_reason != "max_tool_rounds":` 分支，导致撞满 24 轮时整块跳过、
    `_pending_continue` 恒为 `False` → 直接 `break`，`_segment += 1` 不可达
  - 等于用新能力换掉了 v1.1.36 的原有能力（撞满轮次续跑），而非叠加
  - 修复：两条续跑路径拆开，pending 检查提到 `max_tool_rounds` 判断之外；
    撞满轮次时**无条件续跑**（不依赖 pending 查询，避免查询失败再次静默停止）

### 测试

- 修正 `test_pending_check_runs_even_when_agent_thinks_done`：原断言
  `assert 'if _stop_reason != "max_tool_rounds"' in src` 断言的正是缺陷结构
  本身，把 bug 锁成了预期；改为反向断言
- 新增 5 项**行为测试**：按真实控制流模拟分段循环，让「轮数用尽是否续跑」
  可证伪。源码文本断言只能证明「代码长这样」，不能证明「跑起来是这样」
- 验证：还原 v1.2.0 代码后新测试失败，恢复后全绿（750 passed，ruff 通过）

## 1.2.1 (2026-10-21)

- **fix(auto-continue)**：`get_pending_all` 补异常兜底。它是 chat_turn 续跑判定的入口，一旦抛异常会被 `except Exception: logger.debug(...)` 静默吞掉 → Agent 误判「无未完成事项」而停止。这是「24 轮后静默停止」的隐形来源
- **test(auto-continue)**：新增 `tests/test_auto_continue_wiring.py`（8 项接线层契约测试）。原有 41 项只覆盖 `auto_continue.py` 纯函数（该不该续），完全没测 `chat_turn.py` 接线 —— 而静默停止类 bug 只出在接线处。新增锁定：① 与 seed-kernel 的 `stopped_reason` 字段契约（上游改名会静默失效）② nudge 必须注入 `api_msgs`（续跑空转的唯一判据）③ pending 检查在 Agent 自认为完成时也执行 ④ 分段上限两处生效 ⑤ 记录开关默认关闭的事实
- **端到端实测**：mock LLM 循环验证「轮数用尽 → 续跑 → 第二段 LLM 收到 nudge」链路完好

### 已知行为（非 bug，供部署参考）
`CODEAGENT_CHAT_AUTO_CONTINUE_ON_LIMIT` **默认关闭**。未显式配置时，`max_tool_rounds`（默认 24）用尽即停止等用户。需要自主续跑必须设 `=1`。

## 1.2.0 (2026-10-18)

本轮把 RSI 实验线的 31 个 commit 合入正式线，并修复合入过程中暴露的计费缺陷。

### 新增能力
- **团队协作**：team run 真实 LLM 执行（替换 `[模拟]`）、成员可配角色提示词（A 形态角色扮演）、运行历史面板 + 失败 run 恢复重跑、卡死 run watchdog 惰性清理 + 手动停止、并发上限与成本统计
- **多 Agent 管理**：page-agent 多 Agent 管理、`list_agents` 工具让 Agent 可发现彼此、团队结果导出、Agent 页改主从两栏布局（页面高度 2400px → 1100px）
- **A2A 协议**：Agent Card + JSON-RPC 端点、`message/stream`（SSE 流式）、`tasks/get` 改从磁盘加载 session（重启后不再丢）
- **交付证据链**：Agent 声明完成时附可验证证据（测试计数去累加、lint/收集错误不再漏报）
- **自动续跑**：未完成事项驱动续跑，覆盖「做完一个 Wave 就问要不要继续」、`task.md` 计划检测、陈旧 pending 过滤
- **CLI**：`chat --project-id` 让派发任务归入 Web UI 项目视图

### 修复
- **计费时刻不可控**（真实缺陷）：`merge_accumulated_usage` 内部调用 `calculate_cost` 不传 `now`，费用随运行时刻在 peak/off_peak 间浮动，同一用量白天算 2 倍价。新增 `now` 参数透传
- **测试随运行时刻飘移**：`test_pricing` / `test_usage_billing` 未固定时段，白天跑 peak(2.0)、深夜跑 off_peak(1.0)，同一断言时对时错。全部显式传 `now`，并新增 peak vs off_peak 2 倍差验证
- **定价表口径同步**：测试跟随 `seed_model_providers` 1.0.2 真实定价表（`deepseek-flash` / `deepseek-v4-pro`）
- **CLI `--version` 写死**：硬编码 `v1.1.0`，改为动态读取包版本
- **版本号静默回落**：`__version__` 只查 `tagword-codeagent`，历史 editable 安装的 dist-info 名是 `codeagent` → 异常 → 回落 `0.0.0`。改为依次尝试两个名字
- **Agent 数据根不一致**：统一 agent 数据根解析，根治「新建后 WebUI 不可见」；空壳 agent 不再注册，persona 初始化不再静默降级
- **Agent 删除误删**：图标语义 + 弱化 + 强确认

### 依赖
- `seed-model-providers>=1.0.3`（新增非数值 usage 字段容错，避免 `ValueError` 中断计费）

### 质量
- 测试 737 passed（新增约 20 组测试，+6400 行）
- ruff 全仓归零

## 1.1.36 (2026-08-27)

- fix(build): Docker 镜像升级到 tagword-codeagent 1.1.36 + seed-kernel 1.0.19 — 让 Docker 部署也拿到 mcp_call 参数名冲突修复（此前钉死 seed-kernel==1.0.16 缺修复）。seed-kernel 1.0.19 含 ToolExecutor 调度参数 tool_name→tool 修复

## 1.1.35 (2026-08-27)

- fix(packaging): Windows Stage 卡死根治 — 所有下载（node/ast-grep/mac node tarball）改用 `_download_with_timeout`：分块读取 + 每块 socket 读超时。`urllib.urlopen(timeout=120)` 只限制 TCP 连接建立，响应体开始流式后停滞的对端会让 `copyfileobj` 无限挂起（v1.1.29/1.1.34 Windows 构建反复在 Stage bundled tools 卡到 15min 超时被 kill 的根因）。现在任何停滞都会在超时内抛错 → fallback 或失败可见
- feat(webui): git 凭据检查改用 `credential fill` 按 host 精确判定（`/api/ui/git` 新增 `action: fill`），前端 PAT 状态卡片不再用 `show` 结果做模糊字符串匹配，避免误判
- fix(webui): 文件下载 Content-Disposition 支持非 ASCII 文件名 — 按 RFC 5987/6266 输出 `filename*=UTF-8''percent-encoded`（裸 `filename="中文"` 触发 latin-1 header 编码异常 → UnicodeEncodeError 500）
- chore: `.gitignore` 忽略误建的 `home/` 测试数据库目录

## 1.1.34 (2026-08-27)

- fix(mcp): `mcp_call` 调用必崩修复 — `ToolExecutor` 调度参数 `tool_name` 与 `mcp_call` 工具入参 `tool_name`（远程工具名）同名冲突，`execute_async("mcp_call", tool_name=..., ...)` 抛 `TypeError: got multiple values for argument 'tool_name'`，请求到不了 MCP server。修复：executor 调度参数改名为 `tool`（bundled seed-kernel，见 tagword/seed@57fceef）。新增 4 个回归用例（sync/async × execute/execute_with_validation）

## 1.1.33 (2026-08-27)

- feat(chat): `api_chat` 抽薄壳 + `run_chat_turn` 核心抽取 — 聊天核心逻辑独立为 `chat_turn.py`，cron 任务复用 WebUI 消息口（同一套会话/上下文处理，不再各写各的）；`app_factory.py` 相应精简 ~800 行
- fix(server): WebUI `on_round_persist` 增量合并兼容 mid-loop compact — `n_before_ref` 索引失效（compact 后消息位移）时退化为最后一条 user 消息之后，防止工具循环输出丢失
- feat(packaging): PyPI 元数据营销优化 — classifiers + project_urls（Homepage/Repository/Changelog）+ description
- docs(readme): 营销导向重写 + 真实界面截图（替换侧边栏暴露本地项目名的旧截图）+ 官网徽章（codeagent.tagword.cn）

## 1.1.32 (2026-08-18)

- fix(webui): cron 定时任务时间配置保存 bug — ①daily/weekly/monthly 修改「分钟」保存不生效（`readFreqFromForm` 用 `querySelector('.cron-fld-minute')` 误取 hidden 的 hours-block 分钟下拉）；②「每 N 小时」模式非档位分钟（如 7 分）无选中项静默变 0 分（硬编码档位表缺动态插入）；③后端 `save_cron_job` 丢弃 `max_continuations`、`cron_status_for_ui` 不回显 `max_tool_rounds`/`max_continuations`（UI 编辑已有任务时轮数静默回退默认 30→12）。修复：minute select 类名按模式区分（`cron-fld-minute-hours`/`cron-fld-minute-time`）+ 改用 `minutesOptions()` 动态插入非档位值；依赖 seed-kernel ≥1.0.17 保留字段
- fix(webui): cron 调度器启动失败可见化 — `app_factory._lifespan` 用 `getattr` 兼容旧版 seed 缺失 `register_main_loop`，ImportError 不再吞掉整个调度器启动；cron 面板展示 `startup_error` / scheduler 未运行告警（此前静默白屏）
- test: tests/test_cron_time_options.js 新增 6 个时间保存回归用例（44 通过）

## 1.1.31 (2026-08-06)

- fix(core): `codeagent.__version__` 改为从包元数据动态读取（此前写死 1.1.8，与 pyproject 版本脱节，显示误导）
- build(docker): Dockerfile 重构为纯 PyPI 安装 — 本体与依赖（seed-kernel / seed-model-providers / seed-toolbox[code]）均从 PyPI 拉取（版本与 main 对齐），apt 切清华源、pip 用清华 PyPI 镜像；修复原 editable 安装导致的 `ModuleNotFoundError: No module named 'codeagent'` 镜像无法启动问题

## 1.1.30 (2026-08-06)

- fix(packaging): Windows stage 卡死根因修复 — node 下载改用带 120s 超时的 `urlopen`（此前 `urlretrieve` 无超时，网络挂起会无限等待卡死构建）；Windows 优先复用系统 node（runner 预装，本地复制零网络风险）；stage 步骤加 `timeout-minutes: 15` 保险

## 1.1.29 (2026-08-06)

- fix(packaging): Windows stage 崩溃根因修复 — 脚本输出含 `✓/←/→/⚠` 等 Unicode，Windows 控制台默认 cp1252 无法编码抛 `UnicodeEncodeError`；启动时强制 stdout/stderr UTF-8 容错（mac 默认 UTF-8 无此问题）

## 1.1.28 (2026-08-06)

- fix(packaging): Windows stage 失败诊断 — prepare_bundle_tools 异常输出 `::error::` annotation（check-runs 匿名可读），workflow 步骤失败时输出日志尾部，便于定位 Windows 构建问题

## 1.1.27 (2026-08-06)

- fix(packaging): Windows 构建修复 #2 — node 解压改用 `shutil.move`（`TemporaryDirectory` 在 `%TEMP%`（C 盘）而 workspace 在 D 盘，跨盘 `rename` 抛 WinError 17）；Windows stage 步骤输出日志并上传诊断 artifact（失败可查）

## 1.1.26 (2026-08-06)

- fix(packaging): Windows 构建修复 — ast-grep stage 支持 `.exe` 二进制查找（win zip 解压出 `sg.exe`，此前 `rglob("sg")` 匹配不到导致 SystemExit 构建失败）；eslint 经 `cmd /c` 执行 npm.cmd；Windows 上用副本替代 symlink（无特权时 symlink 失败）

## 1.1.25 (2026-08-06)

- fix(cron): 启动时 register_main_loop() 记录 uvicorn 主循环 — seed_cron_apply/reload 在 worker 线程通过 run_coroutine_threadsafe 安全触发 cron reload（app_factory.py）
- fix(packaging): 跨平台化 `prepare_bundle_tools.py`（支持 macOS + Windows）— Windows 打包内置 node/npm/eslint/ast-grep/ruff 到 bundle `tools/bin`（git 因体积/结构走系统 PATH）；Windows workflow 增加工具 stage 步骤
- fix(packaging): 所有 monorepo 兄弟包 `git clone` 显式 `-b main`（修复 seed-model-providers GitHub 默认分支为 master 导致 Docker 镜像/桌面应用拿到旧版 1.0.0 的问题，Dockerfile / build.yml / build_mac_dmg.sh / install.sh / install.ps1 共 5 处）
- fix(packaging): Windows spec ruff 收集与 prepare_bundle_tools 输出去重（bundle-tools 已有 ruff 时跳过 spec 直取）

## 1.1.24 (2026-08-06)

- fix(packaging): Windows exe 内置 ruff 二进制 — spec 将构建机 `Scripts/ruff.exe` stage 到 bundle `tools/bin` + `collect_all("ruff")`（此前 prepare_bundle_tools.py 为 macOS-only，Windows 构建无工具目录，code_check 运行时提示 ruff 缺失）；配套 seed-toolbox 1.0.5 的 frozen 探测逻辑

## 1.1.23 (2026-08-06)

- fix(webui): mermaid 放大预览空白 — 根因是含 foreignObject 的 SVG 绘制 canvas 必然污染（SecurityError），PNG 转换 fallback 的原始 SVG `width="100%"` 在 lightbox flex/fit-content 布局里塌陷成 0×0；改为 SVG DOM 直插放大预览（保留文字、矢量无损），显式设置 viewBox 像素尺寸，操作按钮移到弹窗右上角不再遮挡节点，关闭时完整重置状态

## 1.1.22 (2026-08-03)

- fix(webui): cookie 固定名 `ca_webui` + 统一读写端口来源（消除反向代理下登录后 401 循环）
- fix(webui): 登出彻底清理 cookie（无多端口残留）+ 滑动过期（剩余 TTL 过半自动续期）
- feat(webui): `CODEAGENT_WEBUI_COOKIE_SECURE` 环境变量，HTTPS 反代生产可开启 Secure
- fix: `_wd` 未初始化导致 project_id 为空时 UnboundLocalError（app_factory.py）

## 1.1.21 (2026-07-30)

- fix: PyInstaller GUI 模式 (console=False) 下 `sys.stdout=None` 导致 uvicorn 启动崩溃（启动前修补 stdout/stderr）

## 1.1.20 (2026-07-30)

- fix: 服务器启动失败诊断 — 添加异常捕获日志 + .spec 补充 h11/anyio/websockets/sniffio 隐性依赖

## 1.1.19 (2026-07-30)

- fix(windows): launcher 防护 macOS-only `import rumps`，修复 EXE 崩溃

## 1.1.12 ~ 1.1.18 (2026-07-25)

- fix(release): 连续修复 CI 发布资产路径问题（DMG/EXE 定位、upload-artifact 通配符、release 文件复制）

## 1.1.11 (2026-07-25)

- feat: Docker 镜像支持 — 多阶段构建，自动推送到 GHCR（`ghcr.io/tagword/codeagent`）
- feat: CI 增加 Docker 构建任务，tag push 时自动构建并推送
- fix: 手机端 files 模式下汉堡菜单改为抽屉侧边栏（与 chat 模式一致）
- docs: ARCHITECTURE.md 补充交付物说明和 Docker 使用方式
- docs: CONTRIBUTING.md 补充 Docker 本地构建与生产运行说明

## 1.1.8 (2026-07-24)

- feat: 项目级 skills 支持 — 自动扫描 `.codeagent/skills/`，Web UI 技能面板
- fix: 纯文本回复路径的流式占位符删除，覆盖无 tool rounds 场景
- fix: `_on_text_delta` 移除上一个流式占位符防止会话落盘重复
- docs: PyPI 安装说明 (tagword-codeagent)
- chore: 仓库清理 — 移除误入目录、整理 .gitignore、迁移构建脚本

## 1.1.7 (2026-07-20)

- feat(webui): mermaid 图表渲染 + PNG 放大/下载
- fix: 新用户无孩子时显示"添加宝贝"空状态而非白屏

## 1.1.6 (2026-07-08)

- fix: seed 私有依赖改为 git+https URL，`pip install -e .` 可直接安装
- chore: 添加 rules.md 和 upload-weapp.sh 自动上传脚本

## 1.1.5 (2026-07-07)

- fix: 根治 tool messages 在 compact 中丢失的问题 + WebUI 渲染修复
- clean: 移除 `_on_tool_round_persist` 中冗余的 `_streaming` 清理逻辑
- fix: 历史消息 API 不再过滤 `_streaming` 标记

## 1.1.4-p2 (2026-07-06)

- feat: 发布流程 pipeline — collector → raw → review → publish (WebUI + API + MCP)
- feat: 多宝贝家庭支持 — 快速入口可切换孩子
- feat: weapp 首页简化 — 选宝贝自动推荐主题/长度/语种
- feat: 工具链折叠到组容器，默认收起减少视觉干扰
- feat: 收藏按钮移至播放器左上角 + 分享按钮移至进度条右上角
- feat: 神经网络页重写 — 数据流动动画 + 实际应用案例
- feat: pcbagent 核心 + Web PCB Viewer
- feat: 播放器新增播放模式切换——连播/循环/随机
- fix: CDN marked/purify 替换为本地文件
- fix: Git 代理保存时同步写入 git config --global
- fix: MCP 连接失败不再阻塞 WebUI 加载
- refactor: 聊天对话区三刀手术切割

## 1.1.4 (2026-06-26)

- fix: 会话运行状态管理 — 三个根因修复
- fix: 项目目录对话框浏览按钮+路径展开+刷新联动

## 1.1.3 (2026-06-26)

- fix(webui): 修复 WS 断连后 running 状态丢失 + WS 事件不刷新会话列表 + DOM 重建后闪烁

## 1.1.2 (2026-06-26)

- 与 1.1.1 同日发布，包含以下补充修复

## 1.1.1 (2026-06-26)

### 多 Agent 体系 (M1)
- feat: Agent CRUD API + presets API + sessions API
- feat: Agent 管理前端页面 — 列表、创建、编辑、切换
- feat: Agent 详情页增强 — 描述、工具编辑、技能/MD 按 Agent 隔离
- feat: Agent 气泡着色 + 名称显示
- feat: WS 连接改造 — 切换 agent 时重连
- feat: Agent 切换器移至侧栏 brand，等宽不换行

### Team / Hub
- feat: Team CRUD API + Run engine + 管理前端
- feat: Hub SSE 服务端 + 前端面板
- feat: 自愈引擎 + 恢复 API + supervisord 配置
- feat: 健康看板 + CSS
- feat: M1 team foundation — config parsing, auto-registration, dispatch flow

### WebUI 重构
- refactor: 01c-session.js 拆 5 文件 (thinking / identity / tree / tree-menus / utilities)
- refactor: 11f-env-llm-presets.js / 11h-env-mcp.js 各拆 3 文件
- refactor: 00-storage.js 集中 localStorage/sessionStorage key
- refactor: 04-ws-connect.js onmessage handler 改派发表
- refactor: 抽 00-utils.js 统一 6 个散落的 escape 实现
- refactor(webui): switchToPage 回归自然布局，删除 31 行冗余 JS
- perf: 主区 scroll 检测 80ms 节流；17+8 次 getElementById 散落调用 → 集中 IIFE 缓存

### WebUI 新功能
- feat: 停止按钮交互优化 — 点按后显示 "⏳ 正在完成…"，完成时显示 "✅ 已停止。"
- feat: 上下文窗口上限 context_limit 加入环境配置页
- feat: 聊天与会话配置增加「最大输出 tokens」字段
- feat: preset 表单增加「最大输出 tokens」设置
- feat: 代码块复制按钮改为浮动右上角 style（隐藏式，hover 显现）
- feat: 项目规划面板同步展示 Agent 的 docs/ 和 plans/ 文档
- feat: 项目名右侧增加 + 按钮，hover 时显示，快速新建会话
- feat: 输入框草稿本地持久化（跨会话切换保留输入内容）
- feat: bootstrap 引导页替换为 CodeAgent 专属版（含配置指南和目录说明）
- feat: 流式生成时新增一行才触发滚动，避免同一行逐字下拉
- feat: WebUI MCP skill slash command — /skill
- feat(mcp): Streamable HTTP support
- feat: WebUI Git 凭据/SSH 管理
- feat(webui+cli): video_generate end-to-end wiring
- feat: per-session model override (model stack)

### 移动端
- fix: 手机视图顶栏抽屉覆盖全屏无法关闭根因修复
- fix: compose dock 按钮被 activity-bar 遮挡/键盘收起吞事件
- fix: 手机端项目列表按钮始终显示（桌面 hover 才显示）
- fix: token 为 0 时不显示红色；手机端 Enter 换行不发送

### 安装/脚本
- feat: Windows 安装/启动脚本 + run.sh 支持 seed 包自动安装
- feat: 一键运行脚本 run.sh + 国内源检测 + README 更新
- fix: 全面重写安装脚本，修复所有已知问题
- fix: 所有安装/启动脚本统一加超时 + 重试 + 可见输出
- fix: 跨系统自动安装 libxml2/libxslt（编译 lxml 所需）

### 其他
- feat: 添加 /api/health 健康检查端点 + 默认 persona 模板
- feat: .codeagent/{agent_id}/ 路径管理体系落地
- feat: 运行时环境信息块 (time + OS + workdir)
- feat: CodeAgent 扩展变量 + memory.md 渲染
- perf: cache system prompt per session via get_cached_system_prompt()
- refactor: token_counter → seed.core，消除逆向依赖
- refactor: web/ + webui/ + webui.html 合并为一个目录
- refactor: self_healing 配置改为惰性求值 + 安全 env 解析 + 范围约束
- refactor: 移除 codeagent/core/ 死代码 (image_gen/music/video/token_counter/llm)
- clean: 移除死代码目录（apps/tray、storage、integrations）和 webui 开发期文件
- clean: 移除未使用的 Monaco 文件编辑器组件

## 1.1.0 (2026-06-02)

- 多模态工具链：附件、图片理解、图像生成、音乐生成
- 会话存储重构与 Web UI 历史加载
- TTS 语音合成与模型栈设置
- MCP 环境配置 UI
- Tool-first multimodal pipeline with attachments, Web UI, and camera
- 移动端 WebUI + macOS 打包工具链
- auto_continue — 达到 max_tool_rounds 后自动续接
- 停止按钮 — ACTIVE_CHAT_CANCELS + is_chat_cancelled 完整链路
- 同 session 并发消息注入 + PENDING_INJECTIONS 队列
- 上下文 token 用量指示器 + DeepSeek V3 精确计费
- macOS .app bundle + DMG 安装包 + CI 自动构建
- 安装脚本 install.sh
- 代码全面清理和 ruff 修复

## 1.0.0 (2025-05-08)

- 首个公开发布版本
- 基础 Agent 执行引擎
- Web UI 界面
- 会话管理
- 工具调用系统
- 记忆存储
