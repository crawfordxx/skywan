# Memory / 记忆

Skywan 的永久记忆：把关于一个账户/用户的事实写成一份人可读的 Markdown 文件，跨会话保留，并作为 planner 的上下文。对应 OpenAI Skydive 的 memory 能力，实现上只依赖标准库。

## What it stores / 存什么

一行一条事实（fact），纯 UTF-8 文本，按写入顺序从旧到新排列。单条最长 240 个字符，不允许换行，空行忽略。

- 以 `! ` 开头的行是 **pinned（钉住）**：`lines()` 返回事实时去掉这个前缀，预算淘汰永远不会丢掉它。
- `add()` 不接受以 `! ` 开头的输入。要钉住一行，直接编辑文件加上前缀。

## Where / 存哪里

```
<data_dir>/memory/<account>.md
```

- `data_dir` 默认 `~/.skywan`（`Config.data_dir`）。
- `account` 是账户键，会被清洗为 `[A-Za-z0-9_-]`，其余字符变成 `_`；空值用 `default`。因此账户键既出不了 memory 目录，也生成不了隐藏文件。
- 例：`~/.skywan/memory/default.md`、`~/.skywan/memory/work__main.md`

## Word budget / 词数预算

每个账户默认最多 400 词（`max_words`）。中文、日文、韩文每个字算 1 词，其他语言按标点和空白分词：`dark mode` = 2，`深色模式` = 4，`深色 mode` = 3。

新增一条会超出预算时，从最旧的未钉住行开始淘汰（FIFO），淘汰掉的行通过 `AddResult.evicted` / `UpdateResult.evicted_lines` 报告给调用方，由调用方决定是否告诉用户。钉住的行不参与淘汰；如果剩下的全是钉住行仍然放不下，`add()` 抛 `ValueError`，文件保持原样。

## Diff format / 更新格式

`apply_update()` 接受模型给出的 diff 块，一行一条：

```
# comment              忽略
  context line         以空格开头，忽略
+ add this fact        新增，去重和淘汰规则同 add()
- forget this fact     删除，大小写不敏感的精确匹配；没匹配到就不做任何事
```

其他行（例如 `+x`、空的 `+ `、超过 240 字符的文本、以 `! ` 开头的文本、预算被钉住行占满时的新增）不会被应用，原样出现在 `UpdateResult.malformed` 里，块里其余的行照常应用。

## API

```python
from skywan.memory import Memory, count_words

memory = Memory(data_dir, account="default", max_words=400)
memory.lines()           # list[str]  事实，最旧的在前，不含 "! " 钉住标记
memory.words()           # int        当前词数
memory.budget()          # int        max_words
memory.add(text)         # AddResult(text, deduped, evicted)
memory.forget(text)      # bool       大小写不敏感的精确匹配，没找到返回 False
memory.apply_update(diff)  # UpdateResult(added, removed, evicted, malformed, evicted_lines)
memory.clear()           # int        删除的行数（含钉住行）
memory.for_prompt(12)    # str        最近的 N 条，用 " | " 连接；没有事实时为 ""
memory.snapshot()        # dict       lines / pinned / words / max_words / path / account
count_words(text)        # int        预算用的词数
```

`add()` 对空文本、多行文本、超过 240 字符、以 `! ` 开头的文本抛 `ValueError`；重复添加同一条事实不会报错，只会把它移到末尾（保留钉住状态）。

## Crash safety / 崩溃安全

写入先落到同目录的临时文件，`fsync` 后用 `os.replace` 原子替换，文件权限 `0600`。崩溃只会留下旧文件或新文件，不会留下半截内容，也不会留下临时文件。文件不存在或不是合法 UTF-8 时按空处理，读取永远不会抛异常。并发的读-改-写没有加锁（后写覆盖先写），但文件不会损坏。
