#!/usr/bin/env python3
"""
aggregate/build_chains.py

从 python traces + perfetto/cupti 事件中构建并打印调用链（root -> ... -> matched node）。
支持：
 - python trace json: array of trace nodes (trace_id, parent_id, ts_start, ts_end, pid, tid, name, layer)
 - perfetto/cupti json: JSON array, wrapper {"traceEvents": [...]} 或 JSONL (每行一个 JSON)

用法示例：
python aggregate/build_chains.py \
  --python_json python_and_ebpf_layer_traces.json \
  --cupti cupti_perfetto_3737036.json \
  --perfetto python_and_ebpf_layer_perfetto.json

脚本会把 cupti/perfetto 事件映射到 python 节点并输出可读的链路。
"""
import json
import os
import sys
import argparse
from typing import List, Dict, Any, Optional
from datetime import datetime

ENTRY_SIZE = 16

def load_json_flexible(path: str):
    with open(path, "r", encoding="utf-8") as f:
        txt = f.read().strip()
        if not txt:
            return None
        return json.loads(txt)

def load_json_lines(path: str):
    """
    读取文件：支持 JSON array / {"traceEvents": [...]} / JSONL (每行一个 JSON)
    返回: list of event dicts
    """
    with open(path, "r", encoding="utf-8") as f:
        txt = f.read().strip()
        if not txt:
            return []
        try:
            obj = json.loads(txt)
            if isinstance(obj, list):
                return obj
            if isinstance(obj, dict) and "traceEvents" in obj and isinstance(obj["traceEvents"], list):
                return obj["traceEvents"]
            # single object -> wrap
            return [obj]
        except Exception:
            # fallback line-by-line
            events = []
            with open(path, "r", encoding="utf-8") as fr:
                for i, line in enumerate(fr, start=1):
                    s = line.strip()
                    if not s:
                        continue
                    try:
                        ev = json.loads(s)
                        events.append(ev)
                    except Exception:
                        # skip non-json line (but warn)
                        print(f"[WARN] skipping unparsable line {i} in {path}", file=sys.stderr)
                        continue
            return events

def normalize_prefix_hex(val) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, int):
        return f"{val:016x}"
    if isinstance(val, str):
        s = val.strip().lower()
        if s.startswith("0x"):
            s = s[2:]
        if len(s) >= 16:
            return s[:16]
        try:
            v = int(s, 16)
            return f"{v:016x}"
        except Exception:
            return None
    return None

