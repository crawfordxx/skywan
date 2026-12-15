# Skydive 能力对照 / Skydive parity

本文回答三个问题：Skydive 是什么、它怎么工作、Skywan 怎么把它逐项补齐。逆向细节来自对 `~/.codex/skydive/Skydive.app`（26.1213.1002518，OpenAI 2026-12-14 签名）的静态与动态分析。

## 1. Skydive 背后是什么模型

Skydive 本体**没有模型**：43 MB 纯客户端（17 MB Swift + 12 MB LiveKitWebRTC），没有权重，不链接 CoreML/FoundationModels。模型在 OpenAI 云端的 "Transceiver" 实时后端，由服务端分配（Statsig `engines` → `AssignedEngine`），系统提示词也由服务端下发。内部代号 **Sky**，App 旧名 **Hyperdrive**，公开名称未发布（功能门 `codex-app-skydive`，macOS ≥ 26）。

| 证据 | 内容 |
|---|---|
| 传输 | LiveKitWebRTC，强制 Opus + H.264；麦克风 48 kHz → Opus；屏幕 → VideoToolbox H.264 → 视频轨；命令走 "Transceiver data channel" |
| 信令 | `ws.chatgpt.com`（活体抓到）；`chatgpt.com/backend-api/tbo/primary` 会话端点；`wham/usage` 用量（ChatGPT 语音模式同一套） |
| 推理形态 | 帧级流式：`Frame input/output tokens`、`Engine TTFT/TBT`、`time_to_decode_ms`、Statsig `fps: 30` |
| 与 Codex 的关系 | Codex 只是宿主：ChatGPT.app 过门控 → 同步 Skydive.app 到 `~/.codex/skydive/` → 校验 cdhash → 带环境变量 spawn → NDJSON 设置套接字。Skydive 只调 `codex app-server` 的 `account/login/start|completed` 借登录态 |

对 Skywan 的含义：要复刻体验，需要一个**实时多模态端点**（OpenAI Realtime / Gemini Live / 自建），客户端本身与模型无关。GLM 5.4 提供 Chat Completions（vision + tools），因此走"帧 → 规划 → 逐行命令"的循环而不是全双工流。

## 2. Skydive 架构（逆向还原）

```
麦克风 48k ──Opus─────────────┐
屏幕 SCStream ──H.264 ≤30fps──┼─ WebRTC ─► Transceiver（云端 engine）
系统音频（可选）────────────────┘              │ data channel: SkydiveEvents/1 (JSON ≤ 64 KiB)
                                               ▼
             computer.commands（逐行命令流，边生成边执行）/ command.results / input.nack
             computer.inspect.started（AX 树）/ label.updated / safety.started|finished（Guardian 审核）
             input.text.append / tool.result.submit / annotations.clear / canvas.list
             task.activate|dismiss|finish / memory.* / telemetry.report
                                               │
                     命令解析 → 安全校验 → IOHID / CGEvent 注入 → 新帧回传
```

模块（Swift 反射元数据）：`Skydive`（会话引擎、任务/检查点、液态玻璃 UI、远程桌面）、`SkydiveTransceiver`（WebRTC、SDP、预留）、`DesktopCapture`（屏幕音视频编码）、`DesktopControl`（输入执行、IOHID 鼠标、墨迹 Metal 渲染）、`AccessibilitySupport`（AX 树、EventTap、焦点管理）、`SkyPermissions`（权限引导）、`SkydiveSupport`（CarbonHotKey）。

本地数据：`~/Library/Application Support/com.openai.sky.dive/Tasks/<hash>/primary.sqlite3`（tasks / history_items(加密) / rtc_reservation …）；`defaults com.openai.sky.dive` 存 70+ 偏好键。

## 3. 命令语言（模型 → 客户端）

```
# 指针
move X,Y [SPEED]   click [left|right|middle]   down / up [X,Y]   scroll DY[,DX]
wait TIMESTAMP     sleep [MS]                   confirm MS X,Y | confirm cancel   release
# 键盘 / 文本
key <chord>        text "..."                   hold / release KEY
# 感知
inspect            zoom_in | zoom_out
# 墨迹（画在用户屏幕上）
@1..@10000（选笔）
line X1,Y1,X2,Y2 [COLOR] [stroke COLOR] [width N] [id NAME]
circle CX,CY,R [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
arc CX,CY,R,START,END [...]      polyline X1,Y1 X2,Y2 ... [...]
rect X1,Y1,X2,Y2 [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
label X,Y [COLOR] [style STYLE|size N] [font "NAME"] [emphasized] [id NAME] : TEXT   # [[sf:symbol]]
platter X1,Y1,X2,Y2 [tint COLOR] [radius N] [id NAME]
bg move [@SPEED] X,Y | bg down | bg up | bg on [COLOR] | bg off      selection copy|cut|paste [X,Y]
COLOR = 颜色名 | #RRGGBB | #RRGGBBAA；坐标单位 = picture 像素
```

## 4. 宿主协议（ChatGPT.app ↔ Skydive，从 app.asar 还原）

