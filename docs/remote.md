# Remote / 控制另一台 Mac

Control another Mac the Skywan way: the **brain** (Python, `skywan serve`) runs on Mac A, the headless **client** (`skywan-client connect`, Swift) runs on Mac B, streams B's screen to the brain, and executes the brain's commands on B. The only new thing on the wire is a **pairing token** on the WebSocket upgrade.

用 Skywan 控制另一台 Mac：**brain**（Python，`skywan serve`）跑在 Mac A 上，无界面的**客户端**（`skywan-client connect`，Swift）跑在 Mac B 上，把 B 的屏幕推给 brain，并在 B 上执行 brain 下发的命令。协议上唯一新增的东西是 WebSocket 升级请求里的**配对 token**。

- Mac A: the brain. It listens on `ws://A:8765/v1/session` and decides what to do; nothing runs on A's screen.
- Mac B: the client. It needs Screen Recording and Accessibility permission; its pointer and keyboard are driven in `drive` mode.

- Mac A：brain 所在的机器，监听 `ws://A:8765/v1/session`，负责决策；A 自己的屏幕不会被操作。
- Mac B：客户端所在的机器，需要「屏幕录制」和「辅助功能」权限；`drive` 模式下操作的是 B 的鼠标和键盘。

## Quick start / 快速开始

**Mac A (the brain):**

```bash
skywan remote pair            # prints a 6-digit code, the brain's LAN address and a skywan://pair URL
skywan serve --pair           # requires that token until it expires (10 minutes)
```

