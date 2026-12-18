"""校验手册中可由程序定义直接确认的字段，保留手写示例和解释。"""

from pathlib import Path
import re
from urllib.parse import unquote

import pytest

from core._version import __version__
from core.config import DEFAULT_CONFIG
from scripts.readme import render
from ui.parameter_options import CACHE_TYPES, LOAD_MODES


ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_当前版本与依赖徽章():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"^## v([\d.]+) 更新亮点", README, re.M)[1] == __version__
    python = re.search(r'requires-python = ">=([\d.]+)"', project)[1]
    pyside = re.search(r'"PySide6>=([\d.]+)"', project)[1]
    assert f"/badge/Python-{python}%2B-" in README
    assert f"/badge/PySide6-{pyside.removesuffix('.0')}%2B-" in README


def test_生成仅修复表格与徽章且拒绝歧义():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    old = README.replace("| 端口 | 8080 |", "| 端口 | 9000 |").replace("/badge/Python-3.10", "/badge/Python-3.9")
    assert render(old, project) == README
    with pytest.raises(ValueError, match="人工核对"):
        render(old + "\n| 端口 | 1 | 重复行 |", project)


def test_启动器参数表与默认配置一致():
    fields = {
        "端口": "port",
        "上下文长度": "context_size",
        "GPU 层数": "n_gpu_layers",
        "模型加载模式": "load_mode",
        "并发数": "parallel",
        "监听地址": "host",
    }
    defaults = DEFAULT_CONFIG["server"]
    table = README.split("### 基础参数", 1)[1].split("### 高级参数", 1)[0]
    for label, key in fields.items():
        assert f"| {label} | {defaults[key]} |" in table
    assert "、".join(LOAD_MODES) in table
    assert f"{len(CACHE_TYPES)} 种 K/V 缓存类型" in README
    assert f"读写超时默认 {defaults['timeout']} 秒" in README
    assert f"温度 {defaults['temp']}、Top-P {defaults['top_p']}、重复惩罚 {defaults['repeat_penalty']}" in README


def test_本地截图和相对链接可访问():
    links = re.findall(r'(?:<img src="|\]\()([^")]+)', README)
    for link in links:
        if not link.startswith(("https://", "http://", "#")):
            assert (ROOT / unquote(link.split("#")[0])).is_file(), link
