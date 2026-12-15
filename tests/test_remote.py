"""Remote pairing: a brain on another Mac. Tokens on the upgrade, the pair
file, and the `skywan remote` / `serve --token|--pair` command lines."""

import asyncio
import json
import re
import socket
import stat
import sys
import time
import types
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from ws_test_server import socket_dir, ws_connection

from skywan import remote, server
from skywan.cli import build_parser, main
from skywan.config import Config
from skywan.server import Hub

TOKEN = "ab" * 32
OTHER = "cd" * 32
CFG = dict(provider="fake", decider="fake", stt="fake:search")


@pytest.fixture
def pair_file(tmp_path, monkeypatch):
    """~/.skywan/remote.json, moved into the test's temp dir."""
    path = tmp_path / "remote.json"
    monkeypatch.setenv("SKYWAN_REMOTE_FILE", str(path))
    return path


@asynccontextmanager
async def brain(monkeypatch, directory, host="127.0.0.1", **serve_kw):
    """server.serve on an ephemeral loopback port; yields the port."""
    ready = asyncio.get_running_loop().create_future()

    @asynccontextmanager
    async def capture_port(*args, **kwargs):
        async with listen(*args, **kwargs) as listener:
            ready.set_result(listener.sockets[0].getsockname()[1])
            yield listener

    monkeypatch.setattr(server, "listen", capture_port)
    monkeypatch.setattr(server, "socket_path", lambda port: Path(directory) / "test.sock")
    task = asyncio.create_task(server.serve(host, 0, Config(**CFG), **serve_kw))
    try:
        yield await asyncio.wait_for(ready, 5)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def create(ws, mode="dry-run"):
    await ws.send(json.dumps({"type": "session.create", "data": {"mode": mode, "modes": [mode]}}))
    return json.loads(await ws.recv())["type"]


# ------------------------------------------------------------------ bind rules
@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.9", "mymac.local", "", None])
def test_network_bind_needs_a_token(host):
    with pytest.raises(remote.RemoteError, match="--host"):
        asyncio.run(server.serve(host, 0, Config(**CFG)))
    with pytest.raises(remote.RemoteError, match="--token"):
        remote.check_bind(host, None)
    assert not remote.is_loopback(host)
    # With a token the same bind is fine.
    remote.check_bind(host, remote.TokenGate(TOKEN))


@pytest.mark.parametrize("host", ["127.0.0.1", "127.1.2.3", "::1", "[::1]", "localhost", "LOCALHOST"])
def test_loopback_needs_no_token(host):
    remote.check_bind(host, None)
    assert remote.is_loopback(host)


# ------------------------------------------------------- the upgrade itself (401)
def test_upgrade_needs_the_token_before_any_session(monkeypatch):
    async def run():
        async with brain(monkeypatch, directory, token=TOKEN) as port:
            base = f"ws://127.0.0.1:{port}/v1/session"
            for uri, headers in (
                (base, None),
                (base + "?token=" + OTHER, None),
                (base + "?token=", None),
                (base, {"Authorization": "Bearer " + OTHER}),
                (base, {"Authorization": "Basic " + TOKEN}),
                (base, {"Authorization": "Bearer"}),  # a bare scheme: nothing presented
            ):
                with pytest.raises(InvalidStatus) as error:
                    async with connect(uri, proxy=None, additional_headers=headers):
                        pass
                assert error.value.response.status_code == 401
                assert error.value.response.headers["WWW-Authenticate"] == 'Bearer realm="skywan"'
            # Right token: the query string and the header both open a session.
            for uri, headers in (
                (base + "?token=" + TOKEN, None),
                (f"ws://127.0.0.1:{port}/v1/session?token={TOKEN}&x=1", None),
                (base, {"Authorization": "Bearer " + TOKEN}),
                (base + "?token=" + OTHER, {"Authorization": "Bearer " + TOKEN}),  # the header wins
            ):
                async with connect(uri, proxy=None, additional_headers=headers) as ws:
                    assert await create(ws) == "session.created"
            # The path check still holds with a query string.
            with pytest.raises(ConnectionClosedError) as error:
                async with connect(f"ws://127.0.0.1:{port}/other?token={TOKEN}", proxy=None) as ws:
                    await ws.recv()
            assert error.value.rcvd.code == 1008

    with socket_dir() as directory:
        asyncio.run(run())


