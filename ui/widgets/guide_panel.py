from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QScrollArea, QLabel, QFrame, QSizePolicy
)
from PySide6.QtCore import Qt

from ui.parameter_options import (
    ACT_TYPES, CACHE_TYPES, CONTEXT_SIZES, LOAD_MODES, PARALLEL_OPTIONS,
    POOLING_MODES, ROUTER_EXTRA_SIZES, SERVER_DEFAULTS,
)


def _section(title: str, rows: list[tuple[str, str, str]]) -> QFrame:
    """生成一个参数分组卡片。rows: (参数名+命令行标志, 默认值, 说明)"""
    card = QFrame()
    card.setStyleSheet(
        "QFrame { background:#ffffff; border:1px solid #e8eef2; border-radius:6px; }"
    )
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 10, 14, 4)
    layout.setSpacing(0)

    hdr = QLabel(title.upper())
    hdr.setStyleSheet(
        "font-size:10px;font-weight:700;color:#718096;letter-spacing:0.5px;"
        "border:none;padding-bottom:8px;"
    )
    layout.addWidget(hdr)

    sep = QFrame()
    sep.setFixedHeight(1)
    sep.setStyleSheet("background:#e8eef2;border:none;")
    layout.addWidget(sep)

    for i, (param, default, desc) in enumerate(rows):
        row = QFrame()
        row.setStyleSheet(
            "QFrame{border:none;background:" +
            ("#f8fafb" if i % 2 == 0 else "#ffffff") + ";}"
        )
        rl = QVBoxLayout(row)
        rl.setContentsMargins(0, 8, 0, 8)
        rl.setSpacing(3)

        # 第一行：参数名 + 默认值标签
        top = QFrame()
        top.setStyleSheet("border:none;background:transparent;")
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(2)

        name_lbl = QLabel(param)
        name_lbl.setStyleSheet(
            "font-family:'DM Mono',Consolas,monospace;font-size:12px;"
            "font-weight:600;color:#3182ce;border:none;background:transparent;"
        )
        name_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top_layout.addWidget(name_lbl)

        if default:
            def_lbl = QLabel(f"默认：{default}")
            def_lbl.setStyleSheet(
                "font-size:11px;color:#a0aec0;font-family:'DM Mono',Consolas,monospace;"
                "border:none;background:transparent;"
            )
            top_layout.addWidget(def_lbl)

        desc_lbl = QLabel(desc)
        desc_lbl.setStyleSheet(
            "font-size:12px;color:#4a5568;border:none;background:transparent;"
        )
        desc_lbl.setWordWrap(True)

        rl.addWidget(top)
        rl.addWidget(desc_lbl)
        layout.addWidget(row)

    # 底部间距
    bottom = QFrame()
    bottom.setFixedHeight(4)
    bottom.setStyleSheet("border:none;")
    layout.addWidget(bottom)

    return card


