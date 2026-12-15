# Skywan

**Open-source voice + screen computer-use agent for macOS that works with any model. All of Freefall, plus the capabilities of OpenAI Skydive.**

Talk, it clicks: it watches your screen, hears you, and starts acting while you are still talking. GLM 5.4, OpenAI, Anthropic, Gemini, OpenRouter or a local model.

[English](README.md) · [中文](README.zh-CN.md) · [Skydive parity](docs/skydive-parity.md) · [Changelog](CHANGELOG.md)

---

## What it is

Skywan is a fork of [Freefall](https://github.com/walidboulanouar/freefall) (MIT) with one goal: bring every capability of **OpenAI Skydive** (the "voice + screen" companion ChatGPT shipped for macOS in December 2026) to an open-source tool that works with any model. The Skydive reverse-engineering report, its architecture and host protocol live in [docs/skydive-parity.md](docs/skydive-parity.md).

```mermaid
flowchart LR
    S[Screen stream<br/>change-gated, timestamped] --> P
    V[Voice<br/>partial transcripts] --> D
    D{Decision model<br/>for me? done? risky?} --> P
    P[Planner model<br/>one command per line] -->|each line as it is written| G
    D --> G
    G[Safety gate<br/>rules, risk, confirmation] --> E[Executor<br/>mouse and keyboard]
    E --> M[Your Mac]
    M -->|fresh frames| S
    U[You: Esc twice,<br/>mouse or keyboard] -.->|stop or pause| E
```

## Try it in 60 seconds

macOS 14 or later, Command Line Tools (`xcode-select --install`), Python 3.11+ or [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/crawfordxx/skywan && cd skywan
make app                      # Python brain in .venv + Skywan.app
open app/build/Skywan.app
```

Terminal only: `make demo` (scripted dry run, no key), `make doctor` (what is missing and how to fix it).

## Does it have to be the OpenAI protocol?

**No.** Each vendor has a native adapter: OpenAI Responses, OpenAI Realtime, Anthropic Messages, Gemini, Gemini Live, OpenRouter, and OpenAI-compatible Chat Completions for everything else. GLM (Zhipu AI / 智谱) speaks OpenAI-compatible Chat Completions, so one prefix is enough, and it is tested end to end (screenshot vision, tool calls and `thinking` work; GLM has no Responses or Realtime API):

```bash
export GLM_API_KEY=xxxx.yyyy          # open.bigmodel.cn key; a Coding Plan seat key works too
skywan doctor --ping                  # glm:glm-5.4  ok
skywan run --dry-run --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --text "open the Downloads folder"
skywan run --live    --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --text "打开 Safari"
```

- Default endpoint `https://open.bigmodel.cn/api/coding/paas/v4` (serves Coding Plan and pay-as-you-go keys). Outside China: `SKYWAN_GLM_BASE_URL=https://api.z.ai/api/paas/v4`.
- Models seen in December 2026: `glm-5.4`, `glm-5.3-flash`, `glm-5.2`, `glm-5.1`, `glm-5`, `glm-4.7`, ...
- Speech-to-text: GLM's `glm-asr` needs a separate resource pack (`stt = "glm:glm-asr"`); otherwise use OpenAI, Groq or Gemini transcription.
- Decision model: `structured:glm:glm-5.4` answers "done? risky?" in about 1.5 s and falls back to the offline checker on timeout.

In the app: Settings → Models → **GLM (智谱)**, paste the key (stored in the login Keychain, handed only to the brain process as its environment).

## What is new compared with Freefall

| Capability | Status | Notes |
|---|---|---|
| First-class GLM provider | ✅ 0.2 | `glm:<model>`; Coding Plan seats, vision and tool calls tested |
| Chinese instant commands (no model) | ✅ 0.2 | 打开 Downloads 文件夹 · 向下滚动 · 下一个标签页 · 放大 · 按一下 cmd+t · 双击 · 输入 你好 · 再来一次 |
| Instant commands in the CLI | ✅ 0.2 | Only the app had them; `skywan run` now skips the model too |
| Local `open` command | ✅ 0.2 | Home folders, paths, apps by name (LaunchServices) |
| Planner prompt tuned for GLM | ✅ 0.2 | `open` in the command table, "act, don't narrate", few-shot examples |
| Freefall compatibility | ✅ 0.2 | `FREEFALL_*` env vars, `~/.config/freefall/config.toml`, `freefall` command alias |
| Skydive ink grammar (line/arc/polyline/rect/label/erase, colours, width, ids) | ✅ 0.3 | Python + Swift parsers, drawn on the overlay; GLM 5.4 drew circles and labels in testing |
| Permanent memory (`remember` / `forget`, word budget, `+/-` diff updates) | ✅ 0.3 | `~/.skywan/memory/<account>.md`, shown to the planner next session; recall and forget tested live |
| Host embedding protocol (settings socket, as Skydive) | ✅ 0.3 | `skywan companion`, `protocol/skywan-companion-protocol.md`, Electron host example |
| Skydive-style UI (Blossom dock tile, glass composer, indigo gradient, new icon) | ✅ 0.3 | Settings → General → "Show the Blossom in the Dock" |
| Overlay-only tasks are no longer redone by step_done | ✅ 0.3 | ink lives outside the app frame; fix verified live |
| Top-of-screen composer (tap ⌃Space to open, hold still talks) | ✅ 0.4 | Skydive / ChatGPT-style glass bar; Enter sends, Esc closes; the menu-bar icon toggles the dialog; 0.5.1 follows the pointer across displays, optional "stays until closed" |
| `skywan://composer` / `ask?text=` / `popover` / `stop` / `close` deep links | ✅ 0.4 | any web page or app can summon Skywan; see [docs/embedding.md](docs/embedding.md) |
| Bring your own key: paste it in Settings → Models; CLI: `skywan keys set glm` (private file) | ✅ 0.4–0.6 | **never touches the Keychain, no prompts**; Zhipu personal or Coding Plan keys, OpenAI, ...; environment wins |
| Continuous voice session `--continuous` (VAD, wake word, barge-in, idle exit) | ✅ 0.4 | works with any chat model; tested with GLM 5.4 + local Whisper |
| Local Whisper transcription `--stt whisper:small` (no key, offline) | ✅ 0.4 | openai-whisper / mlx_whisper / whisper-cli; simplified-Chinese nudge |
| Remote control of another Mac: `skywan remote pair` + `serve --pair` + token | ✅ 0.4 | 10-minute pair code, Bearer or `?token=`, 401 otherwise; SSH tunnel example |
| Ink: platter tray + selection copy/cut/paste | ✅ 0.4 | GLM 5.4 ran `selection copy` → `selection paste` live |
| GitHub Actions: a tag builds and attaches Skywan.app | ✅ 0.4 | optional Developer ID signing and notarization |
| Teach by recording `skywan teach record / replay` (Skydive movie instructions) | ✅ 0.5 | screen + mic + typed steps; replay hands the key frames and steps to the model; tested with GLM |
| Multi-display composite view `--displays composite` (large view + thumbnails, click to peek) | ✅ 0.5 | verified on 3 displays; GLM counted them and described the thumbnails |
| A stale "active task" no longer steers the next run | ✅ 0.5 | old active tasks are marked stopped when a new run starts (seen live) |
| **Replies typed on the screen**: a topmost transparent glass card, streamed and typed character by character, click-through (the windows underneath stay usable), text not selectable; followed by a receipt of the actions that lingers N seconds | ✅ 0.6 | the brain streams the `say` line being written as `computer.label.updated.detail`; a nonactivating panel with `ignoresMouseEvents`; Settings toggles and linger time |
| Resident top bar: × folds it into the menu-bar icon, a click brings it back, follows the pointer across displays, ⌃Space tap opens it | ✅ 0.6 | Settings → General |
| Realtime voice + video-grade screen stream (WebRTC) | 🔜 0.4 | OpenAI Realtime / Gemini Live / your own endpoint |
| Remote control of another Mac | 🔜 0.5 | pairing code + fragmented stream |

Everything Freefall had stays: the menu-bar app, hold ⌃Space to talk, four modes (Dry-run / Background / Drive / Guide), any model, change-gated continuous capture, line-by-line execution, the decision model, Live mode, six clocks, the MCP server, the brain server, privacy masking, spoken replies.

## Command grammar

The planner writes one command per line; each line runs the moment it is complete:

```
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
open "Safari"       open "Downloads"
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"   (optional pointer lane)
press #N            type #N "text"      focus #N             (accessibility element N)
point X Y ["label"] | point #N ["label"]                     (Guide mode: show, never act)
circle X Y R        arrow X1 Y1 X2 Y2   highlight X Y W H    clear
```

**Instant commands, no model (English and Chinese)**:

| Say or type | Runs |
|---|---|
| 打开 Downloads 文件夹 / open the Downloads folder | `open "Downloads"` |
| 向下滚动 3 行 / scroll down a bit | scroll at the pointer (or the screen centre) |
| 下一个标签页 / 上一个标签页 / next tab | `press control+tab` / `press control+shift+tab` |
| 放大 / 缩小 / zoom in | `press cmd+=` / `press cmd+-` |
| 按一下 cmd+t / 按回车 / 按 esc / press cmd+t | `press ...` |
| 点击 / 双击 / 右键 / click | click at the pointer when you release ⌃Space |
| 输入 你好 / 打字 "see you at 5" / type hello | `type "..."` |
| 再来一次 / 多一点 / again | repeat the last scroll within 15 s |

A phrase with 然后 / 再 / 并 / 之后 or and / then / to is a task and goes to the model.

## Voice: push to talk, or a continuous session

```bash
skywan keys set glm                            # paste your own Zhipu key (Coding Plan seats work); stored in the Keychain
skywan run --voice --provider glm:glm-5.4 --stt whisper:small          # hold ⌃Space to talk
skywan run --voice --continuous --wake skywan --stt whisper:small \
  --provider glm:glm-5.4 --decider structured:glm:glm-5.4              # mic always on: wake word, acts while you talk, speech interrupts, idle exit
```

In a continuous session instant commands ("scroll down", "打开 Safari") skip the model; everything else goes to the planner; "停 / stop / wait" cancels; `--idle-exit 120` ends the session after silence; Esc ×2 always stops. Local Whisper needs no key (`pip install openai-whisper`); GLM's `glm-asr` needs a separate resource pack.

## Control another Mac

```bash
# Mac A (the brain)
skywan remote pair          # 6-digit code (10 min), LAN IP, skywan://pair?... link
skywan serve --pair
# Mac B (its screen goes to A, commands run on B)
skywan-client connect --brain ws://<A's IP>:8765 --token <token> --mode drive --drive-consent
```

Over the internet use an SSH tunnel or Tailscale: `ssh -L 8765:127.0.0.1:8765 macA`, then connect to `ws://127.0.0.1:8765` (no token). Details: [docs/remote.md](docs/remote.md).

## Teach by recording, and several displays

```bash
skywan teach record --instructions "open Safari" --instructions "press cmd+t" --max-seconds 20   # record yourself once (--mic to narrate)
skywan teach replay ~/.skywan/teach/<time> --run --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --dry-run   # let it repeat the task
skywan run --displays composite --provider glm:glm-5.4 --text "what is on my other screen"      # large view + thumbnails; click a thumbnail to peek
```

See [docs/teach.md](docs/teach.md) and [docs/multi-display.md](docs/multi-display.md).

## Embed it in your app

A web page can summon Skywan with one link, `skywan://ask?text=open%20Safari`; Electron and native shells use the companion settings-socket protocol (Skydive's); callwan-ui ships a `skywan-composer` component. See [docs/embedding.md](docs/embedding.md).

## Command line

```bash
skywan doctor
skywan run --dry-run --text "search for Jev in the browser" --provider glm:glm-5.4 --decider structured:glm:glm-5.4
skywan run --live    --text "..." --provider glm:glm-5.4      # real input, asks first
skywan run --voice   --provider glm:glm-5.4 --stt openai:gpt-4o-mini-transcribe
skywan replay runs/
skywan serve                                  # brain on ws://127.0.0.1:8765
skywan mcp                                    # for Claude Code, Codex, Cursor
```

Providers: `openai:` `openai-realtime:` `anthropic:` `gemini:` `gemini-live:` `gemini-computer-use:` `openrouter:` **`glm:`** `ollama:` `lmstudio:` `vllm:` `openai-compatible:` `chatgpt:` (your signed-in Codex CLI, no API key). Deciders: `openai:gpt-6-luna`, `structured:<provider>`, `jev`, `local`. Keys come from the environment (`GLM_API_KEY`, `OPENAI_API_KEY`, ...) and are never written to disk.

## The macOS app

A menu-bar app in `app/` (Swift, macOS 14+): it captures the screen, streams frames and voice to the brain, and runs the brain's commands. Hold **⌃Space** to talk, or type in the popover. Permissions: Screen Recording, Accessibility, Microphone, Input Monitoring. Modes: **Dry-run**, **Background** (default; acts through Accessibility, your pointer stays put), **Drive** (real mouse and keyboard, opt-in), **Guide** (explains, points and draws; never acts). **Esc twice** stops everything; sending, deleting, paying and passwords ask first.

Headless client for scripts: `app/build/skywan-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp`.

## Use it from other agents (MCP)

`skywan mcp` serves MCP over stdio; for HTTP set `SKYWAN_MCP_TOKEN` and run `skywan mcp --http 127.0.0.1:8766`. Tools: `skywan_observe`, `skywan_run_task`, `skywan_task_status`, `skywan_tasks`, `skywan_act`, `skywan_decide`, `skywan_point`, `skywan_stop`, `skywan_set_mode`.

## What leaves your computer

While it runs, screen frames, your voice and the target app's accessibility text go to the model you picked. One screen says so before the first frame; the menu bar shows "Screen → Zhipu AI" live. Password fields are never read. No telemetry; timing logs stay in `runs/`. Pick a local model to keep everything on the Mac.

## Roadmap

- WebRTC full-duplex voice + video-grade screen stream (OpenAI Realtime / Gemini Live): needs a realtime endpoint key to test; the continuous session already gives the voice experience on any model. Mirroring the composite view and teach-by-recording in the Swift app client is tracked in issue #1
- Windows / Linux clients keep Freefall's experimental status

## License

MIT. Forked from Freefall (Walid Boulanouar and contributors, MIT); see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md). The optional pointer lane talks to Dexter-1 0.8B (Apache 2.0), not bundled.
