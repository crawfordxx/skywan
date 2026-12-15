"""Energy VAD with adaptive noise floor and hangover. Pure Python."""
from __future__ import annotations

import array
import math
from dataclasses import dataclass, field
from typing import Callable


def rms_dbfs(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return -120.0
    acc = sum(x * x for x in s) / len(s)
    if acc <= 0:
        return -120.0
    return 20 * math.log10(math.sqrt(acc) / 32768.0)


def zero_crossings_per_s(pcm: bytes, rate: int) -> float:
    """Zero-crossing rate of a PCM16 chunk. Speech sits roughly between 150/s
    (a low hum or rumble is below) and 5000/s (hiss is above)."""
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if len(s) < 2 or rate <= 0:
        return 0.0
    crossings = sum(1 for a, b in zip(s, s[1:]) if (a < 0) != (b < 0))
    return crossings / (len(s) - 1) * rate


@dataclass
class VADEvent:
    kind: str  # start | speech | end
    pcm: bytes = b""  # whole utterance so far (speech) or final (end)
    t: float = 0.0  # seconds since stream start
    voiced: bool = True  # speech: whether this chunk was voiced (False = inside the hangover)


@dataclass
class EnergyVAD:
    rate: int = 16000
    margin_db: float = 12.0  # above the noise floor
    min_db: float = -45.0  # absolute floor for speech
    start_ms: int = 90  # speech needed to open
    hangover_ms: int = 500  # silence needed to close
    max_utterance_s: float = 20.0
    noise_db: float = -60.0
    # Loudness of a chunk: injectable so tests can label frames "speech" or
    # "silence" without synthesizing PCM (default: RMS dBFS of the samples).
    energy: Callable[[bytes], float] | None = None
    # Optional zero-crossing gate (webrtcvad-free heuristic): a loud chunk counts
    # as speech only when its zero-crossing rate lies in (min_zcr, max_zcr).
    # 0 disables a bound, so the default keeps pure energy detection.
    min_zcr: float = 0.0
    max_zcr: float = 0.0
    _voiced_samples: int = 0
    _silent_samples: int = 0
    _active: bool = False
    _buf: bytearray = field(default_factory=bytearray)
    _pre: list[bytes] = field(default_factory=list)
    _total_samples: int = 0

    @property
    def _t(self) -> float:
        return self._total_samples / self.rate

    def is_voiced(self, pcm: bytes, db: float | None = None) -> bool:
        """Loud enough (and, when configured, speech-like) to count as speech."""
        db = (self.energy or rms_dbfs)(pcm) if db is None else db
        if db <= max(self.min_db, self.noise_db + self.margin_db):
            return False
        if self.min_zcr or self.max_zcr:
            zcr = zero_crossings_per_s(pcm, self.rate)
            if zcr <= self.min_zcr or (self.max_zcr and zcr > self.max_zcr):
                return False
        return True

    def feed(self, pcm: bytes) -> list[VADEvent]:
        # Count PCM16 samples so fractional milliseconds survive across chunks.
        samples = len(pcm) // 2
        self._total_samples += samples
        db = (self.energy or rms_dbfs)(pcm)
        voiced = self.is_voiced(pcm, db)
        if not voiced and not self._active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        out: list[VADEvent] = []
        if not self._active:
            self._pre = (self._pre + [pcm])[-10:]
            self._voiced_samples = self._voiced_samples + samples if voiced else 0
            if self._voiced_samples * 1000 >= self.start_ms * self.rate:
                self._active = True
                self._silent_samples = 0
                self._buf = bytearray(b"".join(self._pre))
                out.append(VADEvent("start", t=self._t))
            return out
        self._buf.extend(pcm)
        self._silent_samples = 0 if voiced else self._silent_samples + samples
        out.append(VADEvent("speech", bytes(self._buf), self._t, voiced))
        if (
            self._silent_samples * 1000 >= self.hangover_ms * self.rate
            or len(self._buf) / 2 / self.rate >= self.max_utterance_s
        ):
            out.append(VADEvent("end", bytes(self._buf), self._t))
            self._active = False
            self._voiced_samples = 0
            self._buf = bytearray()
            self._pre = []
        return out

    def flush(self) -> list[VADEvent]:
        if self._active and self._buf:
            self._active = False
            pcm, self._buf = bytes(self._buf), bytearray()
            return [VADEvent("end", pcm, self._t)]
        return []
