"""通过当前项目解释器调用 Nuitka，编译器来自同一环境。"""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import ziglang


def verify_constants(output):
    # Zig 可能复用包含旧 #embed 数据的目标文件，即使输出目录是新的。
    blob = output / "main.build" / "blobs" / "__constant.bin"
    exe = output / "main.dist" / "llm-launcher.exe"
    data = blob.read_bytes()
    if not data or data not in exe.read_bytes():
        raise RuntimeError("EXE 未包含本次生成的 Nuitka 常量数据，请勿分发。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="dist")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PATH"] = str(Path(ziglang.__file__).parent) + os.pathsep + env.get("PATH", "")
    env.setdefault("PROCESSOR_ARCHITECTURE", "AMD64")
    env.setdefault("NUITKA_CACHE_DIR", str(root / "dist" / "nuitka-cache"))
    output = root / args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-m", "nuitka",
        "--zig", "--standalone", "--assume-yes-for-downloads",
        "--windows-console-mode=disable", "--enable-plugin=pyside6",
        "--include-data-dir=assets=assets",
        "--include-data-files=LICENSE=LICENSE",
        "--include-data-files=core/autotune/vendor/LICENSE=core/autotune/vendor/LICENSE",
        "--include-data-files=core/autotune/vendor/README.md=core/autotune/vendor/README.md",
        "--windows-icon-from-ico=assets/icon.ico",
        f"--output-dir={args.output_dir}",
        "--output-filename=llm-launcher.exe", "main.py",
    ]
    with tempfile.TemporaryDirectory(dir=output, prefix="zig-") as cache:
        env["ZIG_LOCAL_CACHE_DIR"] = str(Path(cache) / "local")
        env["ZIG_GLOBAL_CACHE_DIR"] = str(Path(cache) / "global")
        status = subprocess.call(command, cwd=root, env=env)
    if status == 0:
        verify_constants(output)
    return status


if __name__ == "__main__":
    sys.exit(main())
