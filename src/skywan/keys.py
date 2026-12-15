"""Bring your own key, for the CLI: a small private file, never the Keychain.

`skywan keys set glm` writes `~/.skywan/keys.json` (mode 0600, one entry per
env-var name such as `GLM_API_KEY`). `Config.api_key()` reads the environment
first and this file second. Skywan.app keeps its own keys where the user pastes
them (Settings > Models) and hands them to the brain it starts; the CLI never
touches the Keychain, so nothing can pop a Keychain prompt.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

_path: Path | None = None
_cache: dict[str, str | None] = {}


def store_path(data_dir: str | Path | None = None) -> Path:
    global _path
    if _path is None:
        base = Path(data_dir) if data_dir else Path(os.environ.get("SKYWAN_DATA_DIR") or Path.home() / ".skywan")
        _path = base / "keys.json"
    return _path


def _read() -> dict:
    try:
        data = json.loads(store_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    path = store_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    os.replace(tmp, path)


def saved_key(env_name: str) -> str | None:
    """The key saved for this env-var name, or None."""
    if env_name not in _cache:
        value = _read().get(env_name)
        _cache[env_name] = value if isinstance(value, str) and value else None
    return _cache[env_name]


def save_key(env_name: str, value: str) -> None:
    value = value.strip()
    if not value or any(ch.isspace() for ch in value) or len(value) > 4096:
        raise ValueError("an API key is one token without spaces")
    data = _read()
    data[env_name] = value
    _write(data)
    _cache[env_name] = value


def remove_key(env_name: str) -> bool:
    existed = saved_key(env_name) is not None
    data = _read()
    data.pop(env_name, None)
    _write(data)
    _cache[env_name] = None
    return existed


def list_saved() -> list[str]:
    """Env-var names that have a saved key."""
    return sorted(k for k, v in _read().items() if isinstance(v, str) and v)


def first_saved_key(env_names: list[str]) -> str | None:
    for name in env_names:
        value = saved_key(name)
        if value:
            return value
    return None
