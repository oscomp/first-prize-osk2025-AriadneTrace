# AriadneTrace

AriadneTrace 是一个跨层追踪工具，旨在实现对 AI/ML 工作负载（如 vLLM）的多层可观测性，包括 Python 层、eBPF层、 KERNEL 和CUDA 层。

---

## 效果：可以根据不同层级的 trace 数据，进行跨层抓取与关联分析，可以通过修改config.json配置文件，来适配除了vllm抓取外其他模型的抓取功能，更改之后可以追踪各大模型的执行，并在将生成的log文件及json文件导入可视化工具后，可以直观看到火焰图等图标。

## 我们还开发了接入ai进行分析的平台，运行ai\_analyse.py即可对生成的trace数据进行分析,并可由ai给出合理化建议。
d:\10.png

## 演示视频：
通过网盘分享的文件：演示视频——使用Clipchamp制作.mp4
链接: https://pan.baidu.com/s/1DwDJHesoYN66ZePc1rL7Bg 提取码: 2pf8 

## 项目结构说明

开发版目录结构如下（当前上传代码为开发版，便于开发和调试）：
```
PROJECT2172107 - 301273
├── aggregate_trace_alloy               # 汇总不同层级 trace 数据的工具或脚本
├── build_chains.py                     # 构建跨层调用链的脚本
├── Alanlyzenew                         # 数据分析或实验新版本的分析脚本文件夹
├── cbpf_tracer                          # Python 用户态 eBPF (cBPF) 追踪模块
│   ├── __pycache__                     # Python 字节码缓存
│   ├── __init__.py                     # 模块初始化
│   ├── bpf_program.c                    # 内核 BPF C 语言程序
│   ├── config_loader.py                 # 加载 cbpf 追踪配置
│   ├── config.json                      # cbpf 追踪配置文件
│   ├── context.py                       # 管理 trace 上下文 (trace_id / parent_id)
│   ├── example_cbpf_tracer.py           # cbpf_tracer 使用示例
│   ├── tracer.py                        # cbpf 核心追踪逻辑
│   └── utils.py                         # 辅助工具函数
├── configs                              # 配置文件目录
│   ├── trace_cfg_env.json               # 环境追踪配置
│   ├── trace.json                        # trace 配置文件
│   └── trace.json.bak                   # trace.json 备份
├── cupti_tracer                         # CUDA CUPTI API 层追踪模块
│   ├── __pycache__                      # Python 字节码缓存
│   ├── __init__.py                      # 模块初始化
│   ├── config_loader.py                 # 加载 CUPTI 配置
│   ├── cupti_hook.cpp                   # CUPTI hook C++ 实现
│   ├── cupti_hook.so                    # 编译后的动态库，用于 LD_PRELOAD 注入
│   └── cupti_loader.py                  # Python 封装库加载 hook 并启动追踪
├── grafana                              # Grafana 可视化相关目录
│   ├── compose                           # Docker Compose 配置
│   ├── src                               # Grafana dashboard / 配置模板
│   ├── volumes_config                     # 数据卷配置
│   ├── launch.sh                         # 启动 Grafana 脚本
│   ├── service.sh                        # Grafana 服务管理脚本
│   └── stop.sh                            # 停止 Grafana 脚本
├── logs                                 # 存放追踪日志与实验结果
├── pytracer                             # Python 层函数追踪模块
│   ├── __pycache__                      # Python 字节码缓存
│   ├── __init__.py                      # 模块初始化
│   ├── config_loader.py                 # 加载 Python trace 配置
│   ├── context.py                        # 管理 Python trace 上下文
│   ├── example_pytracer.py               # Python trace 示例代码
│   ├── example_trace.optpy               # Python trace 示例脚本
│   ├── example_trace_vllm.py             # vLLM 执行 trace 示例
│   ├── profiler.py                        # 采集执行时间 / 性能分析
│   ├── pyhook.py                          # Python 函数入口/出口 hook
│   ├── test_cupti_init.py                 # 测试 CUPTI 初始化与 hook
│   ├── trace_init.py                      # trace 初始化逻辑
│   └── utils.py                           # 辅助工具函数
├── src                                  # 核心源代码目录
│   ├── include                           # 公共头文件
│   ├── opt - 125m                        # 可能是优化或实验相关代码
│   ├── site_inject                        # 注入/hook 相关代码
│   ├── srcHelp                            # 辅助工具代码
│   ├── tools                              # 工具脚本/模块
│   ├── tracecode                          # trace 相关核心代码
│   ├── utils                               # 工具函数库
│   └── __init__.py                        # 模块初始化
└── setup.py                              # 项目安装/构建脚本

```

