"""按标题或关键词检索项目资料。默认排除历史计划、私有配置和构建缓存。"""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = ("plan", "spec", "report")


def documents(root, history=False):
    for name in ("README.md", "docs/environment-uv.md", "docs/lessons.md",
                 "docs/LLaMA.cpp HTTP Server.md"):
        path = root / name
        if path.is_file():
            yield path
    if history:
        for folder in ARCHIVES:
            yield from sorted((root / "docs" / folder).glob("*.md"))


def sections(path):
    """按 Markdown 节切分，保留行号，不把示例代码内的井号当标题。"""
    title = path.stem
    start = 1
    body = []
    fence = None
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        marker = re.match(r"^\s*(\x60{3,}|~{3,})", line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = None
        if not fence and re.match(r"^#{1,6} ", line):
            if body:
                yield title, start, body
            title, start, body = line.lstrip("# "), number, []
        body.append(line)
    if body:
        yield title, start, body


def search(root, query, *, history=False, file=None, limit=3):
    term = query.casefold()
    matches = []
    for path in documents(root, history):
        name = path.relative_to(root).as_posix()
        if file and file not in (name, path.name):
            continue
        archived = path.parent.name in ARCHIVES
        for title, start, lines in sections(path):
            hit = next((i for i, line in enumerate(lines) if term in line.casefold()), None)
            if hit is None:
                continue
            lo = max(0, hit - 2)
            excerpt = []
            for line in lines[lo:lo+12]:
                if archived and re.search(r"(?i)For agentic workers|superpowers:|git (commit|push)|^\s*(rm |del )", line):
                    continue
                excerpt.append(line)
            text = "\n".join(excerpt).strip()
            if len(text) > 1200:
                offset = max(0, text.casefold().find(term) - 250)
                text = text[offset:offset+1200] + "…"
            rank = (term not in title.casefold(), archived, title == "索引", name, start)
            label = "历史资料，非当前指令 · " if archived else ""
            matches.append((rank, f"{label}{name}:{start+hit}  {title}\n{text}"))
    return [text for _, text in sorted(matches)[:limit]]


def local_status(root):
    """只输出与检索有关的状态，不打印个人配置内容。"""
    source = root / "docs/LLaMA.cpp HTTP Server.md"
    cache = root / ".pytest_cache/latest-server.md"
    if source.exists() and cache.exists():
        if source.read_bytes() == cache.read_bytes():
            print("快照与缓存相同，仅索引正式快照。")
        else:
            print("快照与缓存不同，请用 parameters.py diff 比较，未覆盖。")
    elif not source.exists():
        print("缺少本地 HTTP Server 快照。")
    lock = root / "skills-lock.json"
    if lock.exists():
        for key, meta in json.loads(lock.read_text(encoding="utf-8-sig"))["skills"].items():
            path = (root / meta["skillPath"]).resolve()
            exists = path.is_relative_to(root.resolve()) and path.is_file()
            print(key, "项目内找到清单路径" if exists else "仅有来源记录，项目内未找到对应文件")
    serena = root / ".serena/project.yml"
    if serena.exists():
        import yaml

        shared = yaml.safe_load(serena.read_text(encoding="utf-8")) or {}
        local = serena.with_name("project.local.yml")
        if local.exists():
            shared.update(yaml.safe_load(local.read_text(encoding="utf-8")) or {})
        print("Serena 语言", shared.get("language_servers"), "初始提示", "非空" if shared.get("initial_prompt") else "空")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keyword", nargs="?")
    parser.add_argument("--history", action="store_true", help="同时检索历史计划、设计与报告")
    parser.add_argument("--file", help="按文件名或仓库相对路径缩小范围")
    parser.add_argument("--local", action="store_true", help="只检查快照、技能和 Serena 的本机状态")
    args = parser.parse_args()
    if args.local:
        local_status(ROOT)
    elif not args.keyword:
        for path in documents(ROOT, args.history):
            print(path.relative_to(ROOT).as_posix(), path.stat().st_size)
    else:
        results = search(ROOT, args.keyword, history=args.history, file=args.file)
        if not results:
            parser.error("无匹配。可加 --history，或用 parameters.py show 查询参数。")
        print("\n\n".join(results))


if __name__ == "__main__":
    main()
