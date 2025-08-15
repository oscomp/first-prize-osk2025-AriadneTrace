# pytracer/utils.py
import logging
from typing import Any
import requests

def get_logger(name: str, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
        logger.addHandler(h)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger

logger = get_logger("pytracer.utils")

def http_post_json(url: str, data: Any, timeout: float = 5.0):
    headers = {"Content-Type": "application/json"}
    return requests.post(url, json=data, headers=headers, timeout=timeout)

def nvtx_mark(message: str):
    """Best-effort NVTX mark (optional). No-op if nvtx not available."""
    try:
        # Preferred: torch.cuda.nvtx
        import torch
        if torch.cuda.is_available():
            import torch.cuda.nvtx as nvtx
            nvtx.range_push(message)
            nvtx.range_pop()
            return
    except Exception:
        pass
    try:
        # Fallback: nvtx python pkg (cupy ships nvtx sometimes)
        import nvtx
        nvtx.mark(message)  # type: ignore
        return
    except Exception:
        pass
    # Silent no-op
