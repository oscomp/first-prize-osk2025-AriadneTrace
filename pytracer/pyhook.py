# pytracer/pyhook.py
import uuid
import functools
import importlib
import inspect
import threading
import time
from typing import Optional, Callable, Iterable, List, Any, Dict

from .profiler import Profiler, now_ns  # now_ns imported earlier
from .context import current_trace_id, current_parent_id, TraceContext, set_current_trace
from .utils import get_logger
from cbpf_tracer.tracer import CPUTracer

# 单例 cbpf tracer
_cbpf_tracer = CPUTracer()
_cbpf_tracer._attach_all()


logger = get_logger("pytracer.pyhook")

def new_trace_id() -> str:
    return uuid.uuid4().hex

# NVTX helpers (optional; only works if torch and CUDA are present)
def nvtx_push(message: str):
    try:
        import torch
        nvtx = torch.cuda.nvtx
        nvtx.range_push(message)
    except Exception:
        pass

def nvtx_pop():
    try:
        import torch
        nvtx = torch.cuda.nvtx
        nvtx.range_pop()
    except Exception:
        pass

def nvtx_mark(message: str):
    try:
        import torch
        nvtx = torch.cuda.nvtx
        nvtx.mark(message)
    except Exception:
        pass

class PythonTracer:
    def __init__(self, profiler: Optional[Profiler] = None, default_layer: str = "python"):
        self.profiler = profiler if profiler is not None else Profiler()
        self.default_layer = default_layer
        self._patched: Dict[str, Any] = {}
        self._lock = threading.RLock()

    def _record_start(self, trace_id: str, parent_id: Optional[str], name: str, layer: str, meta: Optional[Dict]=None):
        ts = time.time_ns()
        pid = None
        tid = None
        try:
            import os, threading
            pid = os.getpid()
            tid = threading.get_native_id() if hasattr(threading, "get_native_id") else threading.get_ident()
            # 更新 cbpf trace_id map
            if _cbpf_tracer is not None:
                _cbpf_tracer.update_trace_id(tid, int(trace_id[:16], 16))  # 使用 trace_id 前 64bit
        except Exception:
            pass
        self.profiler.add_or_finish(trace_id=trace_id, parent_id=parent_id, layer=layer, name=name,
                                    ts_start=ts, pid=pid, tid=tid, meta=meta or {})

    def _record_end(self, trace_id: str):
        ts = time.time_ns()
        try:
            import threading
            tid = threading.get_native_id() if hasattr(threading, "get_native_id") else threading.get_ident()
            if _cbpf_tracer is not None:
                _cbpf_tracer.update_trace_id(tid, 0)  # 结束时清空
        except Exception:
            pass
        self.profiler.finish_node(trace_id, ts)

    def trace_decorator(self, name: Optional[str] = None, layer: Optional[str] = None,
                        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None):
        def decorator(fn):
            fn_name = name or (getattr(fn, "__qualname__", None) or getattr(fn, "__name__", str(fn)))
            layer_name = layer or self.default_layer

            @functools.wraps(fn)
            def wrapped(*args, **kwargs):
                # parent id: kwargs can explicitly provide "_parent_trace_id", else use context
                parent = kwargs.pop("_parent_trace_id", current_trace_id())
                trace_id = new_trace_id() if parent is None else new_trace_id()
                # note: if want top-level to reuse incoming trace_id, you can pass it in kwargs
                try:
                    meta = meta_resolver(fn, args, kwargs) if meta_resolver else {}
                except Exception as e:
                    logger.debug(f"meta_resolver error: {e}")
                    meta = {}
                self._record_start(trace_id, parent, fn_name, layer_name, meta)
                # set context for nested calls
                ctx = TraceContext(trace_id, parent)
                ctx.__enter__()
                try:
                    # optional NVTX push to help CUPTI alignment
                    try:
                        if meta and "trace_id" in meta:
                            nvtx_push(f"{meta['trace_id']}|{fn_name}")
                    except Exception:
                        pass
                    res = fn(*args, **kwargs)
                    return res
                finally:
                    # optional NVTX pop
                    try:
                        nvtx_pop()
                    except Exception:
                        pass
                    self._record_end(trace_id)
                    ctx.__exit__(None, None, None)
            return wrapped
        return decorator

    def trace_function(self, fn: Callable, name: Optional[str] = None, layer: Optional[str] = None,
                       meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None) -> Callable:
        return self.trace_decorator(name=name, layer=layer, meta_resolver=meta_resolver)(fn)

    def patch_module_functions(self, module_or_name: Any, func_names: Iterable[str],
                               layer: Optional[str] = None, meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None):
        if isinstance(module_or_name, str):
            module = importlib.import_module(module_or_name)
        else:
            module = module_or_name

        patched = []
        layer_name = layer or self.default_layer
        for name in func_names:
            if not hasattr(module, name):
                logger.debug(f"{module} has no attribute {name}")
                continue
            orig = getattr(module, name)
            if not callable(orig):
                continue
            wrapped = self.trace_function(orig, name, layer_name, meta_resolver)
            key = f"{module.__name__}.{name}"
            with self._lock:
                if key in self._patched:
                    logger.debug(f"{key} already patched")
                    continue
                self._patched[key] = orig
                setattr(module, name, wrapped)
            logger.info(f"patched {key}")
            patched.append((key, orig))
        return patched

    def auto_patch_by_predicate(self, module_or_name: Any, predicate: Callable[[str, Callable], bool],
                                layer: Optional[str] = None, meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None):
        if isinstance(module_or_name, str):
            module = importlib.import_module(module_or_name)
        else:
            module = module_or_name
        patched = []
        for name, obj in vars(module).items():
            if callable(obj) and predicate(name, obj):
                patched += self.patch_module_functions(module, [name], layer=layer, meta_resolver=meta_resolver)
        return patched

    def restore_all(self):
        with self._lock:
            for key, orig in list(self._patched.items()):
                try:
                    modname, funcname = key.rsplit(".", 1)
                    mod = importlib.import_module(modname)
                    setattr(mod, funcname, orig)
                    logger.info(f"restored {key}")
                except Exception as e:
                    logger.error(f"restore failed {key}: {e}")
            self._patched.clear()

    def get_profiler(self) -> Profiler:
        return self.profiler
