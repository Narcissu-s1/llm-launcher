"""任务前后对比项目文件，包含未跟踪代码与被忽略的本地工作记录。不会暂存或提交。"""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / ".pytest_cache" / "work-start.json"


def snapshot(root):
    paths = [root / name for name in ("main.py", "README.md", "pyproject.toml", "uv.lock",
                                       ".python-version", "start.cmd", "C编译.bat")]
    for folder in ("core", "ui", "scripts", "tests", "docs"):
        for path in (root / folder).rglob("*"):
            if path.suffix in (".py", ".cjs", ".md", ".html") and not path.is_symlink():
                paths.append(path)
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths if p.is_file()}


def missing_checks(before, after, *, behavior_changed=True):
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    updated = changed & after.keys()
    code = any(p.startswith(("core/", "ui/", "scripts/")) or p in (
        "main.py", "start.cmd", "C编译.bat", "pyproject.toml", ".python-version", "uv.lock"
    ) for p in changed)
    if code and behavior_changed and not any(p.startswith("tests/") for p in updated):
        yield "功能变更未见更新测试。"
    if code and not any(p == "README.md" or (p.startswith("docs/") and p.endswith(".md")
                         and p != "docs/LLaMA.cpp HTTP Server.md") for p in updated):
        yield "代码变更未见更新工作记录。"
    if "docs/lessons.md" not in updated:
        yield "请将本轮经验记入 docs/lessons.md。"


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("begin", "finish", "sync-rules"))
    parser.add_argument("--no-behavior-change", action="store_true", help="确认只改内部实现，不改变功能。仍运行测试。")
    args = parser.parse_args()
    if args.action == "sync-rules":
        (ROOT / "claude.md").write_bytes((ROOT / "AGENTS.md").read_bytes())
        return 0
    run("git", "status", "--short", "--branch")
    if args.action == "begin":
        BASELINE.parent.mkdir(exist_ok=True)
        if BASELINE.exists():
            parser.error(f"已有未完成的检查，需继续 finish 或确认旧记录后手动移走 {BASELINE}")
        BASELINE.write_text(json.dumps(snapshot(ROOT)), encoding="utf-8")
        print("已保存修改前的文件摘要。")
        return 0
    if not BASELINE.exists():
        parser.error("缺少修改前的文件摘要，请在下次开始前运行 begin。")
    before = json.loads(BASELINE.read_text(encoding="utf-8"))
    run("git", "diff", "--check")
    run("git", "diff", "--cached", "--check")
    problems = list(missing_checks(before, snapshot(ROOT), behavior_changed=not args.no_behavior_change))
    if problems:
        print("\n".join(problems))
        return 1
    run(sys.executable, "-m", "pytest", "-q", "-rs", "--durations=5")
    BASELINE.unlink()
    print("检查通过。仍须用户亲自测试并同意，完成归档后才能提交。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
