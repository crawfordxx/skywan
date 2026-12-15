"""Permanent memory: one Markdown file of facts per account.

The brain writes what it learns about a user here so the next session starts
with it. The store is a plain file on purpose: the user can read it, edit it
and pin a line with any editor, and there is no database to migrate. One fact
per line, oldest first; a leading "! " pins a line so the word budget never
drops it.

The budget exists because the planner receives the most recent facts as
context: an unbounded file would grow the prompt forever. When a new fact
would push the file past `max_words`, the oldest unpinned lines are dropped
(FIFO) and reported to the caller, which can tell the user what was lost.

Writes are atomic (temp file + fsync + os.replace), so a crash leaves the old
file or the new one, never half of either and never a stray temp file. A
missing or undecodable file reads as empty; reads never raise.
"""
from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PIN = "! "  # stored prefix that keeps a fact out of eviction
MAX_CHARS = 240  # longest fact, so one line stays readable in the planner prompt
DEFAULT_MAX_WORDS = 400

# Scripts that write a word per character. Everything else (Latin, Cyrillic,
# Arabic, ...) is split on whitespace and punctuation instead.
_CJK_CLASS = (
    "\u3040-\u30ff"  # kana
    "\u3400-\u4dbf"  # CJK extension A
    "\u4e00-\u9fff"  # CJK unified ideographs
    "\uac00-\ud7af"  # hangul syllables
    "\uf900-\ufaff"  # CJK compatibility ideographs
)
_CJK_RE = re.compile(f"[{_CJK_CLASS}]")
# A run of word characters that contains no CJK: "dark-mode" is two words.
_NON_CJK_WORD_RE = re.compile(f"[^\\W_{_CJK_CLASS}]+")
_ACCOUNT_RE = re.compile(r"[^A-Za-z0-9_-]")

Rows = list[tuple[str, bool]]  # (fact, pinned), oldest first


def count_words(text: str) -> int:
    """Words for the budget: each CJK character is one, every other run of
    word characters is one. "dark mode" is 2, "深色模式" is 4, "深色 mode" is 3."""
    return len(_CJK_RE.findall(text)) + len(_NON_CJK_WORD_RE.findall(text))


def sanitize_account(account: str) -> str:
    """Account key -> file stem.

    Every character outside [A-Za-z0-9_-] becomes "_", so a key can neither
    leave the memory folder ("/", "..") nor name a hidden file (".").
    An empty key is "default".
    """
    key = _ACCOUNT_RE.sub("_", (account or "").strip())
    return key or "default"


def _checked_fact(text: str) -> str:
    """Strip and validate one fact; raise ValueError when it cannot be a line."""
    fact = text.strip()
    if not fact:
        raise ValueError("a memory fact may not be empty")
    # splitlines() also splits on \v, \f, NEL and U+2028, which would turn one
    # fact into two lines on the next read.
    if fact.splitlines() != [fact]:
        raise ValueError("a memory fact must be a single line")
    if len(fact) > MAX_CHARS:
        raise ValueError(f"a memory fact is at most {MAX_CHARS} characters, got {len(fact)}")
    if fact.startswith(PIN):
        raise ValueError(f"a memory fact may not start with {PIN!r}, the pin marker; pin a line by editing the file")
    return fact


@dataclass
class AddResult:
    text: str  # the fact as stored
    deduped: bool  # the fact was already there and only moved to the end
    evicted: list[str] = field(default_factory=list)


@dataclass
class UpdateResult:
    added: int = 0
    removed: int = 0
    evicted: int = 0
    malformed: list[str] = field(default_factory=list)  # lines that were not applied
    evicted_lines: list[str] = field(default_factory=list)


