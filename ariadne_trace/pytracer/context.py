import threading

class TraceContext:
    _local = threading.local()

    def __init__(self, trace_id=None, parent_id=None):
        self.trace_id = trace_id
        self.parent_id = parent_id

    def __enter__(self):
        type(self)._local.trace_id = self.trace_id
        type(self)._local.parent_id = self.parent_id
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        type(self)._local.trace_id = getattr(type(self)._local, "trace_id", None)
        type(self)._local.parent_id = getattr(type(self)._local, "parent_id", None)

def current_trace_id():
    return getattr(TraceContext._local, "trace_id", None)

def current_parent_id():
    return getattr(TraceContext._local, "parent_id", None)

def set_current_trace(trace_id, parent_id=None):
    TraceContext._local.trace_id = trace_id
    TraceContext._local.parent_id = parent_id
