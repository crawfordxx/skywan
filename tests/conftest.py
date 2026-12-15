"""Shared test isolation.

Keys saved with `skywan keys set` live in ~/.skywan/keys.json. Tests must never
touch the real one: every test runs with the store pointed at a fresh temporary
directory. The CLI never uses the Keychain at all.
"""
from __future__ import annotations

import pytest

from skywan import keys


@pytest.fixture(autouse=True)
def _private_key_store(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "_path", None)
    monkeypatch.setattr(keys, "_cache", {})
    monkeypatch.setenv("SKYWAN_DATA_DIR", str(tmp_path / "data"))
    yield
    keys._cache.clear()
