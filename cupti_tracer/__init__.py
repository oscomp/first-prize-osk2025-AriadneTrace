# cupti_tracer/__init__.py
from .cupti_loader import init, set_trace_prefix, clear_trace_prefix, read_trace_prefix
from .config_loader import load_config

__all__ = ["init", "set_trace_prefix", "clear_trace_prefix", "read_trace_prefix", "load_config"]
