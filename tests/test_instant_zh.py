"""中文即时指令：不经模型，直接变成命令行（instant._match_zh）。"""
import pytest

from skywan.instant import Intent, match, plan


@pytest.mark.parametrize(
    "text, intent",
    [
        ("打开 Downloads 文件夹", Intent("open", text="Downloads")),
        ("打开Downloads", Intent("open", text="Downloads")),
        ("请帮我打开 Safari", Intent("open", text="Safari")),
        ("开一下 微信", Intent("open", text="微信")),
        ("启动 Slack 应用", Intent("open", text="Slack")),
        ("skywan，打开 系统设置", Intent("open", text="系统设置")),
        ("向下滚动", Intent("scroll", dy=360)),
        ("往下翻 3 行", Intent("scroll", dy=360)),
        ("往上滚 一点", Intent("scroll", dy=-120)),
        ("向下滚动 多一点", Intent("scroll", dy=360)),
        ("下一个标签页", Intent("press", keys=("control", "tab"))),
        ("切换到上一个标签", Intent("press", keys=("control", "shift", "tab"))),
        ("放大", Intent("press", keys=("cmd", "="))),
        ("缩小", Intent("press", keys=("cmd", "-"))),
        ("按一下 cmd+t", Intent("press", keys=("cmd", "t"))),
        ("按 cmd＋shift＋3", Intent("press", keys=("cmd", "shift", "3"))),
        ("按回车", Intent("press", keys=("return",))),
        ("按 esc", Intent("press", keys=("escape",))),
        ("点击", Intent("click")),
        ("双击", Intent("click", count=2)),
        ("右键", Intent("click", button="right")),
        ("输入 你好", Intent("type", text="你好")),
        ("打字 \"see you at 5\"", Intent("type", text="see you at 5")),
    ],
)
def test_chinese_instant_commands(text, intent):
    assert match(text) == intent


@pytest.mark.parametrize(
    "text",
    [
        "打开设置并开启深色模式",  # 并：是任务
        "打开 Downloads 然后删除里面的文件",
        "打开它",
        "输入一段话告诉 Anna 我晚点到",  # 是任务
        "打开 https://example.com/search?q=skydive 然后截图",
        "往下翻 500 行",  # 超过上限 -> 模型
    ],
)
def test_chinese_tasks_go_to_the_model(text):
    assert match(text) is None


def test_chinese_repeat_only_within_15_s_of_a_scroll():
    now = 100.0
    assert match("再来一次", last_scroll=(95.0, 0, 360), now=now) == Intent("repeat", dx=0, dy=360, scale=1.0)
    assert match("多一点", last_scroll=(95.0, 0, 360), now=now) == Intent("repeat", dx=0, dy=360, scale=0.5)
    assert match("再来一次", last_scroll=(80.0, 0, 360), now=now) is None
    assert match("再来一次") is None


def test_chinese_open_plans_to_a_gated_open_line():
    assert plan(Intent("open", text="Downloads"), 1280, 800) == ['open "Downloads"']
    assert plan(match("往下翻 2 行"), 1280, 800, pointer=(300, 200)) == ["scroll 300 200 0 240"]


def test_english_grammar_still_works_alongside():
    assert match("open the Downloads folder") == Intent("open", text="Downloads")
    assert match("scroll down a bit") == Intent("scroll", dy=120)


def test_open_strips_common_app_suffixes():
    assert match("打开 Safari 浏览器") == Intent("open", text="Safari")
    assert match("打开 音乐 播放器") == Intent("open", text="音乐")
