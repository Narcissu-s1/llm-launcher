"""验证隔离环境、批处理入口和独立构建。"""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import types

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_运行依赖从项目虚拟环境加载():
    venv = (PROJECT_ROOT / ".venv").resolve()
    if Path(sys.prefix).resolve() != venv:
        pytest.skip("未通过项目 .venv 运行")
    assert Path(sys.base_prefix).resolve() != venv
    for path in map(Path, sys.path):
        if path.name.lower() in {"site-packages", "dist-packages"}:
            assert path.resolve().is_relative_to(venv), path
    for module in ("psutil", "yaml", "requests", "huggingface_hub", "PySide6"):
        spec = importlib.util.find_spec(module)
        assert spec and spec.origin and Path(spec.origin).resolve().is_relative_to(venv), module


@pytest.mark.skipif(os.name != "nt", reason="Windows 批处理入口")
@pytest.mark.parametrize("script, uv_exit, expected", [
    ("start.cmd", 0, "run --locked main.py"),
    ("start.cmd", 23, "run --locked main.py"),
    ("start.cmd", None, "uv is not installed"),
    ("C编译.bat", 0, "run --locked --group build python scripts/build.py"),
])
def test_入口使用锁定环境且失败不回退全局解释器(tmp_path, script, uv_exit, expected):
    # 入口会切换到自身目录。用真正会返回父脚本的 exe 运行名为 run 的桩，
    # 直接调用 uv.cmd 会提前结束父脚本，漏掉退出码的传递。
    shutil.copyfile(PROJECT_ROOT / script, tmp_path / script)
    path = [str(tmp_path), str(Path(os.environ["SystemRoot"]) / "System32")]
    if uv_exit is not None:
        path.append(sys.base_prefix)
        shutil.copyfile(sys._base_executable, tmp_path / "uv.exe")
        (tmp_path / "run").write_text(
            f"import sys\nprint(' '.join(sys.argv))\nsys.exit({uv_exit})\n", encoding="ascii",
        )
    (tmp_path / "python.cmd").write_text("@echo PYTHON_FALLBACK\n", encoding="ascii")
    result = subprocess.run(
        [os.environ["COMSPEC"], "/d", "/c", str(tmp_path / script)],
        cwd=tmp_path, env={**os.environ, "PATH": os.pathsep.join(path),
                           "PYTHONHOME": sys.base_prefix, "USERPROFILE": str(tmp_path)},
        input="\n", capture_output=True, text=True, errors="replace", timeout=10,
    )
    assert result.returncode == (1 if uv_exit is None else uv_exit), result.stderr
    if uv_exit is None:
        assert expected in result.stdout
    else:
        assert expected in result.stdout.splitlines()
    assert "PYTHON_FALLBACK" not in result.stdout


@pytest.fixture
def build_module(tmp_path, monkeypatch):
    # 构建依赖是可选的，单独加载脚本，避免缓存引用测试桩的 scripts.build。
    zig_module = types.ModuleType("ziglang")
    zig_module.__file__ = str(tmp_path / "ziglang" / "__init__.py")
    monkeypatch.setitem(sys.modules, "ziglang", zig_module)
    spec = importlib.util.spec_from_file_location("build", PROJECT_ROOT / "scripts/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_构建使用当前解释器和项目内zig并传递退出码(build_module, monkeypatch, tmp_path):
    output_dir = tmp_path / "release-dist"
    captured = {}

    def fake_call(command, *, cwd, env):
        captured["command"] = command
        captured["cwd"] = cwd
        captured["env"] = env
        for key in ("ZIG_LOCAL_CACHE_DIR", "ZIG_GLOBAL_CACHE_DIR"):
            cache = Path(env[key])
            assert cache.parent.is_dir() and cache.parent.parent == output_dir
        return 17

    monkeypatch.setattr(build_module.subprocess, "call", fake_call)
    monkeypatch.setattr(
        sys,
        "argv",
        ["scripts/build.py", "--output-dir", str(output_dir)],
    )
    monkeypatch.setenv("PATH", "base-path")
    monkeypatch.delenv("NUITKA_CACHE_DIR", raising=False)

    assert build_module.main() == 17
    command = captured["command"]
    assert command[:3] == [sys.executable, "-m", "nuitka"]
    assert command[-1] == "main.py"
    assert {
        "--zig", "--standalone", "--enable-plugin=pyside6", "--include-data-dir=assets=assets",
        "--include-data-files=LICENSE=LICENSE",
        "--include-data-files=core/autotune/vendor/LICENSE=core/autotune/vendor/LICENSE",
        "--include-data-files=core/autotune/vendor/README.md=core/autotune/vendor/README.md",
        f"--output-dir={output_dir}", "--output-filename=llm-launcher.exe",
    } <= set(command)
    assert captured["cwd"] == PROJECT_ROOT
    assert captured["env"]["PATH"].split(os.pathsep) == [
        str(tmp_path / "ziglang"),
        "base-path",
    ]
    assert captured["env"]["NUITKA_CACHE_DIR"] == str(
        PROJECT_ROOT / "dist" / "nuitka-cache"
    )
    assert not Path(captured["env"]["ZIG_LOCAL_CACHE_DIR"]).parent.exists()


def test_构建拒绝包含旧常量的程序(tmp_path, build_module):
    constants = tmp_path / "main.build" / "blobs" / "__constant.bin"
    exe = tmp_path / "main.dist" / "llm-launcher.exe"
    constants.parent.mkdir(parents=True)
    exe.parent.mkdir()
    constants.write_bytes(b"new-data")
    exe.write_bytes(b"header-old-data-end")
    with pytest.raises(RuntimeError, match="常量数据"):
        build_module.verify_constants(tmp_path)
    exe.write_bytes(b"header-new-data-end")
    build_module.verify_constants(tmp_path)
