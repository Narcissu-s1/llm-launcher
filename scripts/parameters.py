"""离线参数查询与手册同步。运行 python scripts/parameters.py -h 查看用法。"""

from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass
import html
import json
import os
from pathlib import Path
import re
import tempfile


DOCS = Path(__file__).resolve().parents[1] / "docs"
SOURCE = DOCS / "LLaMA.cpp HTTP Server.md"
GUIDE = DOCS / "llama-server-参数指南.html"
FLAG = re.compile(r"(?<![\w-])--?[A-Za-z][\w.-]*")
CARD = re.compile(r'<div class="(param(?: [^"]*)?)" data-keys="([^"]+)">')
VISIBLE = re.compile(r'<span class="flag(?: [^"]*)?">(.*?)</span>')
DESCRIPTION = re.compile(r'<div class="param-desc">(.*?)</div>', re.S)
VALUES = re.compile(r'\s*<div class="param-vals">((?:\s*<span class="val">[^<]*</span>\s*)*)</div>')


@dataclass(frozen=True)
class Parameter:
    line: int
    flags: tuple[str, ...]
    argument: str
    default: str | None
    env: str | None
    choices: tuple[str, ...]
    description: str


def _choices(argument: str, description: str) -> tuple[str, ...]:
    """只识别 HELP 中明确列出的选项，不把自由文本、数值范围等当成枚举。"""
    explicit = re.search(r" [<\[]([\w+.-]+(?:\|[\w+.-]+)+)[>\]]$", argument)
    option_set = re.search(r" \{([\w+.-]+(?:,[\w+.-]+)+)\}$", argument)
    listing = re.search(r"(?:allowed values|available tools): ([^<]+)", description)
    if explicit:
        values = explicit[1].split("|")
    elif option_set:
        values = option_set[1].split(",")
    elif listing:
        values = [v.strip() for v in listing[1].split(",")]
    elif argument.startswith("--spec-type ") and "," in argument:
        values = argument.split(" ", 1)[1].split(",")
    elif argument.startswith("--reasoning-effort "):
        values = re.findall(r"'([\w-]+)'", description)
    else:
        values = re.findall(r"<br/>\s*- ([\w+.-]+)(?: \(default\))?:", description)
    if len(set(values)) != len(values) or any(not re.fullmatch(r"[\w+.-]+", v) for v in values):
        raise ValueError(f"枚举格式异常或重复：{argument}")
    return tuple(values)


def parse_help(text: str) -> list[Parameter]:
    start, end = "<!-- HELP_START -->", "<!-- HELP_END -->"
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError("需要唯一、成对且有序的 HELP_START 和 HELP_END")
    before, _, remainder = text.partition(start)
    rows = []
    seen = set()
    for line, raw in enumerate(remainder.partition(end)[0].splitlines(), before.count("\n") + 1):
        raw = raw.strip()
        if not raw or raw.startswith(("#", "<!--", "| Argument |", "| ---")):
            continue
        match = re.fullmatch(r"\| `([^`]+)` \| (.+) \|", raw)
        if not match:
            raise ValueError(f"第 {line} 行无法解析：{raw[:90]}")
        argument, description = (s.replace(r"\|", "|") for s in match.groups())
        flags = tuple(FLAG.findall(argument))
        if not flags or seen.intersection(flags) or len(set(flags)) != len(flags):
            raise ValueError(f"第 {line} 行缺少或重复选项：{argument}")
        seen.update(flags)
        default = re.search(r"default: ([^)<]*)", description)
        marked = re.search(r"- ([\w.-]+) \(default\):", description)
        env = re.search(r"\(env: ([A-Z_0-9]+)\)", description)
        if "(env:" in description and not env:
            raise ValueError(f"第 {line} 行环境变量格式异常")
        default_text = default[1].split(" (")[0].strip("'") if default else None
        rows.append(Parameter(line, flags, argument, marked[1] if marked else default_text,
                              env[1] if env else None, _choices(argument, description), description))
    if not rows:
        raise ValueError("HELP 中没有参数")
    return rows


def by_flag(rows: list[Parameter]) -> dict[str, Parameter]:
    return {flag: row for row in rows for flag in row.flags}


