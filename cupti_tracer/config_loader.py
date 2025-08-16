# cupti_tracer/config_loader.py
import json
import os
from typing import Dict, Any

def load_config(config_path: str) -> Dict[str, Any]:
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"trace config not found: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    # return whole config; caller uses ["cupti"]
    return data
