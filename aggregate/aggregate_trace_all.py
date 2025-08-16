#!/usr/bin/env python3
"""
aggregate/aggregate_trace_all.py

将 Python 层 trace (json of TraceNode list)、perfetto events (json)、
以及 cupti perfetto/jsonl 日志 合并成时间线，并尝试根据 trace_prefix 关联到 Python 的完整 trace_id。

输出 CSV 格式的时间线（按微秒排序），列如下：
  ts_us, layer, name, ph, pid, tid, trace_id, trace_prefix, parent_id, dur_us, args_json

兼容输入格式：
 - python_cbpf_json: JSON array of nodes (each has trace_id, parent_id, layer, name, ts_start, ts_end, pid, tid, meta)
 - perfetto json: either a JSON array of events, or {"traceEvents": [...]}
 - cupti json: either JSONL (每行一个 JSON 对象)，或 JSON array；每个对象可能自带 "trace_id" 字段（hex 16）或无

关联策略：
 - 从 python nodes 中收集 map: prefix_hex (first 16 hex chars of trace_id) -> trace_id
 - 对每个 perfetto/cupti event，如果带 trace_id (hex) 就取其 prefix (normalize) 去映射 python trace_id
 - 如果 event 没带 trace_id，但 pid/tid 与某个 python node 的 pid/tid 且时间范围包含 event 时间，也会尝试匹配（best-effort）

要求：
 - Python 环境自带 json/csv/argparse 等库即可
"""

import json
import csv
import os
import sys
import argparse
from typing import List, Dict, Any, Optional
from datetime import datetime

def load_json_flexible(path: str):
    """
    尝试加载常规 JSON 文件：
     - JSON array -> 返回 array
     - JSON object -> 返回 object
    如果解析失败则抛出 JSONDecodeError。
    """
    with open(path, "r", encoding="utf-8") as f:
        text = f.read().strip()
        if not text:
            return None
        # try parse full text
        return json.loads(text)

def load_json_lines(path: str) -> List[Dict[str, Any]]:
    """
    载入 JSONL 或多 JSON object 的文件：
    - 尝试直接作为 JSON 加载（会返回 list 或 dict）
    - 如果失败，按行解析 JSON（跳过空行）
    - 返回解析到的 JSON 对象列表
    """
    results = []
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
        text_strip = text.strip()
        if not text_strip:
            return []
        # first try parse entire content
        try:
            obj = json.loads(text_strip)
            if isinstance(obj, list):
                return obj
            # if it's object with "traceEvents", return that list
            if isinstance(obj, dict):
                # common perfetto wrapper
                if "traceEvents" in obj and isinstance(obj["traceEvents"], list):
                    return obj["traceEvents"]
                # else if top-level dict of a single event, wrap it
                return [obj]
        except json.JSONDecodeError:
            # fallback to line-by-line
            pass

    # line by line parse
    with open(path, "r", encoding="utf-8") as f:
        for i, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                results.append(obj)
            except json.JSONDecodeError:
                # try to fix common trailing commas or combined JSON objects separated by newline?
                # If fail, skip that line but print a debug hint
                print(f"[WARN] skipping unparsable JSON line {i} in {path}", file=sys.stderr)
                continue
    return results

def normalize_prefix_hex(val) -> Optional[str]:
    """
    输入可能是：
      - hex string like "ff9e4b4d5ff64f36"
      - numeric (int)
    输出：lowercase 16-char hex string without '0x'，如果不能解析返回 None。
    """
    if val is None:
        return None
    # numeric
    if isinstance(val, int):
        return f"{val:016x}"
    if isinstance(val, str):
        s = val.strip().lower()
        # remove 0x
        if s.startswith("0x"):
            s = s[2:]
        # if it's long, take rightmost or leftmost? We expect prefix is 16 hex chars (most examples show 16)
        # If user wrote full trace_id, use first 16 chars
        if len(s) >= 16:
            return s[:16]
        # if short, left-pad
        try:
            i = int(s, 16)
            return f"{i:016x}"
        except Exception:
            return None
    return None

