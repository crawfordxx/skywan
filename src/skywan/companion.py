"""Companion protocol: a host app embeds Skywan over a unix socket.

Reverse-engineered from the handshake between the ChatGPT desktop app and
its "Skydive" companion. Everything is newline-delimited: the first line is
the shared token, then plain-text notices (`agent-ready <build>`,
`open-composer`, `open-settings`) and JSON frames (state, settings, stop,
login, handoff). Skywan plays the companion. By default it connects to a
socket the host listens on (like Skydive); `role="listen"` makes it accept
one host connection instead. protocol/skywan-companion-protocol.md is the
wire contract.

Library use::

    server = CompanionServer(cfg, path=SOCK, token=TOKEN)
    server.on_stop = stop_task                      # sync or async
    await server.serve()                            # or async with server:

A settings change only updates the in-memory Config and calls
`on_settings_changed(config, control_id)`; nothing here writes files.
"""
from __future__ import annotations

import asyncio
import hmac
import inspect
import json
import logging
import os
import secrets
import signal
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import Config, split_spec

MAX_LINE = 64 * 1024
BUILD = f"skywan/{__version__}"
ENV_SOCKET = "SKYWAN_SETTINGS_SOCKET"
ENV_TOKEN = "SKYWAN_SETTINGS_TOKEN"
ENV_BACKGROUND_LAUNCH = "SKYWAN_BACKGROUND_LAUNCH"
ENV_HELPER = "SKYWAN_HELPER"
CONTROL_KINDS = ("toggle", "choice", "slider", "text", "action", "info", "shortcut")

MODES = ("dry-run", "background", "drive", "guide")
MODE_LABELS = {
    "dry-run": "Dry run (plan only)",
    "background": "Background (one app, no clicks)",
    "drive": "Drive (real input)",
    "guide": "Guide (point, never click)",
}
# The vendors a host offers, in menu order: the key vendors of
# config.DEFAULT_KEY_ENVS, then ollama, which needs no key (DEFAULT_BASE_URLS).
PROVIDERS = ("openrouter", "openai", "anthropic", "gemini", "glm", "ollama")
PROVIDER_LABELS = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "glm": "GLM (Zhipu)",
    "ollama": "Ollama (local)",
}
Callback = Callable[..., Any]  # may be sync or async


class CompanionError(RuntimeError):
    """Setup problem: no token or path, socket in use, host rejected us."""


# ------------------------------------------------------------------ settings
@dataclass
class Control:
    """One settings control. `field` names the Config attribute it reads and
    writes; `part` picks a piece of a "vendor:model" spec (or "mode" for the
    dry_run flag). `field=None` keeps the value in Settings (shortcuts)."""

    id: str
    label: str
    kind: str  # toggle | choice | slider | text | action | info | shortcut
    field: str | None = None
    part: str | None = None
    value: Any = None
    enabled: bool = True
    hint: str | None = None
    choices: list[dict[str, Any]] | None = None
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id, "label": self.label, "kind": self.kind,
            "value": self.value, "enabled": self.enabled,
        }
        if self.hint is not None:
            data["hint"] = self.hint
        if self.choices is not None:
            data["choices"] = [dict(c) for c in self.choices]
        for name in ("minimum", "maximum", "step"):
            if getattr(self, name) is not None:
                data[name] = getattr(self, name)
        return data

    def clean(self, value: Any) -> Any:
        """Validate a value the host sent for this control; ValueError if bad."""
        if not self.enabled:
            raise ValueError(f"control {self.id!r} is disabled")
        if self.kind == "toggle":
            if not isinstance(value, bool):
                raise ValueError(f"{self.id} expects true or false")
            return value
        if self.kind == "choice":
            if not any(c["value"] == value for c in self.choices or []):
                options = ", ".join(str(c["value"]) for c in self.choices or [])
                raise ValueError(f"{self.id} must be one of: {options}")
            return value
        if self.kind == "slider":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{self.id} expects a number")
            if (self.minimum is not None and value < self.minimum) or (self.maximum is not None and value > self.maximum):
                raise ValueError(f"{self.id} must be between {self.minimum} and {self.maximum}")
            if isinstance(self.value, int):
                if float(value).is_integer():
                    return int(value)
                raise ValueError(f"{self.id} expects a whole number")
            return float(value)
        if self.kind == "text":
            if not isinstance(value, str):
                raise ValueError(f"{self.id} expects a string")
            value = value.strip()
            if not value:
                raise ValueError(f"{self.id} must not be empty")
            return value
        if self.kind == "shortcut":
            if not isinstance(value, str):
                raise ValueError(f"{self.id} expects a shortcut string")
            return value.strip()
        raise ValueError(f"control {self.id!r} ({self.kind}) takes no value")


