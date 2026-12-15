# Changelog

## 0.2.0 — 2026-12-15

First Skywan release (fork of Freefall 0.1.0).

- Rename: Freefall → Skywan (Python package `skywan`, CLI `skywan`, `Skywan.app`, targets `SkywanCore`/`SkywanClient`/`SkywanApp`/`skywan-client`, env prefix `SKYWAN_*`).
- Compatibility: `freefall` command and `python -m freefall.cli` still work; `FREEFALL_*` env vars and `~/.config/freefall/config.toml` are read as fallbacks.
- GLM (Zhipu AI / 智谱) as a first-class provider: `glm:<model>` over OpenAI-compatible Chat Completions, default endpoint `https://open.bigmodel.cn/api/coding/paas/v4` (`SKYWAN_GLM_BASE_URL` to override), keys `GLM_API_KEY` / `ZHIPU_API_KEY`; listed in the app's model picker, `doctor`, `--ping`; tested with a Coding Plan seat on `glm-5.4` (vision, tool calls, `thinking`).
- Chinese instant commands without a model: 打开 X · 向下/上滚动 · 下一个/上一个标签页 · 放大/缩小 · 按 cmd+t / 回车 / esc · 点击/双击/右键 · 输入 · 再来一次/多一点.
- Instant commands now run in the CLI too (`skywan run`), through the same safety gate.
- Local `open` command in the CLI executor: home folders, paths, apps by name.
- Planner prompt: `open` in the command table, "act, do not narrate", few-shot examples (GLM used to describe the screen instead of acting).
- Robustness: SOCKS proxy environments (`socksio` dependency) and `[::1]` in `NO_PROXY` no longer crash httpx.
- Docs: `docs/skydive-parity.md` (Skydive reverse-engineering report, host protocol, capability matrix), README in English and Chinese, NOTICE.

## 0.1.0 — Freefall

See https://github.com/walidboulanouar/freefall.

## 0.3.0 — 2026-12-15

Skydive parity, phase 1. Everything below was exercised live with GLM 5.4 (Coding Plan seat) through the real app path: brain (`skywan serve`) + headless client + FixtureApp in Background mode.

