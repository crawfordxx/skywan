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
