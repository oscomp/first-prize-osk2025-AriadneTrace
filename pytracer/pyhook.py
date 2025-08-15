# pytracer/pyhook.py
import uuid
import inspect
import importlib
import functools
import threading
from typing import Optional, Callable, Iterable, List, Any

from .profiler import Profiler, now_ns
from .context import current_trace_id, TraceContext
from .utils import get_logger, nvtx_mark as _nvtx_mark

logger = get_logger("pytracer.hook")

def new_trace_id() -> str:
    return uuid.uuid4().hex

# re-export nvtx_mark for your example imports
def nvtx_mark(msg: str):
    _nvtx_mark(msg)

class PythonTracer:
    """Python-level tracer with monkey-patch & decorator support (sync + async)."""
    def __init__(self, profiler: Optional[Profiler] = None, default_layer: str = "python", nvtx: bool = False):
        self.profiler = profiler or Profiler()
        self.default_layer = default_layer
        self.enable_nvtx = nvtx
        self._patched: dict[tuple[str, str], Any] = {}
        self._lock = threading.RLock()

    # --- internals ---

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
        self.profiler.add_or_finish(
            trace_id=trace_id, parent_id=parent_id, layer=layer, name=name,
            ts_start=ts, pid=pid, tid=tid, meta=meta or {}
        )
        if self.enable_nvtx:
            try:
                _nvtx_mark(f"{name}:B trace_id={trace_id} parent_id={parent_id}")
            except Exception:
                pass

    def _record_end(self, trace_id: str, name: Optional[str] = None):
        self.profiler.finish_node(trace_id, now_ns())
        if self.enable_nvtx and name:
            try:
                _nvtx_mark(f"{name}:E trace_id={trace_id}")
            except Exception:
                pass

    # --- public API ---

    def trace_decorator(
        self,
        name: Optional[str] = None,
        layer: Optional[str] = None,
        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None,
    ):
        """Decorator for functions/methods (sync or async)."""
        def _decorator(fn: Callable):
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
                    token_cm = TraceContext(trace_id, parent_id)
                    token_cm.__enter__()
                    try:
                        res = await fn(*args, **kwargs)
                    finally:
                        self._record_end(trace_id, fn_name)
                        token_cm.__exit__(None, None, None)
                    return res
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
                token_cm = TraceContext(trace_id, parent_id)
                token_cm.__enter__()
                try:
                    return fn(*args, **kwargs)
                finally:
                    self._record_end(trace_id, fn_name)
                    token_cm.__exit__(None, None, None)
            return _wrap
        return _decorator

    def trace_function(
        self,
        fn: Callable,
        name: Optional[str] = None,
        layer: Optional[str] = None,
        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None,
    ) -> Callable:
        """Wrap a single callable and return the wrapped version."""
        return self.trace_decorator(name=name, layer=layer, meta_resolver=meta_resolver)(fn)

    def patch_module_functions(
        self,
        module_or_class: Any,
        func_names: Iterable[str],
        layer: Optional[str] = None,
        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None,
    ) -> List[str]:
        """Monkey-patch given attributes on a module or class if callable."""
        # If it's a string, import module
        target = module_or_class
        if isinstance(module_or_class, str):
            target = importlib.import_module(module_or_class)

        patched_fullnames: List[str] = []
        for name in func_names:
            if not hasattr(target, name):
                logger.debug(f"patch skip: {target} has no attr {name}")
                continue
            orig = getattr(target, name)
            if not callable(orig):
                continue
            wrapped = self.trace_function(orig, name=name, layer=layer, meta_resolver=meta_resolver)
            with self._lock:
                key = (getattr(target, "__module__", str(target)), f"{getattr(target, '__name__', type(target).__name__)}.{name}")
                if key not in self._patched:
                    self._patched[key] = (target, name, orig)
                    setattr(target, name, wrapped)
                    fq = f"{target}.{name}"
                    patched_fullnames.append(fq)
                    logger.info(f"patched: {fq}")
        return patched_fullnames

    def auto_hook_by_predicate(
        self,
        module_or_name: Any,
        predicate: Callable[[str, Callable], bool],
        layer: Optional[str] = None,
        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None,
    ) -> List[str]:
        """Patch every callable attr in a module/class matching predicate(name, obj)."""
        target = module_or_name
        if isinstance(module_or_name, str):
            target = importlib.import_module(module_or_name)

        patched = []
        for name, obj in vars(target).items():
            if callable(obj) and predicate(name, obj):
                patched += self.patch_module_functions(target, [name], layer=layer, meta_resolver=meta_resolver)
        return patched

    def restore_all(self):
        """Restore all patched callables."""
        with self._lock:
            for key, (target, name, orig) in list(self._patched.items()):
                try:
                    setattr(target, name, orig)
                    logger.info(f"restored: {target}.{name}")
                except Exception as e:
                    logger.error(f"restore failed: {target}.{name}: {e}")
            self._patched.clear()

    # helper to expose profiler
    def get_profiler(self) -> Profiler:
        return self.profiler