`skywan remote pair` also saves the token to `~/.skywan/remote.json` (mode 0600). `serve --pair` reads that file on every connection, so a code minted before or after the brain started works the same. A live pair is reused when you run `remote pair` again (pass `--new` to mint another); `--host` / `--port` say what address the other Mac should use (default: this Mac's first LAN IP and 8765).

**Mac B (the screen):**

```bash
skywan remote connect --url 'skywan://pair?host=192.168.1.23&port=8765&token=...&code=...&expires=...'
```

That only prints what to run (it compares the code with Mac A's screen and checks that the brain answers). The command is:

```bash
skywan-client connect --brain ws://192.168.1.23:8765 --token <token> --mode drive --drive-consent
```

```bash
# A 上的 brain
skywan remote pair            # 打印 6 位配对码、brain 的局域网地址和 skywan://pair URL
skywan serve --pair           # 在配对码过期前（10 分钟）只接受这个 token
```

`skywan remote pair` 同时把 token 写进 `~/.skywan/remote.json`（权限 0600）。`serve --pair` 每次有连接时都重新读这个文件，所以先 `remote pair` 再启动 brain、或反过来，效果一样。配对码还有效时再次 `remote pair` 会沿用同一个（`--new` 强制换新）；`--host` / `--port` 指定对方连接的地址（默认本机第一个局域网 IP 和 8765）。

```bash
# B 上的客户端：先用 URL 打印出要跑的命令（会核对配对码，并探测 brain 是否在线）
skywan remote connect --url 'skywan://pair?host=192.168.1.23&port=8765&token=...&code=...&expires=...'
```

真正运行的是：

```bash
skywan-client connect --brain ws://192.168.1.23:8765 --token <token> --mode drive --drive-consent
```

## The pairing block / 配对信息

```
Skywan pairing: code 483 917   (valid about 10 min, until 21:42)
  brain   ws://192.168.1.23:8765/v1/session
  pair    skywan://pair?host=192.168.1.23&port=8765&token=<64 hex>&code=483917&expires=<unix time>

On the other Mac (its screen goes to this brain, which runs the commands there):
  skywan remote connect --url 'skywan://pair?...'
  skywan-client connect --brain ws://192.168.1.23:8765/v1/session --token <64 hex> --mode drive --drive-consent
Start the brain here with `skywan serve --pair`; the token works until the code expires.
```

- **code**: six digits derived from the token (HMAC-SHA256, so knowing the code tells nothing about the token). `remote pair` on A and `remote connect` on B both show it: read it to each other and check they match. It is valid for ten minutes (`--ttl`), like the whole pair.
- **pair URL**: everything Mac B needs in one string: host, port, token, code and expiry. Paste it into `skywan remote connect --url` (or as the positional argument) on either Mac; it only prints the command.
- **QR**: when the optional `qrcode` package is installed (`pip install qrcode`), `remote pair` also draws the URL as a QR in Unicode half-blocks. Skywan itself adds no dependency; `--no-qr` skips it.
- **remote.json**: `{token, code, host, port, created_at, expires_at}`, written atomically with mode 0600. `SKYWAN_REMOTE_FILE` moves it elsewhere.

- **配对码**：6 位数字，由 token 推出（HMAC-SHA256，知道配对码推不出 token）。A 上的 `remote pair` 和 B 上的 `remote connect` 都会显示它：两人对一下是否一致。有效期 10 分钟（`--ttl`），和整组配对一起过期。
- **配对 URL**：Mac B 需要的一切都在这一个字符串里：主机、端口、token、配对码和过期时间。粘到任意一台 Mac 的 `skywan remote connect --url`（或直接作为位置参数）即可，它只打印命令。
- **二维码**：装了可选的 `qrcode` 包（`pip install qrcode`）时，`remote pair` 会用 Unicode 半块字符把 URL 画成二维码。Skywan 本身不新增依赖；`--no-qr` 跳过。
- **remote.json**：`{token, code, host, port, created_at, expires_at}`，原子写入，权限 0600。环境变量 `SKYWAN_REMOTE_FILE` 可以把它放到别处。

## Tokens / token 规则

The brain checks the token on the HTTP upgrade, before any `session.create`: a request without it (or with a wrong one) gets **401 Unauthorized** and no WebSocket is opened. Two ways to present it, the header wins when both are there:

- `Authorization: Bearer <token>` (any WebSocket client)
- `?token=<token>` on the URL, e.g. `ws://192.168.1.23:8765/v1/session?token=<token>` (what `skywan-client --token` does; the path check still accepts `/v1/session` with a query string)

| `skywan serve` | who may connect |
| --- | --- |
| (default, `--host 127.0.0.1`) | loopback only, no token asked: exactly as before |
| `--token <hex>` | anyone who presents that token, until the brain stops |
| `--pair` | anyone who presents the token in `~/.skywan/remote.json`, until it expires or `remote unpair` |
| `--host 0.0.0.0` (or `::`, a LAN IP, a hostname) **without** a token | refused: `error: --host 0.0.0.0 accepts connections from the network without a token ...` |
| `--host 0.0.0.0 --token ...` / `--pair` | allowed, with a printed warning that `ws://` is unencrypted (see below) |

`--token` must be 32–128 hex characters (`skywan remote pair` mints a 64-character one); `--token` takes precedence over `--pair`. With `--pair`, a brain that finds no live pair mints one and prints the pairing block on startup; `skywan remote pair` run later is picked up without a restart, and `skywan remote unpair` makes a running brain refuse the token on the very next connection.

`skywan remote unpair` deletes `~/.skywan/remote.json`.

brain 在 HTTP 升级阶段就检查 token，早于任何 `session.create`：没有 token 或 token 错误的请求收到 **401 Unauthorized**，WebSocket 根本不会建立。携带方式有两种，两者都有时以 header 为准：

- `Authorization: Bearer <token>`（任意 WebSocket 客户端）
- URL 上的 `?token=<token>`，例如 `ws://192.168.1.23:8765/v1/session?token=<token>`（`skywan-client --token` 用的就是这种；带查询串的 `/v1/session` 照样通过路径检查）

| `skywan serve` 用法 | 谁能连 |
| --- | --- |
| （默认，`--host 127.0.0.1`） | 只有本机回环，不要求 token：和以前完全一样 |
| `--token <hex>` | 任何能出示这个 token 的客户端，直到 brain 退出 |
| `--pair` | 任何能出示 `~/.skywan/remote.json` 里 token 的客户端，直到过期或 `remote unpair` |
| `--host 0.0.0.0`（或 `::`、局域网 IP、主机名）**且没有** token | 直接拒绝：`error: --host 0.0.0.0 accepts connections from the network without a token ...` |
| `--host 0.0.0.0 --token ...` / `--pair` | 允许，但会打印 `ws://` 未加密的警告（见下文） |

`--token` 必须是 32–128 个十六进制字符（`skywan remote pair` 生成 64 个）；`--token` 优先于 `--pair`。用 `--pair` 时，brain 启动发现没有有效配对会自己生成一组并打印配对信息；之后运行 `skywan remote pair` 换的新 token 不用重启就能生效；`skywan remote unpair` 之后，正在运行的 brain 从下一次连接起就拒绝旧 token。

`skywan remote unpair` 删除 `~/.skywan/remote.json`。

## Security notes / 安全说明

- **The token is a bearer secret.** Whoever holds it can open a session on the brain and stream frames to it (spending the brain's model calls and feeding it a screen). Treat the pair URL like a password: it is valid for ten minutes, and `remote unpair` revokes it early.
- **`ws://` is not encrypted.** With `--host 0.0.0.0` the screen frames of Mac B and every command travel in clear on the LAN. The brain prints a warning; the alternatives, best first:
  1. **Keep the brain on loopback and tunnel**: `skywan serve` (no token needed) on A, then from B:
     ```bash
     ssh -L 8765:127.0.0.1:8765 user@macA
     skywan-client connect --brain ws://127.0.0.1:8765 --mode drive --drive-consent
     ```
     Everything goes through SSH; the brain sees a loopback client. With `--pair` the tunnel works the same, you just still pass `--token` (`remote connect` prints that line too).
  2. **Tailscale / WireGuard**: the brain listens on the tailnet address (`--host 100.x.y.z --pair`); the traffic is encrypted by the overlay network, the token still gates who may connect.
  3. **`wss://` reverse proxy**: Caddy or nginx terminates TLS in front of `skywan serve --host 127.0.0.1 --token ...`; the client connects with `--brain wss://brain.example/v1/session --token ...`.
- **The client trusts the brain.** In `drive` mode the client executes whatever the brain's model decides on B's screen. Connect only to a brain you run, and prefer `dry-run` or `guide` for a first look; `drive` needs `--drive-consent` on the client so it never happens by accident.
- **The brain's local control socket and MCP** are unchanged: they stay on this Mac (`~/.skywan`, 0700) and never accept the pairing token.

- **token 就是持有即凭证的秘密。** 谁拿到它就能在 brain 上开会话、向 brain 推屏幕帧（消耗 brain 的模型调用，并给它喂一块假屏幕）。把配对 URL 当密码对待：它有效 10 分钟，`remote unpair` 可以提前吊销。
- **`ws://` 不加密。** 用 `--host 0.0.0.0` 时，Mac B 的屏幕帧和每一条命令都在局域网上明文传输。brain 会打印警告；替代方案按推荐顺序：
  1. **brain 只监听回环，走 SSH 隧道**：A 上 `skywan serve`（不需要 token），B 上：
     ```bash
     ssh -L 8765:127.0.0.1:8765 user@macA
     skywan-client connect --brain ws://127.0.0.1:8765 --mode drive --drive-consent
     ```
     所有流量走 SSH；brain 看到的是回环客户端。用 `--pair` 时隧道同样可用，只是仍要带 `--token`（`remote connect` 也会打印这一行）。
  2. **Tailscale / WireGuard**：brain 监听 tailnet 地址（`--host 100.x.y.z --pair`）；流量由 overlay 网络加密，token 仍然决定谁能连。
  3. **`wss://` 反向代理**：Caddy 或 nginx 在 `skywan serve --host 127.0.0.1 --token ...` 前面终结 TLS；客户端用 `--brain wss://brain.example/v1/session --token ...` 连接。
- **客户端信任 brain。** `drive` 模式下，客户端会在 B 的屏幕上执行 brain 模型决定的一切。只连自己运行的 brain；第一次试用先用 `dry-run` 或 `guide`；`drive` 必须在客户端显式加 `--drive-consent`，不会误触。
- **brain 的本地控制 socket 和 MCP 没有变化**：它们只在本机（`~/.skywan`，0700），从不接受配对 token。

## What works, what does not yet / 哪些能用，哪些还不行

**Works over the network**

- Screen frames from B (whole display or `--capture app --target-app NAME` for one app), with the brain's frame ring, freshness checks and `media.frame.meta`.
- Commands on B: click, type, scroll, keys, with the safety gate, confirmations (`confirm.request` / `confirm.reply`) and `computer.command.results` round trips.
- Accessibility text from B: `ax.query` and `ax.elements` (element tables for a target app), so `press #N` works remotely.
- Guide mode (ink and labels drawn by the client on B), tasks, labels, clock reports, `say` events.

**Not yet**

- Audio: push-to-talk voice input from B and brain voice output (`voice.out`, `live`) are not carried for a remote session yet; type tasks with `--text` or run them from Mac A.
- The ink overlay appears on B only: whoever sits at Mac A sees no ink, just the client's log (`skywan-client connect` prints `guide`, `cmd`, `label` lines) and the brain's events. There is no viewer window on A yet.
- One session at a time, as before; a second client replaces nothing, it just gets its own session.

**远程可用的**

- B 的屏幕帧（整屏，或 `--capture app --target-app NAME` 只推一个 app），连同 brain 的帧环、新鲜度检查和 `media.frame.meta`。
- 在 B 上执行命令：点击、输入、滚动、按键，带安全门、确认（`confirm.request` / `confirm.reply`）和 `computer.command.results` 回执。
- B 的辅助功能文本：`ax.query` 和 `ax.elements`（目标 app 的元素表），`press #N` 远程可用。
- Guide 模式（由 B 上的客户端画墨迹和标签）、任务、状态标签、时钟报告、`say` 事件。

**还不行**

- 音频：远程会话暂不传 B 的按键说话语音输入和 brain 的语音输出（`voice.out`、`live`）；用 `--text` 发任务，或在 Mac A 上发。
- 墨迹浮层只出现在 B 上：坐在 Mac A 前的人看不到墨迹，只有客户端日志（`skywan-client connect` 打印 `guide`、`cmd`、`label` 行）和 brain 的事件。A 上还没有观看窗口。
- 和以前一样一次一个会话；第二个客户端不会顶掉谁，只是各自开会话。

## Troubleshooting / 排错

| What you see | Why / what to do |
| --- | --- |
| `401 Unauthorized` (python: `InvalidStatus: server rejected WebSocket connection: 401`) | No or wrong token: `skywan remote pair` on A, then the new `--token` / URL on B. Check the token has no trailing space. |
| `the code expired N min ago` | Run `skywan remote pair` on A again; a brain with `--pair` takes the new token without restart. |
| `brain: not reachable (...)` from `remote connect` | The brain is not running (`skywan serve --pair` on A), the IP changed (`remote pair --host`), or the macOS firewall blocks python on port 8765. Same LAN, no guest-network isolation. |
| `expected /v1/session` (close 1008) | The `--brain` URL path is wrong; let `skywan-client` append `/v1/session` (pass just `ws://host:port`). |
| `drive mode needs --drive-consent` | Deliberate: add `--drive-consent` to the client command, or use `--mode background` / `dry-run`. |
| Frames but no commands | Dry-run mode prints commands in the brain's log only; the client must send `drive_consent: true` (`--drive-consent`) for `drive`. |
| No frames | Mac B needs Screen Recording (and Accessibility for input); check with `skywan-client doctor`. |

| 现象 | 原因 / 处理 |
| --- | --- |
| `401 Unauthorized`（Python 客户端：`InvalidStatus: server rejected WebSocket connection: 401`） | 没带 token 或 token 错：在 A 上 `skywan remote pair`，把新的 `--token` / URL 用到 B。检查 token 末尾没有多余空格。 |
| `the code expired N min ago` | 在 A 上重新 `skywan remote pair`；`--pair` 启动的 brain 不用重启就会接受新 token。 |
| `remote connect` 报 `brain: not reachable (...)` | brain 没在运行（A 上 `skywan serve --pair`）、IP 变了（`remote pair --host`），或 macOS 防火墙拦了 python 的 8765 端口。确认两台机器在同一局域网，且不是访客网络隔离。 |
| `expected /v1/session`（关闭码 1008） | `--brain` 的路径不对；只传 `ws://host:port`，让 `skywan-client` 自己补 `/v1/session`。 |
| `drive mode needs --drive-consent` | 故意的：在客户端命令里加 `--drive-consent`，或改用 `--mode background` / `dry-run`。 |
| 有帧但没有命令 | dry-run 模式只把命令打到 brain 日志；`drive` 需要客户端发 `drive_consent: true`（`--drive-consent`）。 |
| 没有帧 | Mac B 需要「屏幕录制」（输入还需要「辅助功能」）权限；用 `skywan-client doctor` 检查。 |

## Where it lives / 代码位置

- `src/skywan/remote.py`: tokens, codes, `skywan://pair` URLs, `remote.json`, the gates (`TokenGate`, `PairFileGate`), the unencrypted-traffic warning.
- `src/skywan/server/__init__.py`: `serve(host, port, cfg, token=None, gate=None)` rejects a non-loopback bind without a token, and `require_token(gate)` answers 401 on the upgrade (`process_request`) unless `Authorization: Bearer` or `?token=` presents it.
- `src/skywan/cli_ext/remote.py`: `skywan remote pair | connect | unpair`. `cli.py` only gained `serve --token` / `--pair`.
- `app/Sources/SkywanCore/Protocol.swift`: `Skywan.brainURL(_:token:)` builds the client URL; `app/Sources/skywan-client/Connect.swift` passes `--token` into it.
- `tests/test_remote.py`, `app/Tests/SkywanCoreTests/ProtocolTests.swift`.

- `src/skywan/remote.py`：token、配对码、`skywan://pair` URL、`remote.json`、门禁（`TokenGate`、`PairFileGate`）、未加密流量警告。
- `src/skywan/server/__init__.py`：`serve(host, port, cfg, token=None, gate=None)` 拒绝没有 token 的非回环绑定；`require_token(gate)` 在升级阶段（`process_request`）对没有 `Authorization: Bearer` 或 `?token=` 的请求回 401。
- `src/skywan/cli_ext/remote.py`：`skywan remote pair | connect | unpair`。`cli.py` 只新增了 `serve --token` / `--pair`。
- `app/Sources/SkywanCore/Protocol.swift`：`Skywan.brainURL(_:token:)` 构造客户端 URL；`app/Sources/skywan-client/Connect.swift` 把 `--token` 传进去。
- `tests/test_remote.py`、`app/Tests/SkywanCoreTests/ProtocolTests.swift`。
