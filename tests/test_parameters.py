"""不依赖本地完整快照或 HTML 的离线样例。"""

import pytest

from scripts import parameters

HELP = r"""# 固定样例
<!-- HELP_START -->
| Argument | Explanation |
| -------- | ----------- |
| `-fit, --fit [on\|off]` | fit memory (default: 'on')<br/>(env: LLAMA_ARG_FIT) |
<!-- HELP_END -->
"""
GUIDE = r"""<div class="param param-new" data-keys="-fit --fit">
<div class="param-head">
<div class="param-flags"><span class="flag">-fit</span><span class="flag flag-new">--fit [on\|off]</span></div>
<div class="param-meta"><span class="badge badge-default">默认: off</span><span class="badge badge-env">OLD</span></div>
</div>
<div class="param-desc">中文解释和 <code>on</code> 示例。</div>
<div class="param-vals"><span class="val">on\</span><span class="val">off</span><span class="val">on</span></div>
</div>"""
HISTORY = '<div class="param param-deprecated" data-keys="--old"><s>--old</s></div>'


def test_按别名检索可回溯来源和中文卡片():
    rows = parameters.parse_help(HELP)
    result = parameters.lookup(rows, "fit", GUIDE)
    assert result["line"] == 5
    assert result["argument"] == "-fit, --fit [on|off]"
    assert result["choices"] == ("on", "off")
    assert result["env"] == "LLAMA_ARG_FIT"
    assert result["default"] == "on"
    assert result["guide"] == [{"line": 1, "description": "中文解释和 on 示例。"}]
    assert parameters.lookup(rows, "-fit", None)["flags"] == ("-fit", "--fit")
    with pytest.raises(ValueError, match="没有该选项"):
        parameters.lookup(rows, "f", GUIDE)


def test_区分枚举与占位符并保留模型默认条件():
    text = HELP.replace("<!-- HELP_END -->", """| `--mode MODE` | load<br/>- a: a<br/>- b: b |
| `--cache TYPE` | allowed values: f16, q8_0<br/>(default: f16) |
| `--act-type TYPE` | allowed values: f32, bf16<br/>(default: f32) |
| `--device <dev1,dev2,..>` | available devices |
| `--ram N` | limit (default: 8192, 0 for decision models) |
<!-- HELP_END -->""")
    rows = parameters.by_flag(parameters.parse_help(text))
    assert rows["--mode"].choices == ("a", "b")
    assert rows["--cache"].choices == ("f16", "q8_0")
    assert parameters._default_label(rows["--act-type"].default) == "f32"
    assert not rows["--device"].choices
    assert rows["--ram"].default == "8192, 0 for decision models"


def test_版本差异忽略行号变化并按参数合并字段():
    before = parameters.parse_help(HELP)
    shifted = parameters.parse_help("\n" + HELP)
    assert parameters.diff(before, shifted) == {"added": [], "removed": [], "changed": []}
    changed = HELP.replace("-fit, ", "-f, ").replace("off]", "off|auto]").replace("'on'", "'auto'")
    result = parameters.diff(before, parameters.parse_help(changed))
    assert result["added"] == ["-f"]
    assert result["removed"] == ["-fit"]
    assert len(result["changed"]) == 1
    assert {"flags", "choices", "default"} <= result["changed"][0]["fields"].keys()


def test_同步只更新可识别字段并保留旧卡与换行(tmp_path):
    rows = parameters.parse_help(HELP)
    path = tmp_path / "guide.html"
    original = (GUIDE + HISTORY).replace("\n", "\r\n").encode()
    path.write_bytes(original)
    assert parameters.sync(rows, path, write=False)["pending"] == ["-fit --fit"]
    assert path.read_bytes() == original
    assert parameters.sync(rows, path, write=True)["changed"] == ["-fit --fit"]
    new = path.read_bytes().decode()
    assert new.count("\r\n") == original.count(b"\r\n")
    assert new.endswith(HISTORY)
    assert 'class="flag flag-new">--fit [on|off]' in new
    assert '默认: on' in new and 'LLAMA_ARG_FIT' in new
    assert '中文解释和 <code>on</code> 示例。' in new
    assert new.count('class="val"') == 2
    assert '<span class="val">on</span><span class="val">off</span>' in new
    assert not parameters.sync(rows, path, write=True)["changed"]


@pytest.mark.parametrize("text", [
    HELP.replace("HELP_END", "HELP_START"), HELP.replace("-fit, ", "--fit, "),
    HELP.replace("| `-fit", "破损表格"), HELP.replace("on\\|off", "on\\|on"),
])
def test_来源异常时给出错误(text):
    with pytest.raises(ValueError):
        parameters.parse_help(text)


@pytest.mark.parametrize("broken", [
    GUIDE.replace('data-keys="-fit --fit"', 'data-keys="--fit"'),
    GUIDE.replace('class="val"', 'class="custom"'),
    GUIDE.replace('class="param-desc"', 'class="unknown"'),
])
def test_拒绝无法识别的卡片结构(broken):
    with pytest.raises(ValueError):
        parameters.render(parameters.parse_help(HELP), broken)


def test_后续卡片含人工注解时不写入前面的改动(tmp_path):
    path = tmp_path / "guide.html"
    annotated = GUIDE.replace("默认: off", "默认: off（人工注解）")
    path.write_text(GUIDE + annotated, encoding="utf-8")
    original = path.read_bytes()
    with pytest.raises(ValueError, match="人工说明"):
        parameters.sync(parameters.parse_help(HELP), path, write=True)
    assert path.read_bytes() == original


def test_上游枚举格式变化不能被误报为无需同步():
    rows = parameters.parse_help(HELP.replace(r"[on\|off]", "MODE"))
    with pytest.raises(ValueError, match="无法从来源识别枚举"):
        parameters.render(rows, GUIDE)


def test_写入失败保留原手册并清理临时文件(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("模拟占用")

    path = tmp_path / "guide.html"
    path.write_bytes(GUIDE.encode())
    monkeypatch.setattr(parameters.os, "replace", fail)
    with pytest.raises(OSError, match="模拟占用"):
        parameters.sync(parameters.parse_help(HELP), path, write=True)
    assert path.read_bytes() == GUIDE.encode()
    assert list(tmp_path.iterdir()) == [path]


def test_接入标记按别名同步并随命令变化(monkeypatch):
    rows = parameters.parse_help(HELP)
    monkeypatch.setattr(parameters, "launcher_flags", lambda: {"-fit"})
    guide, _ = parameters.render(rows, GUIDE)
    assert ">已接入</span>" in guide and "flag-new" in guide
    monkeypatch.setattr(parameters, "launcher_flags", lambda: set())
    updated, pending = parameters.render(rows, guide)
    assert pending == ["-fit --fit"]
    assert "已接入" not in updated and updated.count("未接入") == 1
    assert parameters.render(rows, updated) == (updated, [])
