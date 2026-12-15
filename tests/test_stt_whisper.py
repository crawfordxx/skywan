"""Local Whisper STT adapter (no key). Uses the installed CLI when there is one."""
import shutil
import wave

import pytest

from skywan.audio.stt import WhisperCLI, make_stt, pcm_to_wav
from skywan.config import Config


def test_make_stt_whisper_spec(monkeypatch):
    monkeypatch.setenv("SKYWAN_WHISPER_CLI", "/usr/bin/true")
    stt = make_stt("whisper:small", Config())
    assert isinstance(stt, WhisperCLI) and stt.model == "small" and stt.name == "whisper:small"


def test_missing_cli_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("SKYWAN_WHISPER_CLI", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="no local Whisper"):
        WhisperCLI("small")


@pytest.mark.skipif(not shutil.which("whisper"), reason="openai-whisper CLI not installed")
def test_real_whisper_transcribes_a_wav(tmp_path):
    """Real: 1.5 s of a 440 Hz tone is silence for Whisper (empty or short)."""
    import asyncio
    import math
    import struct

    pcm = b"".join(struct.pack("<h", int(2000 * math.sin(2 * math.pi * 440 * t / 16000))) for t in range(24000))
    assert pcm_to_wav(pcm, 16000)[:4] == b"RIFF"
    stt = WhisperCLI("small")  # cached on this Mac; tiny would download
    text = asyncio.run(stt.transcribe(pcm, 16000))
    assert isinstance(text, str) and len(text) < 40
    assert stt.last_ms > 0
