# /site_inject/sitecustomize.py
import ctypes, itertools, sys, traceback
from importlib import import_module

_counter = itertools.count(1)

_nv = None
for name in ("libnvToolsExt.so", "libnvToolsExt.so.1"):
    try:
        _nv = ctypes.CDLL(name)
        break
    except Exception:
        _nv = None

if _nv:
    # 尝试找到 nvtxMarkA (simple ASCII mark) and nvtxRangeStartA
    try:
        _nv.nvtxMarkA.argtypes = [ctypes.c_char_p]
        _nv.nvtxMarkA.restype = None
    except Exception:
        pass
    try:
        _nv.nvtxRangeStartA.argtypes = [ctypes.c_char_p]
        _nv.nvtxRangeStartA.restype = ctypes.c_uint64
    except Exception:
        pass

def _mark_callchain(cid):
    if _nv:
        try:
            msg = f"callchain_id={cid}".encode()
            if hasattr(_nv, "nvtxMarkA"):
                _nv.nvtxMarkA(msg)
            elif hasattr(_nv, "nvtxRangeStartA"):
                # fallback: start a range with the id in message
                _nv.nvtxRangeStartA(msg)
        except Exception:
            # don't break application; quietly continue
            traceback.print_exc(file=sys.stderr)

def _patch_vllm():
    try:
        mod = import_module("vllm.engine.llm_engine")
    except Exception:
        # module not imported yet or vllm version differs; try other likely names
        try:
            mod = import_module("vllm.entrypoints.llm")
        except Exception:
            mod = None

    if not mod:
        # can't find module now; that's fine — vllm may import later.
        return

    LLMEngine = getattr(mod, "LLMEngine", None)
    if LLMEngine:
        if hasattr(LLMEngine, "add_request"):
            orig = LLMEngine.add_request
            def wrapped(self, request_id, *a, **kw):
                cid = next(_counter)
                _mark_callchain(cid)
                return orig(self, request_id, *a, **kw)
            LLMEngine.add_request = wrapped

        # try step or similar
        if hasattr(LLMEngine, "step"):
            orig2 = LLMEngine.step
            def wrapped_step(self, *a, **kw):
                # mark too (same callchain id semantics might be desired — we only produce new id on add_request)
                cid = next(_counter)
                _mark_callchain(cid)
                return orig2(self, *a, **kw)
            LLMEngine.step = wrapped_step

# Try patch immediately (if vllm already imported) and also register an import hook fallback
try:
    _patch_vllm()
except Exception:
    traceback.print_exc(file=sys.stderr)
