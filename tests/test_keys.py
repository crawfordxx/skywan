"""Bring your own key: `skywan keys` and the Config fallback to saved keys."""
import json

import pytest

from skywan import keys
from skywan.config import Config


@pytest.fixture
def file_store(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "_macos_keychain", lambda: False)
    monkeypatch.setenv("SKYWAN_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(keys, "_fallback_path", None)
    monkeypatch.setattr(keys, "_cache", {})
    yield tmp_path


def test_save_read_remove_in_fallback_file(file_store):
    assert keys.saved_key("GLM_API_KEY") is None
    keys.save_key("GLM_API_KEY", " abc ")
    assert keys.saved_key("GLM_API_KEY") == "abc"
    assert keys.list_saved() == ["GLM_API_KEY"]
    path = file_store / "keys.json"
    assert json.loads(path.read_text()) == {"GLM_API_KEY": "abc"}
    assert (path.stat().st_mode & 0o777) == 0o600
    assert keys.remove_key("GLM_API_KEY") is True
    assert keys.saved_key("GLM_API_KEY") is None and keys.remove_key("GLM_API_KEY") is False


def test_rejects_bad_keys(file_store):
    for bad in ("", "   ", "has space", "x" * 5000):
        with pytest.raises(ValueError):
            keys.save_key("GLM_API_KEY", bad)


def test_config_prefers_environment_then_saved_key(file_store, monkeypatch):
    monkeypatch.delenv("GLM_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPUAI_API_KEY", raising=False)
    cfg = Config()
    assert cfg.api_key("glm") is None and cfg.api_key_source("glm") is None
    keys.save_key("GLM_API_KEY", "saved-key")
    assert cfg.api_key("glm") == "saved-key"
    assert cfg.api_key_source("glm") == "GLM_API_KEY (Keychain)"
    monkeypatch.setenv("ZHIPU_API_KEY", "env-key")
    assert cfg.api_key("glm") == "env-key" and cfg.api_key_source("glm") == "ZHIPU_API_KEY"


def test_cli_keys_round_trip(file_store, capsys):
    from skywan.cli import main

    assert main(["keys", "set", "glm", "--value", "from-cli"]) == 0
    assert main(["keys", "list"]) == 0 and "GLM_API_KEY" in capsys.readouterr().out
    assert main(["keys", "remove", "glm"]) == 0 and keys.saved_key("GLM_API_KEY") is None
    with pytest.raises(SystemExit):
        main(["keys", "set", "nope-vendor"])
