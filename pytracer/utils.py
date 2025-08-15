# pytracer/utils.py
import logging
from typing import Any
import requests

def get_logger(name: str, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        ch = logging.StreamHandler()
        ch.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
        logger.addHandler(ch)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger

logger = get_logger("pytracer.utils")

def http_post_json(url: str, data: Any, timeout: float = 5.0):
    headers = {"Content-Type": "application/json"}
    return requests.post(url, json=data, headers=headers, timeout=timeout)

def nvtx_mark(message: str):
    """Best-effort NVTX range push/pop or mark. Silent if not available."""
    try:
        import torch
        # torch.cuda.nvtx supports range_push/pop
        if torch.cuda.is_available():
            try:
                import torch.cuda.nvtx as nvtx
                nvtx.range_push(message)
                nvtx.range_pop()
                return
            except Exception:
                pass
    except Exception:
        pass
    try:
        import nvtx
        nvtx.mark(message)  # type: ignore
    except Exception:
        pass
