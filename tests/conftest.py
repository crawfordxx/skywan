"""Shared test isolation.

Saved keys live in the user's login Keychain (service ai.skywan.app). Tests must
never read or write it: every test runs with the Keychain disabled and the file
store pointed at a fresh temporary directory. A test that needs to exercise the
Keychain code path monkeypatches `skywan.keys._macos_keychain` itself.
"""
from __future__ import annotations

import pytest

from skywan import keys


@pytest.fixture(autouse=True)
def _no_real_keychain(tmp_path, monkeypatch):
    monkeypatch.setattr(keys, "_macos_keychain", lambda: False)
    monkeypatch.setattr(keys, "_fallback_path", None)
    monkeypatch.setattr(keys, "_cache", {})
    monkeypatch.setenv("SKYWAN_DATA_DIR", str(tmp_path / "data"))
    yield
    keys._cache.clear()
