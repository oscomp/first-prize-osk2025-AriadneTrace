import json
import os
from typing import Dict, Any

def load_pytrace_config(path: str = None) -> Dict[str, Any]:
    default_path = path or os.path.join(os.path.dirname(__file__), "../configs/trace_cfg.json")
    if not os.path.exists(default_path):
        raise FileNotFoundError(f"PythonTracer config not found: {default_path}")
    with open(default_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg.get("python", {})
