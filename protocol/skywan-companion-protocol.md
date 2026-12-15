# Skywan companion protocol / Skywan 伴生协议

A host app (the ChatGPT desktop app, or any Electron/Swift app with a sidebar button)
embeds Skywan over a local unix socket: it starts Skywan, shows its state, renders its
settings, opens its composer, stops a task and hands over its login. The wire format
was reverse-engineered from the ChatGPT ↔ Skydive handshake; Skywan plays the companion.
Implementation: `src/skywan/companion.py` (`CompanionServer`), tests: `tests/test_companion.py`.

宿主应用（ChatGPT 桌面版，或任何带侧栏按钮的 Electron/Swift 应用）通过本地 unix socket
嵌入 Skywan：启动它、显示状态、渲染设置、打开 composer、停止任务、移交登录。线格式逆向自
ChatGPT ↔ Skydive 的握手，Skywan 扮演伴生端（companion）。

## Roles / 角色

| Role | Who listens on the socket | How Skywan joins |
|---|---|---|
| `connect` (default, like Skydive / 默认，同 Skydive) | the host 宿主 | `skywan companion --connect /path/settings.sock` |
| `listen` | Skywan | `skywan companion --listen /path/settings.sock --token <hex>` |

One host at a time; in listen mode a second connection is closed at once.
同一时间只有一个宿主；listen 模式下第二个连接会立即被关闭。

## Transport / 传输

- Newline-delimited UTF-8 over a unix domain socket (mode 0600). No framing beyond `\n`.
  基于 unix domain socket（权限 0600）的按行分隔 UTF-8 文本，除 `\n` 外没有分帧。
- A line is at most 64 KiB; a longer line is dropped whole and the next ones are kept.
  Malformed JSON is ignored; the companion never closes the connection over a bad line.
  单行上限 64 KiB，超长整行丢弃、后续行照常处理；非法 JSON 忽略，伴生端不会因坏行断开。
- The token is compared in constant time (`hmac.compare_digest`).
- Plain-text lines: `<token>`, `agent-ready <build>`, `open-composer`, `open-settings`. Everything else is JSON.

## Handshake / 握手

1. Companion → host: the token line (`SKYWAN_SETTINGS_TOKEN` or `--token`). A wrong token gets the
   connection dropped by the receiving side. 伴生端先发 token 行；token 不对则接收方断开连接。
2. Companion → host: `agent-ready skywan/0.2.0`, once. 只发一次。
3. Companion → host: a state frame (`sequence: -1`) carrying `sections`. 随后发一帧状态，带设置。
4. Either side may start sending messages; `{"sequence":0,"login":{...}}` is accepted before step 2 as well.
   宿主的 login 消息在 agent-ready 之前到达同样被接受。

## Messages / 消息

### Companion → host / 伴生端 → 宿主

| Line | Meaning |
|---|---|
| `<token>` | first line, the shared secret / 第一行，共享密钥 |
| `agent-ready <build>` | sent once after the token / token 之后发送一次 |
| `open-composer` | ask the host to focus its composer / 请宿主聚焦输入框 |
| `open-settings` | ask the host to show its settings panel / 请宿主打开设置面板 |
| state frame | below; re-sent after every state or settings change / 状态或设置变化后重发 |

State frame / 状态帧:

| Field | Type | Meaning |
|---|---|---|
| `sequence` | `-1` | marks a state frame / 状态帧标记 |
| `visible` | bool | companion window shown / 伴生窗口可见 |
| `working` | bool | a task is running / 任务进行中 |
| `returning` | bool | handing control back to the host / 正在把控制权交还宿主 |
| `settingsReady` | bool | `sections` may be rendered / 可以渲染设置 |
| `canReopen` | bool | a previous task can be reopened / 可重新打开上次任务 |
| `error` | str \| null | last error, if any / 最近错误 |
| `sections` | list? | the settings UI, present while `settingsReady` / 设置界面 |

### Host → companion / 宿主 → 伴生端

| Message | Reply | Effect |
|---|---|---|
| `{"sequence": N≥1, "refresh": true, "id": null, "value": null}` | `{"sequence": N, "sections": [...]}` | read all settings / 读取全部设置 |
| `{"sequence": N≥1, "refresh": false, "id": "max_turns", "value": 9}` | `{"sequence": N, "sections": [...]}` or `{"sequence": N, "error": "..."}` | change one control in memory, call `on_settings_changed(config, id)`, then a state frame follows / 修改内存配置并回调，随后再发一帧状态 |
| `{"sequence": N<0, "measureLauncher": true}` | `{"sequence": N, "anchor": {"x": 0, "y": 0}}` | where the launcher sits / 启动器锚点 |
| `{"sequence": 0, "stop": true, "anchor": {"x": 0, "y": 0}}` | none | stop the task: `on_stop(anchor)` |
| `{"sequence": 0, "login": {"userID": "...", "accountID": "..."}, "miniShortcut": "⌘/" \| null}` | none | stored as `CompanionServer.identity`, then `on_login(identity)` |
| `{"sequence": 0, "handoff": true}` | `{"sequence": 0, "handoff": "ok"}`, then the socket closes | the host is quitting: `on_handoff()`. Listen mode keeps serving; connect mode exits unless `keep_running_after_handoff` |

