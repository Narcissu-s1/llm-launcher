"""更新 llama Service 参数。用 python -m scripts.upstream prepare 开始，详见 scripts/upstream.md。"""

import argparse
import difflib
import hashlib
import html
import json
import re
from datetime import date
from pathlib import Path
from urllib.request import urlopen

from scripts import parameters as params

URL = "https://raw.githubusercontent.com/ggml-org/llama.cpp/master/tools/server/README.md"
WORK = params.DOCS / "upstream"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def retired(row):
    return re.search(r"deprecated|argument has been removed", row.description, re.I)


def prose(text):
    return re.sub(r"<!-- HELP_START -->.*?<!-- HELP_END -->", "", text, flags=re.S).splitlines()


def prepare(data):
    old_data = params.SOURCE.read_bytes()
    old_text = old_data.decode("utf-8")
    text = data.decode("utf-8")
    old, new = params.parse_help(old_text), params.parse_help(text)
    after = params.by_flag(new)
    flags = params.launcher_flags()
    guide = params.GUIDE.read_bytes()
    delta = params.diff(old, new)
    folder = WORK / f"{digest(old_data)[:12]}-{digest(data)[:12]}-{digest(guide)[:8]}"
    if folder.exists():
        if (folder / "source.md").read_bytes() != data:
            raise ValueError("工作目录中的候选快照有变化")
        return folder
    folder.mkdir(parents=True)
    (folder / "source.md").write_bytes(data)
    (folder / "previous.md").write_bytes(old_data)
    (folder / "previous.html").write_bytes(guide)
    (folder / "draft.html").write_bytes(guide)
    outside = difflib.unified_diff(prose(old_text), prose(text), "旧正文", "新正文", lineterm="")
    (folder / "body.diff").write_text("\n".join(outside), encoding="utf-8")
    descriptions = {}
    for start, body in params.cards(guide.decode()):
        desc = params.DESCRIPTION.search(body)
        for key in start[2].split():
            descriptions[key] = params.plain(desc[1]) if desc else ""
    known = set(descriptions)
    added = {key for key in after.keys() - known if not retired(after[key])}
    groups = {}
    changes = []
    options = []
    for row in new:
        existing = set(row.flags) & known
        connected = not flags.isdisjoint(row.flags)
        if not existing:
            groups[row.flags[0]] = {"category": "", "description": ""}
        if not connected and not retired(row) and not set(row.flags).intersection(
                {"--help", "--version", "--cache-list", "--completion-bash", "--list-devices"}):
            options.append(row.flags[0])
        if not existing or any(f in delta["added"] for f in row.flags):
            changes.append(row.argument + "  " + row.description)
    audit = {
        "base": digest(old_data), "target": digest(data), "guide": digest(guide),
        "date": date.today().isoformat(), "flags": sorted(flags), "options": options,
        "new_names": sorted(added), "diff": delta,
        "controlled_changes": [c for c in delta["changed"] if flags.intersection(c["flags"])],
        "invalid_commands": sorted(f for f in flags if f not in after or retired(after[f])),
        "new_rows": changes,
        "categories": re.findall(r'<div class="cat" id="([^"]+)">', guide.decode()),
    }
    for name, obj in [("audit", audit), ("cards", groups)]:
        (folder / (name + ".json")).write_text(
            json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = ["# 控制面板选参", "", "- [ ] 已完成语义审阅", "- [ ] 已确认选参", "", "勾选要接入的组。其余只保留在指南中。", ""]
    for title, fresh in [("本次新增", True), ("已有未接入", False)]:
        lines.extend(["## " + title, ""])
        for key in options:
            if (key in groups) == fresh:
                row = after[key]
                detail = descriptions.get(key) or "待模型补充中文用途和建议"
                lines.append(f"- [ ] `{key}` {row.argument[len(key):].lstrip(', ')} — {detail}")
        lines.append("")
    (folder / "panel.md").write_text("\n".join(lines), encoding="utf-8")
    return folder


def flag_spans(row):
    names = list(row.flags)
    names[-1] += row.argument.rsplit(names[-1], 1)[1]
    return '<span class="flag-sep">/</span>'.join(
        f'<span class="flag">{html.escape(name)}</span>' for name in names)


def new_card(row, description):
    spans = flag_spans(row)
    values = "".join(f'<span class="val">{html.escape(v)}</span>' for v in row.choices)
    choices = f'<div class="param-vals">{values}</div>' if values else ""
    return f"""<div class="param" data-keys="{' '.join(row.flags)}">
      <div class="param-head">
        <div class="param-flags">{spans}</div>
        <div class="param-meta"></div>
      </div>
      <div class="param-desc">{html.escape(description)}</div>{choices}
    </div>
    """


def build(guide, rows, entries, audit):
    index = params.by_flag(rows)
    for key, entry in entries.items():
        if entry["category"] not in audit["categories"] or not entry["description"].strip():
            raise ValueError(f"{key} 缺少有效分类或中文说明")
        start = guide.index(f'<div class="cat" id="{entry["category"]}">')
        anchor = params.CARD.search(guide, start).start()
        guide = guide[:anchor] + new_card(index[key], entry["description"]) + guide[anchor:]
    fresh = set(audit["new_names"])
    if any(audit["diff"].values()):
        guide = guide.replace('class="param param-new"', 'class="param"')
        guide = guide.replace('class="flag flag-new"', 'class="flag"')
        guide = guide.replace('<span class="badge badge-new">新增</span>', '')
        chunks = []
        for start, body in params.cards(guide):
            if not chunks:
                chunks.append(guide[:start.start()])
            tag = start[0]
            keys = start[2].split()
            row = next((index[k] for k in keys if k in index), None)
            if row and set(keys) < set(row.flags) and not set(row.flags).difference(keys, fresh):
                tag = tag.replace(start[2], " ".join(row.flags))
                body = re.sub(r'(<div class="param-flags">).*?</div>',
                              lambda m: m[1] + flag_spans(row) + "</div>", body, count=1, flags=re.S)
                keys = row.flags
            if (row is None or retired(row)) and "param-deprecated" not in tag:
                status = "来源未列出，支持状态待核实"
                if row:
                    status = "已移除" if "removed" in row.description.lower() else "已弃用"
                tag = tag.replace('class="param"', 'class="param param-deprecated"')
                body = params.VISIBLE.sub(
                    lambda m: f'<span class="flag flag-deprecated"><s>{m[1]}</s></span>', body)
                body = body.replace('<div class="param-head">',
                                    f'<div class="param-head"><span class="badge badge-deprecated">{status}</span>', 1)
            elif fresh.intersection(keys):
                tag = tag.replace('class="param"', 'class="param param-new"')
                body = params.VISIBLE.sub(
                    lambda m: m[0].replace('class="flag"', 'class="flag flag-new"')
                    if params.plain(m[1]).split()[0] in fresh else m[0], body)
                body = body.replace('<div class="param-head">',
                                    '<div class="param-head"><span class="badge badge-new">新增</span>', 1)
            chunks.extend([tag, body])
        guide = "".join(chunks)
        count = guide.count('class="param param-new"')
        guide = re.sub(r'<span class="sub">[^<]*新增 [^<]+</span>',
                       f'<span class="sub">{audit["date"]} · 新增 {count} 卡 / {len(fresh)} 名</span>', guide)
    total = len(params.CARD.findall(guide))
    guide = re.sub(r"\d+ 张卡 · \d+ 个源选项名", f"{total} 张卡 · {len(index)} 个源选项名", guide)
    return params.render(rows, guide)[0]


def stage(folder, apply=False):
    audit = json.loads((folder / "audit.json").read_text(encoding="utf-8"))
    data = (folder / "source.md").read_bytes()
    if digest(data) != audit["target"] or digest(params.SOURCE.read_bytes()) != audit["base"]:
        raise ValueError("快照与本轮基准不一致，请重新准备")
    if digest(params.GUIDE.read_bytes()) != audit["guide"]:
        raise ValueError("正式指南已变化，请先核对本地修改")
    rows = params.parse_help(data.decode("utf-8"))
    index = params.by_flag(rows)
    draft = (folder / "draft.html").read_text(encoding="utf-8")
    entries = json.loads((folder / "cards.json").read_text(encoding="utf-8"))
    guide = build(draft, rows, entries, audit)
    previous = (folder / "previous.html").read_text(encoding="utf-8")
    if digest((folder / "previous.html").read_bytes()) != audit["guide"]:
        raise ValueError("备份指南已变化")
    old_keys = {k for start, _ in params.cards(previous) for k in start[2].split()}
    kept = {k for start, _ in params.cards(guide) for k in start[2].split()}
    if old_keys - kept:
        raise ValueError(f"缺少历史名称，请保留删除线卡片 {sorted(old_keys - kept)}")
    if any(audit["diff"].values()):
        marked = {params.plain(value).split()[0] for value in
                  re.findall(r'<span class="flag flag-new">(.*?)</span>', guide)}
        if marked != set(audit["new_names"]):
            raise ValueError("新增标记与基准不一致，请检查别名和历史卡")
    panel = (folder / "panel.md").read_text(encoding="utf-8")
    selected = set(re.findall(r"^- \[[xX]\] `([^`]+)`", panel, re.M))
    if selected - set(audit["options"]):
        raise ValueError("存在无效候选项")
    flags = params.launcher_flags()
    invalid = sorted(k for k in flags if k not in index or retired(index[k]))
    newly_supported = {k for k in audit["options"] if flags.intersection(index[k].flags)}
    lost = sorted(k for k in audit["flags"] if k in index and not retired(index[k])
                  and flags.isdisjoint(index[k].flags))
    checks = {"失效命令": invalid, "待接入": sorted(selected - newly_supported),
              "未选择却已接入": sorted(newly_supported - selected), "丢失支持": lost}
    (folder / "preview.html").write_text(guide, encoding="utf-8")
    print(json.dumps(checks, ensure_ascii=False))
    if not apply:
        return
    if any(checks.values()):
        raise ValueError("请先完成适配并核对选择")
    if "- [x] 已确认选参" not in panel or "- [x] 已完成语义审阅" not in panel:
        raise ValueError("尚未完成模型审阅或选参确认")
    if params.render(rows, guide)[0] != guide:
        raise ValueError("重复同步结果不一致")
    guide_temp = folder / "guide.tmp"
    source_temp = folder / "source.tmp"
    guide_temp.write_bytes(guide.encode())
    source_temp.write_bytes(data)
    old_guide = params.GUIDE.read_bytes()
    guide_temp.replace(params.GUIDE)
    try:
        source_temp.replace(params.SOURCE)
    except OSError:
        guide_temp.write_bytes(old_guide)
        guide_temp.replace(params.GUIDE)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    scan = commands.add_parser("prepare", help="下载或读取新快照，生成审阅文件")
    scan.add_argument("--source", type=Path)
    for name in ("preview", "apply"):
        commands.add_parser(name).add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            if args.source:
                data = args.source.read_bytes()
            else:
                with urlopen(URL, timeout=30) as response:
                    data = response.read()
            print(prepare(data))
        else:
            stage(args.folder, args.action == "apply")
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
