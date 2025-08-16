# pytracer/example_trace_vllm.py
import importlib
import sys
import os

# 如果直接执行脚本，确保 pytracer 模块在 sys.path 中
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    __package__ = "pytracer"

from .pyhook import PythonTracer, new_trace_id, nvtx_mark
from .profiler import Profiler
from .utils import get_logger

logger = get_logger("pytracer.example")

# 模型路径与输出文件
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_and_ebpf_layer_traces.json"
OUT_PERFETTO = "python_and_ebpf_layer_perfetto.json"

# 配置文件路径（统一配置，包含 cupti/cbpf/python 等）
TRACE_CFG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "configs", "trace_cfg.json")
if not os.path.exists(TRACE_CFG_PATH):
    # also try repository-root path
    TRACE_CFG_PATH = "/root/ebpf_upload/project2721707-301273/configs/trace_cfg.json"

def meta_resolver_vllm(fn, args, kwargs):
    """捕获轻量级元信息，例如输入长度"""
    meta = {}
    try:
        if args and len(args) >= 2:
            maybe_prompts = args[1]
            try:
                if hasattr(maybe_prompts, "__len__"):
                    meta["input_len"] = len(maybe_prompts)
            except Exception:
                pass
    except Exception:
        pass
    return meta

def patch_high_level(tracer: PythonTracer):
    """Patch 已知高层入口函数"""
    patched = []
    # 1) vllm.LLM.generate
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            tracer.patch_module_functions(
                vllm.LLM, ["generate"], layer="python", meta_resolver=meta_resolver_vllm
            )
            logger.info("patched vllm.LLM.generate")
    except Exception as e:
        logger.debug(f"patch vllm.LLM.generate failed: {e}")

    # 2) vllm.engine.llm_engine.LLMEngine.step
    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(
                mod.LLMEngine, ["step"], layer="python", meta_resolver=meta_resolver_vllm
            )
            logger.info("patched vllm.engine.llm_engine.LLMEngine.step")
    except Exception as e:
        logger.debug(f"patch llm_engine.step failed: {e}")

    # 3) vllm.model_executor.model_runner.ModelRunner.execute_model
    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(
                mod2.ModelRunner, ["execute_model"], layer="python", meta_resolver=meta_resolver_vllm
            )
            logger.info("patched vllm.model_executor.model_runner.ModelRunner.execute_model")
    except Exception as e:
        logger.debug(f"patch model_runner.execute_model failed: {e}")

def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof)

    # 1) 尽早初始化 cupti_tracer（如果可用）。这样 LD_PRELOAD 的 wrapper 可以读取到 /dev/shm/trace_cfg_<pid>.json 与 map 文件。
    try:
        # lazy import cupti loader to avoid hard dependency
        from cupti_tracer.cupti_loader import init as cupti_init
        # configure bucket_count: tune as needed. Keep default 65536 for moderate memory usage.
        bucket_count = 65536
        if os.path.exists(TRACE_CFG_PATH):
            cupti_init(
                TRACE_CFG_PATH,
                bucket_count=bucket_count,
                log_dir='/root/ebpf_upload/project2721707-301273/logs',   # log 文件目录
                json_dir='/root/ebpf_upload/project2721707-301273'         # perfetto json 目录
            )
            logger.info(f"cupti_tracer initialized with config {TRACE_CFG_PATH}")
        else:
            logger.warning(f"trace config not found for cupti init: {TRACE_CFG_PATH}")
    except Exception as e:
        logger.info(f"cupti_tracer not available or init failed: {e}")

    # 2) optionally auto-patch from config for high-level python functions (if configured)
    try:
        tracer.auto_patch_from_config(TRACE_CFG_PATH)
    except Exception:
        # ignore if config loader not present
        pass

    # 3) patch known vllm specific high-level entry points (keeps backward compatibility)
    patch_high_level(tracer)

    # 顶层 trace_id
    try:
        from .context import TraceContext
    except ImportError:
        # fallback for direct script execution
        from context import TraceContext

    top_trace = new_trace_id()

    # 使用上下文管理器，自动 enter/exit
    with TraceContext(top_trace, None):
        try:
            try:
                from vllm import LLM, SamplingParams
            except ImportError as e:
                logger.error(f"Failed to import vLLM: {e}")
                return

            logger.info("Loading vLLM model ...")
            llm = LLM(model=MODEL_PATH)
            params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
            prompt = "Hello, my name is"

            # NVTX mark 开始
            nvtx_mark(f"trace_id={top_trace}|LLM.generate:B")
            outputs = llm.generate([prompt], params)
            # NVTX mark 结束
            nvtx_mark(f"trace_id={top_trace}|LLM.generate:E")

            # 保存 traces
            prof.save_json(OUT_JSON)
            prof.save_perfetto(OUT_PERFETTO)
            logger.info(f"Saved traces: {OUT_JSON}, {OUT_PERFETTO}")

        finally:
            tracer.restore_all()

if __name__ == "__main__":
    main()
