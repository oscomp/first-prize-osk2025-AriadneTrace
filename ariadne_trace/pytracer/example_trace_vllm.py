import importlib
import sys
import os
import hashlib
import time

if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    __package__ = "pytracer"

from .pyhook import PythonTracer, new_trace_id, nvtx_mark
from .profiler import Profiler
from .utils import get_logger

logger = get_logger("pytracer.example")

MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_and_ebpf_layer_traces.json"
OUT_PERFETTO = "python_and_ebpf_layer_perfetto.json"
TRACE_CFG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "configs", "trace_cfg.json")

if not os.path.exists(TRACE_CFG_PATH):
    TRACE_CFG_PATH = "/root/ebpf_upload/project2721707-301273/configs/trace_cfg.json"

def trace_id_to_int(trace_id: str) -> int:
    h = hashlib.sha256(trace_id.encode()).digest()
    return int.from_bytes(h[:8], byteorder="little", signed=False)


def meta_resolver_vllm(fn, args, kwargs):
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
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            orig_generate = vllm.LLM.generate

            def wrapped_generate(self, *args, **kwargs):

                return orig_generate(self, *args, **kwargs)

            tracer.patch_module_functions(
                vllm.LLM, 
                ["generate"], 
                layer="python", 
                meta_resolver=meta_resolver_vllm,
                wrapper_fn=wrapped_generate
            )
            logger.info("patched vllm.LLM.generate with artificial delay")
    except Exception as e:
        logger.debug(f"patch vllm.LLM.generate failed: {e}")


    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(mod.LLMEngine, ["step"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.engine.llm_engine.LLMEngine.step")
    except Exception as e:
        logger.debug(f"patch llm_engine.step failed: {e}")


    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(mod2.ModelRunner, ["execute_model"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.model_executor.model_runner.ModelRunner.execute_model")
    except Exception as e:
        logger.debug(f"patch model_runner.execute_model failed: {e}")


def init_cupti_and_trace_prefix(trace_prefix_str):
    try:
        from cupti_tracer.cupti_loader import init as cupti_init, set_trace_prefix

        if os.path.exists(TRACE_CFG_PATH):
            cupti_init(
                TRACE_CFG_PATH,
                bucket_count=65536,
                log_dir='/root/ebpf_upload/project2721707-301273/logs',
                json_dir='/root/ebpf_upload/project2721707-301273'
            )
            logger.info(f"cupti_tracer initialized with config {TRACE_CFG_PATH}")
        else:
            logger.warning(f"trace config not found for cupti init: {TRACE_CFG_PATH}")

        trace_prefix_int = trace_id_to_int(trace_prefix_str)
        set_trace_prefix(os.getpid(), trace_prefix_int)
        logger.info(f"CUPTI trace prefix set: {trace_prefix_int}")
    except Exception as e:
        logger.warning(f"cupti_tracer not available or init failed: {e}")

def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof)
    tracer.auto_patch_from_config(TRACE_CFG_PATH)
    patch_high_level(tracer)

    try:
        from .context import TraceContext
    except ImportError:
        from context import TraceContext

    top_trace_str = new_trace_id()
    top_trace_int = trace_id_to_int(top_trace_str)


    init_cupti_and_trace_prefix(top_trace_str)

    with TraceContext(top_trace_str, None):
        try:
            from vllm import LLM, SamplingParams

            logger.info("Loading vLLM model ...")
            llm = LLM(model=MODEL_PATH)
            params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
            prompt = "Hello, my name is"

            nvtx_mark(f"trace_id={top_trace_str}|LLM.generate:B")
            outputs = llm.generate([prompt], params)
            nvtx_mark(f"trace_id={top_trace_str}|LLM.generate:E")

            prof.save_json(OUT_JSON)
            prof.save_perfetto(OUT_PERFETTO)
            logger.info(f"Saved traces: {OUT_JSON}, {OUT_PERFETTO}")
        finally:
            tracer.restore_all()

if __name__ == "__main__":
    main()