def diff(old: list[Parameter], new: list[Parameter]) -> dict:
    """按选项名计算增减，同一行的多个别名只报告一次字段变化。"""
    before, after = by_flag(old), by_flag(new)
    changes = {}
    for flag in sorted(before.keys() & after.keys()):
        a, b = before[flag], after[flag]
        if (a, b) in changes:
            continue
        changes[a, b] = {key: [value, getattr(b, key)] for key, value in asdict(a).items()
                         if key != "line" and value != getattr(b, key)}
    return {"added": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys()),
            "changed": [{"flags": b.flags, "line": b.line, "fields": fields}
                        for (_, b), fields in changes.items() if fields]}


def cards(guide: str):
    starts = list(CARD.finditer(guide))
    if not starts or len(starts) != len(re.findall(r'<div class="param[ "][^>]*>', guide)):
        raise ValueError("卡片结构已变化，请检查 class 和 data-keys")
    for i, start in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(guide)
        yield start, guide[start.end():end]


def plain(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def lookup(rows: list[Parameter], name: str, guide: str | None) -> dict:
    index = by_flag(rows)
    if not name.startswith("-"):
        name = "--" + name if "--" + name in index else "-" + name
    if name not in index:
        raise ValueError(f"来源中没有该选项：{name}")
    result = asdict(index[name])
    if guide is not None:
        result["guide"] = []
        for start, body in cards(guide):
            desc = DESCRIPTION.search(body)
            if desc and name in start[2].split():
                result["guide"].append({"line": guide.count("\n", 0, start.start()) + 1,
                                        "description": plain(desc[1])})
    return result


def _default_label(value: str | None) -> str | None:
    """只生成可无损映射的基础值，带条件、单位或来源解释的说明留给人审阅。"""
    if value is None:
        return None
    simple = re.split(r"[,;] | = | - ", value, maxsplit=1)[0]
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?|auto|none|on|off|greedy|default|layer|f16|f32|true|false", simple):
        return simple
    return {"enabled": "启用", "disabled": "禁用", "unused": "未使用"}.get(simple)


def _update_card(body: str, param: Parameter) -> str:
    # 限定在模板的头部与值列表中替换，绝不对整卡的中文、代码示例做全局替换。
    desc = DESCRIPTION.search(body)
    if not desc:
        raise ValueError("缺少说明")
    head, rest = body[:desc.start()], body[desc.start():]
    names = [plain(v).split(" ", 1)[0] for v in VISIBLE.findall(head)]
    if set(names) != set(param.flags) or len(names) != len(param.flags):
        raise ValueError("可见别名与来源不一致，需人工确认新增或弃用标记")
    tail = param.argument.rsplit(" ", 1)[-1]
    if param.choices and (tail[0] in "<[{" or param.flags[0] == "--spec-type"):
        # 同步带枚举的可见写法，保留 flag-new 等状态样式。
        last = list(VISIBLE.finditer(head))[-1]
        if "<" in last[1] or not last[1].startswith(param.flags[-1] + " "):
            raise ValueError("枚举参数标题包含人工标记或别名顺序变化")
        if param.flags[0] == "--spec-type":
            tail = ", ".join(param.choices)
        title = param.flags[-1] + " " + html.escape(tail)
        head = head[:last.start(1)] + title + head[last.end(1):]
    for kind, expected in (("env", param.env), ("default", _default_label(param.default))):
        badge = re.compile(fr'<span class="badge badge-{kind}">([^<]*)</span>')
        current = badge.search(head)
        if expected is None:
            if kind == "env" and current:
                raise ValueError("来源未列出该环境变量")
            continue
        label = ("默认: " if kind == "default" else "") + expected
        if current:
            if current[1] == label or current[1].startswith((label + "（", label + " ")):
                continue
            if kind == "default" and not re.fullmatch(r"默认: (?:[a-zA-Z0-9.+-]+|启用|禁用|未使用)", current[1]):
                raise ValueError("默认值带有人工说明，请核对")
            head = head[:current.start(1)] + label + head[current.end(1):]
        else:
            anchor = '<div class="param-meta">'
            if anchor not in head:
                raise ValueError("缺少属性容器")
            head = head.replace(anchor, anchor + f'<span class="badge badge-{kind}">{label}</span>', 1)
    if not param.choices and 'class="param-vals"' in rest and not param.argument.endswith(" N"):
        # 例如上游把 [on|off] 改成了未识别的格式。数值型 N 的示意标签由人维护。
        raise ValueError("已有候选值，但无法从来源识别枚举")
    if param.choices:
        values = VALUES.match(rest, len(desc[0]))
        if not values:
            raise ValueError("候选值标签缺失或包含人工标记")
        old = re.findall(r'<span class="val">([^<]*)</span>', values[1])
        if sorted(old) != sorted(param.choices):
            if any(not re.fullmatch(r"[\w+.\\-]+", v, re.ASCII) for v in old):
                raise ValueError("候选值含人工说明")
            tags = "".join(f'<span class="val">{html.escape(v)}</span>' for v in param.choices)
            rest = rest[:values.start(1)] + tags + rest[values.end(1):]
    return head + rest


def launcher_flags() -> set[str]:
    """直接读取启动命令使用的参数名，离线同步无需安装界面依赖。"""
    source = DOCS.parent / "core" / "process_manager.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    method = next(node for node in ast.walk(tree)
                  if isinstance(node, ast.FunctionDef) and node.name == "_build_command")
    return {node.value for node in ast.walk(method)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and FLAG.fullmatch(node.value)}