def ts_us_from_event(ev: Dict[str, Any]) -> Optional[int]:
    if "ts" in ev and isinstance(ev["ts"], (int, float)):
        return int(ev["ts"])
    if "ts_us" in ev and isinstance(ev["ts_us"], (int, float)):
        return int(ev["ts_us"])
    if "ts_ns" in ev and isinstance(ev["ts_ns"], (int, float)):
        return int(ev["ts_ns"]//1000)
    return None

def build_tree(nodes: List[Dict[str, Any]]):
    """
    nodes: python trace nodes list
    返回:
      node_by_trace: trace_id -> node
      children: trace_id -> [child nodes]
      roots: list of nodes with no parent
    """
    node_by_trace = {}
    children = {}
    for n in nodes:
        tid = n.get("trace_id")
        if not tid:
            continue
        node_by_trace[tid] = n
    for tid, n in node_by_trace.items():
        p = n.get("parent_id")
        if p:
            children.setdefault(p, []).append(n)
        else:
            children.setdefault(None, []).append(n)
    roots = children.get(None, [])
    return node_by_trace, children, roots

def find_node_by_prefix(prefix_map: Dict[str, List[Dict[str, Any]]], prefix: str) -> Optional[Dict[str,Any]]:
    if not prefix: return None
    lst = prefix_map.get(prefix)
    if not lst:
        return None
    # choose the most recent by ts_start if multiple
    try:
        lst_sorted = sorted([x for x in lst if x.get("ts_start")], key=lambda z: z.get("ts_start"), reverse=True)
        if lst_sorted:
            return lst_sorted[0]
    except Exception:
        return lst[0]
    return lst[0]

def find_by_pid_tid_time(nodes_by_tid: Dict[int, List[Dict[str,Any]]], pid:int, tid:int, ts_us:int) -> Optional[Dict[str,Any]]:
    lst = nodes_by_tid.get(tid, [])
    for n in lst:
        ts_b = n.get("ts_start")
        ts_e = n.get("ts_end")
        try:
            ts_b_us = int(ts_b//1000) if ts_b else None
            ts_e_us = int(ts_e//1000) if ts_e else None
        except Exception:
            ts_b_us = None
            ts_e_us = None
        if ts_b_us is not None and ts_e_us is not None:
            if ts_b_us <= ts_us <= ts_e_us:
                return n
        elif ts_b_us is not None:
            if ts_us >= ts_b_us:
                return n
    return None

def build_prefix_map(nodes: List[Dict[str,Any]]) -> Dict[str, List[Dict[str,Any]]]:
    m = {}
    for n in nodes:
        tid = n.get("trace_id")
        if not tid or not isinstance(tid, str): continue
        pref = tid[:16].lower()
        m.setdefault(pref, []).append(n)
    return m

def walk_chain(node_by_trace: Dict[str, Dict[str,Any]], trace_id: str) -> List[Dict[str,Any]]:
    chain = []
    cur = node_by_trace.get(trace_id)
    seen = set()
    while cur and cur.get("trace_id") not in seen:
        chain.append(cur)
        seen.add(cur.get("trace_id"))
        parent = cur.get("parent_id")
        cur = node_by_trace.get(parent)
    chain.reverse()  # root -> ... -> leaf
    return chain

def format_chain(chain: List[Dict[str,Any]]) -> str:
    parts = []
    for n in chain:
        name = n.get("name") or n.get("pretty") or "node"
        tid = n.get("trace_id")[:16] if n.get("trace_id") else ""
        parts.append(f"{name}({tid})")
    return " -> ".join(parts)

def run(python_json: str, perfetto_files: List[str], cupti_files: List[str], out_txt: Optional[str] = None):
    if not os.path.exists(python_json):
        print(f"[ERR] python json not found: {python_json}", file=sys.stderr)
        return 1

    py_raw = load_json_flexible(python_json)
    if isinstance(py_raw, dict):
        # wrap if single
        if "nodes" in py_raw and isinstance(py_raw["nodes"], list):
            py_nodes = py_raw["nodes"]
        elif "traces" in py_raw and isinstance(py_raw["traces"], list):
            py_nodes = py_raw["traces"]
        else:
            py_nodes = [py_raw]
    elif isinstance(py_raw, list):
        py_nodes = py_raw
    else:
        py_nodes = []

    node_by_trace, children, roots = build_tree(py_nodes)
    prefix_map = build_prefix_map(py_nodes)

    nodes_by_tid = {}
    for n in py_nodes:
        tid = n.get("tid")
        try:
            t_i = int(tid) if tid is not None else None
        except Exception:
            t_i = None
        if t_i is not None:
            nodes_by_tid.setdefault(t_i, []).append(n)

    # load events
    perfetto_events = []
    for p in perfetto_files or []:
        if os.path.exists(p):
            perfetto_events.extend(load_json_lines(p))

    cupti_events = []
    for c in cupti_files or []:
        if os.path.exists(c):
            cupti_events.extend(load_json_lines(c))

    out_lines = []
    def log(s):
        out_lines.append(s)
        print(s)

    # For perfetto events and cupti events, try to attach to python nodes.
    for ev in perfetto_events + cupti_events:
        ts_us = ts_us_from_event(ev)
        name = ev.get("name") or ev.get("op") or ev.get("event") or "<ev>"
        pid = ev.get("pid") or 0
        tid = ev.get("tid") or 0
        prefix = None
        if "trace_id" in ev:
            prefix = normalize_prefix_hex(ev["trace_id"])
        if not prefix and isinstance(ev.get("args"), dict):
            prefix = normalize_prefix_hex(ev["args"].get("trace_id"))
        matched_node = None
        matched_full_trace = None

        if prefix:
            node = find_node_by_prefix(prefix_map, prefix)
            if node:
                matched_node = node
                matched_full_trace = node.get("trace_id")
        if not matched_node:
            try:
                ttid = int(tid)
                matched_node = find_by_pid_tid_time(nodes_by_tid, pid, ttid, ts_us) if ts_us else None
                if matched_node:
                    matched_full_trace = matched_node.get("trace_id")
            except Exception:
                matched_node = None

        # If still not matched but prefix exists and prefix_map had nodes, take first
        if not matched_node and prefix and prefix in prefix_map:
            matched_node = prefix_map[prefix][0]
            matched_full_trace = matched_node.get("trace_id")

        # Prepare chain string
        if matched_full_trace:
            chain = walk_chain(node_by_trace, matched_full_trace)
            chain_str = format_chain(chain)
        else:
            chain_str = "<no-match>"

        # extra: check if this event corresponds to a parent of some python node and that python node is in the tree
        # find python nodes whose parent_id equals matched_full_trace and whose time overlaps event
        child_info = ""
        if matched_full_trace:
            candidates = [n for n in py_nodes if n.get("parent_id") == matched_full_trace]
            # if ts_us available, filter by time overlap
            if ts_us:
                overlapping = []
                for c in candidates:
                    ts_b = c.get("ts_start")
                    ts_e = c.get("ts_end")
                    try:
                        tb = int(ts_b//1000) if ts_b else None
                        te = int(ts_e//1000) if ts_e else None
                    except Exception:
                        tb = None; te = None
                    if tb is not None and te is not None and tb <= ts_us <= te:
                        overlapping.append(c)
                if overlapping:
                    child_info = " | overlapping child: " + ", ".join([f"{x.get('name')}({x.get('trace_id')[:16]})" for x in overlapping])
            else:
                if candidates:
                    child_info = " | child_count=" + str(len(candidates))

        iso = datetime.utcfromtimestamp((ts_us or 0)/1_000_000).isoformat() + "Z" if ts_us else ""
        line = f"EV ts_us={ts_us} {iso} name={name} pid={pid} tid={tid} prefix={prefix} matched_trace={matched_full_trace} chain={chain_str}{child_info}"
        log(line)

    # optionally write to file
    if out_txt:
        with open(out_txt, "w", encoding="utf-8") as f:
            f.write("\n".join(out_lines))
        print(f"[INFO] wrote chains to {out_txt}")
    return 0

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--python_json", required=True)
    p.add_argument("--perfetto", nargs="*", default=[])
    p.add_argument("--cupti", nargs="*", default=[])
    p.add_argument("--out", default=None)
    args = p.parse_args()
    return run(args.python_json, args.perfetto, args.cupti, args.out)

if __name__ == "__main__":
    sys.exit(main())
