# Teach / 影片教学（movie instructions）

Skywan's answer to Skydive's "movie instructions": record yourself doing something on the screen, type what you are doing while you do it, and the agent later does the task from the recording. `skywan teach record | replay | list | show`. Nothing in it needs a particular model: GLM, OpenAI, Anthropic, Gemini, OpenRouter and local servers all work, because the lesson is just task text plus images on the planner's first turn.

对应 OpenAI Skydive 的 "movie instructions"：把自己在屏幕上做一件事的过程录下来，边做边打字说明在做什么，之后让 agent 照着录影把这件事做出来。不依赖特定模型：课程（lesson）只是发给 planner 的任务文字加上第一轮的几张截图，GLM、OpenAI、Anthropic、Gemini、OpenRouter、本地模型都可以。

## Record / 录制

```
skywan teach record [--out DIR] [--instructions TEXT]... [--fps 2] [--max-seconds 120] [--max-frames 60]
                     [--mic] [--stt whisper:small] [--display N] [--no-stdin]
```

```
skywan teach record --instructions "打开 Safari" --instructions "按 cmd+t" --max-seconds 30
# 边做边在终端里打字，每按一次 Enter 就是一条带时间戳的 instruction；Ctrl-C 结束
```

| flag | default | meaning |
|---|---|---|
| `--instructions TEXT` | none | what you are about to do (repeatable). Stamped at `t=0` |
| stdin | on | every line you type while recording (Enter to submit) becomes an instruction stamped with the current time. Blank lines are dropped; `--no-stdin` turns it off |
| `--fps` | 2 | grabs per second of the display under the cursor (`--display N` picks another one) |
| `--max-seconds` | 120 | stop after this long (`0` = until Ctrl-C or the frame budget) |
| `--max-frames` | 60 | keep at most this many frames |
| `--mic` | off | also record the microphone (optional extra `pip install 'skywan[voice]'`) |
| `--stt SPEC` | `whisper:small` with `--mic` | speech-to-text for the recording; local Whisper needs no key |
| `--out DIR` | `~/.skywan/teach/<timestamp>/` | where the lesson goes |

Recording stops with Ctrl-C, `--max-seconds` or when the frame budget is full; a Ctrl-C keeps what was recorded. Frames are **change-gated**: a frame is kept only when the screen differs from the last kept one, so a still screen costs one frame and a menu opening costs one. The screen is captured with the same ScreenCaptureKit/mss backend and `--exclude-app` support as `skywan run`, downscaled to `max_edge` px.

录制在 Ctrl-C、到 `--max-seconds` 或帧数用完时结束；Ctrl-C 会保留已录到的内容。截图是**按变化保留**的：只有画面和上一张保留的帧不同才保存，所以静止的屏幕只占一帧，弹出菜单也只占一帧。`--mic` 时麦克风整段录音，结束后用 `--stt`（默认本地 `whisper:small`，不需要 key）转写成文字。

### What is written / 写了什么

```
~/.skywan/teach/20261215-221123/
  lesson.json
  frame_000.jpg  frame_001.jpg ...
  audio.wav          (only with --mic)
```

`lesson.json`:

```json
{
  "version": 1,
  "created": "2026-12-15T14:11:23+00:00",
  "display": {"display_id": 4, "x": 1728, "y": 37, "width_pt": 1920, "height_pt": 1080, "scale": 2.0, "is_main": false},
  "fps": 2.0, "max_edge": 1280,
  "duration_s": 6.0, "stopped": "max-seconds",
  "warnings": [],
  "frames": [{"t": 0.0, "file": "frame_000.jpg", "changed": true}, {"t": 2.02, "file": "frame_001.jpg", "changed": true}],
  "audio": "audio.wav",
  "transcript": [{"t": 0.0, "text": "打开下载文件夹"}],
  "instructions": [{"t": 0.0, "text": "打开 Safari"}, {"t": 2.5, "text": "按 cmd+t"}]
}
```

`t` is seconds from the start of the recording. `audio` is `null` and `transcript` is `null` without a microphone; `transcript` is `[]` when there was audio but no speech was recognized. `stopped` is `max-seconds | max-frames | ctrl-c | stopped`.

`t` 是从录制开始算的秒数。没有麦克风时 `audio` 和 `transcript` 都是 `null`；有录音但没识别出语音时 `transcript` 是 `[]`。

## Replay / 回放

```
skywan teach replay DIR [--run] [--provider vendor:model] [--decider ...] [--dry-run|--live] [--max-frames 8]
skywan teach replay ~/.skywan/teach/20261215-221123                      # print the lesson
skywan teach replay ~/.skywan/teach/20261215-221123 --run \
    --provider glm:glm-5.4 --decider structured:glm:glm-5.4 --dry-run     # do the task from the lesson
```

Without `--run` it prints the summary: the frames kept, the ones chosen for replay, the transcript, the instructions, and the exact task text that would be sent.

With `--run` it starts a normal brain run, exactly like `skywan run` (same provider/decider options, safety gate, kill switch, input tap, telemetry under `runs/`), in **dry-run by default**; `--live` injects real input and asks you to type `live` first, like `skywan run`. The lesson's task list is its own: a task another session left active cannot take over the run.

不带 `--run` 只打印摘要：保留了哪些帧、回放选了哪几帧、转写、instruction，以及将要发给模型的任务原文。

