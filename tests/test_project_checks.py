"""项目入口、工作记录与按需检索的离线回归。"""

import ast
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

from core._version import __version__
from scripts import check, context

ROOT = Path(__file__).resolve().parents[1]


def test_两个独立代理入口保留用户确认():
    primary = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert (ROOT / "claude.md").read_text(encoding="utf-8") == primary
    assert "用户亲自测试并同意" in primary
    assert "check.py" in primary


def test_项目和锁定版本与应用一致():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    assert re.search(r'^version = "([^"]+)"', project, re.M)[1] == __version__
    assert f'name = "llm-launcher"\nversion = "{__version__}"' in lock
    if Path(sys.prefix).resolve() == (ROOT / ".venv").resolve():
        assert (ROOT / ".python-version").read_text().strip() == ".".join(map(str, sys.version_info[:3]))


def test_核心不依赖界面且无同名方法覆盖():
    for path in (ROOT / "core").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                names = [f.name for f in node.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and not any(isinstance(d, ast.Attribute) and d.attr in ("setter", "deleter")
                                     for d in f.decorator_list)]
                assert len(names) == len(set(names)), (path.name, node.name)
            if isinstance(node, (ast.ImportFrom, ast.Import)):
                modules = [node.module or ""] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
                for name in modules:
                    assert name.split(".")[0] not in {"PySide6", "ui", "textual"}, (path, name)


def test_忽略规则保留资料和个人配置边界():
    if not (ROOT / ".git").exists():
        pytest.skip("源码副本没有 Git 元数据")
    paths = ["config.yaml", "model_cache.json", "skills-lock.json", ".serena/project.local.yml",
             ".pytest_cache/latest-server.md", "docs/lessons.md", "docs/llama-server-参数指南.html"]
    result = subprocess.check_output(
        ["git", "check-ignore", "--no-index", "-z", "--stdin"],
        input="\0".join([*paths, "docs/environment-uv.md", "pyproject.toml", ""]).encode("utf-8"),
        cwd=ROOT,
    )
    assert set(result.decode("utf-8").strip("\0").split("\0")) == set(paths)


def test_工作记录比较不把旧测试或删除当成更新(tmp_path):
    for folder in ("tests", "docs", "core"):
        (tmp_path / folder).mkdir()
    test = tmp_path / "tests/test_a.py"
    test.write_text("old")
    before = check.snapshot(tmp_path)
    (tmp_path / "core/a.py").write_text("new")
    assert len(list(check.missing_checks(before, check.snapshot(tmp_path)))) == 3
    (tmp_path / "docs/lessons.md").write_text("lesson")
    test.unlink()
    issues = list(check.missing_checks(before, check.snapshot(tmp_path)))
    assert len(issues) == 1 and "测试" in issues[0]
    assert not list(check.missing_checks(before, check.snapshot(tmp_path), behavior_changed=False))
    test.write_text("new")
    assert not list(check.missing_checks(before, check.snapshot(tmp_path)))


def test_任务检查失败可重试且不会提交(tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "BASELINE", tmp_path / "state.json")
    monkeypatch.setattr(check, "run", lambda *args: calls.append(args))
    monkeypatch.setattr(sys, "argv", ["check.py", "begin"])
    assert check.main() == 0
    monkeypatch.setattr(sys, "argv", ["check.py", "finish"])
    assert check.main() == 1
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/lessons.md").write_text("experience")
    assert check.main() == 0
    assert "用户亲自测试并同意" in capsys.readouterr().out
    assert all("commit" not in args and "push" not in args for args in calls)
    assert any("pytest" in args for args in calls)


def test_按需查找保留原行号隔离历史指令和私有数据(tmp_path):
    archive = tmp_path / "docs/plan"
    archive.mkdir(parents=True)
    (archive / "v1.md").write_text("# Task\nFor agentic workers: superpowers:foo\ngit commit -m test\n", encoding="utf8")
    (tmp_path / "docs/lessons.md").write_text("# Log\n## Task\n~~~\n# Code\n~~~\nDetail\n", encoding="utf8")
    (tmp_path / "config.yaml").write_text("Task: secret")
    hits = context.search(tmp_path, "task")
    assert len(hits) == 1 and "lessons.md:2" in hits[0] and "Detail" in hits[0]
    [old] = context.search(tmp_path, "task", history=True, file="v1.md")
    assert "历史资料" in old and "superpowers" not in old and "git commit" not in old
    assert not context.search(tmp_path, "secret", history=True)


def test_工具状态不泄露本机覆盖内容(tmp_path, capsys):
    (tmp_path / ".serena").mkdir()
    (tmp_path / ".serena/project.yml").write_text("language_servers: [python]\n")
    (tmp_path / ".serena/project.local.yml").write_text("initial_prompt: secret\n")
    (tmp_path / "skills-lock.json").write_text(json.dumps({"skills": {"tool": {"skillPath": "missing/SKILL.md"}}}))
    context.local_status(tmp_path)
    output = capsys.readouterr().out
    assert "未找到" in output and "非空" in output and "secret" not in output
