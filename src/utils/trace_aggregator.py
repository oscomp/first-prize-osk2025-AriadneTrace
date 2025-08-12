import json
from collections import defaultdict

class TraceAggregator:
    def __init__(self):
        self.events = []
        self.callchains = defaultdict(list)
        self.current_callchain = defaultdict(list)
        self.nvtx_stack = defaultdict(list)
    
    def add_ebpf_event(self, event):
        """处理eBPF捕获的NVTX事件"""
        if event['type'] == 'nvtx':
            if event['subtype'] == 'start':
                # 开始新范围
                self.nvtx_stack[event['callchain_id']].append({
                    "name": event['name'],
                    "start": event['timestamp'],
                    "end": None,
                    "events": []
                })
            elif event['subtype'] == 'end':
                # 结束当前范围
                if self.nvtx_stack[event['callchain_id']]:
                    current = self.nvtx_stack[event['callchain_id']].pop()
                    current['end'] = event['timestamp']
                    self.callchains[event['callchain_id']].append(current)
            elif event['subtype'] == 'mark':
                # 添加标记事件
                if self.nvtx_stack[event['callchain_id']]:
                    current = self.nvtx_stack[event['callchain_id']][-1]
                    current['events'].append({
                        "type": "mark",
                        "name": event['name'],
                        "timestamp": event['timestamp']
                    })
    
    def add_cupti_event(self, event):
        """处理CUPTI捕获的GPU事件"""
        if 'callchain' in event and event['callchain']:
            # 关联到调用链
            callchain_id = event['callchain']
            if self.nvtx_stack.get(callchain_id):
                current = self.nvtx_stack[callchain_id][-1]
                current['events'].append(event)
            else:
                # 添加到调用链根
                self.callchains[callchain_id].append({
                    "type": "gpu",
                    "event": event
                })
    
    def build_callchains(self):
        """构建完整的调用链结构"""
        result = []
        for callchain_id, events in self.callchains.items():
            chain = {
                "callchain_id": callchain_id,
                "events": self._flatten_events(events)
            }
            result.append(chain)
        return result
    
    def _flatten_events(self, events):
        """展平嵌套事件"""
        flattened = []
        for event in events:
            if "events" in event:
                # 范围事件
                flattened.append({
                    "type": "range",
                    "name": event["name"],
                    "start": event["start"],
                    "end": event["end"]
                })
                flattened.extend(self._flatten_events(event["events"]))
            else:
                # 其他事件
                flattened.append(event)
        return flattened
    
    def save_trace(self, filename):
        """保存完整的trace文件"""
        callchains = self.build_callchains()
        trace = {
            "callchains": callchains,
            "statistics": self.calculate_statistics(callchains)
        }
        
        with open(filename, 'w') as f:
            json.dump(trace, f, indent=2)
    
    def calculate_statistics(self, callchains):
        """计算性能统计"""
        stats = defaultdict(lambda: {
            "count": 0,
            "total_duration": 0,
            "min_duration": float('inf'),
            "max_duration": 0
        })
        
        for chain in callchains:
            for event in chain["events"]:
                if event["type"] == "range":
                    duration = event["end"] - event["start"]
                    e_stats = stats[event["name"]]
                    e_stats["count"] += 1
                    e_stats["total_duration"] += duration
                    e_stats["min_duration"] = min(e_stats["min_duration"], duration)
                    e_stats["max_duration"] = max(e_stats["max_duration"], duration)
        
        # 计算平均时长
        for name, data in stats.items():
            data["avg_duration"] = data["total_duration"] / data["count"] if data["count"] else 0
        
        return dict(stats)