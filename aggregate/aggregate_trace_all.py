#!/usr/bin/env python3
"""
aggregate_trace_all.py

Aggregate and link traces from:
 - Python / cbpf trace JSON (list of trace nodes with trace_id / parent_id / ts_start/ts_end)
 - Perfetto JSON(s) (list of perfetto-style events)
 - cupti JSON(s) (may be full JSON or newline-delimited JSON objects)

Output: CSV with one line per event including matched python node and reconstructed chain.

Usage examples:
python aggregate_trace_all.py \
  --python_cbpf_json python_and_ebpf_layer_traces.json \
  --perfetto_jsons python_and_ebpf_layer_perfetto.json \
  --cupti_jsons cupti_perfetto_3737036.json \
  --out full_trace_chain.csv
"""

import json
import argparse
import csv
import os
import sys
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime, timezone

# ---- Helpers to load various JSON-ish formats ----
def load_json_flexible(path: str) -> Any:
    """
    Try to load a file as JSON. If it fails (Extra data), attempt:
      - If file looks like newline-delimited JSON objects -> parse per-line
      - If file content is a raw list on multiple lines, attempt json.load again
      - Otherwise raise
    Returns parsed Python object (list/dict)
    """
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    text_stripped = text.strip()
    if not text_stripped:
        return None
    # Try normal load
    try:
        return json.loads(text_stripped)
    except json.JSONDecodeError as e:
        # Try line-delimited JSON (each line a full JSON object)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        objs = []
        success_all = True
        for ln in lines:
            try:
                objs.append(json.loads(ln))
            except Exception:
                success_all = False
                break
        if success_all and objs:
            return objs
        # Try wrapping with [ ... ] by joining lines with commas (last resort)
        try:
            joined = "[" + ",".join(lines) + "]"
            return json.loads(joined)
        except Exception:
            # give up
            raise

# ---- Load python trace nodes ----
def load_python_nodes(path: str) -> List[Dict[str, Any]]:
    """
    Expect path to contain list of trace nodes as produced by pytracer.profiler.save_json.
    Each node: trace_id, parent_id, layer, name, ts_start (ns), ts_end (ns), pid, tid, meta
    """
    data = load_json_flexible(path)
    if data is None:
        return []
    if isinstance(data, dict):
        # maybe wrapped; try to find list
        # if e.g. {"nodes": [...]}
        for v in data.values():
            if isinstance(v, list):
                data = v
                break
    if not isinstance(data, list):
        raise ValueError(f"python_cbpf_json not a list: {path}")
    return data

# ---- Perfetto loader / normalizer ----
def load_perfetto_events(path: str) -> List[Dict[str, Any]]:
    """
    Load perfetto events file. Accept either a plain list (JSON) or dict with "traceEvents" key,
    or newline-delimited JSON objects.
    Each perfetto event should have fields like: name, cat, ph, ts (us), pid, tid, args
    """
    data = load_json_flexible(path)
    if data is None:
        return []
    # If it's a dict with "traceEvents"
    if isinstance(data, dict) and "traceEvents" in data:
        evs = data["traceEvents"]
    elif isinstance(data, list):
        evs = data
    elif isinstance(data, dict):
        # single perfetto event?
        evs = [data]
    else:
        raise ValueError(f"Unsupported perfetto file format: {path}")
    # Ensure each event has ts (us)
    normalized = []
    for e in evs:
        if not isinstance(e, dict):
            continue
        # Some perfetto outputs use "ts" or "ts" as microseconds. Keep as is.
        if "ts" not in e and "ts_us" in e:
            e["ts"] = e["ts_us"]
        normalized.append(e)
    return normalized

# ---- cupti loader (line-delimited or full JSON) ----
def load_cupti_events(path: str) -> List[Dict[str, Any]]:
    """
    cupti outputs may be newline-delimited JSON or a JSON list. Use flexible loader.
    cupti perfetto-like logs may include top-level keys like name, cat, ph, ts, pid, tid, trace_id.
    """
    data = load_json_flexible(path)
    if data is None:
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        # Could be a perfetto wrapper, or single event
        if "traceEvents" in data:
            return data["traceEvents"]
        else:
            return [data]
    raise ValueError(f"Unsupported cupti format: {path}")