def default_sections() -> list[tuple[str, list[Control]]]:
    """The settings UI Skywan exposes to a host, modelled on config.Config."""
    return [
        ("Models", [
            Control("provider", "Provider", "choice", field="provider", part="vendor",
                    hint="Vendor that serves the planner model",
                    choices=[{"value": v, "label": PROVIDER_LABELS.get(v, v)} for v in PROVIDERS]),
            Control("model", "Model", "text", field="provider", part="model",
                    hint="Vendor model id, e.g. google/gemini-3.1-flash-lite"),
            Control("decider", "Safety decider", "text", field="decider",
                    hint="local, openai:gpt-6-luna, structured:<provider> or jev"),
        ]),
        ("Behaviour", [
            Control("mode", "Mode", "choice", field="dry_run", part="mode",
                    hint="Dry run plans without acting; drive injects real input",
                    choices=[{"value": m, "label": MODE_LABELS[m]} for m in MODES]),
            Control("max_turns", "Max turns", "slider", field="max_turns", minimum=1, maximum=12, step=1),
            Control("fps", "Capture rate (fps)", "slider", field="fps", minimum=1, maximum=10, step=1),
            Control("confirmations", "Ask before risky actions", "toggle", field="confirmations",
                    hint="Send, delete, pay and credential actions pause for a confirmation"),
        ]),
        ("Shortcuts", [
            Control("launcher_shortcut", "Launcher shortcut", "shortcut", field=None,
                    hint="Global hotkey that opens the composer, e.g. ⌥Space"),
            Control("stop_shortcut", "Stop shortcut", "shortcut", field=None,
                    hint="Global hotkey that stops the running task, e.g. ⌥⌘S"),
            Control("shortcut_hint", "Hint", "info", field=None,
                    value="Esc stops the current task. Shortcuts are kept in memory and "
                          "registered by the host that renders them."),
        ]),
    ]


@dataclass
class Settings:
    """Control ids mapped to Config fields; values come from a Config instance."""

    sections: list[tuple[str, list[Control]]] = field(default_factory=default_sections)
    values: dict[str, Any] = field(default_factory=dict)  # controls without a Config field

    def __post_init__(self) -> None:
        self._by_id = {c.id: c for _, controls in self.sections for c in controls}

    def control(self, control_id: str) -> Control:
        try:
            return self._by_id[control_id]
        except KeyError:
            raise ValueError(f"unknown control {control_id!r}") from None

    def value(self, cfg: Config, control: Control) -> Any:
        if control.field is None:
            return self.values.get(control.id, control.value)
        if control.part == "vendor":
            return split_spec(str(getattr(cfg, control.field)))[0] or None
        if control.part == "model":
            return split_spec(str(getattr(cfg, control.field)))[1]
        if control.part == "mode":
            return "dry-run" if getattr(cfg, control.field) else self.values.get("mode", "drive")
        return getattr(cfg, control.field)

    def refresh(self, cfg: Config) -> "Settings":
        for control in self._by_id.values():
            control.value = self.value(cfg, control)
        return self

    def to_json(self, cfg: Config) -> list[dict[str, Any]]:
        self.refresh(cfg)
        return [{"title": title, "controls": [c.to_json() for c in controls]} for title, controls in self.sections]

    def apply(self, cfg: Config, control_id: str, value: Any) -> Any:
        """Validate and apply one change to the in-memory Config; return the stored value."""
        control = self.control(str(control_id))
        clean = control.clean(value)
        if control.field is None:
            self.values[control.id] = clean
        elif control.part == "vendor":
            model = split_spec(str(getattr(cfg, control.field)))[1]
            setattr(cfg, control.field, f"{clean}:{model}" if model else str(clean))
        elif control.part == "model":
            vendor = split_spec(str(getattr(cfg, control.field)))[0]
            setattr(cfg, control.field, f"{vendor}:{clean}")
        elif control.part == "mode":
            self.values["mode"] = clean
            setattr(cfg, control.field, clean == "dry-run")
        else:
            setattr(cfg, control.field, clean)
        control.value = self.value(cfg, control)
        return control.value