def ts_from_event(event: Dict[str, Any]) -> Optional[int]:
    """
    获取事件的时间戳，返回 microseconds (int) 统一单位
    支持字段： 'ts' (us), 'ts_us', 'ts_ns' (ns -> convert), 'ts_ns' inside root
    """
    if "ts" in event and isinstance(event["ts"], (int, float)):
        return int(event["ts"])
    if "ts_us" in event and isinstance(event["ts_us"], (int, float)):
        return int(event["ts_us"])
    if "ts_ns" in event and isinstance(event["ts_ns"], (int, float)):
        return int(event["ts_ns"] // 1000)
    # some cupti raw logs used "ts_ns" or "ts_us" keys but might be under nested 'args'
    if "ts_ns" in event:
        try:
            return int(event["ts_ns"] // 1000)
        except Exception:
            pass
    return None

def safe_json_str(x):
    try:
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"), default=str)
    except Exception:
        try:
            return str(x)
        except Exception:
            return ""

def build_prefix_map_from_python(nodes: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    nodes: list of trace nodes (python/cbpf merged) each expected to have 'trace_id' maybe full hex.
    返回 prefix_hex -> list of node dicts (可能多个)
    """
    m = {}
    for node in nodes:
        tid = node.get("trace_id")
        if not tid:
            continue
        if not isinstance(tid, str):
            try:
                tid = str(tid)
            except Exception:
                continue
        prefix = tid[:16].lower()
        m.setdefault(prefix, []).append(node)
    return m

def find_python_node_by_pid_tid_time(nodes_by_tid: Dict[int, List[Dict[str, Any]]], pid:int, tid:int, ts_us:int):
    """
    若事件没有 trace_prefix，但 pid/tid 与某些 python node 匹配且时间包含 event 时间，则返回匹配 node（best-effort）
    nodes_by_tid: dict tid -> list of nodes (each with ts_start, ts_end in ns)
    ts_us: event time in microseconds
    """
    lst = nodes_by_tid.get(tid) or []
    for node in lst:
        ts_b = node.get("ts_start")
        ts_e = node.get("ts_end")
        if ts_b:
            try:
                ts_b_us = int(ts_b // 1000)
            except Exception:
                ts_b_us = None
        else:
            ts_b_us = None
        if ts_e:
            try:
                ts_e_us = int(ts_e // 1000)
            except Exception:
                ts_e_us = None
        else:
            ts_e_us = None
        # if event timestamp inside [ts_b_us, ts_e_us] (if both present) choose it
        if ts_b_us is not None and ts_e_us is not None:
            if ts_b_us <= ts_us <= ts_e_us:
                return node
        elif ts_b_us is not None:
            # event after start -> assume belongs
            if ts_us >= ts_b_us:
                return node
    return None

def aggregate_traces(python_cbpf_json: str, perfetto_jsons: List[str], cupti_jsons: List[str], out_csv: str, trace_map_out: Optional[str] = None):
    # 1) load python/cbpf nodes (expected as a JSON array)
    if not os.path.exists(python_cbpf_json):
        raise FileNotFoundError(python_cbpf_json)
    py_nodes_raw = load_json_flexible(python_cbpf_json)
    if py_nodes_raw is None:
        py_nodes = []
    elif isinstance(py_nodes_raw, list):
        py_nodes = py_nodes_raw
    elif isinstance(py_nodes_raw, dict):
        # if dict probably contains array somewhere; try 'nodes' or 'traces' or treat as single node dict
        if "nodes" in py_nodes_raw and isinstance(py_nodes_raw["nodes"], list):
            py_nodes = py_nodes_raw["nodes"]
        elif "traces" in py_nodes_raw and isinstance(py_nodes_raw["traces"], list):
            py_nodes = py_nodes_raw["traces"]
        else:
            # try to wrap as single node
            py_nodes = [py_nodes_raw]
    else:
        raise RuntimeError("Unsupported python cbpf json structure")

    # build map prefix -> python full trace_id (may be many)
    prefix_map = build_prefix_map_from_python(py_nodes)

    # also build nodes_by_tid for time-range matching
    nodes_by_tid = {}
    for n in py_nodes:
        tid = n.get("tid")
        try:
            tid_int = int(tid) if tid is not None else None
        except Exception:
            tid_int = None
        if tid_int is not None:
            nodes_by_tid.setdefault(tid_int, []).append(n)

    # 2) load perfetto events (python and cbpf perfetto)
    perfetto_events = []
    for p in perfetto_jsons or []:
        if not os.path.exists(p):
            print(f"[WARN] perfetto json not found: {p}", file=sys.stderr)
            continue
        evs = load_json_lines(p)
        perfetto_events.extend(evs)

    # 3) load cupti jsons (support JSONL or array)
    cupti_events = []
    for c in cupti_jsons or []:
        if not os.path.exists(c):
            print(f"[WARN] cupti json not found: {c}", file=sys.stderr)
            continue
        evs = load_json_lines(c)
        cupti_events.extend(evs)

    # 4) normalize and try to attach python trace_id via prefix
    merged_rows = []

    # a) add python nodes -> create B and E events
    for n in py_nodes:
        trace_id = n.get("trace_id") or ""
        parent_id = n.get("parent_id") or ""
        layer = n.get("layer") or "python"
        name = n.get("name") or ""
        pid = n.get("pid") or 0
        tid = n.get("tid") or 0
        ts_start = n.get("ts_start")
        ts_end = n.get("ts_end")
        args = n.get("meta") or {}
        # normalize microseconds
        if ts_start is not None:
            try:
                ts_b = int(ts_start // 1000)
            except Exception:
                ts_b = None
        else:
            ts_b = None
        if ts_end is not None:
            try:
                ts_e = int(ts_end // 1000)
            except Exception:
                ts_e = None
        else:
            ts_e = None

        prefix = trace_id[:16].lower() if isinstance(trace_id, str) and len(trace_id) >= 16 else None

        if ts_b is not None:
            merged_rows.append({
                "ts_us": ts_b,
                "layer": layer,
                "name": name,
                "ph": "B",
                "pid": pid,
                "tid": tid,
                "trace_id": trace_id,
                "trace_prefix": prefix,
                "parent_id": parent_id,
                "dur_us": None,
                "args": args,
                "src": "python_node"
            })
        if ts_e is not None:
            dur = None
            if ts_b is not None:
                dur = ts_e - ts_b
            merged_rows.append({
                "ts_us": ts_e,
                "layer": layer,
                "name": name,
                "ph": "E",
                "pid": pid,
                "tid": tid,
                "trace_id": trace_id,
                "trace_prefix": prefix,
                "parent_id": parent_id,
                "dur_us": dur,
                "args": {},
                "src": "python_node"
            })

    # b) add perfetto events
    for ev in perfetto_events:
        ts = ts_from_event(ev)
        if ts is None:
            continue
        name = ev.get("name") or ev.get("arg", ev.get("cat", "perf_event"))
        layer = ev.get("cat") or "perfetto"
        ph = ev.get("ph") or ev.get("phase") or "B"
        pid = ev.get("pid") or 0
        tid = ev.get("tid") or 0
        # try to get trace_prefix from event fields / args
        prefix = None
        # event may store as string in "trace_id"
        if "trace_id" in ev:
            prefix = normalize_prefix_hex(ev["trace_id"])
        # or inside args: ev.get("args", {}).get("trace_id")
        if not prefix and isinstance(ev.get("args"), dict):
            prefix = normalize_prefix_hex(ev["args"].get("trace_id"))
        # find python trace_id by prefix
        full_trace = None
        if prefix and prefix in prefix_map:
            # pick first python trace node with that prefix (could be multiple)
            lst = prefix_map.get(prefix)
            if lst:
                full_trace = lst[0].get("trace_id")
        # fallback: try pid/tid/time-range matching
        if not full_trace:
            try:
                ttid = int(tid)
                if ttid in nodes_by_tid and ts is not None:
                    node = find_python_node_by_pid_tid_time(nodes_by_tid, pid, ttid, ts)
                    if node:
                        full_trace = node.get("trace_id")
                        if full_trace:
                            prefix = full_trace[:16].lower()
            except Exception:
                pass

        merged_rows.append({
            "ts_us": int(ts),
            "layer": layer,
            "name": name,
            "ph": ph,
            "pid": pid,
            "tid": tid,
            "trace_id": full_trace,
            "trace_prefix": prefix,
            "parent_id": None,
            "dur_us": None,
            "args": ev.get("args") or {},
            "src": "perfetto"
        })

    # c) add cupti events (similar handling)
    for ev in cupti_events:
        ts = ts_from_event(ev)
        if ts is None:
            continue
        name = ev.get("name") or ev.get("op") or ev.get("event", "cupti")
        layer = ev.get("cat") or "cupti"
        ph = ev.get("ph") or ev.get("phase") or "B"
        pid = ev.get("pid") or 0
        tid = ev.get("tid") or 0

        prefix = None
        if "trace_id" in ev:
            prefix = normalize_prefix_hex(ev["trace_id"])
        if not prefix and isinstance(ev.get("args"), dict):
            prefix = normalize_prefix_hex(ev["args"].get("trace_id"))

        full_trace = None
        if prefix and prefix in prefix_map:
            lst = prefix_map.get(prefix)
            if lst:
                full_trace = lst[0].get("trace_id")

        if not full_trace:
            try:
                ttid = int(tid)
                if ttid in nodes_by_tid and ts is not None:
                    node = find_python_node_by_pid_tid_time(nodes_by_tid, pid, ttid, ts)
                    if node:
                        full_trace = node.get("trace_id")
                        if full_trace:
                            prefix = full_trace[:16].lower()
            except Exception:
                pass

        merged_rows.append({
            "ts_us": int(ts),
            "layer": layer,
            "name": name,
            "ph": ph,
            "pid": pid,
            "tid": tid,
            "trace_id": full_trace,
            "trace_prefix": prefix,
            "parent_id": None,
            "dur_us": ev.get("dur_ns") and int(ev.get("dur_ns")//1000) or None,
            "args": ev.get("args") or {},
            "src": "cupti"
        })

    # sort by timestamp
    merged_rows.sort(key=lambda x: (x["ts_us"] or 0, x.get("pid", 0), x.get("tid", 0)))

    # write CSV header
    headers = ["ts_us", "iso_time", "layer", "name", "ph", "pid", "tid", "trace_id", "trace_prefix", "parent_id", "dur_us", "args_json", "src"]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for r in merged_rows:
            ts_us = r.get("ts_us")
            iso = datetime.utcfromtimestamp(ts_us/1_000_000).isoformat() + "Z" if ts_us else ""
            argsj = safe_json_str(r.get("args") or {})
            writer.writerow([
                ts_us,
                iso,
                r.get("layer"),
                r.get("name"),
                r.get("ph"),
                r.get("pid"),
                r.get("tid"),
                r.get("trace_id") or "",
                r.get("trace_prefix") or "",
                r.get("parent_id") or "",
                r.get("dur_us") or "",
                argsj,
                r.get("src")
            ])

    # optional trace map output
    if trace_map_out:
        # create compact mapping prefix -> python trace_id (first occurrence)
        compact = {}
        for pref, lst in prefix_map.items():
            compact[pref] = lst[0].get("trace_id") if lst else ""
        with open(trace_map_out, "w", encoding="utf-8") as f:
            json.dump(compact, f, ensure_ascii=False, indent=2)

    return {
        "merged_rows": merged_rows,
        "prefix_map": prefix_map
    }

def main():
    parser = argparse.ArgumentParser(description="Aggregate Python/CBPF/Perfetto/CUPTI traces into a single timeline CSV")
    parser.add_argument("--python_cbpf_json", required=True, help="Python cbpf merged traces JSON (array)")
    parser.add_argument("--perfetto_jsons", nargs="*", default=[], help="Perfetto JSON files (can be array or wrapper or JSONL)")
    parser.add_argument("--cupti_jsons", nargs="*", default=[], help="CUPTI perfetto/jsonl files (one JSON object per line often)")
    parser.add_argument("--out", required=True, help="Output CSV path")
    parser.add_argument("--trace_map_out", default=None, help="Optional write prefix->trace_id map JSON")
    args = parser.parse_args()

    res = aggregate_traces(args.python_cbpf_json, args.perfetto_jsons, args.cupti_jsons, args.out, args.trace_map_out)
    print(f"[INFO] wrote merged CSV to {args.out}  events={len(res['merged_rows'])}")
    if args.trace_map_out:
        print(f"[INFO] wrote trace map to {args.trace_map_out}")

if __name__ == "__main__":
    main()