def test_query_token_keeps_the_session_path_on_the_hub_harness():
    """The existing session test harness (unix socket, Hub.websocket): a
    `?token=` URL is accepted as /v1/session, a token-less one too (the Hub
    itself asks for nothing; the gate sits in serve()'s handshake)."""
    async def run():
        hub = Hub(Config(**CFG))
        with socket_dir() as tmp:
            for query in ("", "?token=" + TOKEN):
                async with ws_connection(hub.websocket, tmp + "/ws", uri="ws://localhost/v1/session" + query) as ws:
                    assert await create(ws) == "session.created"

    asyncio.run(run())


def test_without_a_token_the_brain_behaves_as_before(monkeypatch):
    async def run():
        async with brain(monkeypatch, directory) as port:
            async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
                assert await create(ws) == "session.created"

    with socket_dir() as directory:
        asyncio.run(run())


def test_pair_file_gate_expires_and_unpairs_live(monkeypatch, pair_file):
    gate, record, minted = remote.serve_gate(pair=True, path=pair_file)
    assert minted and isinstance(gate, remote.PairFileGate) and gate.accepts(record["token"])
    assert not gate.accepts(OTHER) and not gate.accepts(None) and not gate.accepts("")

    async def run():
        async with brain(monkeypatch, directory, gate=gate) as port:
            uri = f"ws://127.0.0.1:{port}/v1/session?token={record['token']}"
            async with connect(uri, proxy=None) as ws:
                assert await create(ws) == "session.created"
            # `skywan remote unpair` while the brain runs: the next upgrade is refused.
            assert remote.clear_pair(pair_file)
            with pytest.raises(InvalidStatus) as error:
                async with connect(uri, proxy=None):
                    pass
            assert error.value.response.status_code == 401
            # A fresh `skywan remote pair` is picked up without a restart.
            again = remote.save_pair(pair_file, remote.new_token(), port)
            async with connect(f"ws://127.0.0.1:{port}/v1/session?token={again['token']}", proxy=None) as ws:
                assert await create(ws) == "session.created"

    with socket_dir() as directory:
        asyncio.run(run())


def test_token_gate_expiry_and_serve_gate_precedence(pair_file):
    gate = remote.TokenGate(TOKEN, expires_at=time.time() + 60)
    assert gate.accepts(TOKEN) and not gate.accepts(OTHER) and not gate.accepts(TOKEN + " ")
    assert not remote.TokenGate(TOKEN, expires_at=time.time() - 1).accepts(TOKEN)
    with pytest.raises(remote.RemoteError, match="hex"):
        remote.TokenGate("short")
    # --token wins over --pair; neither means no gate at all.
    gate, record, minted = remote.serve_gate(TOKEN, pair=True, path=pair_file)
    assert isinstance(gate, remote.TokenGate) and record is None and not minted and not pair_file.exists()
    assert remote.serve_gate(path=pair_file) == (None, None, False)


# ------------------------------------------------------------- remote.json round trips
def test_pair_code_and_url_round_trip():
    code = remote.pair_code(TOKEN)
    assert re.fullmatch(r"\d{6}", code) and code == remote.pair_code(TOKEN)
    assert remote.pair_code(OTHER) != code and remote.format_code(code) == code[:3] + " " + code[3:]
    url = remote.pair_url("10.0.0.5", 9000, TOKEN, code=code, expires=1797342184)
    assert url == f"skywan://pair?host=10.0.0.5&port=9000&token={TOKEN}&code={code}&expires=1797342184"
    parsed = remote.parse_pair_url("  " + url + "\n")
    assert parsed == {"host": "10.0.0.5", "port": 9000, "token": TOKEN, "code": code, "expires": 1797342184}
    # Without the scheme (pasted by hand) and without port/code/expires (defaults).
    assert remote.parse_pair_url("pair?host=mac&token=" + OTHER) == {
        "host": "mac", "port": 8765, "token": OTHER, "code": remote.pair_code(OTHER), "expires": None
    }
    for bad in ("", "https://example.com/x", "skywan://pair?host=1", "skywan://pair?token=" + TOKEN,
                f"skywan://pair?host=1&token={TOKEN}&port=eight", f"skywan://pair?host=1&token={TOKEN}&expires=soon"):
        with pytest.raises(remote.RemoteError):
            remote.parse_pair_url(bad)