def _mark_support(body: str, supported: bool) -> str:
    head = '<div class="param-head">'
    if head not in body:
        return body
    body = re.sub(r'<span class="badge badge-launcher-[a-z]+">[^<]*</span>', '', body, count=1)
    status, label = ("yes", "已接入") if supported else ("no", "未接入")
    badge = f'<span class="badge badge-launcher-{status}">{label}</span>'
    return body.replace(head, head + badge, 1)


def render(rows: list[Parameter], guide: str) -> tuple[str, list[str]]:
    index = by_flag(rows)
    supported = launcher_flags()
    missing = set(index)
    changed, problems, chunks = [], [], []
    for start, body in cards(guide):
        flags = start[2].split()
        missing.difference_update(flags)
        matches = {index[f] for f in flags if f in index}
        chunks.append(guide[:start.end()] if not chunks else start[0])
        if not matches and "param-deprecated" in start[1]:
            generated = _mark_support(body, False)
            if generated != body:
                changed.append(start[2])
            chunks.append(generated)
            continue
        try:
            if len(matches) != 1:
                raise ValueError("卡片与 HELP 行无法唯一对应")
            param = matches.pop()
            if set(flags) != set(param.flags) or len(flags) != len(param.flags):
                raise ValueError("检索键集合变化，请核对别名")
            generated = _update_card(body, param)
            generated = _mark_support(generated, not supported.isdisjoint(flags))
            if generated != body:
                changed.append(start[2])
            chunks.append(generated)
        except ValueError as exc:
            problems.append(f"{start[2]}：{exc}")
    if missing:
        problems.append(f"缺少卡片：{sorted(missing)}")
    if problems:
        raise ValueError("\n".join(problems))
    return "".join(chunks), changed


def sync(rows: list[Parameter], path: Path, write: bool) -> dict:
    original = path.read_bytes().decode("utf-8")
    generated, changed = render(rows, original)
    if changed and write:
        if render(rows, generated)[0] != generated:
            raise ValueError("生成结果二次检查不一致")
        f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(f.name)
        try:
            with f:
                f.write(generated.encode("utf-8"))
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    return {"rows": len(rows), "names": len(by_flag(rows)), "cards": len(CARD.findall(generated)),
            "changed" if write else "pending": changed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE, help="HTTP Server 快照")
    parser.add_argument("--guide", type=Path, default=GUIDE, help="本地 HTML 参数手册")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="按完整参数名或别名查询").add_argument("name", help="例如 load-mode 或 lm")
    sub.add_parser("diff", help="比较旧快照与当前来源").add_argument("old", type=Path)
    sub.add_parser("check", help="检查手册字段差异，不写文件")
    sub.add_parser("sync", help="安全更新已识别的卡片字段，歧义时保留原文件")
    args = parser.parse_args()
    try:
        rows = parse_help(args.source.read_text(encoding="utf-8"))
        if args.command == "show":
            guide = args.guide.read_text(encoding="utf-8") if args.guide.is_file() else None
            result = lookup(rows, args.name, guide)
        elif args.command == "diff":
            result = diff(parse_help(args.old.read_text(encoding="utf-8")), rows)
        else:
            result = sync(rows, args.guide, args.command == "sync")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result.get("pending")))


if __name__ == "__main__":
    raise SystemExit(main())
