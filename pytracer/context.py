# pytracer/context.py
import contextvars
from typing import Optional

_current_trace_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("_current_trace_id", default=None)
_current_parent_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("_current_parent_id", default=None)

def current_trace_id() -> Optional[str]:
    return _current_trace_id.get()

def current_parent_id() -> Optional[str]:
    return _current_parent_id.get()

def set_current_trace(trace_id: Optional[str], parent_id: Optional[str] = None):
    _current_trace_id.set(trace_id)
    _current_parent_id.set(parent_id)

class TraceContext:
    """Context manager to set trace_id and parent_id for the current context."""
    def __init__(self, trace_id: Optional[str], parent_id: Optional[str] = None):
        self.trace_id = trace_id
        self.parent_id = parent_id
        self._tok_t = None
        self._tok_p = None

    def __enter__(self):
        self._tok_t = _current_trace_id.set(self.trace_id)
        self._tok_p = _current_parent_id.set(self.parent_id)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._tok_t is not None:
            _current_trace_id.reset(self._tok_t)
        if self._tok_p is not None:
            _current_parent_id.reset(self._tok_p)
