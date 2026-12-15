"""Remote pairing: a client on another Mac connects to this brain.

`skywan serve` takes WebSocket sessions from loopback without asking for
anything. To let a client on another Mac in, the brain requires a bearer token
on the HTTP upgrade (before any session exists): `--token HEX`, or `--pair`,
which takes the token from ~/.skywan/remote.json (0600) that
`skywan remote pair` wrote, until that pair expires. Standard library only.

    Mac A (the brain)    skywan remote pair          -> code + skywan://pair URL
                         skywan serve --pair
    Mac B (the screen)   skywan remote connect --url 'skywan://pair?...'
                         skywan-client connect --brain ws://A:8765 --token HEX --mode drive --drive-consent

The brain checks the token on every handshake: `Authorization: Bearer <token>`
or `?token=<token>` in the URL. `skywan remote unpair` deletes the file, and a
brain running with `--pair` refuses that token from then on.
"""

from __future__ import annotations

import hmac
import io
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

PAIR_TTL_S = 600  # a pair code lives ten minutes
PAIR_FILE = "remote.json"
DEFAULT_PORT = 8765
TOKEN_RE = re.compile(r"[0-9a-fA-F]{32,128}")


class RemoteError(ValueError):
    """A pairing problem the CLI prints as `error: ...` and exits 2 for."""


def remote_file() -> Path:
    """~/.skywan/remote.json (under SKYWAN_DATA_DIR when set); SKYWAN_REMOTE_FILE moves it (tests)."""
    if os.environ.get("SKYWAN_REMOTE_FILE"):
        return Path(os.environ["SKYWAN_REMOTE_FILE"])
    return Path(os.environ.get("SKYWAN_DATA_DIR") or Path.home() / ".skywan") / PAIR_FILE


# ------------------------------------------------------------------ bind rules
def is_loopback(host: str | None) -> bool:
    """True only for addresses that stay on this Mac: 127.0.0.0/8, ::1 and
    localhost. An unset host binds every interface, and a name we cannot
    resolve to an address may too: both count as public."""
    if not host or not host.strip():
        return False
    name = host.strip().lower().strip("[]")
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def check_bind(host: str | None, token=None, gate=None) -> None:
    """A brain without a token may listen only on loopback."""
    if token or gate is not None or is_loopback(host):
        return
    raise RemoteError(
        f"--host {host} accepts connections from the network without a token: pass --token <hex> "
        "or --pair (see `skywan remote pair`), or bind 127.0.0.1 and use an SSH tunnel"
    )


def unencrypted_warning(host: str) -> str:
    return (
        f"warning: --host {host} takes connections from the network and ws:// is not encrypted: "
        "anyone on that path can read the screen frames and the token. Prefer an SSH tunnel "
        "(ssh -L 8765:127.0.0.1:8765 macA, then connect to ws://127.0.0.1:8765) or Tailscale, "
        "or put a wss:// reverse proxy (Caddy, nginx) in front of the brain."
    )


# ------------------------------------------------------------------- the token
def new_token() -> str:
    """32 random bytes as hex: the pairing secret and bearer token in one."""
    return secrets.token_hex(32)


def check_token(token) -> str:
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise RemoteError("--token must be 32-128 hex characters (`skywan remote pair` mints one)")
    return token


def pair_code(token: str) -> str:
    """Six digits from the token (HMAC-SHA256, mod 1e6): both Macs can show the
    same code, so the two people pairing can tell they hold the same secret."""
    digest = hmac.new(token.encode(), b"skywan-pair-code", "sha256").digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1_000_000:06d}"


def format_code(code: str) -> str:
    return f"{code[:3]} {code[3:]}" if len(code) == 6 else code


def lan_ips() -> list[str]:
    """This Mac's LAN IPv4 addresses, the default route's first. Loopback,
    link-local (169.254.x.x) and multicast addresses are left out. Nothing
    is sent: a UDP connect only picks the interface."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except (OSError, UnicodeError):
        pass
    out: list[str] = []
    for ip in found:
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if (address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified
                or ip in out):
            continue
        out.append(ip)
    return out


# ----------------------------------------------------------------- the pair URL
def pair_url(host, port, token, *, code=None, expires=None) -> str:
    """skywan://pair?host=<ip>&port=<port>&token=<token>&code=<code>&expires=<unix>"""
    query = {"host": host, "port": str(int(port)), "token": token, "code": code or pair_code(token)}
    if expires is not None:
        query["expires"] = str(int(expires))
    return "skywan://pair?" + urlencode(query)


def parse_pair_url(url: str) -> dict:
    """host, port, token, code and expires of a skywan://pair URL (the scheme
    may be missing when the URL was pasted by hand)."""
    text = url.strip()
    if "://" not in text:
        text = "skywan://" + text
    parts = urlsplit(text)
    if parts.scheme != "skywan" or parts.netloc != "pair":
        raise RemoteError("expected a skywan://pair?host=...&port=...&token=... URL")
    q = dict(parse_qsl(parts.query))
    host, token = q.get("host"), q.get("token")
    if not host or not token:
        raise RemoteError("the pair URL has no host or no token")
    try:
        port = int(q.get("port") or DEFAULT_PORT)
        expires = int(q["expires"]) if "expires" in q else None
    except ValueError:
        raise RemoteError("the pair URL's port and expires must be integers") from None
    return {"host": host, "port": port, "token": token, "code": q.get("code") or pair_code(token), "expires": expires}


