# Skywan

**开源、任意模型的语音 + 屏幕电脑助手（macOS）。Freefall 的全部能力 + OpenAI Skydive 的能力清单，一个 App。**

Talk, it clicks. 你说话，它看屏幕、动手做。GLM 5.4、OpenAI、Anthropic、Gemini、OpenRouter、本机模型都能接。

[English](README.md) · [中文](README.zh-CN.md) · [Skydive 能力对照](docs/skydive-parity.md) · [CHANGELOG](CHANGELOG.md)

---

## 这是什么

Skywan 是 [Freefall](https://github.com/walidboulanouar/freefall)（MIT）的fork，目标是把 **OpenAI Skydive**（ChatGPT 桌面端 2026-12 新推出的"语音 + 屏幕"原生助手）的能力全部搬到一个开源、可接任意模型的工具里。Skydive 的逆向报告、架构和宿主协议在 [docs/skydive-parity.md](docs/skydive-parity.md)。

```mermaid
flowchart LR
    S[屏幕流<br/>变更门控、时间戳] --> P
    V[语音 / ⌃Space<br/>部分转写] --> D
    D{决策模型<br/>对我说的？做完了？有风险？} --> P
    P[规划模型<br/>一行一条命令] -->|边写边执行| G
    D --> G
    G[安全门<br/>规则 + 风险 + 确认] --> E[执行器<br/>鼠标键盘]
    E --> M[你的 Mac]
    M -->|新帧| S
    U[你：Esc ×2<br/>动鼠标或键盘] -.->|停止或暂停| E
```

## 60 秒试一下

macOS 14+，Command Line Tools，Python 3.11+（或 [uv](https://docs.astral.sh/uv/)）。

```bash
git clone https://github.com/crawfordxx/skywan && cd skywan
make app                      # Python brain 装进 .venv + 构建Skywan.app
open app/build/Skywan.app
```

不想装 App：

```bash
make demo                     # 脚本化的 dry run，不需要 key
make doctor                   # 权限、key、模型，缺什么怎么修
```

## 接 GLM（智谱）5.4 席位

**不必须是 OpenAI 协议。** Skywan 对每家厂商都有原生适配器（OpenAI Responses / OpenAI Realtime / Anthropic Messages / Gemini / Gemini Live / OpenRouter / OpenAI-compatible Chat Completions）。GLM 走的是 OpenAI 兼容的 **Chat Completions**，所以一个 `glm:` 前缀就够了，已实测（vision 截图、工具调用、`thinking` 都可用；GLM 不提供 Responses 和 Realtime 接口）：

```bash
export GLM_API_KEY=xxxx.yyyy          # open.bigmodel.cn 的 API key，Coding Plan 席位 key 也可以
skywan doctor --ping                  # 看到glm:glm-5.4  ok 即可
skywan run --dry-run --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --text "打开 Downloads 文件夹"
skywan run --live    --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --text "打开 Safari"
```

- 默认端点 `https://open.bigmodel.cn/api/coding/paas/v4`（Coding Plan 与按量 key 通用）。海外用 `SKYWAN_GLM_BASE_URL=https://api.z.ai/api/paas/v4`。
- 可用模型（2026-12 实测）：`glm-5.4`、`glm-5.3-flash`、`glm-5.2`、`glm-5.1`、`glm-5`、`glm-4.7` ……
- 语音识别：GLM 的 `glm-asr` 需单独开通资源包（`stt = "glm:glm-asr"`）；没开通就用 OpenAI / Groq / Gemini 的转写，或本地 Whisper。
- 决策模型（判断"做完了吗 / 有风险吗"）：`structured:glm:glm-5.4`，每次判断约 1.5 s；超时自动退回离线规则。

在 App 里：Settings → Models → **GLM (智谱)**，粘贴 key（存 Keychain，只传给 brain 进程的环境变量）。

## 相比 Freefall 新增

| 能力 | 状态 | 说明 |
|---|---|---|
| GLM / 智谱 一等公民 provider | ✅ 0.2 | `glm:<model>`，Coding Plan 席位、vision、工具调用实测 |
| 中文即时指令（不经模型） | ✅ 0.2 | "打开 Downloads 文件夹 / 向下滚动 / 下一个标签页 / 放大 / 按一下 cmd+t / 双击 / 输入 你好 / 再来一次" |
| CLI 也走即时指令 | ✅ 0.2 | 原来 App 才有，`skywan run` 现在同样免模型直达 |
| `open` 命令本地执行 | ✅ 0.2 | 主目录文件夹、路径、按名字启动 App（LaunchServices） |
| 规划提示词面向 GLM 调优 | ✅ 0.2 | `open` 进命令表、禁止"只描述不动手"、few-shot |
| 兼容 Freefall 配置 | ✅ 0.2 | `FREEFALL_*` 环境变量、`~/.config/freefall/config.toml`、`freefall` 命令别名 |
| Skydive 墨迹语法（line/arc/polyline/rect/label/erase，颜色/线宽/id） | ✅ 0.3 | Python + Swift 双解析器，Overlay 真绘制；GLM 5.4 实测画圈 + 标签 |
| 永久记忆（`remember` / `forget`，词数预算，`+/-` diff 更新） | ✅ 0.3 | `~/.skywan/memory/<account>.md`，下一会话自动进上下文；实测记忆召回与遗忘 |
| 宿主嵌入协议（设置套接字，Skydive 同款） | ✅ 0.3 | `skywan companion`，`protocol/skywan-companion-protocol.md`，含 Electron 宿主示例 |
| Skydive 风格 UI（Blossom Dock 花瓣、玻璃 Composer、靛蓝渐变、新图标） | ✅ 0.3 | Settings → General → "Show the Blossom in the Dock" |
| 只画不改的任务不再被 step_done 反复重做 | ✅ 0.3 | 墨迹在 App 帧之外，验证看不见；实测修复 |
| 屏幕顶部输入框（⌃Space 轻点打开，按住仍为说话） | ✅ 0.4 | Skydive / ChatGPT 同款玻璃条，Enter 发送、Esc 关闭；菜单栏图标点击开合对话框；0.5.1 跟随鼠标跨显示器，可设"常驻直到关闭" |
| `skywan://composer / ask?text= / popover / stop / close` 深度链接 | ✅ 0.4 | 任何网页或 App 一键唤起 Skywan，见 [docs/embedding.md](docs/embedding.md) |
| 自带 key：Settings → Models 里粘贴；CLI 用 `skywan keys set glm`（私有文件） | ✅ 0.4–0.6 | **完全不碰钥匙串，不会弹授权框**；智谱个人 key / Coding Plan 席位、OpenAI 等都可；环境变量优先 |
| 连续语音会话 `--continuous`（VAD、唤醒词、打断、闲置退出） | ✅ 0.4 | 任意对话模型都能用；GLM 5.4 + 本地 Whisper 实测 |
| 本地 Whisper 转写 `--stt whisper:small`（无 key、离线） | ✅ 0.4 | openai-whisper / mlx_whisper / whisper-cli；中文提示简化字 |
| 远程控制另一台 Mac：`skywan remote pair` + `serve --pair` + token | ✅ 0.4 | 配对码 10 分钟、Bearer/`?token=`、错 token 401；SSH 隧道示例 |
| 墨迹：platter 托盘 + selection 选中/复制/剪切/粘贴 | ✅ 0.4 | GLM 5.4 实测 `selection copy` → `selection paste` |
| GitHub Actions：打 tag 自动构建并附上 Skywan.app | ✅ 0.4 | 可选 Developer ID 签名与公证 |
| 录屏教学 `skywan teach record / replay`（Skydive movie instructions） | ✅ 0.5 | 录屏 + 麦克风 + 边做边打字；回放把关键帧和步骤交给模型重做；GLM 实测 |
| 多屏合成视图 `--displays composite`（大视图 + 其他显示器缩略图，点缩略图 peek） | ✅ 0.5 | 三屏实测，GLM 正确数出 3 个显示器并描述缩略图 |
| 上一轮残留的"活动任务"不再把模型带偏 | ✅ 0.5 | 启动新任务时把旧活动任务标为 stopped（实测踩坑） |
| **回复直接打在屏幕上**：顶层透明玻璃卡片，边流式边逐字打出，鼠标穿透（点得到下层窗口），文字不可选中复制；下面跟一张"执行回执"（每个动作一行 ✓），任务结束后停留 N 秒淡出 | ✅ 0.6 | brain 把模型正在写的 `say` 行以 `computer.label.updated.detail` 流给 App；`ignoresMouseEvents` 的 nonactivating 面板；设置可开关与调停留时长 |
| 常驻顶部输入框：× 收回菜单栏、点菜单栏图标再展开、跟随鼠标跨屏、⌃Space 轻点打开 | ✅ 0.6 | 见 Settings → General |
| 实时语音 + 视频级屏幕流（WebRTC） | 🔜 0.4 | 对接 OpenAI Realtime / Gemini Live / 自建端点 |
| 远程控制另一台 Mac | 🔜 0.5 | 配对码 + 分片流 |

Freefall 原有能力全部保留：菜单栏 App、⌃Space 按住说话、四种模式（Dry-run / Background / Drive / Guide）、任意模型、变更门控的连续截屏、边流边执行、决策模型、Live 模式、六时钟遥测、MCP server、brain server、隐私遮罩、本地朗读。

## 命令语法

规划模型每行写一条命令，写完一行就执行一行：

```
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
open "Safari"       open "Downloads"                        （打开 App 或文件夹）
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"   (可选的指针模型通道)
press #N            type #N "text"      focus #N             （无障碍元素 N）
point X Y ["label"] | point #N ["label"]                     （Guide 模式：只指不做）
circle X Y R        arrow X1 Y1 X2 Y2   highlight X Y W H    clear
```

**即时指令（中英文都不经过模型）**：

| 你说 / 你输入 | 执行 |
|---|---|
| 打开 Downloads 文件夹 / open the Downloads folder | `open "Downloads"` |
| 向下滚动 3 行 / scroll down a bit | 在指针处（或屏幕中央）滚动 |
| 下一个标签页 / 上一个标签页 / next tab | `press control+tab` / `press control+shift+tab` |
| 放大 / 缩小 / zoom in | `press cmd+=` / `press cmd+-` |
| 按一下 cmd+t / 按回车 / 按 esc / press cmd+t | `press ...` |
| 点击 / 双击 / 右键 / click | 松开 ⌃Space 时在指针处点击 |
| 输入 你好 / 打字 "see you at 5" / type hello | `type "..."` |
| 再来一次 / 多一点 / again | 15 秒内重复上一次滚动 |

带"然后 / 再 / 并 / 之后"或 "and / then / to" 的句子是任务，照常交给模型。

## 语音：按住说话，或连续会话

```bash
skywan keys set glm                            # 粘贴自己的智谱 key（Coding Plan 席位也可以），存 Keychain
skywan run --voice --provider glm:glm-5.4 --stt whisper:small          # ⌃Space 按住说话（CLI 里是录到松开）
skywan run --voice --continuous --wake skywan --stt whisper:small \
  --provider glm:glm-5.4 --decider structured:glm:glm-5.4              # 麦克风常开：唤醒词、边说边做、说话即打断、闲置退出
```

连续会话里，即时指令（"向下滚动""打开 Safari"）不经过模型；其他话交给规划模型；你说"停 / stop / 等一下"就取消；`--idle-exit 120` 秒没人说话自动结束；Esc ×2 随时停止。本地 Whisper 转写不需要任何 key（`pip install openai-whisper`），GLM 的 `glm-asr` 需单独开通资源包。

## 远程控制另一台 Mac

```bash
# Mac A（大脑）
skywan remote pair          # 6 位配对码（10 分钟）、局域网 IP、skywan://pair?… 链接
skywan serve --pair
# Mac B（被控，屏幕流给 A，命令在 B 执行）
skywan-client connect --brain ws://<A 的 IP>:8765 --token <token> --mode drive --drive-consent
```

公网请走 SSH 隧道或 Tailscale：`ssh -L 8765:127.0.0.1:8765 macA`，然后连 `ws://127.0.0.1:8765`（不需要 token）。详见 [docs/remote.md](docs/remote.md)。

## 录屏教学与多屏

```bash
skywan teach record --instructions "打开 Safari" --instructions "按 cmd+t" --max-seconds 20   # 录自己做一遍（可加 --mic 边做边说）
skywan teach replay ~/.skywan/teach/<时间> --run --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --dry-run   # 让它照着做
skywan run --displays composite --provider glm:glm-5.4 --text "看看另一块屏幕上是什么"      # 大视图 + 其他显示器缩略图，点缩略图切换
```

见 [docs/teach.md](docs/teach.md)、[docs/multi-display.md](docs/multi-display.md)。

## 嵌进你的 App

网页一行链接 `skywan://ask?text=打开%20Safari` 即可唤起；Electron / 原生壳用 companion 设置套接字协议（Skydive 同款）；callwan-ui 已有 `skywan-composer` 组件。见 [docs/embedding.md](docs/embedding.md)。

## 命令行

```bash
skywan doctor                                  # 权限、key、模型
skywan run --dry-run --text "search for Jev in the browser" \
  --provider glm:glm-5.4 --decider structured:glm:glm-5.4
skywan run --live    --text "..." --provider glm:glm-5.4   # 真实注入，先确认
skywan run --voice   --provider glm:glm-5.4 --stt openai:gpt-4o-mini-transcribe
skywan replay runs/                           # 上一次的时序表
skywan serve                                  # brain 在 ws://127.0.0.1:8765
skywan mcp                                    # 给 Claude Code / Codex / Cursor 用
```

Provider 一览：`openai:` `openai-realtime:` `anthropic:` `gemini:` `gemini-live:` `gemini-computer-use:` `openrouter:` **`glm:`** `ollama:` `lmstudio:` `vllm:` `openai-compatible:` `chatgpt:`（用你已登录的 Codex CLI，不需要 API key）。

决策模型：`openai:gpt-6-luna`、`structured:<provider>`、`jev`、`local`。key 只从环境变量读（`GLM_API_KEY` `OPENAI_API_KEY` `ANTHROPIC_API_KEY` `GEMINI_API_KEY` `OPENROUTER_API_KEY` …），从不落盘。

## macOS App

菜单栏 App（`app/`，Swift，macOS 14+）。截屏、把帧和语音流给 brain、执行 brain 的命令。

- **按住 ⌃Space 说话**，松开结束；或在弹窗里打字。
- 权限：屏幕录制（给模型的帧）、辅助功能（点按 / 聚焦 / 输入）、麦克风、输入监控。
- 四种模式：**Dry-run**（只展示不动）、**Background**（默认，在目标 App 内通过辅助功能操作，指针不动）、**Drive**（真鼠标键盘，需要显式允许）、**Guide**（只讲解、只指、只画，绝不动手）。
- **Esc 按两次**停止一切；发消息 / 删除 / 支付 / 输密码前会倒计时确认。
- 头less 客户端：`app/build/skywan-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp`

## 从其他 Agent 调用（MCP）

`skywan mcp` 通过 stdio 提供 MCP；HTTP 模式设 `SKYWAN_MCP_TOKEN` 后 `skywan mcp --http 127.0.0.1:8766`。

```toml
# ~/.codex/config.toml
[mcp_servers.skywan]
command = "skywan"
args = ["mcp"]
```

工具：`skywan_observe` `skywan_run_task` `skywan_task_status` `skywan_tasks` `skywan_act` `skywan_decide` `skywan_point` `skywan_stop` `skywan_set_mode`。

## 数据都去了哪

运行时屏幕帧 + 语音 + 目标 App 的无障碍文本会发给你选的模型（如 GLM / OpenAI / Google）。第一次发送前有一屏明示；菜单栏实时显示 "Screen → 智谱"。密码框内容永远不读。没有遥测；时序日志只在本机 `runs/`。要完全不出机器：选 Ollama 本地模型。

## 路线图

- WebRTC 全双工实时语音 + 视频级屏幕流（OpenAI Realtime / Gemini Live）：需要实时端点的 key 才能实测，连续会话已覆盖"任意模型"的语音体验；多屏合成与录屏教学在 App 端（Swift 客户端）的镜像实现见 issue #1
- Windows / Linux 客户端沿用 Freefall 的实验状态

## 许可

MIT。基于 Freefall（Walid Boulanouar 及贡献者，MIT），见 [LICENSE](LICENSE) 与 [NOTICE.md](NOTICE.md)。可选的指针通道对接 Dexter-1 0.8B（Apache 2.0），不随包分发。