# --------------------------------------------------------------------- state
@dataclass
class CompanionState:
    """What the host shows: the companion's window, task and settings state."""

    visible: bool = False
    working: bool = False
    returning: bool = False
    settings_ready: bool = True
    can_reopen: bool = False
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "sequence": -1,
            "visible": self.visible,
            "working": self.working,
            "returning": self.returning,
            "settingsReady": self.settings_ready,
            "canReopen": self.can_reopen,
            "error": self.error,
        }


async def iter_lines(reader: asyncio.StreamReader, limit: int = MAX_LINE):
    """Yield newline-terminated lines from a StreamReader. A line longer than
    `limit` is dropped whole, whatever chunking the transport uses; lines after
    it are kept. `readline()` would lose those too when it clears its buffer."""
    buf = bytearray()
    dropping = False
    while True:
        chunk = await reader.read(65536)
        if not chunk:
            return
        buf += chunk
        while True:
            end = buf.find(b"\n")
            if end < 0:
                if len(buf) > limit:
                    buf.clear()
                    dropping = True
                break
            line = bytes(buf[:end])
            del buf[: end + 1]
            if dropping:  # this was the tail of an oversized line
                dropping = False
                continue
            if len(line) > limit:  # an oversized line that arrived whole
                continue
            yield line


class _Conn:
    __slots__ = ("reader", "writer", "lock", "lines", "opened", "rejected")

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()
        self.lines = 0
        self.opened = asyncio.get_running_loop().time()
        self.rejected = False  # client side: the host closed before saying anything


