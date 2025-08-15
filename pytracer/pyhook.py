# pytracer/pyhook.py
import uuid
import inspect
import importlib
import functools
import threading
from typing import Optional, Callable, Iterable, List, Any, Tuple, Dict

from .profiler import Profiler, now_ns
from .context import current_trace_id, TraceContext
from .utils import get_logger, nvtx_mark as _nvtx_mark

logger = get_logger("pytracer.hook")

def new_trace_id() -> str:
    return uuid.uuid4().hex

def nvtx_mark(msg: str):
    _nvtx_mark(msg)

class PythonTracer:
    def __init__(self, profiler: Optional[Profiler] = None, default_layer: str = "python", enable_nvtx: bool = False):
        self.profiler = profiler or Profiler()
        self.default_layer = default_layer
        self.enable_nvtx = enable_nvtx
        # mapping key -> (target_object, attr_name, original_callable)
        self._patched: Dict[Tuple[str, str], Tuple[Any, str, Callable]] = {}
        self._lock = threading.RLock()

    # internal helpers
    def _record_start(self, trace_id: str, parent_id: Optional[str], name: str, layer: str, meta: Optional[dict]):
        ts = now_ns()
        pid = None
        tid = None
        try:
            import os, threading as th
            pid = os.getpid()
            tid = th.get_native_id() if hasattr(th, "get_native_id") else th.get_ident()
        except Exception:
            pass
        self.profiler.add_or_finish(trace_id=trace_id, parent_id=parent_id, layer=layer, name=name,
                                    ts_start=ts, pid=pid, tid=tid, meta=meta or {})
        if self.enable_nvtx:
            try:
                nvtx_msg = f"{name}:B trace_id={trace_id} parent_id={parent_id}"
                _nvtx_mark(nvtx_msg)
            except Exception:
                pass

    def _record_end(self, trace_id: str, name: Optional[str]):
        self.profiler.finish_node(trace_id, now_ns())
        if self.enable_nvtx and name:
            try:
                _nvtx_mark(f"{name}:E trace_id={trace_id}")
            except Exception:
                pass

    # decorator generator (sync/async aware)
    def trace_decorator(self, name: Optional[str] = None, layer: Optional[str] = None,
                        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None):
        def decorator(fn: Callable):
            fn_name = name or getattr(fn, "__qualname__", getattr(fn, "__name__", "unknown"))
            layer_name = layer or self.default_layer

            if inspect.iscoroutinefunction(fn):
                @functools.wraps(fn)
                async def _awrap(*args, **kwargs):
                    parent_id = kwargs.pop("_parent_trace_id", current_trace_id())
                    trace_id = new_trace_id()
                    meta = None
                    if meta_resolver:
                        try:
                            meta = meta_resolver(fn, args, kwargs) or {}
                        except Exception:
                            meta = None
                    self._record_start(trace_id, parent_id, fn_name, layer_name, meta)
                    ctx = TraceContext(trace_id, parent_id)
                    ctx.__enter__()
                    try:
                        return await fn(*args, **kwargs)
                    finally:
                        self._record_end(trace_id, fn_name)
                        ctx.__exit__(None, None, None)
                return _awrap

            @functools.wraps(fn)
            def _wrap(*args, **kwargs):
                parent_id = kwargs.pop("_parent_trace_id", current_trace_id())
                trace_id = new_trace_id()
                meta = None
                if meta_resolver:
                    try:
                        meta = meta_resolver(fn, args, kwargs) or {}
                    except Exception:
                        meta = None
                self._record_start(trace_id, parent_id, fn_name, layer_name, meta)
                ctx = TraceContext(trace_id, parent_id)
                ctx.__enter__()
                try:
                    return fn(*args, **kwargs)
                finally:
                    self._record_end(trace_id, fn_name)
                    ctx.__exit__(None, None, None)
            return _wrap
        return decorator

    def trace_function(self, fn: Callable, name: Optional[str] = None, layer: Optional[str] = None,
                       meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None) -> Callable:
        return self.trace_decorator(name=name, layer=layer, meta_resolver=meta_resolver)(fn)

    def patch_module_functions(self, module_or_class: Any, func_names: Iterable[str],
                               layer: Optional[str] = None,
                               meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None) -> List[str]:
        """Patch attributes named in func_names on the provided module/class object.
        module_or_class may be: module object, module import string, or class object.
        Returns list of patched full-names.
        """
        target = module_or_class
        if isinstance(module_or_class, str):
            target = importlib.import_module(module_or_class)

        patched = []
        layer_name = layer or self.default_layer
        for name in func_names:
            if not hasattr(target, name):
                logger.debug(f"skip patch: {getattr(target, '__name__', str(target))}.{name} (missing)")
                continue
            orig = getattr(target, name)
            if not callable(orig):
                logger.debug(f"skip patch: {getattr(target, '__name__', str(target))}.{name} (not callable)")
                continue
            wrapped = self.trace_function(orig, name=name, layer=layer_name, meta_resolver=meta_resolver)
            with self._lock:
                # store by (module_name, attrname) key
                module_name = getattr(target, "__module__", getattr(target, "__name__", str(target)))
                key = (module_name, name)
                if key in self._patched:
                    logger.debug(f"already patched: {module_name}.{name}")
                    continue
                # set attribute
                try:
                    setattr(target, name, wrapped)
                except Exception as e:
                    logger.error(f"failed to set attr {target}.{name}: {e}")
                    continue
                self._patched[key] = (target, name, orig)
                fq = f"{module_name}.{name}"
                patched.append(fq)
                logger.info(f"patched {fq}")
        return patched

    def auto_hook_by_predicate(self, module_or_name: Any, predicate: Callable[[str, Callable], bool],
                               layer: Optional[str] = None, meta_resolver: Optional[Callable] = None) -> List[str]:
        target = module_or_name
        if isinstance(module_or_name, str):
            target = importlib.import_module(module_or_name)
        patched = []
        for name, obj in vars(target).items():
            if callable(obj) and predicate(name, obj):
                patched += self.patch_module_functions(target, [name], layer=layer, meta_resolver=meta_resolver)
        return patched

    def restore_all(self):
        with self._lock:
            for (module_name, name), (target, attr, orig) in list(self._patched.items()):
                try:
                    setattr(target, name, orig)
                    logger.info(f"restored {module_name}.{name}")
                except Exception as e:
                    logger.error(f"restore failed {module_name}.{name}: {e}")
            self._patched.clear()

    def get_profiler(self) -> Profiler:
        return self.profiler
