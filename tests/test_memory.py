"""Permanent memory: facts, word budget, diff updates and crash safety.

Every store here lives under pytest's tmp_path; nothing touches ~/.skywan.
"""
import pytest

from skywan.memory import MAX_CHARS, Memory, count_words


def mem(tmp_path, max_words=400, account="default"):
    return Memory(tmp_path, account=account, max_words=max_words)


def test_add_lines_and_word_count(tmp_path):
    m = mem(tmp_path)
    assert m.lines() == [] and m.words() == 0 and m.budget() == 400
    m.add("I prefer dark mode")
    m.add("我喜欢深色模式")  # 7 CJK characters
    assert m.lines() == ["I prefer dark mode", "我喜欢深色模式"]
    assert m.words() == 4 + 7
    assert m.path.read_text(encoding="utf-8") == "I prefer dark mode\n我喜欢深色模式\n"


def test_count_words():
    assert count_words("") == 0
    assert count_words("hello world") == 2
    assert count_words("你好，世界") == 4  # punctuation is not a word
    assert count_words("深色 mode") == 3
    assert count_words("dark-mode, 24/7") == 4
    assert count_words("!!!") == 0


def test_missing_file_reads_as_empty(tmp_path):
    m = mem(tmp_path)
    assert m.lines() == [] and m.words() == 0 and m.for_prompt() == ""
    assert m.clear() == 0 and m.forget("nothing") is False
    assert not m.path.exists()  # reading and no-op writes create nothing


def test_facts_survive_a_new_instance(tmp_path):
    mem(tmp_path).add("remember this")
    assert Memory(tmp_path).lines() == ["remember this"]


def test_budget_evicts_oldest_first_and_spares_pinned(tmp_path):
    m = mem(tmp_path, max_words=5)
    m.add("one two")
    m.add("three four")
    m.path.write_text(m.path.read_text(encoding="utf-8").replace("one two", "! one two"), encoding="utf-8")
    result = m.add("five six")
    assert result.evicted == ["three four"]  # the oldest unpinned line, not the oldest line
    assert m.lines() == ["one two", "five six"]
    assert m.snapshot()["pinned"] == ["one two"]
    assert m.words() == 4 <= m.budget()


def test_budget_full_of_pins_raises_and_leaves_the_file_alone(tmp_path):
    m = mem(tmp_path, max_words=2)
    m.add("one two")
    m.path.write_text("! one two\n", encoding="utf-8")
    with pytest.raises(ValueError):
        m.add("three four")
    assert m.lines() == ["one two"]
    assert m.path.read_text(encoding="utf-8") == "! one two\n"


def test_a_fact_longer_than_the_budget_is_refused(tmp_path):
    m = mem(tmp_path, max_words=1)
    with pytest.raises(ValueError):
        m.add("one two three")
    assert m.lines() == []


def test_pin_marker_is_not_part_of_the_fact(tmp_path):
    m = mem(tmp_path)
    m.add("fact")
    m.path.write_text("! fact\n", encoding="utf-8")
    assert m.lines() == ["fact"] and m.words() == 1
    assert m.for_prompt() == "fact"


def test_dedupe_moves_the_existing_line_to_the_end(tmp_path):
    m = mem(tmp_path)
    m.add("likes tea")
    m.add("lives in Lyon")
    result = m.add("likes tea")
    assert result.deduped and result.evicted == []
    assert m.lines() == ["lives in Lyon", "likes tea"]
    assert m.words() == 5


def test_dedupe_keeps_the_pin(tmp_path):
    m = mem(tmp_path)
    m.add("keep me")
    m.path.write_text("! keep me\n", encoding="utf-8")
    m.add("other")
    assert m.add("keep me").deduped
    assert m.lines() == ["other", "keep me"]
    assert m.snapshot()["pinned"] == ["keep me"]


def test_add_rejects_empty_long_multiline_and_leading_pin(tmp_path):
    m = mem(tmp_path)
    for bad in ("", "   ", "two\nlines", "one\x0btwo", "x" * (MAX_CHARS + 1), "! pinned by hand"):
        with pytest.raises(ValueError):
            m.add(bad)
    assert m.lines() == [] and not m.path.exists()
    m.add("x" * MAX_CHARS)  # the limit itself is fine
    assert m.lines() == ["x" * MAX_CHARS]


def test_forget_is_case_insensitive_and_reports_absent(tmp_path):
    m = mem(tmp_path)
    m.add("Likes Tea")
    m.add("lives in Lyon")
    assert m.forget("  lIkEs TeA  ") is True
    assert m.lines() == ["lives in Lyon"]
    assert m.forget("likes tea") is False


