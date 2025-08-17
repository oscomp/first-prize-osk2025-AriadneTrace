# pytracer/example_trace_vllm.py
import importlib
from .pyhook import PythonTracer, new_trace_id, nvtx_mark
from .profiler import Profiler
from .utils import get_logger

logger = get_logger("pytracer.example")

# adjust model path if needed
MODEL_PATH = "/root/ebpf_upload/project2721707-301273/src/opt-125m"
OUT_JSON = "python_layer_traces.json"
OUT_PERFETTO = "python_layer_perfetto.json"

def meta_resolver_vllm(fn, args, kwargs):
    """Try to capture lightweight metadata such as input length."""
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
    """Patch the known high-level entry points for this vLLM version."""
    patched = []
    # 1) vllm.LLM.generate (module-level class LLM)
    try:
        import vllm
        if hasattr(vllm, "LLM"):
            tracer.patch_module_functions(vllm.LLM, ["generate"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.LLM.generate")
    except Exception as e:
        logger.debug(f"patch vllm.LLM.generate failed: {e}")

    # 2) vllm.engine.llm_engine.LLMEngine.step
    try:
        mod = importlib.import_module("vllm.engine.llm_engine")
        if hasattr(mod, "LLMEngine"):
            tracer.patch_module_functions(mod.LLMEngine, ["step"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.engine.llm_engine.LLMEngine.step")
    except Exception as e:
        logger.debug(f"patch llm_engine.step failed: {e}")

    # 3) model runner execute_model
    try:
        mod2 = importlib.import_module("vllm.model_executor.model_runner")
        if hasattr(mod2, "ModelRunner"):
            tracer.patch_module_functions(mod2.ModelRunner, ["execute_model"], layer="python", meta_resolver=meta_resolver_vllm)
            logger.info("patched vllm.model_executor.model_runner.ModelRunner.execute_model")
    except Exception as e:
        logger.debug(f"patch model_runner.execute_model failed: {e}")

# def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof, enable_nvtx=True)

    patch_high_level(tracer)

    # top trace id per request/session
    from .context import TraceContext
    top_trace = new_trace_id()
    ctx = TraceContext(top_trace, None)
    ctx.__enter__()

    try:
        # import vllm and run a quick generation (needs your environment configured)
        from vllm import LLM, SamplingParams
        logger.info("Loading vLLM model ...")
        llm = LLM(model=MODEL_PATH)
        params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
        prompt = "Hello, my name is"

        nvtx_mark(f"trace_id={top_trace}|LLM.generate:B")
        outputs = llm.generate([prompt], params)
        nvtx_mark(f"trace_id={top_trace}|LLM.generate:E")

        # Save traces
        prof.save_json(OUT_JSON)
        prof.save_perfetto(OUT_PERFETTO)
        logger.info(f"Saved traces: {OUT_JSON}, {OUT_PERFETTO}")

        # optionally push to your Flask server
        # prof.push_to_server("http://127.0.0.1:8800/receive_trace_data")

    finally:
        ctx.__exit__(None, None, None)
        tracer.restore_all()

def main():
    prof = Profiler()
    tracer = PythonTracer(profiler=prof)  # remove enable_nvtx, class doesn't accept it

    patch_high_level(tracer)

    # top trace id per request/session
    from .context import TraceContext
    top_trace = new_trace_id()

    # 使用 with 管理上下文，更安全
    with TraceContext(top_trace, None):
        try:
            # import vllm and run a quick generation
            from vllm import LLM, SamplingParams
            logger.info("Loading vLLM model ...")
            llm = LLM(model=MODEL_PATH)
            params = SamplingParams(temperature=0.8, top_p=0.95, max_tokens=32)
            prompt = "Hello, my name is"

            nvtx_mark(f"trace_id={top_trace}|LLM.generate:B")
            outputs = llm.generate([prompt], params)
            nvtx_mark(f"trace_id={top_trace}|LLM.generate:E")

            # Save traces
            prof.save_json(OUT_JSON)
            prof.save_perfetto(OUT_PERFETTO)
            logger.info(f"Saved traces: {OUT_JSON}, {OUT_PERFETTO}")

            # optionally push to your Flask server
            # prof.push_to_server("http://127.0.0.1:8800/receive_trace_data")

        finally:
            tracer.restore_all()


if __name__ == "__main__":
    main()
