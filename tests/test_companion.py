"""Companion settings-socket protocol: a fake host talks to CompanionServer.

No network and no screen. The fake host is asyncio.start_unix_server on a
short temp dir: macOS caps unix socket paths at 104 bytes, which pytest's
tmp_path can exceed, so the directory falls back to /tmp when it is long.
"""
import asyncio
import secrets
import json
import os
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from skywan.cli import build_parser, cmd_companion
from skywan.companion import BUILD, MAX_LINE, CompanionError, CompanionServer, Settings
from skywan.config import DEFAULT_BASE_URLS, DEFAULT_KEY_ENVS, Config

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="unix sockets")

TOKEN = secrets.token_hex(32)  # a random 64-hex token per run (never a real secret)


@pytest.fixture
def sock_dir(tmp_path, request):
    """A directory for sockets. macOS caps unix socket paths at 104 bytes and
    pytest's tmp_path can exceed that, so long ones get a short /tmp dir."""
    if len(str(tmp_path / "settings.sock").encode()) < 100:
        return tmp_path
    d = Path(tempfile.mkdtemp(dir="/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(d, ignore_errors=True))
    return d


class FakeHost:
    """asyncio.start_unix_server playing the Electron host: it listens, checks the
    token the companion presents, and records every line it receives."""

    def __init__(self, path: Path, *, drop_after_token: bool = False):
        self.path = path
        self.drop_after_token = drop_after_token
        self.lines: asyncio.Queue[bytes] = asyncio.Queue()
        self.writers: list[asyncio.StreamWriter] = []

    async def __aenter__(self):
        self.server = await asyncio.start_unix_server(self._handle, str(self.path), limit=1 << 20)
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        for w in list(self.writers):
            w.close()
        await self.server.wait_closed()

    async def _handle(self, reader, writer):
        self.writers.append(writer)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                await self.lines.put(line)
                if self.drop_after_token:
                    break
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def text(self) -> str:
        return (await asyncio.wait_for(self.lines.get(), 3)).decode().rstrip("\n")

    async def frame(self) -> dict:
        return json.loads(await self.text())

    async def send(self, obj) -> None:
        await self.write(json.dumps(obj).encode() + b"\n")

    async def write(self, data: bytes) -> None:
        self.writers[-1].write(data)
        await self.writers[-1].drain()


async def listen(server: CompanionServer):
    """Start a listen-mode server and wait until its socket accepts."""
    await server.start()
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        try:
            _, w = await asyncio.open_unix_connection(server.path)
        except OSError:
            await asyncio.sleep(0.02)
            continue
        w.close()
        break
    return task


async def dial(path: str, token: str = TOKEN):
    """A host connecting to a listening companion: token line, then agent-ready."""
    r, w = await asyncio.open_unix_connection(str(path), limit=MAX_LINE)
    w.write(token.encode() + b"\n")
    await w.drain()
    return r, w


async def read_frame(reader) -> dict:
    return json.loads(await asyncio.wait_for(reader.readline(), 3))


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ handshake
def test_wrong_token_is_dropped_in_listen_mode(sock_dir):
    async def scenario(sock):
        server = CompanionServer(Config(), path=sock, token=TOKEN, role="listen")
        task = await listen(server)
        r, w = await dial(sock, "not-the-token")
        assert await asyncio.wait_for(r.read(), 3) == b""  # closed without agent-ready
        assert not server.connected
        server.stop()
        await task
        assert not sock.exists()

    run(scenario(sock_dir / "settings.sock"))


def test_wrong_token_is_rejected_by_host_in_connect_mode(sock_dir):
    """The host closes the socket on a bad token; the companion reports it
    instead of retrying forever."""

    async def scenario(sock):
        async with FakeHost(sock, drop_after_token=True) as host:
            server = CompanionServer(Config(), path=sock, token="wrong", reconnect=True)
            task = asyncio.create_task(server.serve())
            assert await host.text() == "wrong"  # the token is the first line
            with pytest.raises(CompanionError, match="dropped the connection"):
                await asyncio.wait_for(task, 5)
            assert not server.connected

    run(scenario(sock_dir / "settings.sock"))


def test_state_frame_and_agent_ready_after_token(sock_dir):
    async def scenario(sock):
        async with FakeHost(sock) as host:
            server = CompanionServer(Config(), path=sock, token=TOKEN, background_launch=True, helper=False)
            task = asyncio.create_task(server.serve())
            try:
                assert await host.text() == TOKEN
                assert await host.text() == f"agent-ready {BUILD}"
                state = await host.frame()
                assert state["sequence"] == -1
                assert {k: state[k] for k in ("visible", "working", "returning", "settingsReady", "canReopen", "error")} == {
                    "visible": False, "working": False, "returning": False,
                    "settingsReady": True, "canReopen": False, "error": None,
                }
                assert [s["title"] for s in state["sections"]] == ["Models", "Behaviour", "Shortcuts"]
                assert server.background_launch is True and server.helper is False
                await server.set_state(working=True, error="boom")
                state = await host.frame()
                assert state["working"] is True and state["error"] == "boom"
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


# ------------------------------------------------------------------- settings
def test_settings_read_returns_sections(sock_dir):
    async def scenario(sock):
        cfg = Config()
        async with FakeHost(sock) as host:
            server = CompanionServer(cfg, path=sock, token=TOKEN)
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()  # token, agent-ready, state
                await host.send({"sequence": 1, "refresh": True, "id": None, "value": None})
                reply = await host.frame()
                assert reply["sequence"] == 1 and "error" not in reply
                sections = {s["title"]: {c["id"]: c for c in s["controls"]} for s in reply["sections"]}
                assert set(sections) == {"Models", "Behaviour", "Shortcuts"}
                kinds = {cid: c["kind"] for cs in sections.values() for cid, c in cs.items()}
                assert kinds == {
                    "provider": "choice", "model": "text", "decider": "text", "mode": "choice",
                    "max_turns": "slider", "fps": "slider", "confirmations": "toggle",
                    "launcher_shortcut": "shortcut", "stop_shortcut": "shortcut", "shortcut_hint": "info",
                }
                assert set(kinds.values()) == {"toggle", "choice", "slider", "text", "info", "shortcut"}
                provider = sections["Models"]["provider"]
                assert [c["value"] for c in provider["choices"]] == ["openrouter", "openai", "anthropic", "gemini", "glm", "ollama"]
                assert all(v in DEFAULT_KEY_ENVS or v in DEFAULT_BASE_URLS for v in (c["value"] for c in provider["choices"]))
                assert all({"value", "label"} <= set(c) for c in provider["choices"])
                assert provider["value"] == "openrouter" and sections["Models"]["model"]["value"] == "google/gemini-3.1-flash-lite"
                max_turns = sections["Behaviour"]["max_turns"]
                assert (max_turns["minimum"], max_turns["maximum"], max_turns["value"]) == (1, 12, 6)
                fps = sections["Behaviour"]["fps"]
                assert (fps["minimum"], fps["maximum"], fps["value"]) == (1, 10, 4.0)
                assert [c["value"] for c in sections["Behaviour"]["mode"]["choices"]] == ["dry-run", "background", "drive", "guide"]
                assert sections["Behaviour"]["confirmations"]["value"] is True
                assert isinstance(sections["Shortcuts"]["shortcut_hint"]["value"], str)
                for cs in sections.values():  # every control carries the full schema
                    for c in cs.values():
                        assert {"id", "label", "kind", "value", "enabled"} <= set(c)
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_settings_change_updates_config_and_fires_callback(sock_dir):
    async def scenario(sock):
        cfg = Config()
        changes = []

        def changed(config, control_id):
            changes.append((control_id, config.provider, config.max_turns, config.dry_run))

        async with FakeHost(sock) as host:
            server = CompanionServer(cfg, path=sock, token=TOKEN, on_settings_changed=changed)
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                for seq, (control_id, value) in enumerate((("provider", "anthropic"), ("model", "claude-haiku-5-5"),
                                                           ("max_turns", 9), ("fps", 7), ("mode", "guide"),
                                                           ("confirmations", False), ("launcher_shortcut", "⌥Space"),
                                                           ("decider", "local")), start=10):
                    await host.send({"sequence": seq, "refresh": False, "id": control_id, "value": value})
                    reply = await host.frame()
                    assert reply["sequence"] == seq and "error" not in reply, reply
                    assert (await host.frame())["sequence"] == -1  # a fresh state frame follows
                assert cfg.provider == "anthropic:claude-haiku-5-5" and cfg.decider == "local"
                assert cfg.max_turns == 9 and type(cfg.max_turns) is int
                assert cfg.fps == 7.0 and cfg.dry_run is False and cfg.confirmations is False
                assert server.settings.values == {"mode": "guide", "launcher_shortcut": "⌥Space"}
                assert [c[0] for c in changes] == ["provider", "model", "max_turns", "fps", "mode", "confirmations",
                                                   "launcher_shortcut", "decider"]
                assert changes[2][2] == 9  # the callback sees the applied config
                # the sections now show the new values, including the mode
                await host.send({"sequence": 20, "refresh": True, "id": None, "value": None})
                sections = {c["id"]: c["value"] for s in (await host.frame())["sections"] for c in s["controls"]}
                assert sections["provider"] == "anthropic" and sections["model"] == "claude-haiku-5-5"
                assert sections["mode"] == "guide" and sections["max_turns"] == 9 and sections["launcher_shortcut"] == "⌥Space"
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_invalid_value_returns_error_frame(sock_dir):
    async def scenario(sock):
        cfg = Config()
        async with FakeHost(sock) as host:
            server = CompanionServer(cfg, path=sock, token=TOKEN)
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                bad = (("max_turns", 99), ("max_turns", 2.5), ("fps", "fast"), ("provider", "bogus"),
                       ("mode", "turbo"), ("confirmations", "yes"), ("model", "   "), ("launcher_shortcut", 5),
                       ("nope", 1), ("shortcut_hint", "x"))
                for seq, (control_id, value) in enumerate(bad, start=1):
                    await host.send({"sequence": seq, "refresh": False, "id": control_id, "value": value})
                    reply = await host.frame()
                    assert reply == {"sequence": seq, "error": reply["error"]} and reply["error"], (control_id, reply)
                assert cfg.provider == Config().provider and cfg.max_turns == 6 and cfg.fps == 4.0
                assert server.connected
                # a disabled control refuses too
                server.settings.control("max_turns").enabled = False
                await host.send({"sequence": 99, "refresh": False, "id": "max_turns", "value": 3})
                assert "disabled" in (await host.frame())["error"]
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_measure_launcher_reply(sock_dir):
    async def scenario(sock):
        async with FakeHost(sock) as host:
            server = CompanionServer(Config(), path=sock, token=TOKEN, launcher_anchor={"x": 3, "y": 4})
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                await host.send({"sequence": -7, "measureLauncher": True})
                assert await host.frame() == {"sequence": -7, "anchor": {"x": 3, "y": 4}}
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


# ------------------------------------------------------------------- commands
def test_stop_login_and_handoff_callbacks(sock_dir):
    """Connect mode: stop, login and handoff reach their callbacks; a handoff
    lets serve() return (the companion keeps running on its own)."""

    async def scenario(sock):
        calls = []
        async with FakeHost(sock) as host:
            server = CompanionServer(
                Config(), path=sock, token=TOKEN,
                on_stop=lambda anchor: calls.append(("stop", anchor)),
                on_login=lambda identity: calls.append(("login", dict(identity))),
                on_handoff=lambda: calls.append(("handoff",)),
            )
            task = asyncio.create_task(server.serve())
            await host.text(); await host.text(); await host.frame()
            await host.send({"sequence": 0, "stop": True, "anchor": {"x": 10, "y": 20}})
            await host.send({"sequence": 0, "login": {"userID": "user-1", "accountID": "acct-1"}, "miniShortcut": "⌘/"})
            await asyncio.sleep(0.05)
            assert server.identity == {"userID": "user-1", "accountID": "acct-1"} and server.mini_shortcut == "⌘/"
            await host.send({"sequence": 0, "login": {"userID": "user-2", "accountID": "acct-2"}, "miniShortcut": None})
            await asyncio.sleep(0.05)
            assert server.identity["userID"] == "user-2" and server.mini_shortcut is None
            await host.send({"sequence": 0, "handoff": True})
            assert await host.frame() == {"sequence": 0, "handoff": "ok"}
            await asyncio.wait_for(task, 5)  # connect mode: serve() returns after the handoff
            assert server.handoff_requested and not server.connected
            assert calls == [("stop", {"x": 10, "y": 20}), ("login", {"userID": "user-1", "accountID": "acct-1"}),
                             ("login", {"userID": "user-2", "accountID": "acct-2"}), ("handoff",)]

    run(scenario(sock_dir / "settings.sock"))


def test_connect_mode_can_keep_serving_after_handoff(sock_dir):
    async def scenario(sock):
        async with FakeHost(sock) as host:
            server = CompanionServer(Config(), path=sock, token=TOKEN, keep_running_after_handoff=True)
            task = asyncio.create_task(server.serve())
            await host.text(); await host.text(); await host.frame()
            await host.send({"sequence": 0, "handoff": True})
            assert await host.frame() == {"sequence": 0, "handoff": "ok"}
            await asyncio.sleep(0.1)
            assert not task.done()  # stays alive until stop()
            server.stop()
            await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_login_before_agent_ready_is_accepted(sock_dir):
    """Listen mode: the host writes the token and its login in one go; the
    companion stores the identity although it had not said agent-ready yet."""

    async def scenario(sock):
        server = CompanionServer(Config(), path=sock, token=TOKEN, role="listen")
        seen = []
        server.on_login = lambda identity: seen.append(identity)
        task = await listen(server)
        try:
            r, w = await asyncio.open_unix_connection(str(sock))
            w.write(TOKEN.encode() + b"\n" + json.dumps({"sequence": 0, "login": {"userID": "u", "accountID": "a"},
                                                         "miniShortcut": "⌥S"}).encode() + b"\n")
            await w.drain()
            assert (await asyncio.wait_for(r.readline(), 3)).decode().strip() == f"agent-ready {BUILD}"
            assert (await read_frame(r))["sequence"] == -1
            await asyncio.sleep(0.05)
            assert server.identity == {"userID": "u", "accountID": "a"} and server.mini_shortcut == "⌥S"
            assert seen == [{"userID": "u", "accountID": "a"}]
            w.close()
        finally:
            server.stop()
            await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_listen_mode_handoff_keeps_serving(sock_dir):
    async def scenario(sock):
        handoffs = []
        server = CompanionServer(Config(), path=sock, token=TOKEN, role="listen", on_handoff=lambda: handoffs.append(1))
        task = await listen(server)
        try:
            r, w = await dial(sock)
            assert (await asyncio.wait_for(r.readline(), 3)).decode().strip() == f"agent-ready {BUILD}"
            await read_frame(r)
            w.write(json.dumps({"sequence": 0, "handoff": True}).encode() + b"\n")
            await w.drain()
            assert await read_frame(r) == {"sequence": 0, "handoff": "ok"}
            assert await asyncio.wait_for(r.read(), 3) == b""  # the slot is free again
            assert handoffs == [1] and not task.done() and sock.exists()
            r2, w2 = await dial(sock)  # the next host is served
            assert (await asyncio.wait_for(r2.readline(), 3)).decode().strip() == f"agent-ready {BUILD}"
            state = await read_frame(r2)
            assert state["sequence"] == -1 and state["sections"]
            w2.close()
        finally:
            server.stop()
            await asyncio.wait_for(task, 5)
        assert not sock.exists()

    run(scenario(sock_dir / "settings.sock"))


def test_second_client_is_dropped(sock_dir):
    async def scenario(sock):
        server = CompanionServer(Config(), path=sock, token=TOKEN, role="listen")
        task = await listen(server)
        try:
            r, w = await dial(sock)
            await asyncio.wait_for(r.readline(), 3)
            r2, w2 = await dial(sock)
            try:  # EOF on macOS; Linux may reset a connection closed before it was read
                dropped = await asyncio.wait_for(r2.read(), 3)
            except (ConnectionResetError, BrokenPipeError):
                dropped = b""
            assert dropped == b""  # no agent-ready, just EOF
            assert server.connected
            w.close()
        finally:
            server.stop()
            await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


# ---------------------------------------------------------------- robustness
def test_oversized_and_malformed_lines_are_ignored(sock_dir):
    async def scenario(sock):
        cfg = Config()
        async with FakeHost(sock) as host:
            server = CompanionServer(cfg, path=sock, token=TOKEN)
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                oversized = b'{"sequence": 4, "refresh": true, "pad": "' + b"x" * (70 * 1024) + b'"}\n'
                valid = json.dumps({"sequence": 5, "refresh": True, "id": None, "value": None}).encode() + b"\n"
                # one write: the oversized line, junk, a non-object, a bad sequence, then a good request
                await host.write(oversized + b"not json\n\n[]\n" + b'{"sequence": "6", "refresh": true}\n'
                                 + b'{"sequence": true, "stop": true}\n' + valid)
                reply = await host.frame()
                assert reply["sequence"] == 5 and reply["sections"]  # 4 and the junk produced nothing
                await host.write(json.dumps({"sequence": 6, "refresh": False, "id": "max_turns", "value": 3}).encode() + b"\n")
                assert (await host.frame())["sequence"] == 6
                await host.frame()  # state
                assert cfg.max_turns == 3 and server.connected
                # a 64 KiB line is still a line
                ok = b'{"sequence": 7, "refresh": true, "pad": "' + b"y" * (MAX_LINE - 60) + b'"}\n'
                assert len(ok) <= MAX_LINE
                await host.write(ok)
                assert (await host.frame())["sequence"] == 7
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_callback_errors_never_kill_the_connection(sock_dir):
    async def scenario(sock):
        def boom(*a):
            raise RuntimeError("host UI is gone")

        async with FakeHost(sock) as host:
            server = CompanionServer(Config(), path=sock, token=TOKEN, on_stop=boom, on_settings_changed=boom)
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                await host.send({"sequence": 0, "stop": True})
                await host.send({"sequence": 8, "refresh": False, "id": "max_turns", "value": 2})
                reply = await host.frame()
                assert reply["sequence"] == 8 and "error" not in reply
                assert server.connected
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_open_composer_and_open_settings_requests(sock_dir):
    async def scenario(sock):
        async with FakeHost(sock) as host:
            server = CompanionServer(Config(), path=sock, token=TOKEN)
            assert await server.request_open_composer() is False  # nobody connected yet
            task = asyncio.create_task(server.serve())
            try:
                await host.text(); await host.text(); await host.frame()
                assert await server.request_open_composer() is True
                assert await host.text() == "open-composer"
                assert await server.request_open_settings() is True
                assert await host.text() == "open-settings"
            finally:
                server.stop()
                await asyncio.wait_for(task, 5)

    run(scenario(sock_dir / "settings.sock"))


def test_listen_refuses_a_live_socket_and_replaces_a_stale_one(sock_dir):
    async def scenario(sock):
        other = CompanionServer(Config(), path=sock, token=TOKEN, role="listen")
        other_task = await listen(other)
        try:
            with pytest.raises(CompanionError, match="already listening"):
                await CompanionServer(Config(), path=sock, token=TOKEN, role="listen").start()
        finally:
            other.stop()
            await other_task
        assert not sock.exists()
        sock.write_bytes(b"")  # a plain file where the socket should be
        with pytest.raises(CompanionError, match="not a socket"):
            await CompanionServer(Config(), path=sock, token=TOKEN, role="listen").start()
        sock.unlink()
        raw = socket.socket(socket.AF_UNIX)  # stale: bound, but nobody listens
        raw.bind(str(sock))
        raw.close()
        assert sock.exists()
        server = CompanionServer(Config(), path=sock, token="", role="listen")  # listen mode mints a token
        assert server.token_generated and len(server.token) == 64
        task = await listen(server)
        r, w = await dial(sock, server.token)
        assert (await asyncio.wait_for(r.readline(), 3)).startswith(b"agent-ready ")
        w.close()
        server.stop()
        await task
        assert not sock.exists()

    run(scenario(sock_dir / "settings.sock"))


# --------------------------------------------------------------------- plumbing
def test_from_env(tmp_path, monkeypatch):
    monkeypatch.delenv("SKYWAN_SETTINGS_SOCKET", raising=False)
    monkeypatch.delenv("SKYWAN_SETTINGS_TOKEN", raising=False)
    env = {"SKYWAN_SETTINGS_SOCKET": str(tmp_path / "settings.sock"), "SKYWAN_SETTINGS_TOKEN": "tok",
           "SKYWAN_BACKGROUND_LAUNCH": "1", "SKYWAN_HELPER": "0"}
    server = CompanionServer.from_env(Config(), env=env)
    assert (server.path, server.token, server.role) == (env["SKYWAN_SETTINGS_SOCKET"], "tok", "connect")
    assert server.background_launch is True and server.helper is False
    assert server.keep_running_after_handoff is False
    listen_server = CompanionServer.from_env(Config(), env=env, role="listen", token="other", path="/x.sock")
    assert (listen_server.role, listen_server.token, listen_server.path) == ("listen", "other", "/x.sock")
    assert listen_server.keep_running_after_handoff is True
    with pytest.raises(CompanionError, match="token"):
        CompanionServer.from_env(Config(), path="/x.sock", env={})  # connect mode needs a token
    with pytest.raises(CompanionError, match="path"):
        CompanionServer.from_env(Config(), env={"SKYWAN_SETTINGS_TOKEN": "tok"})
    with pytest.raises(CompanionError, match="token"):
        CompanionServer(Config(), path="/x.sock", role="connect")
    with pytest.raises(ValueError):
        CompanionServer(Config(), path="/x.sock", token=TOKEN, role="server")


def test_cli_parser():
    parser = build_parser()
    args = parser.parse_args(["companion", "--socket", "/tmp/x/settings.sock", "--token", "ab", "--config", "c.toml"])
    assert (args.socket, args.connect, args.listen, args.token, args.config) == ("/tmp/x/settings.sock", None, None, "ab", "c.toml")
    assert args.reconnect is True and args.keep_running is False and args.build is None
    assert args.func is cmd_companion
    args = parser.parse_args(["companion", "--listen", "/tmp/x/settings.sock", "--no-reconnect", "--keep-running"])
    assert (args.listen, args.connect, args.reconnect, args.keep_running) == ("/tmp/x/settings.sock", None, False, True)
    with pytest.raises(SystemExit):
        parser.parse_args(["companion", "--listen", "a", "--connect", "b"])


def test_cli_process_sigterm_removes_socket(sock_dir):
    sock = sock_dir / "cli.sock"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SKYWAN_SETTINGS")}
    proc = subprocess.Popen([sys.executable, "-m", "skywan.cli", "companion", "--listen", str(sock), "--token", TOKEN],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        deadline = time.time() + 15
        while not sock.exists() and time.time() < deadline:
            time.sleep(0.05)
        assert sock.exists(), proc.stderr.read()

        async def hello():
            r, w = await asyncio.open_unix_connection(str(sock))
            w.write(TOKEN.encode() + b"\n")
            await w.drain()
            line = await asyncio.wait_for(r.readline(), 5)
            w.close()
            await w.wait_closed()
            return line

        assert asyncio.run(hello()) == f"agent-ready {BUILD}\n".encode()
        assert oct(sock.stat().st_mode & 0o777) == "0o600"
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=15)
        assert proc.returncode == 0, err
        assert "companion listening on" in out
        assert not sock.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()


def test_settings_dataclass_standalone():
    settings = Settings()
    cfg = Config(provider="ollama:llama3")
    values = {c["id"]: c["value"] for s in settings.to_json(cfg) for c in s["controls"]}
    assert values["provider"] == "ollama" and values["model"] == "llama3"
    assert settings.apply(cfg, "provider", "glm") == "glm" and cfg.provider == "glm:llama3"
    with pytest.raises(ValueError):
        settings.apply(cfg, "missing", 1)