def test_apply_update_applies_plus_minus_and_skips_context_and_comments(tmp_path):
    m = mem(tmp_path)
    m.add("likes tea")
    m.add("lives in Lyon")
    result = m.apply_update(
        "# plan for this turn\n"
        "  likes tea\n"
        "+ prefers dark mode\n"
        "- LIKES TEA\n"
        "? not an operation\n"
        "\n"
    )
    assert (result.added, result.removed, result.evicted) == (1, 1, 0)
    assert result.malformed == ["? not an operation"]
    assert m.lines() == ["lives in Lyon", "prefers dark mode"]


def test_apply_update_reports_evictions(tmp_path):
    m = mem(tmp_path, max_words=6)
    for fact in ("one two", "three four", "five six"):
        m.add(fact)
    result = m.apply_update("+ seven eight\n")
    assert (result.added, result.removed, result.evicted) == (1, 0, 1)
    assert result.evicted_lines == ["one two"]
    assert m.lines() == ["three four", "five six", "seven eight"]


def test_apply_update_collects_bad_lines_without_applying_them(tmp_path):
    m = mem(tmp_path)
    result = m.apply_update("+ ok\n+ \n+x\n- \n+ " + "y" * (MAX_CHARS + 1) + "\n+ ! via the pin marker\n- absent\n")
    assert (result.added, result.removed, result.evicted) == (1, 0, 0)
    assert result.malformed == ["+ ", "+x", "- ", "+ " + "y" * (MAX_CHARS + 1), "+ ! via the pin marker"]
    assert m.lines() == ["ok"]


def test_apply_update_leaves_the_file_alone_when_nothing_applies(tmp_path):
    m = mem(tmp_path)
    m.add("one")
    before = m.path.stat().st_mtime_ns, m.path.read_bytes()
    assert m.apply_update("# only a comment\n  one\n- nothing here\n").malformed == []
    assert (m.path.stat().st_mtime_ns, m.path.read_bytes()) == before


def test_clear_removes_every_line_and_reports_the_count(tmp_path):
    m = mem(tmp_path)
    m.add("one")
    m.path.write_text("! one\ntwo\n", encoding="utf-8")
    assert m.clear() == 2
    assert m.lines() == [] and m.words() == 0
    assert m.clear() == 0


def test_for_prompt_returns_the_most_recent_facts(tmp_path):
    m = mem(tmp_path)
    assert m.for_prompt() == ""
    for fact in ("a", "b", "c", "d"):
        m.add(fact)
    assert m.for_prompt() == "a | b | c | d"
    assert m.for_prompt(2) == "c | d"
    assert m.for_prompt(0) == "" and m.for_prompt(-1) == ""


def test_snapshot_shows_the_store(tmp_path):
    m = mem(tmp_path, max_words=50)
    m.add("one two")
    snap = m.snapshot()
    assert snap["lines"] == ["one two"] and snap["pinned"] == []
    assert snap["words"] == 2 and snap["max_words"] == 50
    assert snap["path"] == str(m.path) and snap["account"] == "default"


def test_corrupt_file_reads_as_empty_and_is_replaced_on_write(tmp_path):
    m = mem(tmp_path)
    m.path.parent.mkdir(parents=True)
    m.path.write_bytes(b"\xff\xfe\x00bad utf-8")
    assert m.lines() == [] and m.words() == 0 and m.for_prompt() == ""
    m.add("fresh start")
    assert m.lines() == ["fresh start"]
    assert m.path.read_text(encoding="utf-8") == "fresh start\n"


def test_account_key_is_sanitized_to_a_safe_file_name(tmp_path):
    assert Memory(tmp_path, account="").path.name == "default.md"
    assert Memory(tmp_path, account="   ").path.name == "default.md"
    assert Memory(tmp_path, account="a/b c").path.name == "a_b_c.md"
    m = Memory(tmp_path, account="../Evil Work/栈")
    assert m.path.parent == tmp_path / "memory"  # the key cannot leave the folder
    assert m.path.name == "___Evil_Work__.md"
    assert all(c.isascii() and (c.isalnum() or c in "_-") for c in m.path.stem)


def test_writes_are_atomic_and_leave_no_temp_files(tmp_path):
    m = mem(tmp_path)
    m.add("one")
    m.apply_update("+ two\n- one\n")
    m.clear()
    m.add("three")
    assert [p.name for p in m.path.parent.iterdir()] == ["default.md"]
    assert m.path.stat().st_mode & 0o777 == 0o600


def test_a_failed_replace_removes_its_temp_file(tmp_path, monkeypatch):
    m = mem(tmp_path)
    m.add("one")
    before = m.path.read_bytes()

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("skywan.memory.os.replace", boom)
    with pytest.raises(OSError):
        m.add("two")
    assert [p.name for p in m.path.parent.iterdir()] == ["default.md"]
    assert m.path.read_bytes() == before


def test_rejects_a_negative_budget(tmp_path):
    with pytest.raises(ValueError):
        Memory(tmp_path, max_words=-1)
