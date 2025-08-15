import threading

class TraceContext:
    _local = threading.local()

    @classmethod
    def set_trace_id(cls, trace_id):
        cls._local.trace_id = trace_id

    @classmethod
    def get_trace_id(cls):
        return getattr(cls._local, "trace_id", 0)
