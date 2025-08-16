# pytracer/pyhook.py
import os
import uuid
import functools
import importlib
import inspect
import threading
import time
import ctypes
from typing import Optional, Callable, Iterable, List, Any, Dict, Tuple

from .profiler import Profiler, now_ns
from .context import TraceContext, current_trace_id, current_parent_id, set_current_trace, set_current_trace as _set_current_trace
from .utils import get_logger

logger = get_logger("pytracer.pyhook")

# ====== cbpf tracer singleton (lazy init, attach in background) ======
_cbpf_tracer: Optional[Any] = None
_cbpf_tracer_ready: bool = False

def _start_cbpf_tracer_async():
    global _cbpf_tracer, _cbpf_tracer_ready
    try:
        import cbpf_tracer
        from cbpf_tracer.tracer import CPUTracer
    except Exception as e:
        logger.info(f"cbpf_tracer package not available: {e}")
        return

    _cbpf_pkg_dir = os.path.dirname(cbpf_tracer.__file__)
    _cbpf_default_cfg = os.path.join(_cbpf_pkg_dir, "config.json")
    if not os.path.exists(_cbpf_default_cfg):
        _cbpf_default_cfg = os.path.join(os.getcwd(), "cbpf_tracer", "config.json")

    try:
        _cbpf_tracer = CPUTracer(_cbpf_default_cfg)
    except Exception as e:
        logger.warning(f"cbpf tracer init failed: {e}")
        _cbpf_tracer = None
        return

    def _attach_thread():
        global _cbpf_tracer, _cbpf_tracer_ready
        try:
            logger.info("cbpf tracer: starting resolve+attach in background thread")
            _cbpf_tracer._resolve_and_prepare()
            _cbpf_tracer._attach_all()
            _cbpf_tracer_ready = getattr(_cbpf_tracer, "trace_id_map", None) is not None
            logger.info(f"cbpf tracer: attach thread finished. ready={_cbpf_tracer_ready}")
        except Exception as e:
            logger.warning(f"cbpf tracer attach failed in background thread: {e}")
            logger.debug("traceback: ", exc_info=True)
            _cbpf_tracer = None
            _cbpf_tracer_ready = False

    t = threading.Thread(target=_attach_thread, daemon=True, name="cbpf_attach_thread")
    t.start()

# kick off async attach at import time (best-effort)
_start_cbpf_tracer_async()

# ====== helpers ======
def new_trace_id() -> str:
    return uuid.uuid4().hex

# NVTX helpers (best effort)
def nvtx_push(message: str):
    try:
        import torch
        if torch.cuda.is_available():
            import torch.cuda.nvtx as nvtx
            nvtx.range_push(message)
    except Exception:
        pass

def nvtx_pop():
    try:
        import torch
        if torch.cuda.is_available():
            import torch.cuda.nvtx as nvtx
            nvtx.range_pop()
    except Exception:
        pass

def nvtx_mark(message: str):
    try:
        import torch
        if torch.cuda.is_available():
            import torch.cuda.nvtx as nvtx
            nvtx.mark(message)
    except Exception:
        pass

# ====== gettid syscall helper ======
_libc = None
_SYS_gettid = None
def _init_gettid():
    global _libc, _SYS_gettid
    if _libc is not None:
        return
    try:
        _libc = ctypes.CDLL("libc.so.6", use_errno=True)
        # x86_64 SYS_gettid number; if different arch adjust accordingly
        _SYS_gettid = 186
    except Exception:
        _libc = None
        _SYS_gettid = None

def gettid() -> int:
    _init_gettid()
    try:
        if _libc is not None and _SYS_gettid is not None:
            tid = _libc.syscall(_SYS_gettid)
            if isinstance(tid, int) and tid != 0:
                return int(tid)
    except Exception:
        pass
    import threading
    if hasattr(threading, "get_native_id"):
        return threading.get_native_id()
    return threading.get_ident()

