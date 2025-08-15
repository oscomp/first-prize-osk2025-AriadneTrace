# pytracer/example_trace_vllm.py
import os
import time
import importlib
from .pyhook import PythonTracer, new_trace_id, nvtx_mark
from .profiler import Profiler
from .utils import get_logger

logger = get_logger("pytracer.example")

# model path you provided
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_layer_traces.json"
OUT_PERFETTO = "python_layer_perfetto.json"

def meta_resolver_vllm(fn, args, kwargs):
    meta = {}
    try:
        # heuristics: if first arg is 'self' and second arg is prompts list
        if args and len(args) >= 2:
            maybe_prompts = args[1]
            try:
                if hasattr(maybe_prompts, "__len__"):
                    meta["input_len"] = len(maybe_prompts)
            except Exception:
                pass
    except Exception:
        pass
    # include current trace id (if present) so NVTX/meta may include it
    try:
        from .context import current_trace_id
        tid = current_trace_id()
        if tid:
            meta["trace_id"] = tid
    except Exception:
        pass
    return meta

def best_patch_targets(tracer: PythonTracer):
    """Try multiple import paths and patch likely functions."""
    patched = []
    # 1. vllm.LLM (top-level convenience class)
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            tracer.patch_module_functions(vllm, ["generate"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.LLM.generate (module-level)")
    except Exception:
        pass

    # 2. vllm.engine.llm_engine.LLMEngine.generate
    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(mod.LLMEngine, ["generate", "_run_step"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.engine.llm_engine.LLMEngine.generate/_run_step")
    except Exception:
        pass

    # 3. model runner forward
    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(mod2.ModelRunner, ["forward", "execute_model"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.model_executor.model_runner.ModelRunner.forward/execute_model")
    except Exception:
        pass

    # 4. fallback: try top-level functions on vllm module
    try:
        mod_top = importlib.import_module("vllm")
        for name in ["generate", "run", "infer"]:
            if hasattr(mod_top, name):
                tracer.patch_module_functions(mod_top, [name], layer="python", meta_resolver=meta_resolver_vllm)
    except Exception:
        pass

def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof)

    # Attempt to patch various likely entrypoints in this vllm version
    best_patch_targets(tracer)

    # Create a top-level trace id at script start (acts like API request id)
    top_trace = new_trace_id()
    # set it in context for nested calls (this requires importing context manager)
    from .context import TraceContext
    ctx = TraceContext(top_trace, None)
    ctx.__enter__()
    try:
        # import vllm LLM inside context to ensure patched code sees context (not required but safe)
        from vllm import LLM, SamplingParams
        print("[example] Loading model:", MODEL_PATH)
        llm = LLM(model=MODEL_PATH)
        params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
        prompt = "Hello, my name is"

        # Optionally mark NVTX with trace id for GPU alignment (if torch+CUDA present)
        nvtx_msg = f"trace_id={top_trace}|LLM.generate:start"
        nvtx_mark(nvtx_msg)

        print("[example] Calling LLM.generate ...")
        outputs = llm.generate([prompt], params)

        nvtx_mark(f"trace_id={top_trace}|LLM.generate:end")

        # print a snippet
        if outputs and len(outputs) > 0:
            try:
                text = outputs[0].outputs[0].text
                print("[example] Generated text snippet:", text[:200])
            except Exception:
                pass

        # save traces
        prof.save_json(OUT_JSON)
        prof.save_perfetto(OUT_PERFETTO)
        print(f"[example] saved traces -> {OUT_JSON}, {OUT_PERFETTO}")
    finally:
        ctx.__exit__(None, None, None)
        tracer.restore_all()

if __name__ == "__main__":
    main()