_SECTIONS = [
    ("基础参数", [
        ("上下文长度  -c",
         str(SERVER_DEFAULTS["context_size"]),
         f"模型单次可处理的最大 token 数。初始选项：{' / '.join(CONTEXT_SIZES)}，选择模型后按其上下文上限调整。"
         f"路由模式另有 {' / '.join(ROUTER_EXTRA_SIZES)}。Agent 场景建议至少 32K，系统提示、工具定义和多轮对话都会占用上下文。"),
        ("GPU 层数  --n-gpu-layers",
         SERVER_DEFAULTS["n_gpu_layers"],
         "由 llama-server 自动决定卸载到 GPU 显存的层数。0 = 纯 CPU；1~N = 指定卸载层数，适合显存不足时分担部分层。切换模型后数值上限自动按 block_count 更新。"),
        ("模型加载模式  -lm / --load-mode",
         SERVER_DEFAULTS["load_mode"],
         "控制模型文件的加载方式。" + "；".join([
             f"{mode} = {description}" for mode, description in LOAD_MODES.items()
         ]) + "。选择 auto 时不显式传参。"),
        ("并发数  -np",
         str(SERVER_DEFAULTS["parallel"]),
         f"同时处理的请求槽位数。选项：{' / '.join(PARALLEL_OPTIONS)}。启用统一 KV 池时多个 slot 共享缓存。上游默认 -1 为自动，启动器明确传入所选值。"),
        ("端口  --port",
         str(SERVER_DEFAULTS["port"]),
         "启动器明确传入端口，上游省略端口时默认使用 9931。若被其他程序占用，启动时会提示冲突，换一个未占用的端口即可。"),
        ("监听地址  --host",
         SERVER_DEFAULTS["host"],
         "127.0.0.1 = 仅本机访问（安全）；0.0.0.0 = 允许局域网内其他设备访问（需注意防火墙与安全风险）。"),
        ("模型别名  --alias",
         "留空（不传参）",
         "设置 API 使用的模型名称，例如 embeddinggemma2。留空使用模型默认名称。"),
        ("嵌入服务模式  --embedding / --embeddings",
         "关闭",
         "勾选后仅支持嵌入服务，适用于专用嵌入模型。通过 /v1/embeddings 获取向量，内置聊天面板不适用于此模式。"),
        ("池化方式  --pooling",
         f"{SERVER_DEFAULTS['pooling']}（由模型决定，不传参）",
         f"可选 {'、'.join(POOLING_MODES)}。mean 对 token 向量取平均；none 返回逐 token 向量，不能用于 /v1/embeddings。三项设置会自动保存，也会随预设保存和恢复；旧预设缺少三项时恢复默认。"),
        ("激活精度  --act-type",
         SERVER_DEFAULTS["act_type"],
         f"控制推理中间激活值的精度，可选 {'、'.join(ACT_TYPES)}。auto 不传参，上游默认 f32。"
         "旧引擎请选 auto。选择 bf16 时，仅模型和设备都支持的部分使用 bf16，其余使用 f32。"
         "此项不改变模型权重或 KV 缓存的精度。"),
    ]),
    ("KV Cache 与显存", [
        ("KV-K 量化  -ctk\nKV-V 量化  -ctv",
         f"{SERVER_DEFAULTS['cache_type_k']} / {SERVER_DEFAULTS['cache_type_v']}",
         f"K / V 缓存类型均可选 {'、'.join(CACHE_TYPES)}。浮点类型保留较高精度；量化类型可节省缓存空间，收益与模型和后端有关。"),
        ("统一 KV 池  -kvu",
         "开启（默认勾选）",
         "多个并发 slot 共享同一 KV 池。新版引擎默认启用 --kv-unified-preempt，池满时暂停最新请求，稍后重新计算。勾选后明确传入 --kv-unified，取消勾选传入 --no-kv-unified；分组未启用时交给上游决定（自动槽位时默认启用）。"),
        ("统一 KV 抢占  --kv-unified-preempt / --no-kv-unified-preempt",
         "跟随引擎（不传参）",
         "仅在统一 KV 池开启时可选。开启后池满时暂停最新请求，稍后重算。关闭时明确传入反向开关。"),
        ("KV 不放 GPU  --no-kv-offload",
         "关闭",
         "强制 KV Cache 保留在 CPU 内存，适合 GPU 显存极度紧张时牺牲速度换稳定性。"),
        ("Flash Attention  -fa",
         "auto",
         "分块计算注意力，减少显存读写次数，长上下文时速度提升显著。auto = 由 llama.cpp 自动判断；on = 强制开启；off = 强制关闭。部分模型架构（MLA、某些 GQA 变体）有兼容性问题时设为 off。"),
        ("Prompt Cache  --cache-prompt",
         "开启（默认勾选）",
         "缓存 system prompt 的 KV 状态，下次相同前缀时跳过重算。Agent 场景每轮共享相同 system prompt + 工具定义，开启后首 token 延迟大幅降低。"),
        ("缓存空闲 Slot  --cache-idle-slots",
         "开启（默认勾选）",
         "新任务到来时将空闲 slot 保存到 prompt cache；统一 KV 模式下随后清空该 slot。需要启用 cache-ram。"),
        ("磁盘缓存目录  -cdisk / --cache-disk",
         "留空禁用",
         "选择目录后可在重启后复用提示缓存。Cache RAM 为 0 时不传目录，-1 表示不限制内存缓存大小。"),
        ("Cache RAM 上限  --cache-ram",
         f"{SERVER_DEFAULTS['cache_ram']} MiB",
         "启用本组时明确传入缓存上限。未启用时，决策模型默认 0，其他模型默认 8192 MiB。-1 = 无上限，0 = 禁用；超出上限后旧缓存会被逐出。"),
    ]),
    ("推理速度", [
        ("线程数  -t",
         "-1（自动）",
         "CPU 推理线程数。-1 = 自动使用物理核心数。GPU 推理时影响较小；纯 CPU 推理时设为物理核心数（非超线程数）通常最优。"),
        ("Prompt 线程  -tb",
         "-1（同 -t）",
         "Prompt 预填充（prefill）阶段的线程数，独立于解码阶段线程数。-1 = 与 -t 相同。"),
        ("逻辑批大小  -b",
         "2048",
         "一次 prefill 处理的最大 token 批量（逻辑层）。较大值加快 prompt 处理速度，但占用更多内存。"),
        ("物理批大小  -ub",
         "512",
         "GPU 内核实际计算的批量大小，须 ≤ -b。较小值降低显存峰值，较大值提升吞吐量。"),
        ("HTTP 线程  --threads-http",
         "-1（自动）",
         "处理 HTTP 请求的线程数。高并发（-np > 4）时可适当提高，-1 = 自动。"),
        ("自动配置 MoE 缓存  --moe-cache-fit",
         "关闭",
         "按可用内存和 CPU 自动选择未指定的专家缓存、加载模式、线程数和批大小。命令中明确指定的值优先。"),
        ("CPU MoE 层数  --n-cpu-moe",
         "0（不传参），范围 0 ~ 模型层数",
         "让前 N 层 MoE 权重保留在 CPU，减少显存占用。0 = 不额外保留；1~N = 指定保留层数，切换模型后数值上限自动按 block_count 更新。数值越大越省显存但速度越慢。"),
        ("跳过预热  --no-warmup",
         "关闭",
         "跳过启动时的预热推理，加快启动速度，但首次实际请求可能稍慢（需 JIT 编译/缓存初始化）。"),
        ("上下文滑动  --context-shift",
         "关闭（与上游默认一致）",
         "控制无限文本生成中的上下文滑动。需要时勾选后传入 --context-shift，可配合 --keep 保护初始提示词。"),
        ("保护前缀  --keep <n>",
         "0",
         "配合 --context-shift，保护初始提示词中的 N 个 token。0 = 不保护，-1 = 保留全部初始提示词。"),
        ("轮询级别  --poll <0-100>",
         "50",
         "控制服务端等待新请求时的 CPU 轮询比例。0 = 纯睡眠（低 CPU 占用，延迟略高）；100 = 纯忙等（最低延迟，高 CPU 占用）；50 = 平衡默认值。低延迟场景可调高，后台运行可调低。"),
    ]),
    ("采样参数", [
        ("温度  --temp",
         f"{SERVER_DEFAULTS['temp']:.2f}，范围 0.0 ~ 2.0",
         "控制输出随机性。0 = 贪心解码（完全确定性）；0.6 = Agent 推荐值，减少格式错误；> 1.0 = 更随机发散。代码生成推荐 0.1~0.3，创意写作推荐 0.8~1.0。"),
        ("Top-K  --top-k",
         str(SERVER_DEFAULTS["top_k"]),
         "每步只从概率最高的 K 个候选 token 中采样。40 为常用值；0 = 关闭（不限制候选数量）。"),
        ("Top-P  --top-p",
         f"{SERVER_DEFAULTS['top_p']:.2f}，范围 0.0 ~ 1.0",
         "核采样（Nucleus Sampling）：从累计概率达 P 的最小候选集合中采样。0.90 = 覆盖概率最高的 90% 候选，比 0.95 更保守。"),
        ("Min-P  --min-p",
         f"{SERVER_DEFAULTS['min_p']:.2f}，范围 0.0 ~ 1.0",
         "过滤概率低于「最高 token 概率 × Min-P」的候选，有效减少低质输出。0.05 为推荐值，可与 Top-P 联合使用。"),
        ("重复惩罚  --repeat-penalty",
         f"{SERVER_DEFAULTS['repeat_penalty']:.2f}，范围 0.5 ~ 2.0",
         "对已出现的 token 施加惩罚以抑制重复。1.0 = 不惩罚；1.1 = 推荐值，防止生成重复内容；1.3+ 会导致输出刻意回避已用词汇。"),
        ("存在惩罚  --presence-penalty",
         f"{SERVER_DEFAULTS['presence_penalty']:.2f}，范围 0.0 ~ 2.0",
         "惩罚已经出现过的 token，与出现次数无关。0.0 = 禁用；提高后会鼓励模型更换用词或话题。"),
        ("频率惩罚  --frequency-penalty",
         f"{SERVER_DEFAULTS['frequency_penalty']:.2f}，范围 0.0 ~ 2.0",
         "按 token 已出现次数施加惩罚，出现越多惩罚越强。0.0 = 禁用；适合抑制高频词反复出现。"),
        ("随机种子  -s",
         "-1（随机）",
         "固定随机种子以复现相同输出。-1 = 每次使用随机种子，结果不可复现。"),
        ("最大生成长度  -n",
         "-1（无限）",
         "单次生成的最大 token 数。-1 = 不限制（受上下文长度约束）；正数 = 硬截断，适合控制输出长度或成本。"),
        ("忽略 EOS  --ignore-eos",
         "关闭",
         "忽略模型输出的终止符（EOS token），强制继续生成直到达到最大长度。调试或测试场景使用，正常对话不建议开启。"),
    ]),
    ("聊天模板与思考 / 推理", [
        ("聊天模板文件  --chat-template-file",
         "空（使用模型内置模板）",
         "从文件读取自定义 Jinja 聊天模板。适用于模型元数据缺少模板，或需要使用特定提示词格式的场景。"),
        ("Jinja 模板  --jinja / --no-jinja",
         "开启（默认勾选）",
         "控制 llama-server 是否启用 Jinja 模板引擎。关闭后传入 --no-jinja；使用自定义聊天模板和 Tool Calling 时应保持开启。"),
        ("思考模式  -rea / --reasoning",
         "auto，选项：auto / on / off",
         "控制模型的链式思考（Chain-of-Thought）行为。auto = 模型自行决定；on = 强制开启 CoT；off = 禁用思考过程。适用于 DeepSeek-R1 等支持思考模式的模型。"),
        ("思考格式  --reasoning-format",
         "auto，选项：auto / none / deepseek / deepseek-legacy",
         "none = 思考内容保持未解析状态并留在 message.content；deepseek = 抽取到 message.reasoning_content；deepseek-legacy = 保留 content 中的 <think> 标签，同时填写 reasoning_content。"),
        ("思考预算  --reasoning-budget",
         "-1（不限），0 = 不思考",
         "限制思考阶段的 token 预算。-1 = 不限制；0 = 立即结束思考；正数 = token 预算。此参数与是否启用思考模式分别控制。"),
    ]),
    ("多模态", [
        ("自动加载 mmproj  --mmproj-auto / --no-mmproj",
         "开启（默认）",
         "自动使用可用的多模态投影文件。关闭后传入 --no-mmproj；手动指定的 mmproj 文件不受此开关影响。"),
        ("视觉编码器放 GPU  --mmproj-offload / --no-mmproj-offload",
         "开启",
         "将 mmproj 视觉投影模型卸载到 GPU 加速图像编码。显存不足时关闭可回退到 CPU，但速度会明显下降。"),
        ("最小视觉 Token  --image-min-tokens\n最大视觉 Token  --image-max-tokens",
         "不限制",
         "图像编码后映射到的 token 数量范围。较小值加快处理但损失图像细节；较大值精度更高但消耗更多上下文长度和计算资源。"),
    ]),
    ("安全与访问控制", [
        ("API Key  --api-key",
         "空（无鉴权）",
         "设置后，客户端请求须携带 Authorization: Bearer <key> 请求头。仅本机访问（127.0.0.1）时可留空；局域网访问时强烈建议设置以防止未授权使用。"),
        ("超时秒数  --timeout",
         f"{SERVER_DEFAULTS['timeout']} 秒（默认）",
         "服务器读写超时时间。默认不额外传参；旧预设中的 1200 秒等非默认值仍会明确传入 --timeout。"),
        ("Prometheus 监控  --metrics",
         "关闭",
         "暴露 /metrics 端点，供 Prometheus 抓取延迟、吞吐量、KV Cache 命中率等指标，用于生产环境监控。"),
        ("Slots 端点  --slots",
         "开启",
         "暴露 /slots 端点，可实时查看各并发槽位的当前状态（空闲 / 处理中 / 等待）。取消勾选会传入 --no-slots。"),
        ("WUI 工具  --tools all",
         "关闭",
         "启用内置代理工具，包括读取、搜索、写入文件和执行 Shell 命令。勾选「启动WUI工具」后传入 --tools all；监听非回环地址时默认需要 API 密钥。上游默认不启用工具，并会默认将 CORS 来源限制为 localhost。"),
    ]),
    ("投机解码", [
        ("投机类型  --spec-type",
         "none，选项见下拉框",
         "选择投机解码类型。可选 draft-dflash、draft-dspark、draft-dflash2、draft-lilicorr 等；none = 关闭，draft-* 使用草稿模型，ngram-* 使用 n-gram 规则。上游支持逗号分隔多个类型，当前界面选择单一类型。"),
        ("最大草稿数  --spec-draft-n-max",
         "3，范围 1 ~ 64",
         "每轮最多接受的草稿 token 数。数值越大理论吞吐越高，但草稿质量不足时可能增加回退开销。"),
        ("最小草稿数  --spec-draft-n-min",
         "0，范围 0 ~ 64",
         "每轮至少尝试的草稿 token 数。0 表示不强制最低数量，适合保持默认策略。"),
        ("分割概率  --spec-draft-p-split",
         "0.10，范围 0.0 ~ 1.0",
         "控制草稿分支拆分概率。保持默认通常更稳，只有在调优投机解码吞吐时再调整。"),
        ("最小概率  --spec-draft-p-min",
         "0.00，范围 0.0 ~ 1.0",
         "过滤低概率草稿 token 的阈值。0.0 = 不额外过滤；调高可减少低质量草稿。"),
        ("草稿模型  -md",
         "空",
         "指定 draft 模型 GGUF 路径。使用 draft-* 投机类型时通常需要填写；留空则不传入 -md。"),
    ]),
    ("路由模式（多模型）", [
        ("模型目录  --models-dir",
         "空（关闭）",
         "勾选左侧面板「路由模式」后选择模型目录，服务器自动扫描目录中的 GGUF 文件。请求中指定 \"model\" 字段路由到对应模型，/v1/models 列出所有可用模型。上下文长度选项自动扩展至 256K。"),
    ]),
    ("待实现参数", [
        ("输出格式约束  --grammar / --json-schema",
         "—",
         "约束模型输出必须符合指定的 GBNF 语法或 JSON Schema，确保结构化输出。需文本输入区 UI 支持，计划在后续版本实现。"),
        ("推理预算提示  --reasoning-budget-message",
         "—",
         "思考预算用完时自动注入给模型的提示语，引导模型基于已有思考作出总结回答。"),
    ]),
]


class GuidePanel(QWidget):
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(10)

        title = QLabel("参数指南")
        title.setStyleSheet(
            "font-size:15px;font-weight:700;color:#2d3748;padding-bottom:2px;border:none;"
        )
        layout.addWidget(title)

        subtitle = QLabel(
            "依据 docs/LLaMA.cpp HTTP Server.md 同步（2026-12-20）。此处默认值为启动器界面值。"
            "按 Ctrl+K 在左侧搜索参数名或命令行选项。搜索时可预览未启用的分组，勾选后才会传入命令行。"
        )
        subtitle.setStyleSheet("font-size:12px;color:#718096;border:none;padding-bottom:4px;")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        for sec_title, rows in _SECTIONS:
            layout.addWidget(_section(sec_title, rows))

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll)
