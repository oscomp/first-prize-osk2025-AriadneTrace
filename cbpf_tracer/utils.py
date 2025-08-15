import json
import logging
import os
import re
import subprocess
from typing import List, Dict, Tuple, Optional

def get_logger(name: str = "cbpf") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler()
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        h.setFormatter(fmt)
        logger.addHandler(h)
        logger.setLevel(os.environ.get("CBPF_LOGLEVEL", "INFO"))
    return logger

logger = get_logger("cbpf")

def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_json(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)

def run_nm_defined(so_path: str) -> List[str]:
    """
    Return mangled symbol list from `nm -D --defined-only`.
    Third column is the symbol name; we keep raw (mangled) for attach.
    """
    if not os.path.exists(so_path):
        raise FileNotFoundError(so_path)
    cmd = ["nm", "-D", "--defined-only", so_path]
    out = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT)
    symbols = []
    for line in out.splitlines():
        # typical: 0000000000031be0 T _Z11copy_blocks...
        parts = line.strip().split()
        if len(parts) >= 3:
            sym = parts[-1]
            # filter out non-text maybe if needed; here keep all
            symbols.append(sym)
    return symbols

def demangle(name: str) -> str:
    """Try to demangle via c++filt if available. Otherwise return original."""
    try:
        out = subprocess.check_output(["c++filt", name], text=True)
        return out.strip()
    except Exception:
        return name

def resolve_symbols(so_path: str, patterns: List[str], treat_as_regex: bool) -> List[str]:
    """
    Given an so and pattern list, return a unique list of mangled symbols to attach.
    - If treat_as_regex=True: patterns are regex applied to *mangled* names.
    - Else: patterns are exact mangled names.
    """
    all_syms = run_nm_defined(so_path)
    resolved = set()
    if treat_as_regex:
        regexes = [re.compile(p) for p in patterns]
        for s in all_syms:
            if any(r.search(s) for r in regexes):
                resolved.add(s)
    else:
        # exact list
        for p in patterns:
            if p in all_syms:
                resolved.add(p)
    return list(resolved)

def us_time_from_ns(ns: int) -> int:
    return ns // 1000