带 `--run` 就是正常的 brain run，和 `skywan run` 一样（同样的 provider/decider 参数、安全闸、Esc 两次急停、输入监听、`runs/` 下的日志），默认 **dry-run**；`--live` 才会真的操作，并且和 `skywan run` 一样要先输入 `live` 确认。

### How the lesson reaches the model / 课程怎样送给模型

1. **Task text** = the typed instructions and the transcript merged in chronological order (typed first when both share a time):

   ```
   Do the task the user recorded earlier: they performed the steps below on their own screen while typing what they were doing. Perform the same steps now, in the same order, on the current screen. The recording is only a reference for what to do; do not describe the recording.
   Steps in order (t = seconds into the recording; plain = typed by the user, said = heard by the microphone):
     t=0.0  打开 Safari
     t=0.0  said: 打开下载文件夹
     t=2.5  按 cmd+t
   ```

   With no typed steps and no transcript the second line is `The user typed no steps: follow the recorded frames.` It becomes `Task: ...` in the planner's context.

2. **Key frames** (`--max-frames`, default 8): all frames when the lesson has at most that many; otherwise the frame at or just before each typed instruction (the screen as it was when the user described the step), filled up evenly spaced to the budget, first and last frame included.

3. **First planner turn only**: the key frames are attached after the current screenshot (`Brain.extra_images`), with one context hint: "The images after the first screenshot are frames from a recording the user made of the task, in order, with their instructions; do the task now on the current screen." Later turns are plain turns with the live screen.

任务文字 = 打字的 instruction 和转写按时间顺序合并（同一时刻打字的在前）；关键帧默认最多 8 张：instruction 对应时刻（或之前最近）的那一帧优先，再用等间隔的帧补足，首尾两帧一定包含；这些帧只附在 planner 的第一轮截图之后，并带一句说明，后续轮次只看当前屏幕。

## List and show / 列表与查看

```
skywan teach list            # lessons under ~/.skywan/teach/ (newest first)
skywan teach show DIR        # the same summary as replay without --run
```

## Limits / 限制

- At most 60 frames per lesson (`--max-frames`), change-gated; a long recording keeps the changes, not every grab. Replay sends at most `--max-frames` of them (default 8), so a 1280 px lesson costs about 8 × 100 KB of images on the first request.
- No audio without the voice extra: `--mic` needs `pip install 'skywan[voice]'` (sounddevice). Without it the lesson is recorded with a warning and no audio. The first local Whisper run downloads the model (`small`, about 460 MB) once; after that it is offline. The default input device is used, so a muted speaker is not heard by the microphone.
- Whisper `small` through the speaker-to-microphone path is close but not letter-perfect for short Chinese sentences (in the test below `打开下载文件夹` came back as `打开下载文件姜`); typed instructions are exact, so type the step and talk at the same time when the wording matters.
- Frames are downscaled to `max_edge` px (default 1280) at `fps` (default 2): fine for menus and windows, too coarse for small text.
- `t=0` instructions (`--instructions`) all sit at the start; type on stdin while recording when a step belongs to a later moment.

每节课最多 60 帧（按变化保留）；回放最多送 `--max-frames` 张（默认 8）。没有 `skywan[voice]` 就没有声音，`--mic` 会带一条 warning 继续录画面；本地 Whisper 第一次运行会下载 `small` 模型，之后离线。扬声器播放再被麦克风录回去的识别接近但不一定每个字都对（测试里 `打开下载文件夹` 识别成 `打开下载文件姜`），措辞要紧时请边做边打字。

## Privacy / 隐私

- **Recording stays on this Mac.** Frames, `audio.wav` and `lesson.json` are written under `~/.skywan/teach/` (or `--out`) and nothing is uploaded. With the default `--stt whisper:small` the audio is transcribed locally too; another `--stt` spec (`openai:...`, `gemini:...`) sends the audio to that vendor, exactly as `skywan run --voice` would.
- **Replay sends the frames to the model you pick.** `--run` uploads the current screenshot and the chosen lesson frames to `--provider` (or the configured provider), as every `skywan run` does with its screenshots. `teach show` / `replay` without `--run` sends nothing.
- `runs/<session>.jsonl` (the run's telemetry) holds the task text, so the typed instructions, but no images. Delete a lesson with `rm -rf DIR`.

录制阶段所有东西都留在本机：截图、`audio.wav`、`lesson.json` 写在 `~/.skywan/teach/`，不上传；默认 `--stt whisper:small` 的转写也在本地完成（换成 `openai:...`、`gemini:...` 等则音频会发给对应厂商，和 `skywan run --voice` 一样）。只有 `replay --run` 才会把当前截图和选中的课程帧发给你指定的模型；`show` 和不带 `--run` 的 `replay` 什么都不发。`runs/` 下的日志包含任务文字（也就是你打的 instruction），不含图片。

## API

```python
from skywan import teach

lesson = await teach.record_lesson(out_dir, display=display, backend=backend, fps=2, max_seconds=120,
                                   instructions=["打开 Safari"], stdin=sys.stdin,   # lines typed while recording
                                   mic=teach.mic_source(), stt=make_stt("whisper:small", cfg))
lesson = teach.Lesson.load("~/.skywan/teach/20261215-221123")
entries = teach.key_frames(lesson, 8)             # the frames replay attaches
images = teach.load_frames(lesson, entries)       # skywan.types.Frame objects
task = teach.task_text(lesson)                    # what brain.run() gets
brain = teach.LessonBrain(..., lesson_images=images)   # a Brain that shows them on turn 1 only
result = await brain.run(task)
```
