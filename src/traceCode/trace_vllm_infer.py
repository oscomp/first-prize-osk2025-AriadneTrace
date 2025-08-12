#!/usr/bin/env python3
import os
import sys
import traceback
import time
import json

# 把项目根目录加入路径，确保能导入 vllm 和工具
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from vllm.engine.llm_engine import LLMEngine
from vllm.config import (
    ModelConfig,
    CacheConfig,
    ParallelConfig,
    SchedulerConfig,
    DeviceConfig,
    LoadConfig,
    LoRAConfig,
    VisionLanguageConfig,
    SpeculativeConfig,
    DecodingConfig,
)
from vllm.executor.executor_base import ExecutorBase
from vllm.usage.usage_lib import UsageContext

from src.utils.trace_aggregator import TraceAggregator
from src.tools import Tracer

def main():
    print("=== Start vLLM inference with NVTX/eBPF tracing ===")

    # 1) 初始化 TraceAggregator 和 Tracer (eBPF)
    try:
        aggregator = TraceAggregator()
        print("[agg] TraceAggregator initialized")
        tracer = Tracer(log_level="info")
        print("[tracer] Tracer initialized")
    except Exception:
        print("[agg/tracer] initialization failed")
        traceback.print_exc()
        return

    # 2) 启动 tracer 线程/进程
    try:
        tracer.run()
        print("[tracer] tracer.run() started")
        time.sleep(0.5)  # 等待 tracer 稳定运行
    except Exception:
        print("[tracer] tracer.run() failed")
        traceback.print_exc()
        return

    # 3) 初始化 LLMEngine 所需配置
    model_path = "/root/ebpf/T202410558993154-811/hf_models/TinyLlama-1.1B-Chat-v1.0/models--TinyLlama--TinyLlama-1.1B-Chat-v1.0/snapshots/fe8a4ea1ffedaf415f4da2f062534de366a451e6"

    try:
        model_config = ModelConfig(
            model=model_path,
            tokenizer="llama",
            tokenizer_mode="default",
            trust_remote_code=False,
            dtype="float16",
            seed=42,
        )
        cache_config = CacheConfig()
        parallel_config = ParallelConfig()
        scheduler_config = SchedulerConfig()
        device_config = DeviceConfig()
        load_config = LoadConfig()
        lora_config = None
        vision_language_config = None
        speculative_config = None
        decoding_config = DecodingConfig()

        engine = LLMEngine(
            model_config=model_config,
            cache_config=cache_config,
            parallel_config=parallel_config,
            scheduler_config=scheduler_config,
            device_config=device_config,
            load_config=load_config,
            lora_config=lora_config,
            vision_language_config=vision_language_config,
            speculative_config=speculative_config,
            decoding_config=decoding_config,
            executor_class=ExecutorBase,
            log_stats=False,
            usage_context=UsageContext.ENGINE_CONTEXT,
        )
        print("[vllm] LLMEngine initialized")
    except Exception:
        print("[vllm] LLMEngine init failed")
        traceback.print_exc()
        return

    # 4) 构造生成请求，示例简单提示
    prompt = "Hello, vLLM!"
    try:
        from vllm.schema import GenerationRequest, SamplingParams

        gen_request = GenerationRequest(
            prompt=prompt,
            max_tokens=32,
            sampling_params=SamplingParams(),
        )
        outputs = engine.generate([gen_request])

        # 只打印第一个生成的文本
        for output in outputs:
            print("[vllm] generation output:", output.outputs[0].text)
    except Exception:
        print("[vllm] generation failed")
        traceback.print_exc()

    # 5) 结束 tracing
    try:
        tracer.close()
        print("[tracer] tracer closed")
    except Exception:
        print("[tracer] tracer.close() failed")
        traceback.print_exc()

    # 6) 保存 eBPF 追踪结果
    try:
        out_perf = "vllm_ebpf_trace.json"
        tracer.savePerf(out_perf)
        print(f"[tracer] perf saved to {out_perf}")
    except Exception:
        print("[tracer] savePerf failed")
        traceback.print_exc()

    # 7) 加载并合并 GPU trace（CUPTI 生成）
    gpu_trace_path = "gpu_trace.json"
    if os.path.exists(gpu_trace_path):
        print("[gpu] gpu_trace.json found, merging...")
        try:
            with open(gpu_trace_path, 'r', encoding='utf-8') as f:
                for line in f:
                    try:
                        evt = json.loads(line)
                        aggregator.add_cupti_event(evt)
                    except Exception:
                        continue
            print("[gpu] gpu_trace.json merged")
        except Exception:
            print("[gpu] gpu_trace.json merge failed")
            traceback.print_exc()

    # 8) 保存完整聚合追踪结果
    try:
        out_full = "vllm_full_trace.json"
        aggregator.save_trace(out_full)
        print(f"[agg] aggregated trace saved to {out_full}")
        print(f"[agg] total events: {len(aggregator.events)}")
    except Exception:
        print("[agg] save_trace failed")
        traceback.print_exc()

    print("=== Done ===")

if __name__ == "__main__":
    main()