- Ink grammar (Skydive): `line`, `circle` with fill/stroke/width, `arc`, `polyline`, `rect`, `label` (text or `[sf:symbol]`), `erase [id]`; colours by name or #RRGGBB/#RRGGBBAA; ids. Two agreeing parsers (Python and Swift) and real drawing on the overlay; Guide-safe.
- Permanent memory (Skydive): `skywan.memory` (one fact per line, word budget with FIFO eviction, pinned lines, atomic writes) written by the planner with `remember "..."` / `forget "..."`, shown in every later context; `Memory.apply_update` accepts Skydive's `+ / - / context` diff blocks. Config: `memory_enabled`, `memory_words`, `memory_account`.
- Host embedding protocol (Skydive's settings socket): `skywan companion` — NDJSON over a Unix socket, token first line, `agent-ready`, state frames with settings `sections`, settings read/change, `stop`, `login`, `handoff`; connect (default) or listen role; `SKYWAN_SETTINGS_SOCKET/TOKEN`, `SKYWAN_BACKGROUND_LAUNCH`, `SKYWAN_HELPER`. Spec: `protocol/skywan-companion-protocol.md` with an Electron host example.
- UI: Blossom dock tile (petals follow the voice level; thinking/working/paused/error/done states; off by default for the menu-bar app, Settings → General → "Show the Blossom in the Dock"), glass composer platter, pill mode switch, indigo→cyan palette, new app icon and wordmarks, GLM chip and the "Talk, it clicks. 你说话，它动手。" tagline in onboarding.
- Brain: overlay-only tasks (ink, labels, points) finish without step_done, which could not see the overlay and made the planner redraw everything; mutating tasks are still verified. `remember`/`forget` are no-ops for the client and are acked like `say`.
- Tests: 193 Swift tests, ~730 Python tests.

## 0.4.0 — 2026-12-15

Skydive parity, phase 2 — everything below was exercised live (GLM 5.4 via the Keychain key).

- Top-of-screen composer (Skydive / ChatGPT style): a glass bar under the menu bar with the ask field, talk button, mode pill and the last reply; a tap of ⌃Space opens it (a hold still talks); Esc/Enter/clicking elsewhere closes; Settings for the tap and the bar offset; the menu-bar icon toggles the dialog.
- `skywan://composer | close | popover | stop | ask?text=…` deep links, for web pages and hosts (docs/embedding.md; callwan-ui `skywan-composer` component).
- Bring your own key: `skywan keys set|list|remove` stores API keys in the login Keychain (`ai.skywan.app`), shared with Skywan.app; `Config.api_key` falls back to it after the environment; doctor names the source. Tests never touch the real Keychain.
- Continuous voice session: `skywan run --voice --continuous [--wake word] [--end-of-speech 0.8] [--idle-exit 120] [--barge-ack "好的"] [--no-tts]` — energy VAD with hangover, wake-word filtering, instant commands without the model, one task at a time with barge-in (speech pauses the task; the new utterance replaces it), stop words (停 / stop / wait), TTS replies cancelled by speech, idle exit (never while a transcription is in flight).
- Local Whisper STT: `--stt whisper:small` (openai-whisper, mlx_whisper or whisper-cli; no key, offline once cached; partials off for CLI backends; simplified-Chinese nudge). GLM's `glm-asr` stays available for seats with the resource pack.
- Remote control of another Mac: `skywan remote pair` (6-digit code for 10 min, LAN IP, `skywan://pair?…` link, `~/.skywan/remote.json` 0600 or `SKYWAN_DATA_DIR`), `skywan serve --pair` / `--token` (Bearer or `?token=` checked before the WebSocket upgrade, 401 otherwise; non-loopback binds need a token and print the unencrypted-WS warning), `skywan remote connect --url`, `skywan remote unpair`; `skywan-client connect --token`. docs/remote.md.
- Ink: `platter X1 Y1 X2 Y2 [tint COLOR] [radius N] [id NAME]` (a soft tray under your drawings) and `selection X1 Y1 X2 Y2 | copy | cut | paste [X Y] | clear` (marching ants, clipboard of drawings, paste moves the top-left corner, unique ids). Both parsers agree; GLM 5.4 ran selection copy → paste live.
- Planner prompt: `selection paste` semantics spelled out; `打开 Safari 浏览器` strips the app suffix.
- Release workflow: a `v*` tag builds Skywan.app on a macOS runner and attaches it (plus FixtureApp and skywan-client) with SHA256SUMS; optional Developer ID signing and notarization via secrets.
- Tests: 199 Swift tests, ~740 Python tests.

## 0.5.0 — 2026-12-15

Skydive parity, phase 3.

- Teach by recording (Skydive's movie instructions): `skywan teach record` captures the screen (change-gated, ≤ 60 frames), optionally the microphone (transcribed with local Whisper) and instructions typed while recording; `skywan teach replay DIR --run` builds the task text from the typed and spoken steps and attaches the key frames to the planner's first turn; `teach list|show`. Tested with GLM 5.4: a 6 s recording of "打开 Safari / 按 cmd+t" replayed as `open "Safari"`, `press cmd+t`, `done` (dry-run, step_done p=0.95); a narrated recording transcribed through the microphone.
- Multi-display composite view: `--displays composite` (config `displays`) shows the display under the cursor large with grayscale thumbnails of the other displays along the bottom; a click inside a thumbnail is consumed as a peek (no input posted), the large view switches for 10 s or until the mouse changes display, and the planner is told about the view. Verified on 3 displays with GLM 5.4. Python/CLI path; the Swift app client mirrors it in issue #1.
- A task left active by an earlier run is marked `stopped` when a new run starts (TaskStore schema gains the status, with a one-time migration of old databases); it no longer appears in the planner's task list. Seen live: GLM answered the stale task instead of the new one.
- CI: deterministic Blossom tile test (no live clock in tests), the companion second-client test tolerates ECONNRESET on Linux, the test-token gitleaks finding is ignored via `.gitleaksignore`.
- Tests: 199 Swift, ~770 Python.

## 0.5.1 — 2026-12-15

- Top bar follows the pointer across displays (checked 4×/s while visible) and no longer vanishes when the panel resigns key; new setting "Keep the bar on screen until I close it (Esc)" keeps it on top across apps (`composerStays`).
- Freefall removed from this Mac in favour of Skywan at /Applications/Skywan.app (not a code change; noted for the install notes).

## 0.5.2 — 2026-12-15

- Menu-bar item is icon-only while connected (a crowded menu bar pushed the wide "Screen → company" text off screen); the sentence stays in the tooltip and accessibility label, and Settings → General can bring the text back.
- ⌘Q with the top bar focused closes the bar instead of quitting Skywan.
- Signed locally with a self-signed "Skywan Local" code-signing identity so Screen Recording / Accessibility grants survive rebuilds (`SKYWAN_SIGN_ID="Skywan Local" scripts/bundle.sh`).

## 0.6.0 — 2026-12-15

- Replies typed on the screen, as Skydive does: a topmost, transparent, click-through glass card under the top bar shows the request, the reply typed character by character while the model writes it, and a receipt of the actions (one ✓ line each) that lingers `replyLinger` seconds (default 25) and fades. The text is drawn, never an editable field, so it cannot be selected or copied. The brain streams the partial `say`/`done` line as `computer.label.updated.detail` (throttled to 10 Hz); the finished `say` replaces the preview.
- Top bar is resident: shown at launch, folded back into the menu-bar icon with × (or Esc), brought back by clicking the icon; follows the pointer across displays; ⌃Space tap opens it; a list button opens the tasks/settings panel; ⌘Q with the bar focused closes the bar only.
- No more permission prompt loops: the microphone is never started without its permission, and a ⌃Space tap no longer touches the microphone at all (the engine starts only after the keys are held 0.25 s).
- Task ids restart with every brain, so a new task could update an old finished record from history (its hours-old `ended` hid the reply at once); a task that becomes active again is now a fresh record.
- Status-bar item is icon-only while connected; the "Screen → company" sentence is optional (Settings) and always in the tooltip.

## 0.6.1 — 2026-12-16

- No Keychain anywhere, so no Keychain prompts ever: keys pasted in Settings → Models live in Skywan's own private store (`~/.skywan/keys-<service>.json`, 0600) and go only to the brain the app starts; `skywan keys set|list|remove` uses `~/.skywan/keys.json`; the CLI no longer queries the Keychain for anything (doctor, serve notes).
- Why a task stopped is now shown on screen ("no frames captured (Screen Recording permission?)", "Task failed: …") instead of a bare ✗; the brain log keeps the traceback; `skywan://permissions` asks for Screen Recording and opens the pane.
- Reply preview sends are serialized with the task flow's frames (concurrent ws.send corrupted the stream in tests).
