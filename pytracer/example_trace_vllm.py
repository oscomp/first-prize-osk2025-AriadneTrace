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
tracer = PythonTracer()
tracer.auto_patch_from_config("/root/ebpf_upload/project2721707-301273/configs/trace_cfg.json")
# 模型路径与输出文件
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_and_ebpf_layer_traces.json"
OUT_PERFETTO = "python_and_ebpf_layer_perfetto.json"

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

    # patch 高层入口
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