def test_pair_file_round_trip_expiry_and_unpair(pair_file):
    record = remote.save_pair(pair_file, TOKEN, 9000, host="10.0.0.5", ttl=600)
    assert record["token"] == TOKEN and record["host"] == "10.0.0.5" and record["port"] == 9000
    assert record["code"] == remote.pair_code(TOKEN)
    assert record["expires_at"] - record["created_at"] == 600
    assert pair_file.exists() and not list(pair_file.parent.glob("*.tmp"))
    if sys.platform != "win32":
        assert stat.S_IMODE(pair_file.stat().st_mode) == 0o600
    assert remote.load_pair(pair_file) == record
    assert remote.load_pair(pair_file, now=record["expires_at"]) is None  # expired
    # A malformed file is no pair at all.
    pair_file.write_text("{not json", encoding="utf-8")
    assert remote.load_pair(pair_file) is None
    pair_file.write_text(json.dumps({"token": 5}), encoding="utf-8")
    assert remote.load_pair(pair_file) is None
    # An expired pair makes serve --pair mint a new one; unpair removes it.
    old = remote.save_pair(pair_file, TOKEN, 9000, ttl=0)
    gate, record, minted = remote.serve_gate(pair=True, path=pair_file, port=9000)
    assert minted and record["token"] != TOKEN and record["port"] == 9000 and gate.path == pair_file
    assert remote.load_pair(pair_file) == record
    assert remote.clear_pair(pair_file) and not pair_file.exists()
    assert not remote.clear_pair(pair_file)


def test_lan_ips_and_probe():
    ips = remote.lan_ips()
    assert isinstance(ips, list) and all(re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip) and not ip.startswith("127.") for ip in ips)
    assert len(ips) == len(set(ips))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        host, port = s.getsockname()
        assert remote.probe(host, port) == "reachable"
    # Closed: the message says what to start, and never raises.
    assert "not reachable" in remote.probe(host, port, timeout=0.5)
    assert "is `skywan serve --pair` running" in remote.probe("127.0.0.1", port, timeout=0.5)


def test_ascii_qr_only_with_the_optional_package(monkeypatch):
    url = remote.pair_url("10.0.0.5", 8765, TOKEN)
    try:
        import qrcode  # noqa: F401
        installed = True
    except ImportError:
        installed = False
    block = remote.pair_block({"host": "10.0.0.5", "port": 8765, "token": TOKEN, "code": remote.pair_code(TOKEN),
                               "expires_at": time.time() + 600})
    assert url in block and "code " + remote.format_code(remote.pair_code(TOKEN)) in block
    assert "skywan-client connect --brain ws://10.0.0.5:8765/v1/session --token " + TOKEN in block
    if not installed:
        assert remote.ascii_qr(url) is None and "█" not in block
    # A stub package: the QR goes into the block, --no-qr leaves it out.
    drawn = []

    class QRCode:
        def __init__(self, border=0):
            drawn.append(("border", border))

        def add_data(self, text):
            drawn.append(("data", text))

        def make(self, fit=True):
            drawn.append(("fit", fit))

        def print_ascii(self, out=None, tty=False, invert=False):
            out.write("█▀█\n▄▄▄\n")

    stub = types.ModuleType("qrcode")
    stub.QRCode = QRCode
    monkeypatch.setitem(sys.modules, "qrcode", stub)
    assert remote.ascii_qr(url) == "█▀█\n▄▄▄"
    assert drawn == [("border", 2), ("data", url), ("fit", True)]
    with_qr = remote.pair_block({"host": "10.0.0.5", "port": 8765, "token": TOKEN, "expires_at": None})
    assert with_qr.endswith("█▀█\n▄▄▄") and "valid about 10 min" in with_qr
    assert "█" not in remote.pair_block({"host": "10.0.0.5", "port": 8765, "token": TOKEN}, qr=False)


