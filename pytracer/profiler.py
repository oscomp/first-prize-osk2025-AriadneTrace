# pytracer/profiler.py
import time
import threading
import json
from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, Any, List

from .utils import get_logger, http_post_json

logger = get_logger("pytracer.profiler")

def now_ns() -> int:
    return time.time_ns()

@dataclass
class TraceNode:
    trace_id: str
    parent_id: Optional[str]
    layer: str             # 'python' / 'runtime' / 'cuda' / 'gpu'
    name: str              # func/op/kernel
    ts_start: int          # ns
    ts_end: Optional[int] = None
    pid: Optional[int] = None
    tid: Optional[int] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    def finish(self, ts_end: Optional[int] = None):
        self.ts_end = ts_end if ts_end is not None else now_ns()

    def duration_ns(self) -> Optional[int]:
        return None if self.ts_end is None else (self.ts_end - self.ts_start)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_perfetto_events(self) -> List[Dict[str, Any]]:
        """Return two Perfetto events (B/E). Timestamps are in microseconds."""
        pid = self.pid or 0
        tid = self.tid or 0
        ts_b = self.ts_start // 1_000
        ev = [{
            "name": self.name,
            "cat": self.layer,
            "ph": "B",
            "ts": ts_b,
            "pid": pid,
            "tid": tid,
            "args": self.meta or {},
        }]
        if self.ts_end is not None:
            ts_e = self.ts_end // 1_000
            ev.append({
                "name": self.name,
                "cat": self.layer,
                "ph": "E",
                "ts": ts_e,
                "pid": pid,
                "tid": tid,
                "args": {},
            })
        return ev

class Profiler:
    def __init__(self):
        self._lock = threading.RLock()
        self._nodes: Dict[str, TraceNode] = {}
        self._order: List[str] = []

    def add_node(self, node: TraceNode):
        with self._lock:
            self._nodes[node.trace_id] = node
            self._order.append(node.trace_id)
            logger.debug(f"add_node: {node.trace_id} {node.name} layer={node.layer}")

    def finish_node(self, trace_id: str, ts_end: Optional[int] = None):
        with self._lock:
            node = self._nodes.get(trace_id)
            if not node:
                logger.error(f"finish_node: not found trace_id={trace_id}")
                return
            node.finish(ts_end)
            logger.debug(f"finish_node: {trace_id} dur={node.duration_ns()}ns")

    def add_or_finish(self, *, trace_id: str, parent_id: Optional[str], layer: str, name: str,
                      ts_start: Optional[int] = None, ts_end: Optional[int] = None,
                      pid: Optional[int] = None, tid: Optional[int] = None, meta: Optional[Dict] = None):
        if ts_start is not None:
            self.add_node(TraceNode(
                trace_id=trace_id,
                parent_id=parent_id,
                layer=layer,
                name=name,
                ts_start=ts_start,
                ts_end=ts_end,
                pid=pid, tid=tid,
                meta=meta or {}
            ))
        elif ts_end is not None:
            self.finish_node(trace_id, ts_end)

    def export_json(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._nodes[tid].to_dict() for tid in self._order]

    def export_perfetto(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        with self._lock:
            for tid in self._order:
                out.extend(self._nodes[tid].to_perfetto_events())
        return out

    def save_json(self, path: str):
        data = self.export_json()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def save_perfetto(self, path):
        events = []
        for tr in self.traces:  # self.traces 是 python_layer_traces.json 格式的列表
            events.append({
                "name": tr["name"],
                "cat": tr["layer"],
                "ph": "B",
                "ts": int(tr["ts_start"] / 1000),  # 转成 μs
                "pid": tr["pid"],
                "tid": tr["tid"],
                "args": tr.get("meta", {})
            })
            events.append({
                "name": tr["name"],
                "cat": tr["layer"],
                "ph": "E",
                "ts": int(tr["ts_end"] / 1000),
                "pid": tr["pid"],
                "tid": tr["tid"],
                "args": {}
            })
        with open(path, "w", encoding="utf-8") as f:
            json.dump(events, f, indent=2)

    def clear(self):
        with self._lock:
            self._nodes.clear()
            self._order.clear()

    def push_to_server(self, url: str, timeout: float = 5.0, batch: bool = True):
        payload = self.export_json() if batch else [self._nodes[self._order[-1]].to_dict()]  # last node
        r = http_post_json(url, payload, timeout=timeout)
        logger.info(f"push_to_server: {len(payload)} nodes -> {url} status={getattr(r, 'status_code', 'N/A')}")
        return r
