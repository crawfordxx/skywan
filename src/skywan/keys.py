"""Bring your own key: saved API keys for the CLI.

The app keeps keys in the login Keychain (service `ai.skywan.app`, account =
the env var name such as `GLM_API_KEY`). The CLI reads keys from the
environment first and, failing that, from the same Keychain items, so a key
pasted in the app or saved with `skywan keys set` works for `skywan run` too.
On systems without the Keychain (Windows, Linux) keys go to
`~/.skywan/keys.json` (mode 0600). Nothing is ever printed; `list` shows names.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

SERVICE = "ai.skywan.app"
_cache: dict[str, str | None] = {}
_fallback_path: Path | None = None


def _macos_keychain() -> bool:
    return sys.platform == "darwin" and shutil.which("security") is not None


def fallback_file(data_dir: str | Path | None = None) -> Path:
    global _fallback_path
    if _fallback_path is None:
        base = Path(data_dir) if data_dir else Path(os.environ.get("SKYWAN_DATA_DIR") or Path.home() / ".skywan")
        _fallback_path = base / "keys.json"
    return _fallback_path


def _read_fallback(env_name: str) -> str | None:
    path = fallback_file()
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    value = data.get(env_name)
    return value if isinstance(value, str) and value else None


def _write_fallback(env_name: str, value: str | None) -> None:
    path = fallback_file()
    try:
        data = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        data = {}
    if value:
        data[env_name] = value
    else:
        data.pop(env_name, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    os.replace(tmp, path)


def _security(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/security", *args], capture_output=True, text=True, timeout=15)


def saved_key(env_name: str) -> str | None:
    """The key saved for this env-var name (Keychain or fallback file), or None."""
    if env_name in _cache:
        return _cache[env_name]
    value: str | None = None
    if _macos_keychain():
        # -w prints the password; exit 44 = item not found. No prompt: the item
        # was created by `security` or by Skywan.app with the same service.
        r = _security("find-generic-password", "-s", SERVICE, "-a", env_name, "-w")
        if r.returncode == 0:
            value = r.stdout.strip() or None
    else:
        value = _read_fallback(env_name)
    _cache[env_name] = value
    return value


def save_key(env_name: str, value: str) -> None:
    value = value.strip()
    if not value or any(ch.isspace() for ch in value) or len(value) > 4096:
        raise ValueError("an API key is one token without spaces")
    if _macos_keychain():
        r = _security("add-generic-password", "-U", "-s", SERVICE, "-a", env_name, "-w", value)
        if r.returncode != 0:
            raise RuntimeError(f"could not save to the Keychain: {r.stderr.strip()[:120]}")
    else:
        _write_fallback(env_name, value)
    _cache[env_name] = value


def remove_key(env_name: str) -> bool:
    existed = saved_key(env_name) is not None
    if _macos_keychain():
        _security("delete-generic-password", "-s", SERVICE, "-a", env_name)
    else:
        _write_fallback(env_name, None)
    _cache[env_name] = None
    return existed


def list_saved() -> list[str]:
    """Env-var names that have a saved key."""
    if not _macos_keychain():
        try:
            return sorted(json.loads(fallback_file().read_text()))
        except (OSError, ValueError):
            return []
    r = _security("dump-keychain")
    names: list[str] = []
    if r.returncode == 0:
        for block in r.stdout.split("keychain:"):
            if f'"svce"<blob>="{SERVICE}"' in block and '"acct"<blob>=' in block:
                for line in block.splitlines():
                    if '"acct"<blob>=' in line:
                        names.append(line.split("=", 1)[1].strip().strip('"'))
    return sorted(set(n for n in names if n))


def first_saved_key(env_names: list[str]) -> str | None:
    for name in env_names:
        value = saved_key(name)
        if value:
            return value
    return None
