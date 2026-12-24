# llama.cpp 官方辅助脚本

上游为 ggml-org/llama.cpp 的 build 13368，提交 `7b923e60af99239b876f33c192b736623ab573cf`。版权所有者为 The ggml authors，授权条款在同目录 [LICENSE](LICENSE)。

- [server-bench.py](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/scripts/server-bench.py) 对应 `server_bench.py`。保留固定种子的输入、请求生成与客户端计时方式。合成路径使用标准库线程池和单调时钟。数据集及绘图依赖改为按需加载。启动器使用同批连接池访问临时本地服务，提交 4 倍并行数的请求，每路输入 128–256 token 并生成 32 token，核对服务回传的 token 计数后输出 JSONL。
- [moe-cache-tune.py](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/scripts/moe-cache-tune.py) 对应 `moe_cache_tune.py`。保留校准、路由回放与拟合。启动器通过独立目录、内存上限、临时认证、校准启动次数和 JSONL 推荐字段接入。
