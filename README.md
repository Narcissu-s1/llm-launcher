<div align="center">
  <img src="assets/icon.png" width="80" alt="LLM Launcher" />
  <h1 align="center">LLM Launcher</h1>
  <p align="center">
    本地大语言模型一键启动器 ·
    可视化配置 llama.cpp ·
    内置聊天测试与运行时监控
  </p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.10%2B-blue?logo=python" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/PySide6-6.5%2B-41CD52?logo=qt" alt="PySide6" />
    <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4?logo=windows" alt="Windows" />
    <img src="https://img.shields.io/github/license/Narcissu-s1/llm-launcher" alt="MIT License" />
    <img src="https://img.shields.io/github/v/release/Narcissu-s1/llm-launcher?label=Release" alt="GitHub Release" />
    <img src="https://img.shields.io/badge/llama.cpp-%E2%89%A5b4467-FF6F00" alt="llama.cpp" />
  </p>
</div>

---

## v1.3.1 更新亮点

- **环境隔离与依赖锁定** — 使用 uv 管理 Python 和项目虚拟环境，源码运行、测试和构建共享可重建的依赖清单。
- **构建入口统一** — 启动与编译脚本使用项目环境，构建工具不再依赖全局 Python 安装路径。
- **模型加载模式** — 支持选择 llama.cpp 的模型加载方式，默认保留引擎自动选择行为。

---

## v1.3.0 更新亮点

- **新版引擎兼容** — 兼容新版 llama.cpp 的 `listening on` 启动日志，服务就绪后不再一直显示“启动中”
- **聊天模板与推理控制** — 新增聊天模板文件、推理模式与推理格式参数，并在参数指南中说明用途
- **多模态参数完善** — 可控制 mmproj 自动发现与 offload；默认保持 llama.cpp 的启用语义
- **内置聊天增强** — 助手回答支持标题、列表、代码、链接等基础 Markdown 渲染
- **界面与启动优化** — 将 Jinja 聊天模板选项归入聊天模板区域，并提供可直接运行 `main.py` 的启动脚本

---

## 界面预览

<div align="center">
  <img src="img/main.png" width="90%" alt="主界面" />
  <br/>
  <b>📋 主界面</b> — 参数配置与服务控制
  <br/><br/>
  <table>
    <tr>
      <td align="center"><img src="img/model_library.png" width="100%" alt="模型库" /></td>
      <td align="center"><img src="img/chat.png" width="100%" alt="聊天面板" /></td>
      <td align="center"><img src="img/model_download.png" width="100%" alt="下载面板" /></td>
    </tr>
    <tr>
      <td align="center"><b>📚 模型库</b> — 一键切换</td>
      <td align="center"><b>💬 内置聊天</b> — 即用即测</td>
      <td align="center"><b>⬇️ 搜索下载</b> — 多源下载</td>
    </tr>
  </table>
</div>

---

## 功能一览

<div align="center">

| | | |
|---|---|---|
| 🖥️ **模型选择**<br/>文件浏览器选择 .gguf，自动检测 mmproj | 🔄 **路由模式**<br/>多模型路由启动，支持 256K 上下文 | ⚙️ **参数配置**<br/>基础参数 + 30+ 高级参数分组折叠 |
| 🚀 **启停管理**<br/>一键启动/停止，状态实时反馈 | 📊 **进程监控**<br/>实时显示 CPU、内存、GPU 和显存占用 | 📚 **模型库**<br/>扫描目录，展示参数量/量化/架构 |
| ⬇️ **搜索下载**<br/>HF / HF 镜像 / ModelScope 多源 | 💬 **内置聊天**<br/>直接测试 API，支持图片多模态 | 🏎️ **性能测试**<br/>llama-bench 基准测试，多模型对比 |
| 💾 **预设管理**<br/>通用/模型专属预设，支持 JSON 导入导出 | 🪟 **系统托盘**<br/>最小化到托盘，右键快速操作 | 🔛 **开机自启**<br/>一键设置 Windows 开机启动 |
| 🌐 **WUI 工具**<br/>启用 llama-server Web 工具界面 | 🆕 **在线更新**<br/>后台检查 GitHub Releases | 🧩 **MoE / 投机解码**<br/>CPU MoE 层与草稿模型配置 |

</div>

---

## 🚀 快速开始

### 获取程序