# -------------------------------------------------------------------- server
class CompanionServer:
    """Skywan as a companion: serves the settings protocol for one host.

    role="connect" (default) dials the host's socket and presents the token,
    like Skydive; role="listen" binds `path` and accepts one host connection
    at a time (a second one is dropped). Callbacks may be sync or async:
    on_stop(anchor), on_login(identity), on_handoff(), on_settings_changed(config, control_id).
    """

    AUTH_TIMEOUT = 5.0
    RECONNECT_DELAY = 0.5
    RECONNECT_MAX = 5.0

    def __init__(self, config: Config, *, path: str | os.PathLike | None = None, token: str = "",
                 role: str = "connect", build: str = BUILD, keep_running_after_handoff: bool | None = None,
                 reconnect: bool = False, background_launch: bool | None = None, helper: bool | None = None,
                 launcher_anchor: dict[str, Any] | None = None, log: logging.Logger | None = None,
                 on_stop: Callback | None = None, on_login: Callback | None = None,
                 on_handoff: Callback | None = None, on_settings_changed: Callback | None = None):
        if role not in ("connect", "listen"):
            raise ValueError(f"role must be 'connect' or 'listen', got {role!r}")
        if not path:
            raise CompanionError("no settings socket path (SKYWAN_SETTINGS_SOCKET, --connect or --listen)")
        if role == "connect" and not token:
            raise CompanionError("a settings token is required (SKYWAN_SETTINGS_TOKEN or --token)")
        self.config = config
        self.path = str(path)
        self.role = role
        self.build = build
        self.token_generated = not token
        self.token = token or secrets.token_hex(32)
        self.keep_running_after_handoff = (role == "listen") if keep_running_after_handoff is None else bool(keep_running_after_handoff)
        self.reconnect = reconnect
        self.background_launch = background_launch
        self.helper = helper
        self.launcher_anchor = dict(launcher_anchor or {"x": 0, "y": 0})
        self.settings = Settings()
        self.state = CompanionState()
        self.identity: dict[str, Any] | None = None
        self.mini_shortcut: str | None = None
        self.handoff_requested = False
        self.on_stop, self.on_login = on_stop, on_login
        self.on_handoff, self.on_settings_changed = on_handoff, on_settings_changed
        self._conn: _Conn | None = None
        self._server: asyncio.AbstractServer | None = None
        self._bound = False
        self._stopped: asyncio.Event | None = None
        self._log = log or logging.getLogger("skywan.companion")

    # ------------------------------------------------------------ construction
    @classmethod
    def from_env(cls, config: Config | None = None, *, path: str | os.PathLike | None = None,
                 role: str | None = None, token: str | None = None, env: dict[str, str] | None = None,
                 **kwargs: Any) -> "CompanionServer":
        """Build from SKYWAN_SETTINGS_SOCKET, SKYWAN_SETTINGS_TOKEN,
        SKYWAN_BACKGROUND_LAUNCH and SKYWAN_HELPER; explicit arguments win."""
        env = os.environ if env is None else env
        socket = env.get(ENV_SOCKET)
        if path is None and socket:
            path = socket
        if token is None:
            token = env.get(ENV_TOKEN) or ""
        for key, name in (("background_launch", ENV_BACKGROUND_LAUNCH), ("helper", ENV_HELPER)):
            if kwargs.get(key) is None and env.get(name) is not None:
                kwargs[key] = env.get(name) == "1"
        return cls(config or Config(), path=path, role=role or "connect", token=token, **kwargs)

    # ------------------------------------------------------------------ public
    @property
    def connected(self) -> bool:
        conn = self._conn
        return conn is not None and not conn.writer.is_closing()

    async def __aenter__(self) -> "CompanionServer":
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def start(self) -> None:
        """Bind the socket (listen mode; idempotent). Connect mode dials in serve()."""
        self._check_path()
        if self.role == "listen" and self._server is None:
            await self._bind()

    def _check_path(self) -> None:
        if len(os.fsencode(self.path)) > 100:  # sun_path: 104 bytes on macOS, 108 on Linux
            raise CompanionError(f"socket path too long: {self.path}")

    def stop(self) -> None:
        """Ask serve() to return; safe from a signal handler or a callback."""
        if self._stopped is not None:
            self._stopped.set()
        conn = self._conn
        if conn is not None:
            conn.writer.close()  # unblocks the read loop

    async def serve(self) -> None:
        """Run until stop(), a signal, a handoff that lets us exit, or a fatal error."""
        self._stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        signals = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop)
                signals.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                pass  # Windows or no main thread: KeyboardInterrupt still works
        try:
            await self.start()
            if self.role == "listen":
                self._log.info("companion listening on %s", self.path)
                await self._stopped.wait()
            else:
                await self._connect_loop()
        finally:
            for sig in signals:
                try:
                    loop.remove_signal_handler(sig)
                except (NotImplementedError, RuntimeError, ValueError):
                    pass
            await self.close()

    def run(self) -> int:
        """Blocking entry point for the CLI: serve() with SIGTERM/Ctrl-C handling."""
        try:
            asyncio.run(self.serve())
        except KeyboardInterrupt:
            return 0
        except CompanionError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        return 0

    async def close(self) -> None:
        """Close the host connection and the listening socket; remove the socket file."""
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.writer.close()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            try:
                await server.wait_closed()
            except OSError:
                pass
        if conn is not None:
            try:
                await conn.writer.wait_closed()
            except OSError:
                pass
        if self._bound:
            self._bound = False
            try:
                Path(self.path).unlink(missing_ok=True)
            except OSError:
                pass

    async def publish_state(self) -> None:
        """Send a state frame (with sections while settings are ready)."""
        conn = self._conn
        if conn is not None:
            await self._publish(conn)

    async def set_state(self, **changes: Any) -> None:
        """Update CompanionState fields (visible, working, returning, settings_ready,
        can_reopen, error) and publish a state frame."""
        for name, value in changes.items():
            if not hasattr(self.state, name):
                raise AttributeError(f"CompanionState has no field {name!r}")
            setattr(self.state, name, value)
        await self.publish_state()

    async def request_open_composer(self) -> bool:
        """Ask the host to focus its composer. False when no host is connected."""
        return await self._request("open-composer")

    async def request_open_settings(self) -> bool:
        """Ask the host to show its settings panel."""
        return await self._request("open-settings")

    # --------------------------------------------------------------- listen mode
    async def _bind(self) -> None:
        if sys.platform == "win32":
            raise CompanionError("companion sockets need a unix socket; Windows is not supported")
        path = Path(self.path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise CompanionError(f"cannot create {path.parent}: {exc.strerror or exc}") from None
        if path.exists():
            if not stat.S_ISSOCK(path.stat().st_mode):
                raise CompanionError(f"{path} exists and is not a socket")
            try:
                _, writer = await asyncio.open_unix_connection(str(path), limit=MAX_LINE)
            except OSError:
                path.unlink()  # stale: nothing is listening
            else:
                writer.close()
                try:
                    await writer.wait_closed()
                except OSError:
                    pass
                raise CompanionError(f"{path}: another companion is already listening")
        try:
            self._server = await asyncio.start_unix_server(self._accept, str(path), limit=MAX_LINE)
        except OSError as exc:
            raise CompanionError(f"cannot listen on {path}: {exc.strerror or exc}") from None
        self._bound = True
        try:
            path.chmod(0o600)
        except OSError:
            pass

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._conn is not None:
            self._log.info("dropping a second host connection")
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
            return
        await self._serve_connection(reader, writer, client_side=False)

    # -------------------------------------------------------------- connect mode
    async def _connect_loop(self) -> None:
        assert self._stopped is not None
        self._check_path()
        delay = self.RECONNECT_DELAY
        while not self._stopped.is_set():
            try:
                reader, writer = await asyncio.open_unix_connection(self.path, limit=MAX_LINE)
            except OSError as exc:
                if not self.reconnect:
                    raise CompanionError(f"cannot connect to {self.path}: {exc.strerror or exc}") from None
                self._log.info("host socket not ready (%s); retrying", exc.strerror or exc)
                if not await self._pause(delay):
                    return
                delay = min(delay * 2, self.RECONNECT_MAX)
                continue
            conn = await self._serve_connection(reader, writer, client_side=True)
            if self.handoff_requested:
                if not self.keep_running_after_handoff:
                    return  # the host quit and we handed off: run on our own (exit)
                await self._stopped.wait()
                return
            if conn is not None and conn.rejected:
                raise CompanionError(f"{self.path}: the host dropped the connection after the token (wrong token?)")
            if not self.reconnect:
                await self._stopped.wait()
                return
            if not await self._pause(delay):
                return

    async def _pause(self, delay: float) -> bool:
        """Wait `delay` or until stopped; False when stopped."""
        assert self._stopped is not None
        try:
            await asyncio.wait_for(self._stopped.wait(), delay)
            return False
        except TimeoutError:
            return True

    # --------------------------------------------------------------- connection
    async def _serve_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                                *, client_side: bool) -> _Conn:
        conn = _Conn(reader, writer)
        self._conn = conn
        lines = iter_lines(reader)
        try:
            if client_side:
                await self._send(conn, self.token)
                await self._ready(conn)
            else:
                try:
                    async with asyncio.timeout(self.AUTH_TIMEOUT):
                        first = await anext(lines, None)
                except TimeoutError:
                    first = None
                if first is None:
                    self._log.info("host sent no token; dropping the connection")
                    return conn
                if not self._token_ok(first):
                    self._log.info("wrong token; dropping the host connection")
                    return conn
                await self._ready(conn)
            self._log.info("host connected (%s)", "outgoing" if client_side else "incoming")
            async for line in lines:
                await self._handle_line(conn, line)
                if self.handoff_requested:
                    break  # the host is quitting; free the slot for the next one
        except (ConnectionError, OSError):
            pass
        finally:
            stopped = self._stopped is not None and self._stopped.is_set()
            if (client_side and conn.lines == 0 and not stopped
                    and asyncio.get_running_loop().time() - conn.opened < 1.0):
                conn.rejected = True
            if self._conn is conn:
                self._conn = None
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass
        return conn

    def _token_ok(self, line: bytes) -> bool:
        try:
            presented = line.decode("utf-8").strip()
        except UnicodeDecodeError:
            return False
        return bool(self.token) and hmac.compare_digest(presented.encode("utf-8"), self.token.encode("utf-8"))

    async def _ready(self, conn: _Conn) -> None:
        await self._send(conn, f"agent-ready {self.build}")
        await self._publish(conn)

    async def _publish(self, conn: _Conn) -> None:
        frame = self.state.to_json()
        if self.state.settings_ready:
            frame["sections"] = self.settings.to_json(self.config)
        try:
            await self._send(conn, json.dumps(frame, ensure_ascii=False))
        except ConnectionError:
            self._log.debug("state frame not delivered; host is gone")

    async def _request(self, text: str) -> bool:
        conn = self._conn
        if conn is None:
            return False
        try:
            await self._send(conn, text)
        except ConnectionError:
            return False
        return True

    async def _send(self, conn: _Conn, text: str) -> None:
        if conn.writer.is_closing():
            raise ConnectionError("host connection is closed")
        async with conn.lock:
            try:
                conn.writer.write(text.encode("utf-8") + b"\n")
                await conn.writer.drain()
            except (OSError, RuntimeError) as exc:  # RuntimeError: drain() from a closed transport
                raise ConnectionError(str(exc)) from None

    async def _send_json(self, conn: _Conn, frame: dict[str, Any]) -> None:
        await self._send(conn, json.dumps(frame, ensure_ascii=False))

    # ------------------------------------------------------------------ messages
    async def _handle_line(self, conn: _Conn, line: bytes) -> None:
        conn.lines += 1
        if not line.strip():
            return
        try:
            msg = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            self._log.debug("ignoring a malformed line (%d bytes)", len(line))
            return
        if not isinstance(msg, dict):
            return
        seq = msg.get("sequence")
        if isinstance(seq, bool) or not isinstance(seq, int):
            return
        try:
            if seq < 0:
                if msg.get("measureLauncher"):
                    await self._send_json(conn, {"sequence": seq, "anchor": self.launcher_anchor})
            elif seq >= 1:
                await self._settings_request(conn, seq, msg)
            elif msg.get("stop"):
                await self._invoke(self.on_stop, msg.get("anchor"))
            elif "login" in msg:
                login = msg.get("login")
                self.identity = dict(login) if isinstance(login, dict) else None
                mini = msg.get("miniShortcut")
                self.mini_shortcut = mini.strip() if isinstance(mini, str) and mini.strip() else None
                await self._invoke(self.on_login, self.identity)
            elif msg.get("handoff"):
                self.handoff_requested = True
                await self._send_json(conn, {"sequence": 0, "handoff": "ok"})
                await self._invoke(self.on_handoff)
        except ConnectionError:
            raise
        except Exception:
            self._log.exception("companion: a host line failed; ignoring it")

    async def _settings_request(self, conn: _Conn, seq: int, msg: dict[str, Any]) -> None:
        control_id = msg.get("id")
        changed = None
        try:
            if not msg.get("refresh", False) and control_id is not None:
                self.settings.apply(self.config, control_id, msg.get("value"))
                changed = control_id
            reply: dict[str, Any] = {"sequence": seq, "sections": self.settings.to_json(self.config)}
        except (ValueError, TypeError) as exc:
            reply = {"sequence": seq, "error": str(exc)}
        await self._send_json(conn, reply)
        if changed is not None:
            await self._invoke(self.on_settings_changed, self.config, changed)
            await self._publish(conn)

    async def _invoke(self, callback: Callback | None, *args: Any) -> None:
        if callback is None:
            return
        try:
            result = callback(*args)
            if inspect.isawaitable(result):
                await result
        except Exception:
            self._log.exception("companion callback %s failed", getattr(callback, "__name__", callback))
