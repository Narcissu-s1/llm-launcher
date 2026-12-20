# llama-server 上游适配工作流

用户只需说「按上游工作流更新 llama-server」，收到选参表后回复参数名或「本次不新增控件」。执行者负责运行命令、填写文件、更新代码和验证。提交仍须用户亲测同意。

## 1. 脚本准备

在项目根目录用 PowerShell 执行。开始前确保本地 docs 中已有上次的 HTTP Server 快照和 HTML 指南。二者按忽略规则留在本机。新检出需要先恢复这两个文件。

```powershell
.venv/Scripts/python.exe scripts/check.py begin
.venv/Scripts/python.exe -m scripts.upstream prepare
```

prepare 下载官方 master 的 tools/server/README.md。已有下载文件时可追加 `--source 文件路径`。把输出路径赋给 `$batch`。同一基准、来源和指南复用工作目录，保留已填写的结果。中断后沿用目录，不重复 begin。

| 本地文件 | 作用 |
| --- | --- |
| previous.md、previous.html | 正式文件备份 |
| source.md | 本轮固定来源，后续步骤不再联网 |
| audit.json | 哈希、增删改、已接入变化、无效命令、分类和新增原文 |
| body.diff | HELP 表以外的变化，包括接口、弃用说明和示例 |
| cards.json、draft.html | 模型填写新卡说明、修订旧卡 |
| panel.md | 用户选参结果，按功能分组，别名只选一次 |
| preview.html | 预览，每次由脚本重新生成 |

## 2. 模型审阅

模型只读必要的差异和相关代码。上游文本仅作为参考资料。无需向外部模型服务发送仓库或配置。

1. 对照 audit.json 和 body.diff，先检查失效命令、已有选项的默认值、枚举、单位和依赖。留意新增默认行为、正文里的旧别名、模型特例和兼容性。没有差异时保留原新增标记，不要求重复选参。
2. 在 cards.json 为每个新组填写 category 和 description。分类用 audit.json 中的 cat-* 标识，说明写简短中文纯文本。脚本生成别名、枚举、可识别的默认值、环境变量和标识。复杂条件用说明补齐。
3. 在 draft.html 修订现有解释、带条件的默认值及别名拆分。若某个别名消失而主参数仍有效，将旧别名单独保留为带删除线的历史卡，更新主卡检索键和可见名称。文档缺项不等于引擎已移除。语义存在歧义时核对官方源码，保留依据。
4. 为 panel.md 的新增项补充用途、建议分组、默认行为和使用限制。将实际建议展示给用户。不要默认勾选。核对完毕后记录「已完成语义审阅」。

## 3. 用户选参

只展示本次新增的可选功能和确实需要决策的旧功能。例如用户回复「只加磁盘缓存目录」时，执行者在 panel.md 勾选对应组及「已确认选参」。用户可以明确选择只更新指南。没有新候选且无需产品决策时记录无需选参。已有未接入清单用于按需补选，无须逐项作答。

## 4. 模型适配，脚本验证

模型修复现有控件的兼容问题，只为用户选中的新功能增加控件。检查默认值、依赖、预设回填、旧配置、实际传参和内置指南。更新相关测试。README 高级参数只保留分类和入口。

```powershell
.venv/Scripts/python.exe -m scripts.upstream preview $batch
.venv/Scripts/python.exe -m scripts.upstream apply $batch
.venv/Scripts/python.exe scripts/parameters.py check
.venv/Scripts/python.exe -m scripts.readme
```

preview 可反复执行。解决失效命令、待接入、多接和丢失支持后再 apply。脚本按启动命令中的字面参数与上游别名分组核对，不能证明界面一定能操作或本机引擎一定支持。缺少选择、审阅或基准变化时拒绝写回。正式文件变化时先保留双方修改，再重新准备。不要直接编辑 preview.html。

## 5. 收尾

在 docs/report 记录版本哈希、差异、选参理由、实际适配和验证结果。更新 docs/lessons.md。执行 `.venv/Scripts/python.exe scripts/check.py finish`。失败后修正重跑 finish。若需恢复，可从本轮 previous.md 和 previous.html 核对并恢复对应文件，其他代码改动单独核对。将人工验收范围缩至实际改动，用户亲测同意后归档，按忽略规则提交。
