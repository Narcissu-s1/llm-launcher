import json

import pytest

from scripts import parameters, upstream


def snapshot(*rows):
    return ("<!-- HELP_START -->\n" + "\n".join(rows) + "\n<!-- HELP_END -->").encode()


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(upstream, "WORK", tmp_path / "work")
    monkeypatch.setattr(parameters, "SOURCE", tmp_path / "old.md")
    monkeypatch.setattr(parameters, "GUIDE", tmp_path / "guide.html")
    flags = set()
    monkeypatch.setattr(parameters, "launcher_flags", lambda: flags)
    parameters.SOURCE.write_bytes(snapshot("| `--old` | demo |"))
    parameters.GUIDE.write_text(
        '<div class="cat" id="cat-demo"><div class="cat-body">'
        '<div class="param param-new" data-keys="--old"><div class="param-head">'
        '<div class="param-flags"><span class="flag flag-new">--old</span></div>'
        '<span class="badge badge-new">新增</span></div>'
        '<div class="param-desc">原说明</div></div></div></div>', encoding="utf-8")
    return flags


def test_预览和选参校验保护正式文件(local):
    data = snapshot("| `--old` | deprecated and ignored |",
                    "| `-c, --cache PATH` | disk (default: disabled)<br/>(env: ARG_CACHE) |")
    folder = upstream.prepare(data)
    original = parameters.GUIDE.read_bytes()
    with pytest.raises(ValueError, match="分类"):
        upstream.stage(folder)
    (folder / "cards.json").write_text(json.dumps({
        "-c": {"category": "cat-demo", "description": "缓存 <目录>"}
    }), encoding="utf-8")
    panel = folder / "panel.md"
    panel.write_text(panel.read_text("utf-8").replace("[ ]", "[x]"), encoding="utf-8")
    assert upstream.prepare(data) == folder
    with pytest.raises(ValueError, match="选"):
        upstream.stage(folder, True)
    assert parameters.GUIDE.read_bytes() == original
    local.add("--cache")
    upstream.stage(folder, True)
    guide = parameters.GUIDE.read_text("utf-8")
    assert "<s>--old</s>" in guide and "原说明" in guide
    assert "缓存 &lt;目录&gt;" in guide and "ARG_CACHE" in guide
    assert guide.count("flag-new") == 2 and guide.count("已接入") == 1
    assert parameters.SOURCE.read_bytes() == data


def test_仅增加别名不重复建卡(local):
    folder = upstream.prepare(snapshot("| `-o, --old` | demo |"))
    upstream.stage(folder)
    preview = (folder / "preview.html").read_text("utf-8")
    assert preview.count("data-keys=") == 1
    assert 'class="flag flag-new">-o</span>' in preview
    assert 'class="flag">--old</span>' in preview


def test_缺项保留且拒绝覆盖并发修改(local):
    folder = upstream.prepare(snapshot("| `--new` | new |"))
    (folder / "cards.json").write_text(json.dumps({
        "--new": {"category": "cat-demo", "description": "新功能"}
    }), encoding="utf-8")
    upstream.stage(folder)
    assert "支持状态待核实" in (folder / "preview.html").read_text("utf-8")
    parameters.GUIDE.write_text("其他修改", encoding="utf-8")
    with pytest.raises(ValueError, match="正式指南"):
        upstream.stage(folder, True)
