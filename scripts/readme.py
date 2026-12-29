"""从项目定义同步 README 的依赖徽章、基础参数默认值及加载选项。"""

import argparse
from pathlib import Path
import re
import tempfile

from ui.parameter_options import LOAD_MODES, SERVER_DEFAULTS

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "端口": "port",
    "上下文长度": "context_size",
    "GPU 层数": "n_gpu_layers",
    "模型加载模式": "load_mode",
    "并发数": "parallel",
    "监听地址": "host",
    "激活精度": "act_type",
}


def render(text, project):
    def replace(pattern, value, expected=1):
        nonlocal text
        text, count = re.subn(pattern, lambda match: match[1] + value, text, flags=re.M)
        if count != expected:
            raise ValueError(f"需人工核对 README 字段，匹配到 {count} 处：{pattern}")

    python = re.search(r'requires-python = ">=([\d.]+)"', project)
    pyside = re.search(r'"PySide6>=([\d.]+)"', project)
    if not python or not pyside:
        raise ValueError("无法确定最低版本，保留 README")
    replace(r"(/badge/Python-)[\d.]+", python[1], expected=2)
    replace(r'(alt="Python )[\d.]+', python[1])
    replace(r"(/badge/PySide6-)[\d.]+", pyside[1].removesuffix(".0"))
    for label, key in FIELDS.items():
        replace(rf"^(\| {label} \| )[^|\r\n]+(?= \|)", str(SERVER_DEFAULTS[key]))
    replace(r"^(\| 模型加载模式 [^\r\n]+?可选 )[a-z+、]+(?=，)", "、".join(LOAD_MODES))
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="写入已确认的模板字段")
    args = parser.parse_args()
    path = ROOT / "README.md"
    original = path.read_bytes().decode("utf-8")
    result = render(original, (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if result == original:
        print("README 结构化字段一致。")
        return 0
    if not args.write:
        print("检测到差异，可运行 python -m scripts.readme --write 并审阅 Git 差异。")
        return 1
    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        tmp = Path(directory) / path.name
        tmp.write_bytes(result.encode("utf-8"))
        tmp.replace(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