class Memory:
    def __init__(self, data_dir: str | Path, account: str = "default", max_words: int = DEFAULT_MAX_WORDS):
        if max_words < 0:
            raise ValueError("max_words must be zero or more")
        self.data_dir = Path(data_dir).expanduser()
        self.account = sanitize_account(account)
        self.max_words = max_words
        self.path = self.data_dir / "memory" / f"{self.account}.md"

    # ---- read ----
    def lines(self) -> list[str]:
        """Facts, oldest first, without the pin marker."""
        return [fact for fact, _ in self._rows()]

    def words(self) -> int:
        return self._words_of(self._rows())

    def budget(self) -> int:
        return self.max_words

    def for_prompt(self, limit: int = 12) -> str:
        """The most recent `limit` facts joined with " | " for the planner."""
        if limit <= 0:
            return ""
        return " | ".join(self.lines()[-limit:])

    def snapshot(self) -> dict[str, Any]:
        """The store as plain data, for tests and logs."""
        rows = self._rows()
        return {
            "lines": [fact for fact, _ in rows],
            "pinned": [fact for fact, pinned in rows if pinned],
            "words": self._words_of(rows),
            "max_words": self.max_words,
            "path": str(self.path),
            "account": self.account,
        }

    # ---- write ----
    def add(self, text: str) -> AddResult:
        """Append one fact. An exact duplicate moves to the end (keeping its
        pin) instead of being stored twice. Evicts the oldest unpinned lines
        when the budget would be exceeded and returns them. Raises ValueError
        for an empty, multi-line or over-long fact, a leading pin marker, or
        when only pinned lines remain and the fact still does not fit."""
        fact = _checked_fact(text)
        rows = self._rows()
        deduped, evicted = self._append(rows, fact)
        self._write(rows)
        return AddResult(text=fact, deduped=deduped, evicted=evicted)

    def forget(self, text: str) -> bool:
        """Remove every case-insensitive exact match (pinned or not). False when absent."""
        target = text.strip().casefold()
        rows = self._rows()
        kept = [(fact, pinned) for fact, pinned in rows if fact.casefold() != target]
        if len(kept) == len(rows):
            return False
        self._write(kept)
        return True

    def apply_update(self, update: str) -> UpdateResult:
        """Apply a diff block in Skydive's format, one operation per line:

            # comment          ignored
              context line      ignored (starts with a space)
            + add this fact
            - forget this fact  case-insensitive exact match

        Any other line, and any well-formed line that cannot be applied (empty
        or over-long text, a leading pin marker, a budget full of pinned
        lines), is skipped and reported in `malformed`. The rest of the block
        is still applied. A `- ` line that matches nothing is a no-op.
        """
        result = UpdateResult()
        rows = self._rows()
        changed = False
        for raw in update.splitlines():
            line = raw.rstrip()
            if not line.strip() or line.startswith("#"):
                continue
            if line.startswith("+ "):
                try:
                    fact = _checked_fact(line[2:])
                    _, evicted = self._append(rows, fact)
                except ValueError:
                    result.malformed.append(raw)
                    continue
                result.added += 1
                result.evicted += len(evicted)
                result.evicted_lines.extend(evicted)
                changed = True
            elif line.startswith("- "):
                target = line[2:].strip().casefold()
                if not target:
                    result.malformed.append(raw)
                    continue
                kept = [(fact, pinned) for fact, pinned in rows if fact.casefold() != target]
                if len(kept) != len(rows):
                    result.removed += len(rows) - len(kept)
                    rows[:] = kept
                    changed = True
            elif line.startswith(" "):
                continue
            else:
                result.malformed.append(raw)
        if changed:
            self._write(rows)
        return result

    def clear(self) -> int:
        """Remove every line, pinned or not. Returns how many were removed."""
        rows = self._rows()
        if rows:
            self._write([])
        return len(rows)

    # ---- internals ----
    def _rows(self) -> Rows:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return []  # missing, unreadable or not UTF-8: read as empty, never raise
        rows: Rows = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith(PIN):
                fact = line[len(PIN):].strip()
                if fact:
                    rows.append((fact, True))
            else:
                rows.append((line, False))
        return rows

    @staticmethod
    def _words_of(rows: Rows) -> int:
        return sum(count_words(fact) for fact, _ in rows)

    def _append(self, rows: Rows, fact: str) -> tuple[bool, list[str]]:
        """Put `fact` at the end of `rows` (an exact match moves, keeping its
        pin) and drop the oldest unpinned lines until the budget holds. The
        new fact is never one of them. Raises ValueError, leaving `rows`
        untouched, when only pinned lines remain and it still does not fit."""
        deduped = any(f == fact for f, _ in rows)
        pinned = any(pin for f, pin in rows if f == fact)
        trial = [(f, pin) for f, pin in rows if f != fact] + [(fact, pinned)]
        evicted: list[str] = []
        while self._words_of(trial) > self.max_words:
            idx = next((i for i in range(len(trial) - 1) if not trial[i][1]), None)
            if idx is None:
                raise ValueError(
                    f"memory budget of {self.max_words} words is full of pinned lines; "
                    f"the new fact needs {count_words(fact)} words"
                )
            evicted.append(trial.pop(idx)[0])
        rows[:] = trial
        return deduped, evicted

    def _write(self, rows: Rows) -> None:
        # Private like the task store, which shares this folder. The temp file
        # lives in the same directory so os.replace stays on one filesystem.
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = "".join(f"{PIN}{fact}\n" if pinned else f"{fact}\n" for fact, pinned in rows)
        tmp = self.path.parent / f".{self.path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            with tmp.open("w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            tmp.chmod(0o600)
            os.replace(tmp, self.path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
