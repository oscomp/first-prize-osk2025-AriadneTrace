# eBPFAI 项目：AI/ML 工作负载追踪与智能分析系统

本仓库为“操作系统创新实践大赛 - 功能挑战赛道”参赛作品，旨在基于 eBPF 与 CUPTI 技术构建低侵入、高通用性的 AI 模型运行行为追踪与性能分析系统，并结合 AI 模型（Qwen）实现智能瓶颈诊断与可视化反馈。

---

## 赛题：使用 eBPF 对 AI/ML 工作负载进行追踪和性能分析  
2025 年全国大学生计算机系统能力大赛 - 操作系统设计赛（功能挑战赛道）

随着人工智能（AI）技术的快速发展，以及 LLM 模型变得日益复杂，对计算资源的需求也在持续增长。在这种背景下，有效监控和优化AI 工作负载的性能成为了一个重要议题。当模型训练一个超参数组合可能需要数十万美元时，投资于加速这些工作可能会节省大量成本。成本指标可以是美元数额、兆瓦足迹和二氧化碳排放量。提高效率的关键在于可观测性和分析，而很大程度上可观测性是技术、工具、数据集和仪表盘的综合体，它使我们能够首先评估基础设施在不同粒度水平上实现的性能水平，然后指导我们进行投资。

本项目的目的是开发一种基于eBPF（Extended Berkeley Packet Filter）的系统，专门用于AI/ML工作负载的追踪和性能分析。eBPF是Linux内核的一项技术，能够安全地运行内核级的沙箱程序，提供了高效、可编程、低开销的性能分析能力。

项目的灵感来源于Meta（前身为Facebook）的AI观测基础设施，以及在 eBPF submit 2023 中的演讲。Meta 开发了一套多层次的系统，包括底层的硬件遥测和监控、高级性能内省工具、以及大规模性能分析平台。其中，使用 eBPF 进行 GPU 性能分析的概念特别引人注目，因为它提供了一种有效的方法来监控和优化 AI 工作负载，特别是在 GPU 加速计算领域。和传统操作系统的性能分析相比，GPU 的分析涉及到更多的硬件和软件层次，从用户态的运行时库分析到硬件的追踪单元，因此需要更多的工具和技术。

本项目将结合这些先进的方法和技术，开发一个系统，用于实时追踪和分析AI/ML工作负载的性能。该系统将具备以下特点：


- **高效 GPU 性能分析**：利用 eBPF + CUPTI 捕获如 CUDA kernel 启动、流同步、内存访问等 GPU 事件；
- **全面性能视图**：整合 CPU 与 GPU 指标，构建异构协同视图；
- **低开销数据采集**：基于 eBPF 的内核沙箱程序保障极低运行开销；
- **自动化分析与报告**：结合 AI 模型（Qwen）生成自然语言瓶颈报告与优化建议；
- **开源友好、易于集成**：设计为轻量可移植组件，兼容主流训练平台与容器环境。

此外，项目可以参考 Dynolog 系统、GPU性能指标（如FLOPs/秒）、以及使用 DCGM 和 CUPTI 等工具进行 FLOPs 估算的方法。目标是创建一个能够为AI/ML研究和开发社区提供强大支持的开源工具。

项目的特征包括：

能够完整地、以较低的开销追踪 AI/ML 工作负载，包括 CPU 和 GPU 相关的性能数据。
可以对追踪结果进行深度分析，帮助性能工程师快速定位性能瓶颈并进行效能优化。
支持实时追踪和离线分析，满足不同场景的需求。
使用内核态或用户态的 eBPF 运行时，接入多种分析框架，如 Kineto, PyTorch Profiler 和 Strobelight，以及基于 eBPF 的技术，搭建可编程的性能分析平台，实现端到端的性能剖析。

完成一个主要基于 eBPF 的 AI/ML 工作负载追踪和性能分析工具。
该工具能够提供深入的性能分析，帮助 AI 开发人员识别瓶颈并进行效能优化。
如果可以的话，提供可视化的分析结果和报告。

---

- **项目分类**：系统调试 / 支撑库的设计  
- **项目难度**：高  

---


## 仓库内容概览

