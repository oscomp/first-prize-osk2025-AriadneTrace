# pytracer/example_trace_opt.py
import os
import threading
import time
import importlib
from pathlib import Path

from pytracer.pyhook import PythonTracer, new_trace_id, nvtx_mark
from pytracer.profiler import Profiler
from pytracer.utils import get_logger

# cbpf tracer
from cbpf_tracer.tracer import CPUTracer

logger = get_logger("pytracer.example")

# 模型路径与输出文件
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
PYTHON_JSON = "python_layer_traces.json"
PYTHON_PERFETTO = "python_layer_perfetto.json"

CBPF_CONFIG = str(Path(__file__).parent.parent / "cbpf_tracer" / "config.json")

def meta_resolver_vllm(fn, args, kwargs):
    """轻量化抓取 metadata，例如输入长度"""
    meta = {}
    try:
        if args and len(args) >= 2:
            maybe_prompts = args[1]
            if hasattr(maybe_prompts, "__len__"):
                meta["input_len"] = len(maybe_prompts)
    except Exception:
        pass
    return meta

def patch_high_level(tracer: PythonTracer):
    """Patch vLLM 高层函数"""
    # vllm.LLM.generate
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            tracer.patch_module_functions(vllm.LLM, ["generate"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.LLM.generate")
    except Exception as e:
        logger.warning(f"patch vllm.LLM.generate failed: {e}")

    # vllm.engine.llm_engine.LLMEngine.step
    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(mod.LLMEngine, ["step"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.engine.llm_engine.LLMEngine.step")
    except Exception as e:
        logger.warning(f"patch llm_engine.step failed: {e}")

    # vllm.model_executor.model_runner.ModelRunner.execute_model
    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(mod2.ModelRunner, ["execute_model"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.model_executor.model_runner.ModelRunner.execute_model")
    except Exception as e:
        logger.warning(f"patch model_runner.execute_model failed: {e}")

def run_workload(top_trace):
    """执行 vLLM 推理工作负载"""
    try:
        from vllm import LLM, SamplingParams
        logger.info("Loading vLLM model ...")
        llm = LLM(model=MODEL_PATH)
        params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
        prompt = "Hello, my name is"

        nvtx_mark(f"trace_id={top_trace}|LLM.generate:B")
        outputs = llm.generate([prompt], params)
        nvtx_mark(f"trace_id={top_trace}|LLM.generate:E")

        logger.info(f"LLM output: {outputs[0]['generated_text']}")
    except Exception as e:
        logger.warning(f"vLLM workload failed: {e}")
        # fallback sanity workload
        import math
        for _ in range(100000):
            _ = math.sin(0.5) + math.cos(0.5)
        logger.info("Fallback math workload done.")

def main():
    # ---------------- Python Tracer ----------------
    prof = Profiler()
    py_tracer = PythonTracer(profiler=prof)

    # Patch 高层函数
    patch_high_level(py_tracer)

    # 顶层 trace_id
    top_trace = new_trace_id()

    # ---------------- CBPF Tracer ----------------
    cbpf_tracer = CPUTracer(CBPF_CONFIG)
    cbpf_thread = threading.Thread(target=cbpf_tracer.run, daemon=True)
    cbpf_thread.start()
    logger.info("cbpf tracer started in background")

    # ---------------- Workload ----------------
    from pytracer.context import TraceContext
    with TraceContext(top_trace, None):
        run_workload(top_trace)

    # ---------------- 等待 cbpf tracer 完成 ----------------
    cbpf_thread.join()

    # ---------------- 保存 Python 层 trace ----------------
    prof.save_json(PYTHON_JSON)
    prof.save_perfetto(PYTHON_PERFETTO)
    logger.info(f"Saved Python traces -> {PYTHON_JSON}, {PYTHON_PERFETTO}")

if __name__ == "__main__":
    main()
