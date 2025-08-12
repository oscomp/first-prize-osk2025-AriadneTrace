#!/usr/bin/env python3
# src/utils/aggregate_traces.py
import json
import os
from collections import defaultdict, deque
import math

def load_perfetto(path):
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)

def load_gpu_trace(path):
    events = []
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                events.append(evt)
            except Exception:
                continue
    return events

def build_cpu_ranges(perfetto_events):
    """
    从 perfetto-like 事件列表构建按线程栈的范围。
    假设每条 perfetto 事件包含键：name, ph ('B' or 'E'), ts (timestamp), pid, tid。
    返回：
      ranges_by_tid: { (pid, tid): [ {name, start, end, events: []}, ... ] }
      all_ranges: list of ranges with added 'tid','pid' fields （便于查找）
    """
    stacks = defaultdict(list)  # (pid,tid) -> stack of in-progress ranges
    ranges_by_tid = defaultdict(list)
    all_ranges = []

    for ev in perfetto_events:
        ph = ev.get('ph')
        name = ev.get('name') or ev.get('cat') or 'unknown'
        pid = ev.get('pid', 0)
        tid = ev.get('tid', pid)
        ts = ev.get('ts')
        key = (pid, tid)

        if ph == 'B':
            # push
            stacks[key].append({
                'name': name,
                'start': ts,
                'end': None,
                'events': [],
                'pid': pid,
                'tid': tid
            })
        elif ph == 'E':
            # pop -> match last
            if stacks[key]:
                top = stacks[key].pop()
                top['end'] = ts
                ranges_by_tid[key].append(top)
                all_ranges.append(top)
            else:
                # unmatched end — 忽略或记录
                pass
        else:
            # other ph types (instant events), store as events attached to current top if exists
            if stacks[key]:
                stacks[key][-1]['events'].append({
                    'type': 'instant',
                    'name': name,
                    'ts': ts,
                    'pid': pid,
                    'tid': tid,
                    'raw': ev
                })
            else:
                # orphan instant event - could create root-level range or ignore
                ranges_by_tid[(pid, tid)].append({
                    'name': name,
                    'start': ts,
                    'end': ts,
                    'events': [],
                    'pid': pid,
                    'tid': tid
                })
                all_ranges.append(ranges_by_tid[(pid, tid)][-1])

    # for any remaining stacks (open ranges), close them with end = start (or max)
    for key, stack in stacks.items():
        while stack:
            top = stack.pop()
            if top['end'] is None:
                top['end'] = top['start']  # best-effort
            ranges_by_tid[key].append(top)
            all_ranges.append(top)

    # normalize: ensure numeric start<=end, cast to float
    for r in all_ranges:
        try:
            r['start'] = float(r['start'])
            r['end'] = float(r['end'])
        except Exception:
            r['start'] = float(r.get('start', 0) or 0)
            r['end'] = float(r.get('end', r['start']))

        if r['end'] < r['start']:
            # swap defensively
            r['start'], r['end'] = r['end'], r['start']
    return ranges_by_tid, all_ranges

def index_ranges_by_time(all_ranges):
    """
    建立简易的时间索引：将 ranges 按 start 排序，返回 sorted list。
    用于二分/线性搜索匹配覆盖 GPU event 的范围。
    """
    all_ranges_sorted = sorted(all_ranges, key=lambda r: r['start'])
    return all_ranges_sorted

def find_best_range_for_gpu(all_ranges_sorted, gpu_start, gpu_end):
    """
    尝试在 all_ranges_sorted 中找到最合适的 range：
    策略：
      1) 首先找包含 gpu_start 的 range（start <= gpu_start <= end）
      2) 若找不到，找与 GPU interval 重叠最长的 range（交集长度最大）
    返回 matching range 或 None
    """
    # fast scan: since sorted by start, find candidates where start <= gpu_end
    # we do linear scan (all_ranges_sorted 通常不巨大). 若非常大，需建立 interval tree。
    best = None
    best_overlap = 0.0
    for r in all_ranges_sorted:
        if r['start'] > gpu_end:
            break
        # overlap?
        overlap_start = max(r['start'], gpu_start)
        overlap_end = min(r['end'], gpu_end)
        if overlap_end >= overlap_start:
            overlap = overlap_end - overlap_start
            if r['start'] <= gpu_start <= r['end']:
                # prefer containing range immediately
                return r
            if overlap > best_overlap:
                best_overlap = overlap
                best = r
    return best

