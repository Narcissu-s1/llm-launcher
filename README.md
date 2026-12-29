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

## v1.5.0 更新亮点

- **参数搜索与命令预览** — 按 `Ctrl+K` 搜索中文名称或命令行参数。启动前可核对和复制 Windows 命令行，预览会隐藏 API Key。
- **日志与聊天** — 按 `Ctrl+F` 在日志中双向查找。向上回看日志或聊天记录时保留阅读位置，流式回答首片立即显示，后续内容合并刷新。
- **运行状态与资源趋势** — 状态栏显示正在运行的模型、上下文和并发数，支持一键复制本机 API 地址。监控卡片显示近期负载曲线和多卡显存明细。
- **启动与切换** — 指南首次打开时再加载，扫描 GGUF 时跳过无关的大数组。切换预设时清除上一个预设遗留的高级选项。

---

## v1.4.0 更新亮点

- **自动调优** — 原 Bench 页改为自动调优，可单独测试一个参数，也可依次搜索。支持设置最低空闲显存、每路上下文和并发需求，默认优先提高持续生成速度。
- **验证和应用** — 对候选配置进行独立复测，显示实际 GPU 卸载层数与显存余量。通过验证后可以回填、撤销或另存预设。
- **嵌入模型与缓存** — 支持嵌入服务、池化模式和模型别名，补充 KV 缓存、会话缓存与投机解码控制。

旧预设中的投机类型 `none` 现在会明确关闭投机解码。希望只指定草稿模型并由引擎选择方法时，请改用 `auto`。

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
  <img src="img/console.png" width="90%" alt="搜索缓存参数、查看服务日志和资源趋势" />
  <br/>
  <b>📋 主界面</b> — 参数搜索、日志和资源趋势（模拟数据）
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
| ⬇️ **搜索下载**<br/>HF / HF 镜像 / ModelScope 多源 | 💬 **内置聊天**<br/>直接测试 API，支持图片多模态 | 🏎️ **自动调优**<br/>实测当前模型，验证参数收益并一键回填 |
| 💾 **预设管理**<br/>通用/模型专属预设，支持 JSON 导入导出 | 🪟 **系统托盘**<br/>最小化到托盘，右键快速操作 | 🔛 **开机自启**<br/>一键设置 Windows 开机启动 |
| 🌐 **WUI 工具**<br/>启用 llama-server Web 工具界面 | 🆕 **在线更新**<br/>后台检查 GitHub Releases | 🧩 **MoE / 投机解码**<br/>CPU MoE 层与草稿模型配置 |

</div>

---

## 🚀 快速开始

### 获取程序