打包后的 Python 包版本结构为：
核心代码都位于ariadne\_trace目录下，包含以下子模块：

```

ariadne\_trace/
├── aggregate/
├── cbpf\_tracer/
├── cupti\_tracer/
├── pytracer/
├── src/
└── **init**.py

```

> 打包后的包名为 **AriadneTrace**，安装后可直接 import 使用，不会改变内部子模块文件夹名称。

---

## 使用环境与依赖

- **操作系统**：Ubuntu 22.04  
- **CUDA**：11.8  
- **vLLM**：4.1  
- **Python**：3.8+  
- **依赖**：在 `requirements.txt` 中列出

---

## 各层测试脚本说明

- **Python 层**：`pytracer/example_pytracer.py` 
- **eBPF/CBPF 层**：`cbpf_tracer/example_cbpf_tracer.py`  
- **CUDA 层**：`cupti_tracer/cu*`（使用 LD_PRELOAD 调用cupti_hook.so和 CUPTI trace）  
- **完整 vLLM 测试示例**：`pytracer/example_trace_vllm.py`  

---

## 聚合器运行示例

将各层追踪数据聚合生成完整 trace 链：

```bash
python3 aggregate/aggregate_trace_all.py \
  --python_cbpf_json python_and_ebpf_layer_traces.json \
  --perfetto_jsons python_and_ebpf_layer_perfetto.json \
  --cupti_jsons cupti_perfetto_<pid>.json \
  --out full_trace_chain.csv
````

> 注意：`<pid>` 替换为生成的 CUPTI trace 文件对应的进程 ID。

---

## 命令行操作清单

逐行执行即可完成虚拟环境创建、依赖安装、环境变量配置及全链追踪：

```bash
# 1. 创建并激活虚拟环境
python3 -m venv venv
source venv/bin/activate

# 2. 升级 pip 并安装依赖
pip install --upgrade pip
pip install -r requirements.txt
pip install .

# 3. 配置环境变量
export CUDA_PATH=/usr/local/cuda-11.8
export PATH=$CUDA_PATH/bin:$PATH
export LD_LIBRARY_PATH=$CUDA_PATH/lib64:$LD_LIBRARY_PATH

# LD_PRELOAD 用于 BCC / eBPF，如果系统路径不同，请根据自己环境修改
export LD_PRELOAD=/lib/x86_64-linux-gnu/libstdc++.so.6

# 4. 运行完整追踪示例
python3 ariadne_trace/pytracer/example_trace_vllm.py

# 5. 聚合各层 trace
python3 aggregate/aggregate_trace_all.py \
    --python_cbpf_json python_and_ebpf_layer_traces.json \
    --perfetto_jsons python_and_ebpf_layer_perfetto.json \
    --cupti_jsons cupti_perfetto_<pid>.json \
    --out full_trace_chain.csv
```

> ⚠️ 提示：
>
> * LD\_PRELOAD 路径请根据你自己的 BCC / eBPF 安装环境修改
> * `<pid>` 需要根据实际生成的 CUPTI trace 文件名替换
> * 在运行聚合器前，确保各层 trace 已经生成

---

## 使用方法总结

1. 创建并激活虚拟环境
2. 安装依赖和本地包
3. 配置 CUDA、LD\_LIBRARY\_PATH、LD\_PRELOAD 等环境变量
4. 分别运行各层测试脚本验证
5. 使用聚合器生成完整 trace 链

---

## 联系方式

如有问题，请联系项目开发人员。

    author:FANG JIAWEN, GE CHANG, LIN LU
    author_email:fangjw6@mail2.sysu.edu.cn