# ---- Utilities ----
def ns_to_us(ns: int) -> int:
    return int(ns // 1000)

def iso_from_us(us: int) -> str:
    dt = datetime.fromtimestamp(us / 1_000_000.0, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")

# ---- Core aggregation logic ----
class TraceIndex:
    def __init__(self, python_nodes: List[Dict[str, Any]]):
        # map full trace_id -> node dict
        self.nodes_by_id: Dict[str, Dict[str, Any]] = {}
        # map prefix (first 16 hex chars) -> list of nodes (sorted by ts_start_us)
        self.prefix_index: Dict[str, List[Dict[str, Any]]] = {}
        # also index by (pid, tid) for fallback by timestamp
        self.pid_tid_index: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}

        for n in python_nodes:
            # Basic normalization
            tid = n.get("tid")
            pid = n.get("pid")
            trace_id = n.get("trace_id") or n.get("trace") or n.get("id")
            if not trace_id:
                continue
            parent_id = n.get("parent_id")
            ts_start_ns = n.get("ts_start") or n.get("ts") or 0
            ts_end_ns = n.get("ts_end") or None
            n["_ts_start_us"] = ns_to_us(int(ts_start_ns))
            n["_ts_end_us"] = ns_to_us(int(ts_end_ns)) if ts_end_ns else None
            # store
            self.nodes_by_id[trace_id] = n
            prefix = trace_id[:16]
            self.prefix_index.setdefault(prefix, []).append(n)
            if pid is not None and tid is not None:
                self.pid_tid_index.setdefault((int(pid), int(tid)), []).append(n)

        # sort lists by start time
        for k in self.prefix_index:
            self.prefix_index[k].sort(key=lambda x: x["_ts_start_us"])
        for k in self.pid_tid_index:
            self.pid_tid_index[k].sort(key=lambda x: x["_ts_start_us"])

    def find_by_prefix_and_time(self, prefix: str, ts_us: int) -> Optional[Dict[str, Any]]:
        """
        Given a prefix hex (string) and event ts_us, return the best matching node:
        - prefer node whose [start,end] interval contains ts_us
        - otherwise choose the node with the latest start <= ts_us
        - otherwise choose the nearest node by start time
        """
        if not prefix:
            return None
        arr = self.prefix_index.get(prefix)
        if not arr:
            return None
        # first pass: find enclosing interval
        for n in arr:
            s = n["_ts_start_us"]
            e = n["_ts_end_us"]
            if e is not None and s <= ts_us <= e:
                return n
        # second: latest start <= ts_us
        cand = None
        for n in arr:
            if n["_ts_start_us"] <= ts_us:
                cand = n
        if cand:
            return cand
        # third: nearest by start
        nearest = min(arr, key=lambda x: abs(x["_ts_start_us"] - ts_us))
        return nearest

    def find_by_pid_tid_and_time(self, pid: int, tid: int, ts_us: int) -> Optional[Dict[str, Any]]:
        arr = self.pid_tid_index.get((pid, tid))
        if not arr:
            return None
        # same heuristic
        for n in arr:
            s = n["_ts_start_us"]
            e = n["_ts_end_us"]
            if e is not None and s <= ts_us <= e:
                return n
        cand = None
        for n in arr:
            if n["_ts_start_us"] <= ts_us:
                cand = n
        if cand:
            return cand
        return min(arr, key=lambda x: abs(x["_ts_start_us"] - ts_us))

    def chain_from_node(self, node: Dict[str, Any], max_depth: int = 128) -> Tuple[List[str], List[str]]:
        """
        Walk parent_id pointers upward to build chain of (name, trace_id).
        Returns (names_list, trace_ids_list) from root -> node.
        """
        names = []
        ids = []
        cur = node
        depth = 0
        while cur is not None and depth < max_depth:
            tid = cur.get("trace_id")
            names.append(cur.get("name", ""))
            ids.append(tid)
            parent = cur.get("parent_id")
            if not parent:
                break
            cur = self.nodes_by_id.get(parent)
            depth += 1
        # currently this walks upwards from node -> root; reverse to root->node
        names.reverse()
        ids.reverse()
        return names, ids

# ---- Event processing and output ----
def normalize_event_ts(event: Dict[str, Any]) -> Optional[int]:
    """
    Ensure event has microsecond timestamp as int in 'ts_us'.
    Accepts 'ts' (us), 'ts_us', or for raw cbpf events 'ts_ns' (ns).
    """
    if event is None:
        return None
    if "ts" in event and isinstance(event["ts"], (int, float)):
        return int(event["ts"])
    if "ts_us" in event and isinstance(event["ts_us"], (int, float)):
        return int(event["ts_us"])
    if "ts_ns" in event and isinstance(event["ts_ns"], (int, float)):
        return ns_to_us(int(event["ts_ns"]))
    # sometimes perfetto files use 'ts' as float string; try cast
    for k in ("ts", "ts_us", "ts_ns"):
        if k in event:
            try:
                v = int(float(event[k]))
                if k == "ts_ns":
                    return ns_to_us(v)
                return v
            except Exception:
                pass
    return None

def extract_prefix_from_event(event: Dict[str, Any]) -> Optional[str]:
    """
    Try to extract trace prefix (hex string) from various fields:
      - event["trace_id"] (string)
      - event.get("args", {}).get("trace_id")
      - event.get("trace_hash") numeric (format to 16-hex)
      - event.get("args", {}).get("trace_hash")
    Return prefix string (lowercase hex, without 0x) trimmed to 16 chars, or None.
    """
    if not event:
        return None
    cand = None
    if "trace_id" in event and event["trace_id"]:
        cand = str(event["trace_id"])
    if cand is None:
        args = event.get("args") or {}
        if isinstance(args, dict):
            cand = args.get("trace_id") or args.get("trace_hash")
    # check numeric trace_hash
    if cand is None:
        if "trace_hash" in event and isinstance(event["trace_hash"], (int, float)):
            try:
                return f"{int(event['trace_hash']):016x}"
            except Exception:
                pass
    if cand is None:
        return None
    # cand may be numeric string or hex string.
    # If it looks like a decimal numeric string maybe produced by mistaken int->str; try int->hex
    cand_str = str(cand)
    # if cand_str contains non-hex characters (like decimal digits only but intended hex), try to parse as int decimal -> hex
    # If cand_str length > 16 and contains only hex digits, keep left 16?
    # We'll try a few heuristics:
    s = cand_str.strip()
    # remove possible 0x
    if s.startswith("0x") or s.startswith("0X"):
        s = s[2:]
    # if it's purely decimal digits and too long, attempt parse decimal -> hex
    if s.isdigit():
        try:
            val = int(s, 10)
            return f"{val:016x}"
        except Exception:
            pass
    # if it looks hex
    import re
    if re.fullmatch(r"[0-9a-fA-F]+", s):
        # prefer last 16 hex chars? But our convention earlier uses first 16 of full trace id.
        # Many producers stored prefix as full 16-hex prefix. So if s length >= 16, use first 16.
        if len(s) >= 16:
            return s[:16].lower()
        else:
            # pad left with zeros
            return s.rjust(16, "0").lower()
    # fallback: try parse as int
    try:
        val = int(s, 0)
        return f"{val:016x}"
    except Exception:
        return None

def aggregate_traces(python_cbpf_json: str, perfetto_jsons: List[str], cupti_jsons: List[str], out_csv: str):
    # load python nodes
    python_nodes = load_python_nodes(python_cbpf_json)
    idx = TraceIndex(python_nodes)

    # prepare output CSV
    fieldnames = [
        "ts_us", "iso_time", "layer", "name", "ph", "pid", "tid",
        "trace_prefix", "trace_id_full", "matched_node_name", "matched_node_layer",
        "chain_names_root_to_node", "chain_trace_ids_root_to_node", "args_json"
    ]
    rows = []

    def process_event(e: Dict[str, Any], source_layer_hint: str = ""):
        ts_us = normalize_event_ts(e)
        if ts_us is None:
            return
        iso = iso_from_us(ts_us)
        pid = int(e.get("pid")) if e.get("pid") is not None else None
        tid = int(e.get("tid")) if e.get("tid") is not None else None
        name = e.get("name") or e.get("event") or ""
        ph = e.get("ph", "")
        args = e.get("args") or {}
        # extract prefix
        prefix = extract_prefix_from_event(e)
        matched_node = None
        matched_full = None
        matched_name = ""
        matched_layer = ""
        chain_names = []
        chain_ids = []

        if prefix:
            matched_node = idx.find_by_prefix_and_time(prefix, ts_us)
        if matched_node is None and pid is not None and tid is not None:
            # fallback to pid/tid time window
            matched_node = idx.find_by_pid_tid_and_time(pid, tid, ts_us)
        if matched_node:
            matched_full = matched_node.get("trace_id")
            matched_name = matched_node.get("name", "")
            matched_layer = matched_node.get("layer", "")
            chain_names, chain_ids = idx.chain_from_node(matched_node)
        row = {
            "ts_us": ts_us,
            "iso_time": iso,
            "layer": source_layer_hint or e.get("cat") or matched_layer or "",
            "name": name,
            "ph": ph,
            "pid": pid,
            "tid": tid,
            "trace_prefix": prefix or "",
            "trace_id_full": matched_full or "",
            "matched_node_name": matched_name,
            "matched_node_layer": matched_layer,
            "chain_names_root_to_node": " -> ".join(chain_names),
            "chain_trace_ids_root_to_node": " -> ".join(chain_ids),
            "args_json": json.dumps(args, ensure_ascii=False),
        }
        rows.append(row)

    # Process perfetto JSONs
    for p in perfetto_jsons or []:
        if not p:
            continue
        try:
            evs = load_perfetto_events(p)
        except Exception as ex:
            print(f"[WARN] failed to load perfetto {p}: {ex}", file=sys.stderr)
            continue
        for e in evs:
            process_event(e, source_layer_hint="perfetto")

    # Process cupti JSONs (line-delimited or perfetto style)
    for c in cupti_jsons or []:
        if not c:
            continue
        try:
            evs = load_cupti_events(c)
        except Exception as ex:
            print(f"[WARN] failed to load cupti {c}: {ex}", file=sys.stderr)
            continue
        for e in evs:
            process_event(e, source_layer_hint="cupti")

    # Optionally also include python nodes themselves as events (B/E) to show context
    for n in python_nodes:
        ev = {
            "ts": n["_ts_start_us"],
            "name": n.get("name", ""),
            "cat": n.get("layer", "python"),
            "ph": "B",
            "pid": n.get("pid"),
            "tid": n.get("tid"),
            "args": n.get("meta", {}),
            "trace_id": n.get("trace_id")[:16] if n.get("trace_id") else None
        }
        process_event(ev, source_layer_hint="python")

        if n.get("_ts_end_us") is not None:
            ev2 = {
                "ts": n["_ts_end_us"],
                "name": n.get("name", ""),
                "cat": n.get("layer", "python"),
                "ph": "E",
                "pid": n.get("pid"),
                "tid": n.get("tid"),
                "args": {},
                "trace_id": n.get("trace_id")[:16] if n.get("trace_id") else None
            }
            process_event(ev2, source_layer_hint="python")

    # sort rows by ts_us
    rows.sort(key=lambda r: r["ts_us"])

    # write CSV
    os.makedirs(os.path.dirname(out_csv) or ".", exist_ok=True)
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)

    print(f"[INFO] Wrote {len(rows)} aggregated events to {out_csv}")

# ---- CLI ----
def parse_args():
    p = argparse.ArgumentParser(description="Aggregate Python/CBPF/CUPTI traces into a chained CSV")
    p.add_argument("--python_cbpf_json", required=True, help="python+cbpf traces JSON (list of nodes)")
    p.add_argument("--perfetto_jsons", nargs="*", default=[], help="Perfetto JSON file(s) (python+cbpf perfetto output)")
    p.add_argument("--cupti_jsons", nargs="*", default=[], help="CUPTI JSON file(s) (perfetto-like or newline-delimited JSON)")
    p.add_argument("--out", required=True, help="Output CSV path")
    return p.parse_args()

if __name__ == "__main__":
    args = parse_args()
    aggregate_traces(args.python_cbpf_json, args.perfetto_jsons, args.cupti_jsons, args.out)