# ====== tracer class ======
class PythonTracer:
    def __init__(self, profiler: Optional[Profiler] = None, default_layer: str = "python"):
        self.profiler = profiler if profiler is not None else Profiler()
        self.default_layer = default_layer
        # 保存被 patch 的原始函数： key -> (module_obj, attribute_name, original_callable)
        self._patched: Dict[str, Tuple[Any, str, Callable]] = {}
        self._lock = threading.RLock()

    def auto_patch_from_config(self, cfg_path: str = None):
        # Optional helper: load high-level python patch config (if you implemented config_loader)
        try:
            from .config_loader import load_pytrace_config
            cfg = load_pytrace_config(cfg_path)
            modules: Dict[str, list] = cfg.get("modules", {}) if cfg else {}
            layer_map: Dict[str, str] = cfg.get("layer_map", {}) if cfg else {}
            meta_map: Dict[str, Any] = cfg.get("meta_map", {}) if cfg else {}
        except Exception:
            return

        for mod_name, funcs in modules.items():
            layer_name = layer_map.get(mod_name, self.default_layer)
            # meta_resolver handling simplified: use meta_map by key "module.fn"
            def make_meta_resolver(module_name, meta_map_inner):
                def resolver(fn, args, kwargs):
                    key = f"{module_name}.{getattr(fn, '__name__', '')}"
                    meta_fn_name = meta_map_inner.get(key)
                    if not meta_fn_name:
                        return {}
                    try:
                        # Try to import a function by name from current package (user can implement)
                        parts = meta_fn_name.split(":")  # format modulename:callable
                        if len(parts) == 2:
                            modp, fnname = parts
                            m = importlib.import_module(modp)
                            mf = getattr(m, fnname)
                            return mf(fn, args, kwargs)
                    except Exception:
                        return {}
                    return {}
                return resolver

            meta_resolver = make_meta_resolver(mod_name, meta_map)
            self.patch_module_functions(
                module_or_name=mod_name,
                func_names=funcs,
                layer=layer_name,
                meta_resolver=meta_resolver
            )

    def _update_cbpf_trace_map(self, trace_id_hex: str, tid: int, clear: bool = False):
        global _cbpf_tracer, _cbpf_tracer_ready
        if _cbpf_tracer is None or not _cbpf_tracer_ready:
            return
        trace_prefix = 0 if clear else int(trace_id_hex[:16], 16)
        try:
            _cbpf_tracer.update_trace_id(tid, trace_prefix)
        except Exception:
            # swallow errors
            pass

    def _update_cupti_trace_map(self, trace_id_hex: str, tid: int, clear: bool = False):
        """
        Try to set/clear trace prefix in cupti_tracer shared map.
        This uses lazy import so pytracer can run even when cupti_tracer not installed.
        """
        try:
            # lazy import to avoid hard dependency
            from cupti_tracer.cupti_loader import set_trace_prefix, clear_trace_prefix
        except Exception:
            try:
                # fallback to package-level import if user installed differently
                from cupti_tracer import set_trace_prefix, clear_trace_prefix  # type: ignore
            except Exception:
                return

        try:
            if clear:
                clear_trace_prefix(int(tid))
            else:
                prefix = int(trace_id_hex[:16], 16)
                set_trace_prefix(int(tid), int(prefix))
        except Exception as e:
            # best-effort
            logger.debug(f"_update_cupti_trace_map error: {e}")

    def _record_start(self, trace_id: str, parent_id: Optional[str], name: str, layer: str, meta: Optional[Dict] = None):
        ts = time.time_ns()
        pid, tid = None, None
        try:
            import os
            pid = os.getpid()
            tid = gettid()
            # update cbpf map (if available)
            try:
                self._update_cbpf_trace_map(trace_id, tid, clear=False)
            except Exception:
                pass
            # update cupti shared map (if available)
            try:
                self._update_cupti_trace_map(trace_id, tid, clear=False)
            except Exception:
                pass
        except Exception:
            pass
        self.profiler.add_or_finish(trace_id=trace_id, parent_id=parent_id, layer=layer, name=name,
                                    ts_start=ts, pid=pid, tid=tid, meta=meta or {})

    def _record_end(self, trace_id: str):
        ts = time.time_ns()
        try:
            tid = gettid()
            # clear cbpf map
            try:
                self._update_cbpf_trace_map(trace_id, tid, clear=True)
            except Exception:
                pass
            # clear cupti shared map
            try:
                self._update_cupti_trace_map(trace_id, tid, clear=True)
            except Exception:
                pass
        except Exception:
            pass
        self.profiler.finish_node(trace_id, ts)

    def trace_decorator(self, name: Optional[str] = None, layer: Optional[str] = None,
                        meta_resolver: Optional[Callable[[Callable, tuple, dict], dict]] = None):
        def decorator(fn):
            fn_name = name or getattr(fn, "__qualname__", getattr(fn, "__name__", str(fn)))
            layer_name = layer or self.default_layer

            @functools.wraps(fn)
            def wrapped(*args, **kwargs):
                parent = kwargs.pop("_parent_trace_id", None) or current_trace_id()
                trace_id = new_trace_id()
                try:
                    meta = meta_resolver(fn, args, kwargs) if meta_resolver else {}
                except Exception as e:
                    logger.debug(f"meta_resolver error: {e}")
                    meta = {}
                self._record_start(trace_id, parent, fn_name, layer_name, meta)
                ctx = TraceContext(trace_id, parent)
                ctx.__enter__()
                try:
                    try:
                        if meta and "trace_id" in meta:
                            nvtx_push(f"{meta['trace_id']}|{fn_name}")
                    except Exception:
                        pass
                    res = fn(*args, **kwargs)
                    return res
                finally:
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
            key = f"{getattr(module, '__name__', str(type(module)))}.{name}"
            with self._lock:
                if key in self._patched:
                    logger.debug(f"{key} already patched")
                    continue
                self._patched[key] = (module, name, orig)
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
            for key, (module_obj, attr_name, orig) in list(self._patched.items()):
                try:
                    setattr(module_obj, attr_name, orig)
                    logger.info(f"restored {key}")
                except Exception as e:
                    logger.error(f"restore failed {key}: {e}")
            self._patched.clear()

    def get_profiler(self) -> Profiler:
        return self.profiler