# ------------------------------------------------------------------ the CLI
def test_cli_parser():
    serve = build_parser().parse_args(["serve"])
    assert serve.token is None and serve.pair is False and serve.host == "127.0.0.1"
    serve = build_parser().parse_args(["serve", "--host", "0.0.0.0", "--token", TOKEN, "--pair"])
    assert serve.token == TOKEN and serve.pair is True and serve.host == "0.0.0.0"
    pair = build_parser().parse_args(["remote", "pair", "--host", "10.0.0.5", "--port", "9001", "--ttl", "60", "--new", "--no-qr"])
    assert (pair.host, pair.port, pair.ttl, pair.new, pair.no_qr) == ("10.0.0.5", 9001, 60, True, True)
    assert build_parser().parse_args(["remote", "pair"]).ttl == remote.PAIR_TTL_S
    conn = build_parser().parse_args(["remote", "connect", "--url", "skywan://pair?host=a", "--mode", "guide", "--no-check", "--client", "./c"])
    assert conn.url_opt == "skywan://pair?host=a" and conn.url is None and conn.mode == "guide"
    assert conn.check is False and conn.client == "./c"
    conn = build_parser().parse_args(["remote", "connect", "skywan://pair?host=b"])
    assert conn.url == "skywan://pair?host=b" and conn.url_opt is None and conn.check is True and conn.mode == "drive"
    assert build_parser().parse_args(["remote", "unpair"]).remote_cmd == "unpair"


def test_serve_cli_refuses_network_bind_without_token(capsys, pair_file):
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    assert "error: --host 0.0.0.0" in capsys.readouterr().err
    assert main(["serve", "--token", "nothex"]) == 2
    assert "32-128 hex" in capsys.readouterr().err


def test_remote_cli_pair_connect_unpair(capsys, pair_file):
    assert main(["remote", "pair", "--no-qr", "--host", "10.0.0.5", "--port", "9000"]) == 0
    out = capsys.readouterr().out
    url = re.search(r"skywan://pair?\S+", out).group()
    record = remote.load_pair(pair_file)
    assert record["host"] == "10.0.0.5" and record["port"] == 9000
    assert f"code {remote.format_code(record['code'])}" in out and str(pair_file) in out
    # A live pair is reused so a second look (same port) shows the same code;
    # another port or --new mints one.
    assert main(["remote", "pair", "--no-qr", "--port", "9000"]) == 0
    assert remote.load_pair(pair_file)["token"] == record["token"]
    assert f"code {remote.format_code(record['code'])}" in capsys.readouterr().out
    assert main(["remote", "pair", "--no-qr", "--port", "9000", "--new"]) == 0
    assert remote.load_pair(pair_file)["token"] != record["token"]
    capsys.readouterr()
    remote.save_pair(pair_file, record["token"], 9000, host="10.0.0.5")
    # connect: the exact command for the other Mac, with the code to compare.
    assert main(["remote", "connect", "--url", url, "--no-check"]) == 0
    out = capsys.readouterr().out
    assert f"Pairing with 10.0.0.5:9000   code {remote.format_code(record['code'])}" in out
    assert (f"skywan-client connect --brain ws://10.0.0.5:9000/v1/session --token {record['token']} "
            "--mode drive --drive-consent") in out
    assert "ssh -L 9000:127.0.0.1:9000 <user>@10.0.0.5" in out
    assert main(["remote", "connect", url, "--mode", "dry-run", "--no-check", "--client", "./skywan-client"]) == 0
    out = capsys.readouterr().out
    assert f"./skywan-client connect --brain ws://10.0.0.5:9000/v1/session --token {record['token']} --mode dry-run\n" in out
    assert "--mode dry-run --drive-consent" not in out
    # An expired URL says so, a bad one fails.
    expired = remote.pair_url("10.0.0.5", 9000, TOKEN, expires=int(time.time()) - 120)
    assert main(["remote", "connect", "--url", expired, "--no-check"]) == 0
    assert "expired 2 min ago" in capsys.readouterr().out
    assert main(["remote", "connect", "--url", "nope", "--no-check"]) == 2
    assert "expected a skywan://pair" in capsys.readouterr().err
    assert main(["remote", "connect"]) == 2
    assert "error: pass Mac A's URL" in capsys.readouterr().err
    # --check probes the brain: nothing listens on this port.
    assert main(["remote", "connect", "--url", url]) == 0
    assert "not reachable" in capsys.readouterr().out
    # Expiry and unpair.
    remote.save_pair(pair_file, remote.new_token(), 9000, ttl=0)
    assert remote.load_pair(pair_file) is None
    assert main(["remote", "pair", "--no-qr"]) == 0
    assert remote.load_pair(pair_file)["token"] != record["token"]
    capsys.readouterr()
    assert main(["remote", "unpair"]) == 0
    assert "unpaired: removed" in capsys.readouterr().out and not pair_file.exists()
    assert main(["remote", "unpair"]) == 0
    assert "no saved pair" in capsys.readouterr().out
