"""Pluggable speech-to-text. Specs:

  openai:<model>      OpenAI /v1/audio/transcriptions (e.g. gpt-4o-mini-transcribe)
  groq:<model>        any OpenAI-compatible transcription endpoint via base_urls
  gemini:<model>      Google Gemini generateContent with inline WAV audio
  whisper:<model>     local Whisper CLI on this Mac (openai-whisper, mlx_whisper or
                      whisper-cli), no key, no network once the model is cached;
                      SKYWAN_WHISPER_CLI picks the binary, SKYWAN_WHISPER_LANGUAGE
                      forces a language. Default model: small.
  fake:<text>         returns fixed text (tests)
"""
from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import shutil
import tempfile
import time
import wave
from pathlib import Path
from typing import Protocol

import httpx

from ..config import Config, split_spec
from ..providers._http import _safe_error_text, client


class STT(Protocol):
    name: str

    async def transcribe(self, pcm: bytes, rate: int) -> str: ...


def pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class OpenAITranscription:
    def __init__(self, model: str, api_key: str | None, base_url: str, vendor: str = "openai"):
        self.model = model
        self.name = f"{vendor}:{model}"
        self._key = api_key
        self.base_url = base_url
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if not self._key:
            raise RuntimeError(f"no API key for STT {self.name}")
        t0 = time.perf_counter()
        resp = await client(self.base_url).post(
            f"{self.base_url}/audio/transcriptions",
            headers={"authorization": f"Bearer {self._key}"},
            data={"model": self.model, "response_format": "json"},
            files={"file": ("audio.wav", pcm_to_wav(pcm, rate), "audio/wav")},
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {resp.text[:200]}")
        return (resp.json().get("text") or "").strip()


class GeminiTranscription:
    _PROMPT = (
        "Transcribe this audio verbatim. Return only the spoken words, "
        "or an empty string if there is no speech."
    )

    def __init__(self, model: str, api_key: str | None, base_url: str):
        self.model = (model or "gemini-3.5-flash-lite").removeprefix("models/")
        self.name = f"gemini:{self.model}"
        self._key = api_key
        self.base_url = base_url
        self.last_ms = 0.0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if not self._key:
            raise RuntimeError(f"no API key for STT {self.name}")
        audio_b64 = base64.b64encode(pcm_to_wav(pcm, rate)).decode("ascii")
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                        {"text": self._PROMPT},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
        }
        t0 = time.perf_counter()
        resp = await client(self.base_url).post(
            f"{self.base_url}/models/{self.model}:generateContent",
            headers={"x-goog-api-key": self._key, "content-type": "application/json"},
            json=payload,
            timeout=httpx.Timeout(30.0),
        )
        self.last_ms = (time.perf_counter() - t0) * 1000
        if resp.status_code >= 400:
            raise RuntimeError(f"STT HTTP {resp.status_code}: {_safe_error_text(resp.content, 200)}")
        parts = [
            part.get("text", "")
            for cand in resp.json().get("candidates", [])
            for part in cand.get("content", {}).get("parts", [])
            if part.get("text") and not part.get("thought")
        ]
        return "".join(parts).strip()


class FakeSTT:
    def __init__(self, text: str = ""):
        self.text = text
        self.name = "fake"
        self.calls = 0

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        self.calls += 1
        # Partial transcripts grow with audio length, like a real recognizer.
        words = self.text.split()
        secs = len(pcm) / 2 / rate
        n = max(1, min(len(words), int(secs * 3)))
        return " ".join(words[:n])


class WhisperCLI:
    """Local Whisper through its command line: openai-whisper's `whisper`
    (default when installed), `mlx_whisper` (Apple Silicon) or `whisper-cli`.
    The WAV is written to a temp dir and the `.txt` next to it is read back.
    No key; the model downloads once, then runs offline."""

    def __init__(self, model: str, cli: str | None = None, language: str | None = None, timeout_s: float = 90):
        self.model = model or "small"
        self.cli = cli or os.environ.get("SKYWAN_WHISPER_CLI") or next(
            (c for c in ("whisper", "mlx_whisper", "whisper-cli") if shutil.which(c)), "")
        self.language = language or os.environ.get("SKYWAN_WHISPER_LANGUAGE") or None
        self.timeout_s = timeout_s
        self.name = f"whisper:{self.model}"
        self.last_ms = 0.0
        self.supports_partials = False  # a CLI call takes seconds; live partials would only compete for the CPU
        if not self.cli:
            raise RuntimeError("no local Whisper found: pip install openai-whisper (or mlx-whisper), or pick another --stt")

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="skywan-whisper-") as d:
            wav = Path(d) / "audio.wav"
            wav.write_bytes(pcm_to_wav(pcm, rate))
            name = Path(self.cli).name
            if name.startswith("whisper-cli") or name.startswith("whisper_cpp"):  # whisper.cpp: -m model -f wav -otxt -of prefix
                cmd = [self.cli, "-m", self.model, "-f", str(wav), "-otxt", "-of", str(Path(d) / "audio")]
                if self.language:
                    cmd += ["-l", self.language]
            elif name == "mlx_whisper":  # dash-style flags
                cmd = [self.cli, str(wav), "--model", self.model, "--output-dir", d, "--output-format", "txt", "--verbose", "False"]
                if self.language:
                    cmd += ["--language", self.language]
                if self.language in ("zh", "Chinese", "yue"):
                    cmd += ["--initial-prompt", "以下是普通话的句子。"]
            else:  # openai-whisper: underscore flags
                cmd = [self.cli, str(wav), "--model", self.model, "--output_dir", d, "--output_format", "txt"]
                if self.language:
                    cmd += ["--language", self.language]
                if self.language in ("zh", "Chinese", "yue"):
                    cmd += ["--initial_prompt", "以下是普通话的句子。"]  # nudges simplified characters
            env = dict(os.environ)
            # httpx (model downloads) rejects "[::1]" in NO_PROXY; rewrite it.
            for k in ("NO_PROXY", "no_proxy"):
                if env.get(k):
                    env[k] = re.sub(r"^\[([0-9A-Fa-f:]+)\]$", r"\1", env[k].strip())
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, env=env
            )
            try:
                _, err = await asyncio.wait_for(proc.communicate(), self.timeout_s)
            except asyncio.TimeoutError:
                proc.kill()
                raise RuntimeError(f"local Whisper timed out after {self.timeout_s:.0f} s")
            self.last_ms = (time.perf_counter() - t0) * 1000
            if proc.returncode != 0:
                raise RuntimeError(f"local Whisper failed: {err.decode(errors='replace')[-200:]}")
            out = Path(d) / "audio.txt"
            return out.read_text(errors="replace").strip() if out.exists() else ""


def make_stt(spec: str, config: Config) -> STT:
    vendor, model = split_spec(spec)
    if vendor == "fake":
        return FakeSTT(model)
    if vendor == "whisper":
        return WhisperCLI(model)
    if vendor in {"openai", "groq", "openai-compatible", "glm", "zhipu", "bigmodel"}:
        return OpenAITranscription(model, config.api_key(vendor), config.base_url(vendor), vendor)
    if vendor == "gemini":
        return GeminiTranscription(model, config.api_key("gemini"), config.base_url("gemini"))
    raise ValueError(f"unknown STT {spec!r}")
