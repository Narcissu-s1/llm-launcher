"""校验手册中可由程序定义直接确认的字段，保留手写示例和解释。"""

from pathlib import Path
import re
from urllib.parse import unquote

import pytest

from core._version import __version__
from scripts.readme import render


ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_手册版本徽章和参数表同步且拒绝歧义():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"^## v([\d.]+) 更新亮点", README, re.M)[1] == __version__
    assert render(README, project) == README
    old = re.sub(r"\| 端口 \| \d+ \|", "| 端口 | 99999 |", README)
    old = re.sub(r"/badge/Python-[\d.]+", "/badge/Python-0.0", old)
    assert render(old, project) == README
    with pytest.raises(ValueError, match="人工核对"):
        render(README + "\n| 端口 | 1 | 重复行 |", project)


def test_本地截图和相对链接可访问():
    links = re.findall(r'(?:<img src="|\]\()([^")]+)', README)
    for link in links:
        if not link.startswith(("https://", "http://", "#")):
            assert (ROOT / unquote(link.split("#")[0])).is_file(), link