本项目基于开源框架 [pyroscope](https://github.com/grafana/pyroscope) 进行扩展和二次开发，核心自主实现内容如下：

###  1. 项目自研文件目录

####  `vllm-ebpf-monitoring/`：核心采集与集成部署模块
- `setup/1_system_dependencies.sh`：初始化系统环境依赖
- `setup/2_install_bcc.sh`：安装 bcc 以支持 eBPF 程序运行
- `setup/3_cuda_container_setup.md`：GPU 容器环境配置文档（含 CUPTI 支持）
- `setup/4_install_vllm.sh`：安装 vLLM 模型推理引擎
- `setup/5_prometheus_grafana.sh`：监控栈初始化脚本
- `setup/6_metrics_exporter.py`：从 eBPF 与 CUPTI 导出指标到 Prometheus

####  `prometheus/prometheus.yml`：Prometheus 指标采集配置文件

####  `requirements.txt`：Python 分析模块所需依赖

###  2. 设计方案材料与成果文档

- `proj275设计方案文档_1__2_.md`：最终设计方案文档（包含系统设计、架构图、AI 分析模块与技术亮点）
- `PPT材料.pptx`：项目阶段性进展与展示汇报幻灯片

###  3. AI 性能分析与追踪实现（位于 pyroscope-main 解压后子目录中）

路径：`pyroscope-main/examples/grafana-alloy-auto-instrumentation/ebpf-otel/docker/`

以下目录为本项目自研模块：

- `pyroscope_ai_analysis/`：第一版 AI 分析模块（LLM prompt + flamegraph 聚合）
- `pyroscope_ai_analysis_v1/` 到 `pyroscope_ai_analysis_v3/`：功能增强版本（增加多阶段分析、指标结构化）
- `safe_json_analysis_report/`：性能数据的 JSON 格式结构化预处理模块
- `vllm_profile/`：NSight 采集与解析出的 vLLM GPU 执行信息，用于后续分析与对齐

> 以上目录皆不属于原始 pyroscope 仓库内容，而是针对 AI/ML GPU workload 任务设计的增强模块。

---

##  项目内容说明（按要求组织）

### 1. 设计方案文档 
文件：`proj275设计方案文档_1__2_.md`

- 包含：系统设计背景、架构分层、核心模块描述（eBPF、CUPTI、数据解析、LLM 分析）、问题与解决方法、代码说明与非本队来源说明。
- 中英文对照部分可辅助国际参赛或英文评审。

### 2. 项目源代码 
文件夹：
- `vllm-ebpf-monitoring/` 全部自研采集脚本、安装配置与指标导出逻辑
- `pyroscope-main/.../docker/pyroscope_ai_analysis*` 及 `safe_json_analysis_report/` 为 AI 分析增强模块

其余为开源仓库 pyroscope 原始代码，未修改，保留其开源结构。

### 3. 项目测试结果分析 
在 `设计文档` 和 `PPT材料` 中已体现：
- 结合图示和 AI 输出，展示了 token-level 性能瓶颈识别
- 使用聚类模型 + Qwen AI 模型结合 LLM 提供优化建议
- 与传统火焰图手动分析相比，明显提升诊断效率与维度覆盖率

### 4. 演示视频与项目汇报 
文件：`PPT材料.pptx`（同步配套演示视频），已展示：
- 模块功能与使用方法
- AI 自动生成优化报告案例

---

##  功能亮点总结

- eBPF + CUPTI 跨架构追踪 GPU + CPU 行为
- Qwen 大语言模型输出可读性强的自然语言瓶颈诊断结果
- 支持 Pyroscope / Prometheus / Grafana 可视化展示
- 低侵入部署，不依赖修改目标应用

---
## 结果截图
![alt text](../../5c24f1057f3149a235d89465421a11d.jpg)
![alt text](../../67fb90bc36c9c42155f41362a25e111.jpg)
## 演示视频链接

通过网盘分享的文件：结果展示.mp4
链接: https://pan.baidu.com/s/1yVSE_EFNs0bI4F0g0kSAZg 提取码: qqcf

##  致谢与引用

本项目参考以下开源项目：
- [grafana/pyroscope](https://github.com/grafana/pyroscope)：核心火焰图分析引擎
- [Aliyun DashScope](https://dashscope.aliyun.com/)：Qwen 模型 API 接入
- [NVIDIA CUPTI & NSight]：CUDA 层性能采集工具链