1. 门控：Statsig gate `codex-app-skydive`；macOS ≥ 26；需 userID + accountID。
2. 分发：比较 `CFBundleVersion`，新则把内置 Skydive.app 同步到 `~/.codex/skydive/`；`codesign --verify --deep --strict -R=cdhash`。
3. 启动模式：`helper`（LaunchAgent 常驻）/ `background` / `open` / `attach` / `sync`。
4. 环境变量：`SKYWAN_HELPER` `SKYWAN_SETTINGS_SOCKET=/tmp/codex-skydive-XXXX/settings.sock` `SKYWAN_SETTINGS_TOKEN=<32B hex>` `SKYWAN_BACKGROUND_LAUNCH`；非托管模式 `CODEX_HOME` `SKY_DESKTOP_*`。
5. 设置套接字（NDJSON，首行 = token）：
   - Skydive → 宿主：`agent-ready <build>`、`open-composer`、`open-settings`、`remove-mini-shortcut <key>`、状态 `{sequence:-1, visible, working, returning, measureLauncher, settingsReady, canReopen, error, sections}`
   - 宿主 → Skydive：`{sequence:N, refresh, id, value}`、`{sequence:0, stop:true, anchor}`、`{sequence:0, login:{userID,accountID}}`、`{sequence:0, handoff}`
   - `sections` 控件：toggle / choice / slider / text / action / info / shortcut

Skywan 0.3 实现了同一套协议（`skywan companion`，见 `protocol/skywan-companion-protocol.md`），任何 App 都能用它把 Skywan 嵌进侧栏。

## 5. 能力对照与路线

| 能力 | Skydive | Freefall 0.1 | Skywan | 阶段 |
|---|---|---|---|---|
| 任意模型 / 本地模型 | 仅 OpenAI | ✅ | ✅ | 0.1 |
| GLM / 智谱 provider（Coding Plan 席位） | – | – | ✅ 实测 vision + tools | 0.2 |
| 中文即时指令（无模型） | – | 英文 | ✅ 中英文 | 0.2 |
| `open` 命令 CLI 本地执行 | ✅ | 仅 App | ✅ | 0.2 |
| 规划提示词（GLM 调优） | 服务端 | ✅ | ✅ | 0.2 |
| 连续截屏（变更门控） | H.264 视频流 | JPEG 帧 | JPEG 帧 → 0.4 H.264 | 0.2 / 0.4 |
| 逐行命令边写边执行 | ✅ | ✅ | ✅ | 0.1 |
| AX 树感知 | `inspect` 元素树 | `#N` 元素表 | ✅ | 0.1 |
| 多屏合成 + 缩略图 peek | ✅ | 部分 | 🔜 | 0.4 |
| 墨迹：circle / arrow / highlight | ✅ | ✅ Guide 模式 | ✅ | 0.1 |
| 墨迹：line / arc / polyline / rect / label(字体/SF Symbol) / erase id / platter / selection copy-cut-paste | ✅ Metal 动画 | – | ✅ 0.3–0.4 | 0.4 |
| 实时语音（打断、唤醒词、闲置退出） | WebRTC Opus 全双工 | ⌃Space + STT | ✅ `--continuous` 连续会话（VAD + 本地 Whisper，任意对话模型）；WebRTC 全双工 🔜 0.5 | 0.4 / 0.5 |
| 安全审核 | Guardian 外部分类器 + confirm | 规则门 + 决策模型 + 倒计时 | ✅ 等价 | 0.1 |
| 共享控制（用户动则暂停） | quiet period | ✅ 指针/键盘暂停 | ✅ | 0.1 |
| 任务 / 检查点 / 恢复 | 服务端任务 + 加密历史 + resume | 本地任务列表 | 🔜 加密历史 | 0.3 |
| 永久记忆（diff 行，词数预算） | ✅ | note | ✅ `remember`/`forget` + `Memory.apply_update` | 0.3 |
| 录屏教学（movie instructions） | ✅ | – | 🔜 | 0.5 |
| 自带 key（Keychain，CLI 与 App 共用） | ChatGPT 登录 | 仅环境变量 | ✅ `skywan keys set <vendor>` | 0.4 |
| 多屏合成 + 缩略图 peek | ✅ | 部分 | 🔜 | 0.5 |
| 宿主嵌入（侧栏 / 登录态 / 设置套接字） | ✅ | 仅把 codex CLI 当 provider | ✅ `skywan companion`（NDJSON，token，state/settings/stop/login/handoff） | 0.3 |
| 远程控制另一台 Mac | ✅ 配对码 + MP4 分片 | – | ✅ `remote pair` + `serve --pair` + token（WebSocket，SSH 隧道加密） | 0.4 |
| 液态玻璃 UI / Dock 花瓣波形 / 顶部 Composer | macOS 26 | 伴随光标 | ✅ Blossom Dock 花瓣 + 玻璃 Composer + 屏幕顶部输入框（⌃Space 轻点 / `skywan://composer`） | 0.3–0.4 |
| MCP server / CLI / dry-run / Guide | – | ✅ | ✅ | 0.1 |
| 费用 | ChatGPT Pro | 免费 + 模型费 | 同 Freefall | – |
