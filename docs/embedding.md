# 把 Skywan 嵌进你的 App / Embedding Skywan

三种接法，按你的宿主类型选：

| 宿主 | 接法 | 能做什么 |
|---|---|---|
| 任意网页 / Web 应用（如 callwan-ui） | **`skywan://` 深度链接** | 一键打开 Skywan 顶部输入框、直接下发任务；可选轮询任务状态 |
| Electron / 原生桌面壳（像 ChatGPT.app 嵌 Skydive） | **companion 设置套接字协议** | 启停 Skywan、渲染它的设置、开对话框、停止、移交登录态、退出 handoff |
| 其他 Agent（Claude Code、Codex、Cursor） | **`skywan mcp`** | 看屏幕、起任务、发命令、问决策模型 |

## 1. 网页 / Web 应用：`skywan://` 深度链接

Skywan.app 注册了 `skywan` URL scheme（macOS 第一次会询问是否打开）：

| 链接 | 作用 |
|---|---|
| `skywan://composer` | 打开屏幕顶部的玻璃输入框（⌃Space 轻点同款） |
| `skywan://ask?text=<URL 编码>` | 直接把一句话作为任务发给 Skywan（走当前模式与安全门） |
| `skywan://popover` | 切换菜单栏对话框 |
| `skywan://close` | 收起输入框与对话框 |
| `skywan://stop` | 停止当前任务 |

```html
<a href="skywan://ask?text=%E6%89%93%E5%BC%80%20Downloads%20%E6%96%87%E4%BB%B6%E5%A4%B9">用 Skywan 打开下载文件夹</a>
```

现成组件：callwan-ui 的 `src/ui/agents/skywan-composer.tsx`（左下角圆钮 + 玻璃输入条，Enter 即发 `skywan://ask`，可选显示正在运行的任务）：

```tsx
import { SkywanComposer } from "@/components/ui/skywan-composer";

// 放在手机按钮旁边
<SkywanComposer corner="left" offsetSide={76} offsetBottom={20} />
```

要显示任务状态，先起 brain 的 MCP：`skywan mcp --http 127.0.0.1:8766`（设 `SKYWAN_MCP_TOKEN`），再由你的后端代理转发并带上 token，把代理地址传给 `statusUrl`。

## 2. 原生宿主：companion 设置套接字（Skydive 同款协议）

协议全文：[`protocol/skywan-companion-protocol.md`](../protocol/skywan-companion-protocol.md)。要点：

1. 宿主建一个 Unix 套接字（如 `/tmp/myapp-skywan/settings.sock`）并生成 32 字节随机 token。
2. 以环境变量启动 `skywan companion --connect <sock>`：`SKYWAN_SETTINGS_SOCKET`、`SKYWAN_SETTINGS_TOKEN`、`SKYWAN_BACKGROUND_LAUNCH`、`SKYWAN_HELPER`。
3. 按行读 NDJSON：首行是 token（核对），随后 `agent-ready skywan/<ver>`，状态帧 `{"sequence":-1,"visible":…,"working":…,"sections":[…]}`，请求 `open-composer` / `open-settings`。
4. 发 `{"sequence":N,"id":"provider","value":"glm:glm-5.4"}` 改设置，`{"sequence":0,"stop":true}` 停任务，`{"sequence":0,"login":{…}}` 移交登录态，退出前 `{"sequence":0,"handoff":true}`。

Electron 最小宿主（主进程）：

```js
import { createServer } from "node:net";
import { randomBytes } from "node:crypto";
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "myapp-skywan-"));
const sock = join(dir, "settings.sock");
const token = randomBytes(32).toString("hex");
let conn, seq = 0, waiting = new Map();

const server = createServer((c) => {
  conn = c;
  let buf = "";
  c.setEncoding("utf8");
  c.on("data", (chunk) => {
    buf += chunk;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.startsWith("{")) {
        if (line === token) console.log("skywan: token ok");
        else if (line.startsWith("agent-ready")) console.log("skywan:", line);
        else if (line === "open-composer") mainWin?.webContents.send("skywan:open-composer");
        continue;
      }
      const msg = JSON.parse(line);
      if (msg.sequence === -1) mainWin?.webContents.send("skywan:state", msg); // render `sections` as your settings UI
      else if (waiting.has(msg.sequence)) { waiting.get(msg.sequence)(msg); waiting.delete(msg.sequence); }
    }
  });
});
server.listen(sock, () => {
  const env = { ...process.env, SKYWAN_SETTINGS_SOCKET: sock, SKYWAN_SETTINGS_TOKEN: token, SKYWAN_BACKGROUND_LAUNCH: "1" };
  const child = spawn("skywan", ["companion", "--connect", sock], { env, stdio: ["ignore", "ignore", "inherit"] });
  app.on("before-quit", () => conn?.write(JSON.stringify({ sequence: 0, handoff: true }) + "\n"));
});

export function skywanSetting(id, value) {
  return new Promise((resolve) => { const n = ++seq; waiting.set(n, resolve); conn.write(JSON.stringify({ sequence: n, id, value }) + "\n"); });
}
export function skywanStop() { conn?.write(JSON.stringify({ sequence: 0, stop: true }) + "\n"); }
```

侧栏按钮 ↔ `skywanStop()` / `open-composer`；设置页直接渲染 `sections`（控件类型 toggle / choice / slider / text / action / info / shortcut）。

## 3. 其他 Agent：`skywan mcp`

`skywan mcp` 走 stdio；HTTP 模式 `skywan mcp --http 127.0.0.1:8766` 并设 `SKYWAN_MCP_TOKEN`。工具：`skywan_observe` `skywan_run_task` `skywan_task_status` `skywan_tasks` `skywan_act` `skywan_decide` `skywan_point` `skywan_stop` `skywan_set_mode`。

## 4. 自带 key（BYOK）

宿主或用户都可以用自己的模型 key：

```bash
skywan keys set glm            # 存进登录 Keychain（service ai.skywan.app，account GLM_API_KEY）
skywan keys set openai
skywan keys list
```

CLI 与 Skywan.app 共用这些 Keychain 条目；环境变量优先。智谱 Coding Plan 席位 key 与个人按量 key 都走 `glm:<model>`（`SKYWAN_GLM_BASE_URL` 可切到 `api.z.ai`）。

---

## English

Three ways to embed Skywan, by host type:

1. **Web page / web app** (e.g. callwan-ui): `skywan://` deep links — `skywan://composer` opens the top-of-screen bar, `skywan://ask?text=<urlencoded>` starts a task, `skywan://popover`, `skywan://close`, `skywan://stop`. A ready component lives in callwan-ui at `src/ui/agents/skywan-composer.tsx` (round button + glass bar; optional task status from `skywan mcp --http`). Browsers ask once before opening a custom scheme.
2. **Native / Electron host** (as ChatGPT.app embeds Skydive): the companion settings-socket protocol (`protocol/skywan-companion-protocol.md`): a Unix socket, a 32-byte token, NDJSON lines; `agent-ready`, state frames with settings `sections`, `open-composer`, settings read/change, `stop`, `login`, `handoff`. Spawn `skywan companion --connect <sock>` with `SKYWAN_SETTINGS_SOCKET` / `SKYWAN_SETTINGS_TOKEN`.
3. **Other agents**: `skywan mcp` (stdio or `--http` with `SKYWAN_MCP_TOKEN`).

Bring your own key: `skywan keys set glm` stores the key in the login Keychain (`ai.skywan.app`), shared by the CLI and Skywan.app; environment variables win.
