# Voice / 语音

Skywan's `run --voice` records the microphone, transcribes partial results while you talk and plans a task from the final transcript. With `--continuous` the microphone stays open for a hands-free session that works with any chat model (GLM, OpenAI, Anthropic, Gemini, local...): nothing in it needs a realtime API.

## Continuous sessions / 连续对话

```
skywan run --voice --continuous [--provider glm:glm-5.4] [--wake "skywan"] [--end-of-speech 0.8] [--idle-exit 120] [--barge-ack "好的"] [--no-tts]
```

| flag | default | meaning |
|---|---|---|
| `--continuous` | off | the microphone stays open; every utterance becomes a command or a task. With `--voice-file` the WAV file is the microphone (for tests). Does not change the mode: add `--live` to act, otherwise it is a dry run that prints what it would do |
| `--wake WORD[,WORD]` | none | only utterances that contain the wake word go to the agent; the wake word is stripped (`"Hey, skywan, open Safari"` → `open Safari`). Without it, every utterance goes to the agent |
| `--end-of-speech SECONDS` | 0.8 | silence that ends an utterance |
| `--idle-exit SECONDS` | 120 | exit when nothing was said for this long while no task runs (`0` = never) |
| `--barge-ack TEXT` | off | speak this when your speech interrupts a running task, e.g. `好的` |
| `--no-tts` | off | do not speak the model's `say "..."` replies (`say` on macOS, System.Speech on Windows, espeak elsewhere) |

What happens to each utterance, in order:

1. **Stop word** (`停`, `停下`, `等一下`, `暂停`, `stop`, `wait`, `hold on`, `cancel`, `never mind`...): the running task is cancelled, nothing is queued. Phrases that only start like one ("wait for the download to finish") are tasks.
2. **Instant command** (`向下滚动`, `open Safari`, `next tab`, `press cmd+t`...; the same grammar as `instant.py`, Chinese included): runs at once without the model.
3. **Anything else**: a planner task (`brain.run`). Only one task runs at a time; further utterances are queued.

**Barge-in.** The moment you start speaking while a task runs, the brain gets its soft interrupt (the same one typed input triggers: lines in flight are skipped, held keys are released; the kill switch is not used). When the utterance ends, the running task is cancelled and the new one starts; a stop word cancels with nothing queued; speech that is not addressed to the agent (no wake word) lets the task resume. `Esc` twice still stops everything.

**Replies.** `say "..."` lines the model wrote are played through the local TTS after the task. Speaking cuts playback short; a blip that dies out within 150 ms after playback stopped is the speaker's own echo and is dropped, not transcribed into a task.

## API

```python
from skywan.audio import ContinuousVoice, ContinuousSession, TTSSpeaker, Utterance, classify, split_wake, stop_word

voice = ContinuousVoice(source, stt, wake="skywan", end_of_speech_s=0.8, on_partial=print)
async for utt in voice.events():          # Utterance(text, addressed, is_command, t, intent)
    ...                                    # is_command: "stop" | an instant kind ("scroll", ...) | None
voice.stop()

session = ContinuousSession(voice, brain, printer=print, tts=TTSSpeaker(default_tts_command()), ack="好的")
await session.run()                        # drives brain.run / brain.run_instant / brain.interrupt
```

- `ContinuousVoice.events()` segments speech with `EnergyVAD` (an `energy` callable can be injected, as the tests do, so no microphone is needed), transcribes partials every `partial_every_s`, and classifies each final transcript. While `voice.busy` (a task runs) or `voice.tts_active` (a reply plays), speech fires `on_speech_start`; while busy it also fires `on_barge_in`.
- `ContinuousSession` keeps one task at a time, queues utterances, cancels on barge-in and stop words, speaks `say` lines beside the loop, and exits on idle or when the audio source ends (`run()` returns 0), on the kill switch (1) or when the audio input fails (2).
- `EnergyVAD(energy=..., min_zcr=..., max_zcr=...)`: loudness of a chunk is pluggable; an optional zero-crossing band rejects hum and hiss without webrtcvad.
