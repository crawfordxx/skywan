"""Audio: sources (WAV, mic), energy VAD, pluggable STT, voice pipeline,
 hands-free continuous sessions."""
from .continuous import (
    ContinuousSession,
    ContinuousVoice,
    TTSSpeaker,
    Utterance,
    classify,
    default_tts_command,
    split_wake,
    stop_word,
)
from .sources import mic_chunks, read_wav, wav_chunks, write_wav
from .stt import FakeSTT, make_stt
from .vad import EnergyVAD, rms_dbfs
from .voice import VoiceEvent, VoicePipeline

__all__ = [
    "ContinuousSession", "ContinuousVoice", "EnergyVAD", "FakeSTT", "TTSSpeaker", "Utterance",
    "VoiceEvent", "VoicePipeline", "classify", "default_tts_command", "make_stt", "mic_chunks",
    "read_wav", "rms_dbfs", "split_wake", "stop_word", "wav_chunks", "write_wav",
]