## Settings schema / 设置结构

`sections` is a list of `{title, controls: [...]}`. Each control / 每个控件:

| Field | Type | Notes |
|---|---|---|
| `id` | str | stable key used for changes / 修改时使用的键 |
| `label`, `hint?` | str | shown text / 显示文字 |
| `kind` | str | `toggle` \| `choice` \| `slider` \| `text` \| `action` \| `info` \| `shortcut` |
| `value` | any | current value / 当前值 |
| `enabled` | bool | false refuses changes / 为 false 时拒绝修改 |
| `choices?` | `[{value, label}]` | for `choice` |
| `minimum?`, `maximum?`, `step?` | number | for `slider` |

| Section | Controls (id → `skywan.config.Config` field) |
|---|---|
| Models | `provider` choice openrouter/openai/anthropic/gemini/glm/ollama → vendor part of `provider`; `model` text → model part; `decider` text → `decider` |
| Behaviour | `mode` choice dry-run/background/drive/guide → `dry_run` (dry-run = true); `max_turns` slider 1–12; `fps` slider 1–10; `confirmations` toggle |
| Shortcuts | `launcher_shortcut`, `stop_shortcut` (shortcut text, kept in memory by `Settings`); `shortcut_hint` info |

Changes never write config files; values come from the `Config` the server was built with.
设置修改从不写配置文件，值来自构造服务时传入的 `Config`。

## Environment / 环境变量

| Variable | Meaning |
|---|---|
| `SKYWAN_SETTINGS_SOCKET` | host socket path (connect role) / 宿主 socket 路径 |
| `SKYWAN_SETTINGS_TOKEN` | shared token / 共享 token |
| `SKYWAN_BACKGROUND_LAUNCH` | `"1"`: launched in the background, no window / 后台启动 |
| `SKYWAN_HELPER` | `"1"`: running as the host's helper / 作为宿主助手运行 |

`CompanionServer.from_env(cfg)` reads them; explicit arguments win.

## Minimal Electron host / 最小 Electron 宿主示例

```js
// main.js: a sidebar button spawns Skywan and drives it over the socket.
const net = require("net"), crypto = require("crypto"), { spawn } = require("child_process");
const path = require("path"), fs = require("fs"), os = require("os");

const sock = path.join(os.tmpdir(), "skywan-host", "settings.sock");
const token = crypto.randomBytes(16).toString("hex");
fs.mkdirSync(path.dirname(sock), { recursive: true });
let companion, host;

const server = net.createServer((socket) => {            // the companion connects here
  host = socket;
  let authed = false, buf = "";
  socket.setEncoding("utf8").on("data", (chunk) => {
    buf += chunk;
    let i; while ((i = buf.indexOf("\n")) >= 0) { handle(buf.slice(0, i)); buf = buf.slice(i + 1); }
  });
  socket.on("close", () => { host = null; });
  function handle(line) {
    if (!authed) { if (line !== token) return socket.destroy(); authed = true; return; }
    if (!line.startsWith("{")) {                               // agent-ready, open-composer, open-settings
      console.log("companion:", line);
      if (line.startsWith("agent-ready")) write({ sequence: 1, refresh: true, id: null, value: null }); // -> {sequence: 1, sections}
      return;
    }
    const msg = JSON.parse(line);
    if (msg.sequence === -1) renderState(msg);          // sidebar dot + settings sheet from msg.sections
    else if ("error" in msg) console.error("settings:", msg.error);
  }
});
server.listen(sock, () => {
  companion = spawn("skywan", ["companion", "--connect", sock], {   // Skywan dials us, like Skydive
    env: { ...process.env, SKYWAN_SETTINGS_SOCKET: sock, SKYWAN_SETTINGS_TOKEN: token,
           SKYWAN_BACKGROUND_LAUNCH: "1", SKYWAN_HELPER: "1" },
    stdio: ["ignore", "inherit", "inherit"],
  });
});

const write = (obj) => host && host.write(JSON.stringify(obj) + "\n");
write({ sequence: 2, refresh: false, id: "provider", value: "openai" }); // -> sections or {error}
function stop(anchor) { write({ sequence: 0, stop: true, anchor }); }    // sidebar stop button
process.on("SIGTERM", () => { companion && companion.kill("SIGTERM"); server.close(); });
```
