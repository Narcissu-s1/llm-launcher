"""启动器控件与内置指南共用的选项，无需在运行时读取外部手册。"""

from core.config import DEFAULT_CONFIG

SERVER_DEFAULTS = DEFAULT_CONFIG["server"]
CONTEXT_SIZES = ("2048", "4096", "8192", "16384", "32768")
ROUTER_EXTRA_SIZES = ("65536", "131072", "262144")
PARALLEL_OPTIONS = ("1", "2", "4", "8")
POOLING_MODES = ("auto", "none", "mean", "cls", "last", "rank")
ACT_TYPES = ("auto", "f32", "bf16")
CACHE_TYPES = ("f16", "f32", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1")
LOAD_MODES = {
    "auto": "自动选择",
    "none": "不使用特殊加载",
    "mmap": "内存映射",
    "mlock": "锁定在 RAM",
    "mmap+mlock": "同时启用两者",
    "dio": "可用时使用 DirectIO",
}