def client_command(host, port, token, mode="drive", client="skywan-client") -> str:
    """The exact command for the Mac whose screen the brain will see: the
    Swift client streams frames and runs the brain's commands."""
    line = f"{client} connect --brain ws://{host}:{int(port)}/v1/session --token {token} --mode {mode}"
    return line + (" --drive-consent" if mode == "drive" else "")


# ------------------------------------------------------------------ remote.json
def save_pair(path, token, port=DEFAULT_PORT, *, host=None, ttl=PAIR_TTL_S, now=None) -> dict:
    """Write the pair to `path` (mode 0600, atomically) and return the record:
    token, code, host, port, created_at, expires_at."""
    check_token(token)
    start = time.time() if now is None else now
    record = {
        "token": token,
        "code": pair_code(token),
        "host": host or (lan_ips() or ["127.0.0.1"])[0],
        "port": int(port),
        "created_at": int(start),
        "expires_at": int(start + ttl),
    }
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")  # 0600
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(record, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return record


def load_pair(path, *, now=None) -> dict | None:
    """The saved pair while it is live: None when the file is missing,
    unreadable, malformed or expired."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or not isinstance(record.get("token"), str) or not record["token"]:
        return None
    expires = record.get("expires_at")
    if isinstance(expires, (int, float)) and not isinstance(expires, bool):
        if (time.time() if now is None else now) >= expires:
            return None
    return record


def clear_pair(path) -> bool:
    """Remove the saved pair (unpair). True when there was one."""
    try:
        Path(path).unlink()
    except FileNotFoundError:
        return False
    return True


def probe(host, port, timeout=1.5) -> str:
    """Does a brain answer at host:port? One TCP connect, never raises."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return "reachable"
    except OSError as exc:
        return f"not reachable ({exc.strerror or exc}); is `skywan serve --pair` running on {host}?"


# --------------------------------------------------------------------- the gate
def _same(presented, token) -> bool:
    return isinstance(presented, str) and bool(token) and hmac.compare_digest(presented.encode(), token.encode())


class TokenGate:
    """One fixed token every upgrade must present, until `expires_at`."""

    def __init__(self, token, expires_at=None):
        self.token = check_token(token)
        self.expires_at = expires_at

    def expired(self) -> bool:
        return self.expires_at is not None and time.time() >= self.expires_at

    def accepts(self, presented) -> bool:
        return not self.expired() and _same(presented, self.token)


class PairFileGate:
    """The token in remote.json, read again on every handshake, so the ten-minute
    expiry and `skywan remote unpair` apply to a running brain at once."""

    def __init__(self, path):
        self.path = Path(path)

    def accepts(self, presented) -> bool:
        record = load_pair(self.path)
        return record is not None and _same(presented, record["token"])


def token_from_request(headers, path) -> str | None:
    """The token an upgrade presents: `Authorization: Bearer <token>`, else
    `?token=` in the request path. None when there is none."""
    scheme, _, rest = str(headers.get("Authorization", "")).partition(" ")
    if scheme.lower() == "bearer" and rest.strip():
        return rest.strip()
    for key, value in parse_qsl(str(path).partition("?")[2]):
        if key == "token":
            return value
    return None


def serve_gate(token=None, pair=False, port=DEFAULT_PORT, path=None):
    """What `skywan serve` requires. --token: a fixed token. --pair: the saved
    pair, minting one when there is none or it expired. Neither: None, so the
    brain behaves as before (loopback only, no token asked).
    Returns (gate, record, minted); record is the live pair when --pair."""
    if token:
        return TokenGate(token), None, False
    if not pair:
        return None, None, False
    path = Path(path) if path else remote_file()
    record = load_pair(path)
    if record is None:
        record = save_pair(path, new_token(), port)
        return PairFileGate(path), record, True
    return PairFileGate(path), record, False


# -------------------------------------------------------------------- what to show
def ascii_qr(text: str) -> str | None:
    """The URL as a QR in Unicode half-blocks when the optional `qrcode`
    package is installed; None otherwise (Skywan adds no dependency for it)."""
    try:
        import qrcode  # type: ignore[import-not-found]
    except ImportError:
        return None
    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    out = io.StringIO()
    qr.print_ascii(out=out, invert=True)
    return out.getvalue().rstrip()


def pair_block(record: dict, *, qr=True) -> str:
    """The human pairing block: code, brain address, URL and what to run where."""
    host, port, token = record["host"], record["port"], record["token"]
    code = format_code(record.get("code") or pair_code(token))
    url = pair_url(host, port, token, code=record.get("code"), expires=record.get("expires_at"))
    until = "?"
    minutes = PAIR_TTL_S // 60
    if record.get("expires_at"):
        until = time.strftime("%H:%M", time.localtime(record["expires_at"]))
        minutes = max(0, math.ceil((record["expires_at"] - time.time()) / 60))
    lines = [
        f"Skywan pairing: code {code}   (valid about {minutes} min, until {until})",
        f"  brain   ws://{host}:{port}/v1/session",
        f"  pair    {url}",
        "",
        "On the other Mac (its screen goes to this brain, which runs the commands there):",
        f"  skywan remote connect --url '{url}'",
        f"  {client_command(host, port, token)}",
        "Start the brain here with `skywan serve --pair`; the token works until the code expires.",
    ]
    others = [ip for ip in lan_ips() if ip != host]
    if others:
        lines.insert(2, "  also    " + ", ".join(others) + "   (other LAN addresses: `skywan remote pair --host IP`)")
    if qr:
        image = ascii_qr(url)
        if image:
            lines += ["", image]
    return "\n".join(lines)
