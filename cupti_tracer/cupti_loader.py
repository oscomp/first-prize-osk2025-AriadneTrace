import os
import threading
import ctypes
import json
from typing import Optional, Dict, Any, List

from .config_loader import load_cupti_config
from pytracer.profiler import Profiler, TraceNode, now_ns

# ------------- singleton tracer -------------
_cupti_tracer: Optional["CuptiTracer"] = None
_lock = threading.RLock()

def get_tracer() -> "CuptiTracer":
    global _cupti_tracer
    if _cupti_tracer is None:
        with _lock:
            if _cupti_tracer is None:
                _cupti_tracer = CuptiTracer()
    return _cupti_tracer

# ------------- main tracer class -------------
class CuptiTracer:
    """
    CUPTI tracer interface for Python layer.
    - Tracks cuda kernel launches, memcpy, and NCCL ops.
    - Stores TraceNode in provided Profiler.
    """
    def __init__(self, profiler: Optional[Profiler] = None):
        self.profiler = profiler or Profiler()
        self._lock = threading.RLock()
        self._current_trace_id: Optional[str] = None
        self.config: Dict[str, Any] = load_cupti_config()
        self._attached = False

        # 可扩展：CUDA kernel / NCCL op 白名单
        self.kernels: List[str] = self.config.get("kernels", [])
        self.nccl_ops: List[str] = self.config.get("nccl_ops", [])

        self._init_hook()

    # ------------------ hook init ------------------
    def _init_hook(self):
        """
        LD_PRELOAD/CUPTI hook shared lib init
        """
        # 默认共享库路径，可以从环境变量覆盖
        lib_path = os.getenv("CUPTI_TRACER_SO", os.path.join(os.path.dirname(__file__), "cupti_hook.so"))
        if not os.path.exists(lib_path):
            # 可以先用 make 编译 cupti_hook.cpp
            return

        try:
            self._lib = ctypes.CDLL(lib_path)
            # 定义 C++ 导出接口
            self._lib.set_current_trace_id.argtypes = [ctypes.c_char_p]
            self._lib.set_current_trace_id.restype = None
            self._attached = True
        except Exception as e:
            self._lib = None
            self._attached = False

    # ------------------ trace_id 控制 ------------------
    def set_trace_id(self, trace_id: str):
        """
        Set current trace_id for LD_PRELOAD / CUPTI callback
        """
        self._current_trace_id = trace_id
        if self._attached and self._lib:
            try:
                self._lib.set_current_trace_id(trace_id.encode())
            except Exception:
                pass

    # ------------------ 记录事件 ------------------
    def record_event(self, name: str, ts_start: Optional[int] = None, ts_end: Optional[int] = None,
                     meta: Optional[Dict[str, Any]] = None):
        ts_start = ts_start or now_ns()
        trace_id = self._current_trace_id or f"cupti_{ts_start}"
        node = TraceNode(
            trace_id=trace_id,
            parent_id=None,
            layer="cuda",
            name=name,
            ts_start=ts_start,
            ts_end=ts_end,
            meta=meta or {}
        )
        self.profiler.add_node(node)
        return node

    # ------------------ export ------------------
    def get_profiler(self) -> Profiler:
        return self.profiler

    def save_json(self, path: str):
        self.profiler.save_json(path)

    def save_perfetto(self, path: str):
        self.profiler.save_perfetto(path)
