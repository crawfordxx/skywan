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