def aggregate(perfetto_path, gpu_path, out_path):
    perfetto = load_perfetto(perfetto_path) if os.path.exists(perfetto_path) else []
    gpu_events = load_gpu_trace(gpu_path) if os.path.exists(gpu_path) else []

    ranges_by_tid, all_ranges = build_cpu_ranges(perfetto)
    all_ranges_sorted = index_ranges_by_time(all_ranges)

    # create output callchains structure: mapping range id -> range
    # we'll use an integer id for callchain, use incremental id
    callchains = {}
    callchain_id_map = {}  # map range obj id -> callchain_id

    next_callchain_id = 1
    for r in all_ranges_sorted:
        cid = next_callchain_id
        next_callchain_id += 1
        r_entry = {
            'callchain_id': cid,
            'name': r.get('name'),
            'pid': r.get('pid'),
            'tid': r.get('tid'),
            'start': r.get('start'),
            'end': r.get('end'),
            'events': list(r.get('events', []))
        }
        callchains[cid] = r_entry
        callchain_id_map[id(r)] = cid

    # root bucket for unmatched GPU events
    root_bucket = {'callchain_id': 0, 'name': 'root', 'events': []}

    # match GPU events
    matched = 0
    for ge in gpu_events:
        try:
            gstart = float(ge.get('start', ge.get('ts', 0)))
            gend = float(ge.get('end', ge.get('start', ge.get('ts', 0))))
        except Exception:
            # fallback
            gstart = float(ge.get('start', 0) or 0)
            gend = float(ge.get('end', gstart))
        best = find_best_range_for_gpu(all_ranges_sorted, gstart, gend)
        if best is not None:
            cid = callchain_id_map.get(id(best))
            if cid is None:
                # defensive
                cid = next_callchain_id
                next_callchain_id += 1
                callchains[cid] = {
                    'callchain_id': cid,
                    'name': best.get('name'),
                    'pid': best.get('pid'),
                    'tid': best.get('tid'),
                    'start': best.get('start'),
                    'end': best.get('end'),
                    'events': []
                }
                callchain_id_map[id(best)] = cid
            callchains[cid]['events'].append({'type': 'gpu', 'event': ge})
            matched += 1
        else:
            root_bucket['events'].append({'type': 'gpu', 'event': ge})

    # assemble final callchains list: include root bucket if not empty
    chains_out = []
    if root_bucket['events']:
        chains_out.append(root_bucket)
    for cid, entry in sorted(callchains.items()):
        chains_out.append({
            'callchain_id': cid,
            'name': entry.get('name'),
            'pid': entry.get('pid'),
            'tid': entry.get('tid'),
            'start': entry.get('start'),
            'end': entry.get('end'),
            'events': entry.get('events')
        })

    # simple statistics: counts
    stats = {
        'num_cpu_ranges': len(all_ranges_sorted),
        'num_gpu_events': len(gpu_events),
        'matched_gpu_events': matched
    }

    out = {'callchains': chains_out, 'statistics': stats}
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=2)
    print(f"Aggregated -> {out_path}: cpu_ranges={len(all_ranges_sorted)}, gpu_events={len(gpu_events)}, matched_gpu={matched}")

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--perfetto', default='vllm_ebpf_trace.json')
    parser.add_argument('--gpu', default='gpu_trace.json')
    parser.add_argument('--out', default='vllm_full_trace.json')
    args = parser.parse_args()
    aggregate(args.perfetto, args.gpu, args.out)
