# Multi-display view / 多显示器视图

## English

`skywan run --displays composite` (config `displays = "composite"`, default `single`) shows the
model every display in one screenshot, the way Skydive does:

- **Large view**: the display under the mouse cursor, captured at the normal size through the
  existing ScreenCaptureKit / mss path. It is the only display the pointer can act on.
- **Thumbnails**: every other display along the bottom edge, right-aligned, 8 px gaps, 1 px
  border, grayscale and dimmed. They come from Quartz `CGDisplayCreateImage`, refreshed at most
  every 2 s on their own thread, so the capture loop never waits on them; a thumbnail that is not
  captured yet (or failed) is gray. They can be up to 2 s stale.
- The frame carries the layout in `Frame.meta["composite"]`:

  ```json
  {"main": {"display_id": 4, "rect": [0, 0, 1280, 720]},
   "thumbs": [{"display_id": 1, "rect": [863, 726, 188, 122]},
              {"display_id": 5, "rect": [1059, 726, 215, 122]}]}
  ```

  `rect` is `(x, y, w, h)` in frame pixels. `Frame.display` is the large view's display, so
  `Mapping.for_frame` maps the large view (and only it) to that display.

**Peeking.** A pointer command (`move`, `click`, `double`, `drag`, `scroll`) whose point falls on
a thumbnail is never injected. `Mapping.peek_target(frame, x, y)` returns that display's id,
`Executor.execute` records the command as run (`injected=False`, `error=None`,
`ExecResult.peeked=<id>`, label `display N`) and calls `Executor.on_peek(display_id)`; the CLI
wires it to `Capturer.peek(display_id)`, which pins the large view to that display for 10 s or
until the mouse moves to another display. The next frames show it large (the frame's `display`
changes, so clicks there act on that display) and the display the mouse is on becomes a
thumbnail. A point on the strip between thumbnails is refused (`point is on the thumbnail strip`).

**The model is told once per turn** (only in composite mode) through
`build_context(..., multi_display_note=...)`:

> Large view: display N. Thumbnails at the bottom are the other displays (may be stale or gray);
> click a thumbnail to peek, wait for a fresh picture before acting there.

With one display the composite is the plain frame and nothing is appended.

**Cost.** Large view: unchanged (SCStream/mss at `max_edge`). Thumbnails: `CGDisplayCreateImage`
+ grayscale/downscale on a background thread, one stale thumbnail per 200 ms tick, each at most
every 2 s (about 50-100 ms per display on a 3456x2234 Retina screen). Pasting the strip costs
under 1 ms per frame.

**Swift app path (not implemented here).** The app's `computer.frame` client receives the
composite JPEG as-is, so the model side works unchanged. To make the app match it would need:
1. the `displays` setting in `session.create` (today the server builds its `Capturer` from
   `cfg.display` only) and `Capturer(..., displays=cfg.displays)` in `server/session.py`;
2. `peek` as a client command: the executor hook calls `on_peek`, the server would forward it to
   the session's capturer and the app would re-render the thumbnail strip around the pinned
   display (the `composite` meta is already in the frame event);
3. ink/overlay drawings keyed per display (the app already keeps them per display id) so a
   drawing made while peeking lands on that display;
4. `CGDisplayCreateImage` thumbnails are a Python-side shortcut; the app would use its own
   `SCStream` per display or the same call.

## 中文

`skywan run --displays composite`（配置项 `displays = "composite"`，默认 `single`）让模型在一张截图里看到所有显示器，
与 Skydive 的做法一致：

- **大视图**：鼠标所在的显示器，沿用原来的 ScreenCaptureKit / mss 路径按正常尺寸截取，是指针唯一能操作的显示器。
- **缩略图**：其余显示器沿底边右对齐排列，间距 8 px，1 px 边框，灰度并调暗。缩略图来自 Quartz
  `CGDisplayCreateImage`，在独立线程上最多每 2 s 刷新一次，截图主循环从不用等它；还没抓到（或抓取失败）的缩略图是灰色的，
  内容可能滞后 2 s。
- 布局记录在 `Frame.meta["composite"]`：`{"main": {"display_id", "rect"}, "thumbs": [{"display_id", "rect"}...]}`，
  `rect` 是帧像素 `(x, y, w, h)`。`Frame.display` 是大视图所在的显示器，`Mapping.for_frame` 只映射大视图。

**Peek（偷看）。** 指针命令（`move`、`click`、`double`、`drag`、`scroll`）的点落在缩略图里时不会注入：
`Mapping.peek_target(frame, x, y)` 返回该显示器 id，`Executor.execute` 把命令记为已执行
（`injected=False`、`error=None`、`ExecResult.peeked=<id>`，标签 `display N`），并调用
`Executor.on_peek(display_id)`；CLI 把它接到 `Capturer.peek(display_id)`，大视图随即切到该显示器 10 s，
或者直到鼠标移到别的显示器。接下来的帧以大视图显示它（帧的 `display` 随之变化，在那里的点击就作用在这块显示器上），
鼠标所在的显示器变成缩略图。点在缩略图之间的条带上会被拒绝（`point is on the thumbnail strip`）。

**模型每轮被告知一次**（仅 composite 模式），通过 `build_context(..., multi_display_note=...)` 追加：

> Large view: display N. Thumbnails at the bottom are the other displays (may be stale or gray);
> click a thumbnail to peek, wait for a fresh picture before acting there.

只有一个显示器时，合成就等于原始帧，什么也不追加。

**开销。** 大视图：不变（SCStream/mss，`max_edge`）。缩略图：后台线程 `CGDisplayCreateImage` + 灰度/缩小，
每 200 ms 最多刷新一张过期的缩略图，每张最多每 2 s 一次（3456x2234 的 Retina 屏约 50-100 ms）。
拼接条带每帧不到 1 ms。

**Swift App 路径（本次未实现）。** App 的 `computer.frame` 客户端原样收到合成后的 JPEG，模型侧无需改动。
App 要对齐的话需要：
1. `session.create` 里增加 `displays` 设置（目前 server 只用 `cfg.display` 构建 `Capturer`），
   `server/session.py` 改为 `Capturer(..., displays=cfg.displays)`；
2. `peek` 作为客户端命令：executor 钩子调用 `on_peek`，server 转发给会话的 capturer，App 围绕被钉住的显示器重绘缩略图条带
   （帧事件里已经带了 `composite` meta）；
3. 墨迹/覆盖层按显示器保存（App 已经按 display id 保存），peek 期间画的线落在那块显示器上；
4. `CGDisplayCreateImage` 缩略图是 Python 侧的捷径；App 可用自己每个显示器的 `SCStream`，或同样的调用。
