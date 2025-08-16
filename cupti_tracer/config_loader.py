import os
import json
from typing import Dict, Any

def load_cupti_config(path: str = None) -> Dict[str, Any]:
    """
    Load cupti config from configs/trace_cfg.json
    Returns dict with keys: 'kernels', 'nccl_ops', etc.
    """
    default_path = path or os.path.join(os.path.dirname(__file__), "../configs/trace_cfg.json")
    if not os.path.exists(default_path):
        raise FileNotFoundError(f"cupti_tracer config not found: {default_path}")
    with open(default_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg.get("cupti", {})
