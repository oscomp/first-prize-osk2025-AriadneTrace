# pytracer/example_trace_vllm.py
import importlib
from .pyhook import PythonTracer, new_trace_id, nvtx_mark
from .profiler import Profiler
from .utils import get_logger
import inspect
from vllm.engine import llm_engine
print([m for m in dir(llm_engine.LLMEngine) if not m.startswith("__")])

logger = get_logger("pytracer.example")

# 修改为你的模型路径
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_layer_traces.json"
OUT_PERFETTO = "python_layer_perfetto.json"

def meta_resolver_vllm(fn, args, kwargs):
    meta = {}
    try:
        # 经验：args[0]=self, args[1]可能是prompts(list/str)
        if args and len(args) >= 2:
            maybe_prompts = args[1]
            if hasattr(maybe_prompts, "__len__"):
                meta["input_len"] = len(maybe_prompts)
    except Exception:
        pass
    return meta

def best_patch_targets(tracer: PythonTracer):
    # 1) vllm.LLM.generate
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            tracer.patch_module_functions(vllm.LLM, ["generate"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.LLM.generate")
    except Exception:
        pass

    # 2) vllm.engine.llm_engine.LLMEngine.generate/_run_step
    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(mod.LLMEngine, ["generate", "_run_step"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched LLMEngine.generate/_run_step")
    except Exception:
        pass

    # 3) vllm.model_executor.model_runner.ModelRunner.forward/execute_model
    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(mod2.ModelRunner, ["forward", "execute_model"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched ModelRunner.forward/execute_model")
    except Exception:
        pass

def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof, nvtx=True)

    best_patch_targets(tracer)

    # 顶层trace_id，代表一次用户请求（用于串联整个链路）
    from .context import TraceContext
    top_trace = new_trace_id()
    ctx = TraceContext(top_trace, None)
    ctx.__enter__()
    try:
        from vllm import LLM, SamplingParams
        logger.info(f"Loading vLLM model: {MODEL_PATH}")
        llm = LLM(model=MODEL_PATH)
        params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
        prompt = "Hello, my name is"

        nvtx_mark(f"trace_id={top_trace}|LLM.generate:B")
        outputs = llm.generate([prompt], params)
        nvtx_mark(f"trace_id={top_trace}|LLM.generate:E")

        if outputs:
            try:
                text = outputs[0].outputs[0].text
                logger.info(f"Generated: {text[:120]!r} ...")
            except Exception:
                pass

        prof.save_json(OUT_JSON)
        prof.save_perfetto(OUT_PERFETTO)
        logger.info(f"saved: {OUT_JSON}, {OUT_PERFETTO}")

        # 如需推给你的 Flask server：
        # prof.push_to_server("http://127.0.0.1:8800/receive_trace_data", timeout=3.0)

    finally:
        ctx.__exit__(None, None, None)
        tracer.restore_all()

if __name__ == "__main__":
    main()
