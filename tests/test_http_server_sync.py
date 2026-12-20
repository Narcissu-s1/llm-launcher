"""依据用户提供的 HTTP Server 快照检查参数覆盖与实际命令。"""

import ast
import html as html_module
import inspect
import re
import textwrap
from html.parser import HTMLParser

import pytest


from scripts.parameters import GUIDE, SOURCE, cards, parse_help, render


@pytest.fixture
def guide_html():
    if not GUIDE.exists():
        pytest.skip("本地 HTML 参数指南未随仓库提供")
    return GUIDE.read_text(encoding="utf-8")


@pytest.fixture
def guide_cards(guide_html):
    return [(start[1], start[2], body) for start, body in cards(guide_html)]


@pytest.fixture
def parameters():
    if not SOURCE.exists():
        pytest.skip("本地 HTTP Server 参考快照未随仓库提供")
    return parse_help(SOURCE.read_text(encoding="utf-8"))


@pytest.fixture
def source_rows(parameters):
    return [(set(row.flags), row.description) for row in parameters]


def test_完整指南结构化字段与来源一致(parameters, guide_html):
    _, pending = render(parameters, guide_html)
    assert not pending, pending


def test_启动器已支持的枚举与来源一致(parameters):
    from ui.parameter_options import CACHE_TYPES, LOAD_MODES, POOLING_MODES

    choices = {flag: set(row.choices) for row in parameters for flag in row.flags}
    assert choices["--load-mode"] == set(LOAD_MODES)
    assert choices["--cache-type-k"] == choices["--cache-type-v"] == set(CACHE_TYPES)
    # 启动器的 auto 表示不传 --pooling，交给模型决定。
    assert choices["--pooling"] == set(POOLING_MODES) - {"auto"}


def test_每个分类在参数前都有一条介绍(guide_html):
    sections = guide_html.split('<div class="cat-body">')[1:]
    assert sections
    for section in sections:
        intro = section.split("data-keys=", 1)[0]
        tips = re.findall(r'<div class="tip [^"]+">(.*?)</div>', intro, re.S)
        assert len(tips) == 1 and tips[0].strip(), intro


def test_每张卡都在可折叠的分组中(guide_html, guide_cards):
    class Sections(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.keys = []

        def handle_starttag(self, tag, attrs):
            if tag != "div":
                return
            classes = dict(attrs).get("class", "").split()
            if "param" in classes:
                assert self.stack[-1] == ["cat-body"], dict(attrs)
                self.keys.append(dict(attrs)["data-keys"])
            self.stack.append(classes)

        def handle_endtag(self, tag):
            if tag == "div":
                self.stack.pop()

    parser = Sections()
    parser.feed(guide_html)
    parser.close()
    assert not parser.stack
    assert parser.keys == [key for _, key, _ in guide_cards]


def test_当前生成命令仅使用来源有效参数(source_rows):
    from core.process_manager import ProcessSupervisor

    valid = set().union(*(flags for flags, desc in source_rows
                          if "deprecated" not in desc.lower() and "argument has been removed" not in desc))
    tree = ast.parse(textwrap.dedent(inspect.getsource(ProcessSupervisor._build_command)))
    emitted = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
               and isinstance(node.value, str) and re.fullmatch(r"--?[A-Za-z][\w-]*", node.value)}
    valid -= {"--webui-config", "--webui-config-file"}
    assert emitted <= valid, sorted(emitted - valid)


def test_HTML指南覆盖来源全部别名(source_rows, guide_cards):
    keys = set(" ".join(keys for _, keys, _ in guide_cards).split())
    expected = set().union(*(flags for flags, _ in source_rows))
    assert expected <= keys, sorted(expected - keys)


def test_HTML别名可见且包含来源环境变量(source_rows, guide_cards):
    for flags, desc in source_rows:
        bodies = [body for _, keys, body in guide_cards if flags.intersection(keys.split())]
        body = " ".join(bodies)
        visible = " ".join(html_module.unescape(re.sub(r"<[^>]+>", "", text))
                           for text in re.findall(r'<span class="flag(?: [^"]*)?">([\s\S]*?)</span>', body))
        for flag in flags:
            assert flag in visible, flag
        for env in re.findall(r"\(env: ([A-Z_0-9]+)\)", desc):
            assert env in body, (flags, env)


def test_HTML新增标记准确且弃用项保留删除线(guide_cards):
    for alias in ("--webui-config", "--webui-config-file"):
        body = next(body for _, keys, body in guide_cards if alias in keys.split())
        assert f"<s>{alias}</s>" in body
    assert any("--ui-agent" == keys and "已弃用" in body for _, keys, body in guide_cards)
    for classes, keys, body in guide_cards:
        marked = {html_module.unescape(flag).split()[0] for flag in
                  re.findall(r'<span class="flag flag-new">(.*?)</span>', body)}
        assert marked <= set(keys.split())
        assert bool(marked) == ("param-new" in classes) == ("badge-new" in body), keys
    deprecated = [(keys, body) for classes, keys, body in guide_cards if "param-deprecated" in classes]
    assert len(deprecated) >= 10
    for keys, body in deprecated:
        assert "<s>" in body, keys
        if {"--mlock", "--mmap", "--direct-io"}.intersection(keys.split()):
            assert "来源未列出，支持状态待核实" in body
            assert "已移除（本地来源不再列出）" not in body