从 [发布页](https://github.com/Narcissu-s1/llm-launcher/releases) 下载并完整解压 Windows 发行包，保留同目录的依赖和资源，运行 `llm-launcher.exe`。**无需安装 Python 环境**。

**前置条件：**
- ✅ Windows 10/11
- ✅ [llama.cpp](https://github.com/ggml-org/llama.cpp) 已编译（含 `llama-server.exe` 和 `llama-bench.exe`）
- ✅ 至少一个 `.gguf` 格式的模型文件

### 基本使用流程

```mermaid
flowchart LR
  A[🎯 选择模型] --> B[⚙️ 调整参数]
  B --> C[🚀 点击启动]
  C --> D[⏳ 等待状态变绿]
  D --> E[💬 开始对话]
```

**详细步骤：**

1. **选择模型** — 左侧面板「模型文件」→ 点击「浏览」→ 选择 `.gguf` 文件
2. **（可选）设置 llama.cpp 目录** — 如果 `llama-server.exe` 不在 PATH 中，需指定目录
3. **调整参数** — 基础参数通常保持默认即可
4. **启动** — 点击「启动」按钮，日志面板显示服务器输出
5. **等待就绪** — 左侧状态线变绿后，在「聊天」面板对话或用浏览器访问默认地址 `http://127.0.0.1:8080`。勾选「启动后打开浏览器」才会自动打开 Web UI。若页面先于服务就绪打开，请在就绪后刷新。
6. **停止** — 点击「停止」按钮

### 路由模式（多模型）

> [!TIP]
> 路由模式下同时加载多个模型，请求时通过 `"model"` 字段路由到对应模型。

勾选左侧面板「路由模式」→ 选择模型文件所在的上一级目录 → 启动。服务器自动扫描目录中的 GGUF 模型，通过 `--models-dir` 以路由模式启动。

- 请求中指定 `"model"` 字段路由到对应模型
- `/v1/models` 列出所有可用模型及其状态
- 路由模式下上下文长度选项自动扩展至 256K

### 嵌入模型服务

选择专用嵌入模型后，在“基础参数”中填写模型别名，勾选“嵌入服务模式”，并选择模型要求的池化方式。
EmbeddingGemma 示例配置：别名 `embeddinggemma2`、池化 `mean`、上下文 `2048`、并发 `1`、监听 `127.0.0.1:8080`。
勾选“推理速度”分组，将逻辑批大小和物理批大小都设为 `2048`。启动后通过 `/v1/embeddings` 获取向量，内置聊天面板不适用于此模式。

模型别名、嵌入服务开关和池化方式会自动保存，也支持通用和模型专属预设的保存、回填及导入导出。
默认别名为空、嵌入模式关闭、池化为 `auto`，不会额外传参。加载缺少这三个字段的旧预设时，这三项恢复默认。

### 搜索与下载模型

在「下载」Tab 输入关键词 → 选择数据源（HuggingFace / HF 镜像 / ModelScope）→ 点击「搜索」。返回下载量前 50 的仓库，双击结果自动填入仓库 ID，再点击「扫描」获取文件列表。

### 从源码运行（开发者）

项目使用 uv 管理 Python 和项目内的 `.venv`，无需使用全局 Python 或手动激活环境。
先按 [uv 官方说明](https://docs.astral.sh/uv/getting-started/installation/) 安装 uv，再打开新的 PowerShell，在项目目录执行：

```powershell
# 按锁文件安装运行与开发依赖，同时下载固定版本的 Python
uv sync --locked

# 启动，也可以双击 start.cmd
uv run --locked main.py

# 测试
uv run --locked python -m pytest

# 打包，也可以双击 C编译.bat
uv run --locked --group build python scripts/build.py
```

`pyproject.toml` 声明依赖，`uv.lock` 锁定版本，`.python-version` 固定开发用 Python。
运行依赖与开发依赖默认安装，构建依赖通过 `--group build` 安装。项目只使用 uv 管理的 Python。
测试临时文件写入项目 `.pytest_cache/tmp`，每次 pytest 运行会重建该专用目录。

```powershell
# 添加依赖；测试工具使用 uv add --dev，构建工具使用 uv add --group build
uv add 包名

# 显式更新某个依赖，测试通过后提交新的锁文件
uv lock --upgrade-package 包名
uv sync --locked

# 按需导出给 pip 使用，不手工维护第二份清单
uv export --locked --no-dev --format requirements.txt --output-file requirements.txt
```

提交项目配置和锁文件，不提交 `.venv`。环境迁移、验证结果及人工验收步骤见
[uv 环境记录](docs/environment-uv.md)。

> [!NOTE]
> 首次启动会自动在程序目录创建 `config.yaml` 配置文件。

---

## ⚙️ 参数说明

### 基础参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| 端口 | 8080 | HTTP 服务监听端口 |
| 上下文长度 | 32768 | 模型单次处理的最大 token 数 |
| GPU 层数 | auto | 由 llama-server 决定卸载层数；手动数值为 0=纯 CPU，1~N=指定卸载层数 |
| 模型加载模式 | auto | `-lm` / `--load-mode`；可选 auto、none、mmap、mlock、mmap+mlock、dio，默认 auto 交给 llama-server 自动选择 |
| 并发数 | 1 | 同时处理的请求数；启用统一 KV 池时多个 slot 共享缓存，上游默认 -1（自动） |
| 监听地址 | 127.0.0.1 | 仅本机访问；改为 0.0.0.0 允许局域网 |

### 高级参数

高级参数按分组显示，**未勾选的分组不传入命令行**，由 llama.cpp 使用内置默认值。勾选后即使没有修改数值，启动器也可能传入界面值。

内置「参数指南」显示启动器的界面默认值，离线可用。如需查看引擎默认值，请运行对应版本的 `llama-server --help`。2026-12-15 同步所用的本地快照 `docs/LLaMA.cpp HTTP Server.md` 和完整参数指南 `docs/llama-server-参数指南.html` 未随 Git 仓库提供。已有完整指南时，可直接在浏览器中打开，搜索参数并查看新增、弃用和移除标记。

启动器显式使用端口 8080，上游默认端口为 9931。控制面板支持含 `f8_e4m3` 在内的 10 种 K/V 缓存类型，投机解码补入 `draft-dflash2` 和 `draft-lilicorr`。启用 KV 分组时明确传入缓存上限，未启用时决策模型默认禁用该缓存，其他模型默认 8192 MiB。控制面板支持 `--cache-ram -1`（无上限）、`0`（禁用）和 `--keep -1`（保留全部初始提示词）。统一 KV 开关明确传参；`reasoning-format=none` 可正常保存并传入。上下文滑动默认关闭，读写超时默认 3600 秒，旧预设显式设置的值继续生效。采样组启用后，界面默认的温度 0.6、Top-P 0.9、重复惩罚 1.1 会明确传参。

| 分组 | 包含参数 |
|------|----------|
| 🧠 KV Cache 与显存 | KV 量化、统一 KV 池、Flash Attention、Prompt Cache 等 |
| ⚡ 推理速度 | 线程数、批大小、HTTP 线程、预热控制 |
| 🧩 MoE 与投机解码 | CPU MoE 层数、草稿模型文件 |
| 🎯 采样参数 | 温度、Top-K/P、Min-P、重复/存在/频率惩罚、随机种子 |
| 🤔 聊天模板与思考/推理 | 自定义聊天模板文件、思考模式开关、格式、预算（用于 DeepSeek-R1 等模型） |
| 🖼️ 多模态 | mmproj 自动加载、视觉编码器 GPU 卸载、图像 token 范围 |
| 🔒 安全与访问控制 | API Key、超时、监控端点 |

> 详细的参数说明请在软件内点击右上角「参数指南」按钮查看。

---

## 💾 预设管理

- **保存** — 调整好参数后点击「保存」→ 输入预设名称
- **载入** — 从下拉列表选择预设 → 点击「载入」
- **导入/导出** — JSON 格式，方便在不同机器间迁移配置
- **模型专属预设** — 在模型库中为当前模型保存参数，切换到该模型时自动应用

配置文件通过临时文件和原子替换写入；若检测到损坏的 YAML，程序会保留带时间戳的 `.broken-*` 备份并恢复默认配置。

---

## 🆕 在线更新

程序启动后会在后台检查本仓库的 GitHub Releases。发现新版本时，状态栏会显示版本号和下载链接；检查失败不会影响启动，程序也不会自动下载或覆盖现有文件。

---

## 🏎️ 性能测试 (Bench)

「Bench」Tab 基于 llama.cpp 自带的 `llama-bench.exe`，可对模型进行标准化基准测试。

### 使用流程

1. **添加模型** — 从模型库下拉选择 → 点击「添加到列表」（可添加多个模型进行对比）
2. **配置参数** — 设置历史缓存、输入长度、生成长度、Batch Size、GPU 层数等
3. **运行** — 点击「运行」，下方实时输出测试日志
4. **查看结果** — md 格式会自动解析为汇总表格，显示 prompt 处理速度和生成速度

### 参数组合示例

| 场景 | ngl | -d | -p | -n | 说明 |
|------|-----|----|----|----|----|
| 纯生成速度 | 99 | 0 | 512 | 128 | 测试模型的解码速度 |
| 长上下文影响 | 99 | 0,32768 | 1024 | 256 | 对比有无历史缓存时的速度差异 |
| CPU vs GPU | 0,99 | 0 | 512 | 128 | 对比纯 CPU 和全 GPU 的速度差距 |
| KV 量化对比 | 99 | 0 | 512 | 128 | 分别设 f16 和 q8_0 对比显存与速度 |

---

## ❓ 常见问题

> [!WARNING]
> **显存不足 (OOM)** — 降低上下文长度 → 减少 GPU 层数 → KV 量化 q8_0 → 关闭 Flash Attention

> [!TIP]
> **输出重复** — 增大重复惩罚（默认 1.10）或增大检查窗口 `--repeat-last-n`

| 问题 | 解决方案 |
|------|----------|
| **长对话截断** | 开启「上下文滑动」或增大上下文长度 |
| **端口被占用** | 换一个端口，或关闭占用该端口的程序 |
| **找不到 llama-server** | 在左侧面板指定 llama.cpp 目录，或将 llama-server.exe 所在目录加入 PATH |
| **路由模式启动失败** | 确认模型目录存在且包含 .gguf 文件，llama.cpp 版本需支持 `--models-dir`（2025-11 之后） |
| **搜索无结果** | 检查网络连接；HF 镜像源可切换至 HuggingFace；ModelScope 搜索结果可能不含 GGUF 标注，需手动确认 |
| **局域网无法访问** | 监听地址改为 `0.0.0.0`，检查防火墙，建议设置 API Key |
| **模型加载慢** | 使用 SSD 存放模型文件。加载模式默认由引擎自动选择，设备支持时可对比 mmap 的加载速度 |

---

## 🔧 技术栈

<div align="center">

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&style=for-the-badge)
![PySide6](https://img.shields.io/badge/PySide6-Qt6-41CD52?logo=qt&style=for-the-badge)
![llama.cpp](https://img.shields.io/badge/llama.cpp-%E2%89%A5b4467-FF6F00?style=for-the-badge)
![psutil](https://img.shields.io/badge/psutil-process-0D597F?style=for-the-badge)
![huggingface-hub](https://img.shields.io/badge/huggingface--hub-model%20download-FFD21E?style=for-the-badge)

</div>

---

## 📁 项目结构

```
llm-launcher/
├── main.py                      # 入口文件
├── core/
│   ├── config.py                # 配置读写 (ConfigStore)
│   ├── config_preset.py         # 预设导入/导出
│   ├── updater.py               # GitHub Release 更新检查
│   ├── _version.py              # 应用版本号
│   ├── process_manager.py       # llama-server 进程管理（含路由模式）
│   ├── model_library.py         # 模型扫描与 GGUF 解析
│   ├── model_resolver.py        # llama-server 路径查找
│   ├── hf_downloader.py         # HuggingFace / ModelScope 下载与搜索
│   └── events.py                # 事件总线
├── ui/
│   ├── app.py                   # 主窗口布局
│   ├── control_panel.py         # 左侧控制面板
│   ├── parameter_options.py     # 控件与内置指南共用选项
│   ├── log_panel.py             # 日志面板
│   ├── bridge.py                # 事件桥接 (QObject 信号)
│   ├── confirm_dialog.py        # 确认对话框
│   └── widgets/
│       ├── chat_panel.py        # 聊天测试面板
│       ├── monitor_panel.py     # 运行时监控面板
│       ├── model_library_panel.py # 模型库面板
│       ├── download_panel.py    # 下载面板
│       ├── bench_panel.py       # 性能测试面板
│       ├── param_groups.py      # 高级参数分组组件
│       ├── guide_panel.py       # 参数指南面板
│       ├── usage_guide_panel.py # 使用指南面板
│       └── tray_icon.py         # 系统托盘图标
├── assets/                      # 图标、主题等资源
├── scripts/                     # 构建、资料查询、手册同步与项目检查
├── docs/                        # 开发说明及本地设计资料
└── tests/                       # 单元测试
```

---

## 📦 编译打包

项目通过 Nuitka 生成独立目录，目标机器无需另装 Python。

```bash
# 使用项目内置编译脚本
C编译.bat
```

请分发完整的 `dist/main.dist/` 目录，保留程序、依赖、资源和 `LICENSE`。首次启动 `llm-launcher.exe` 会生成配置，分发时请排除个人配置、缓存与日志。

---

## 🌐 相关资源

- [llama.cpp 官方仓库](https://github.com/ggml-org/llama.cpp)
- [GGUF 模型格式说明](https://github.com/ggml-org/ggml/blob/master/docs/gguf.md)
- [HuggingFace GGUF 模型](https://huggingface.co/models?sort=trending&search=gguf)

---

<div align="center">
  <sub>用 ❤️ 和 🤖 构建 | Licensed under MIT</sub>
</div>