从 [发布页](https://github.com/Narcissu-s1/llm-launcher/releases) 下载并完整解压 Windows 发行包，保留同目录的依赖和资源，运行 `llm-launcher.exe`。**无需安装 Python 环境**。

**前置条件：**
- ✅ Windows 10/11
- ✅ [llama.cpp](https://github.com/ggml-org/llama.cpp) 已编译（含 `llama-server.exe` 和运行库，调优辅助工具可选）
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

### 快速定位与核对

- **查参数**。按 `Ctrl+K`，输入「物理批大小」、`-ub` 或 `--ubatch-size` 都能找到同一行。高级分组未启用时，搜索只显示匹配项。勾选分组后即可编辑。在左侧按 `Esc` 清除搜索。
- **查命令**。点「命令预览」查看下次启动使用的 Windows 命令行。预览和复制都会隐藏 API Key。引擎或模型尚未选择时，预览会注明占位内容。
- **查日志**。在日志页按 `Ctrl+F`，用 `Enter` 和 `Shift+Enter` 切换匹配项，按 `Esc` 退出。向上滚动后可停留阅读，点「回到底部」恢复跟随。保留最近 5000 行，「复制」包含留存的全部日志。
- **接入客户端**。服务就绪后，状态栏显示启动时的模型、上下文和并发数。点「复制 API 地址」取得本机地址，例如 `http://127.0.0.1:8080/v1`。编辑下一次启动的设置不会改变这个地址。
- **看负载**。监控图保留最近 48 次采样，窗口隐藏时暂停采样。多张 NVIDIA 显卡取最高可用利用率，显存读数齐全时合计，悬停可看各卡数据。缺少读数时显示「—」。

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

# 运行测试并列出跳过原因、最慢的 5 项
uv run --locked python -m pytest -q -rs --durations=5

# 打包，也可以双击 C编译.bat
uv run --locked --group build python scripts/build.py
```

`pyproject.toml` 声明依赖，`uv.lock` 锁定版本，`.python-version` 固定开发用 Python。
运行依赖与开发依赖默认安装，构建依赖通过 `--group build` 安装。项目只使用 uv 管理的 Python。
测试默认在离屏窗口运行，无需模型或 GPU。每次 pytest 运行会重建专用目录 `.pytest_cache/tmp`。
只改一个模块时可先指定文件，例如 `uv run --locked python -m pytest -q tests/test_autotune_engine.py`。
详见[测试范围和可选的文档交互检查](docs/environment-uv.md#测试流程)。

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
| 激活精度 | auto | `auto` 不传参，兼容旧引擎。支持 `--act-type` 的引擎可指定 `f32` 或 `bf16`，无法使用 `bf16` 的部分仍用 `f32` |

### 高级参数

勾选需要调整的分组，未勾选的分组沿用引擎默认设置。点击软件右上角的**「参数指南」**，可查看各项参数的用途、默认值和使用方法。

| 分组 | 主要用途 |
| --- | --- |
| KV Cache 与显存 | 管理缓存和显存占用 |
| 推理速度 | 调整线程、批处理和 MoE 资源分配 |
| 采样参数 | 控制输出的随机性和重复程度 |
| 聊天模板与思考/推理 | 设置对话格式和思考方式 |
| 多模态 | 配置视觉模型和图像处理 |
| 安全与访问控制 | 管理访问密钥、请求超时和监控 |
| 投机解码 | 选择解码策略和草稿模型，加快生成速度 |

---

## 💾 预设管理

- **保存** — 调整好参数后点击「保存」→ 输入预设名称
- **载入** — 从下拉列表选择预设 → 点击「载入」
- **导入/导出** — JSON 格式，方便在不同机器间迁移配置
- **模型专属预设** — 在模型库中为当前模型保存参数，切换到该模型时自动应用

载入预设时，只启用预设中有对应字段的高级分组。预设未指定有效监听地址时，会恢复为仅本机访问（`127.0.0.1`）。需要局域网访问时，请明确选择监听地址并核对 API Key。点击「命令预览」可查看传给引擎的参数。

配置文件通过临时文件和原子替换写入；若检测到损坏的 YAML，程序会保留带时间戳的 `.broken-*` 备份并恢复默认配置。

---

## 🆕 在线更新

程序启动后会在后台检查本仓库的 GitHub Releases。发现新版本时，状态栏会显示版本号和下载链接；检查失败不会影响启动，程序也不会自动下载或覆盖现有文件。

---

## 🏎️ 自动调优

1. 在左侧选择单个 GGUF 生成模型。调优读取面板上的当前值，未保存的设置也会生效。
2. 默认优化**持续生成速度**，也可选首段正文等待、整次请求耗时或并发总吞吐。生成和吞吐测试可选对话、长文或代码负载。
3. 选「只调一项」查看单个参数各档表现，或选「依次调优」，展开参数列表勾选和锁定。每次以当前起点为对照，只改一个参数。实际只有部分层上卡时优先调 GPU 层数。标准档每项最多试 3 个新值，整轮另有 2 次条件回访。快速档分别为 1 和 0，深入档为 5 和 4。单项模式无跨参数回访。
4. 设置最低空闲显存、每路最低容量及实际并发请求数。容量和并发的 0 表示沿用，显存的 0 表示不限。单卡可换算最多整卡占用。展开「测试设置」可限定总时间、每路完成时间、输入输出长度和 KV 精度。默认保留精度，调 K 或 V 时要先允许试 Q8 或进一步压缩。
5. 点击「开始调优」。日常服务正在运行时会先询问是否暂停，结束后按原配置恢复。可提前结束探索进入复测，也可取消。隐藏到托盘后测试继续，退出启动器会终止测试。
6. 查看逐项说明和原配置与候选的独立对照。通过验证后可「应用到启动面板」或「另存为预设」。应用后从左侧启动服务才会生效，可撤销上次应用。改变缓存精度或投机解码设置时单独确认质量风险。

**一次典型的单项测试**可以选择「持续生成速度」和「GPU 卸载层数」，保留原有每路容量及请求路数，按显卡情况填写显存余量。若想比较多轮缓存，选择提示缓存或内存缓存，程序会生成带相同前缀、槽位替换和历史重访的对应负载。加载速度、缓存命中、草稿接受率等作为单独的参考信息。

投机方法和草稿模型均勾选时，程序会检查本地文件的配套关系，符合条件才尝试使用。未确认配套关系时请在左侧明确选择，不自动下载。类型 `auto` 允许由引擎根据草稿文件选择方法，`none` 明确关闭，即使保留了草稿路径也不会加载该文件。旧预设若希望仅指定文件即使用草稿，请选择 `auto`。

调优固定每路输入、目标输出和实际请求路数。自然对话单独测正文等待。单路生成速度取服务端计时，多路生成速度取各路中位数，并发总吞吐按整批输出量和墙钟时间计算。容量验收同时填充要求的各路，每路预留 2 个 token。硬性显存限制核对实际参与的 NVIDIA 设备及整卡采样最低余量，无法映射或采样就不推荐。

最终用新样本正序、倒序复测。两轮都改善，配对收益中位数超过 3% 和两倍基线变异系数，才判为提速。固定每轮三对时，若已有两对未改善，可以提前判负。次要指标恶化超过 10% 时提示取舍。原配置达不到要求时只报告可用性。未完成验证的配置不能应用。

| 后台工具 | 用途 |
|---|---|
| `llama-server` | 必需。隔离端口和认证，测基线、真实请求及最终复测 |
| `llama-fit-params` | 显存紧张时估算可用的 GPU 层数 |
| `llama-bench` | 合并同一参数的多档单请求对照 |
| `llama-batched-bench` | 按固定负载预筛同一参数的并发候选 |
| `server-bench.py` | 复用临时服务完成较大批量的合成并发请求 |
| `moe-cache-tune.py` | 复用匹配的历史校准给出单项提示，逐项搜索不触发多参数校准 |

配套程序从选定引擎目录查找。两份[随附脚本及许可](core/autotune/vendor/README.md)来自 llama.cpp build 13368。辅助工具缺失、不兼容、无有效结果或预计不能省时时，改用服务实测。调优记录保存在启动器目录的 `autotune_history/`，排除密钥、用户文本和模型回答。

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
│   ├── autotune/                # 搜索、工具调度、复测与记录
│   ├── process_manager.py       # llama-server 进程管理（含路由模式）
│   ├── model_library.py         # 模型扫描与 GGUF 解析
│   ├── model_resolver.py        # llama-server 路径查找
│   ├── hf_downloader.py         # HuggingFace / ModelScope 下载与搜索
│   └── events.py                # 事件总线
├── ui/
│   ├── app.py                   # 主窗口布局
│   ├── autotune_controller.py    # 调优任务与日常服务协调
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
│       ├── autotune_panel.py    # 自动调优面板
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
