import os
import uuid
from contextlib import contextmanager

def set_process_trace_id(trace_id: str):
    os.environ["PYTRACER_TRACE_ID"] = trace_id

def get_process_trace_id():
    return os.environ.get("PYTRACER_TRACE_ID")

@contextmanager
def TraceIdEnv(tid: str = None):
    old = os.environ.get("PYTRACER_TRACE_ID")
    if tid is None:
        tid = uuid.uuid4().hex
    os.environ["PYTRACER_TRACE_ID"] = tid
    try:
        yield tid
    finally:
        if old is None:
            os.environ.pop("PYTRACER_TRACE_ID", None)
        else:
            os.environ["PYTRACER_TRACE_ID"] = old
