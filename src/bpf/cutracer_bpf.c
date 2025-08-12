#include <linux/types.h>

// 添加NVTX事件捕获
struct nvtx_event {
    char name[256];
    uint64_t callchain_id;
    uint64_t timestamp;
    uint8_t type; // 0: start, 1: end, 2: mark
};

BPF_PERF_OUTPUT(nvtx_events);

// 添加uprobe点
int trace_nvtx_range_start(struct pt_regs *ctx, const char *name) {
    struct nvtx_event event = {};
    bpf_probe_read_user_str(event.name, sizeof(event.name), name);
    event.timestamp = bpf_ktime_get_ns();
    event.type = 0;
    
    // 获取调用链ID (存储在RDX寄存器)
    uint64_t callchain_id;
    bpf_probe_read_user(&callchain_id, sizeof(callchain_id), (void *)PT_REGS_PARM3(ctx));
    event.callchain_id = callchain_id;
    
    nvtx_events.perf_submit(ctx, &event, sizeof(event));
    return 0;
}

int trace_nvtx_range_end(struct pt_regs *ctx) {
    struct nvtx_event event = {};
    event.timestamp = bpf_ktime_get_ns();
    event.type = 1;
    nvtx_events.perf_submit(ctx, &event, sizeof(event));
    return 0;
}

int trace_nvtx_mark(struct pt_regs *ctx, const char *message) {
    struct nvtx_event event = {};
    bpf_probe_read_user_str(event.name, sizeof(event.name), message);
    event.timestamp = bpf_ktime_get_ns();
    event.type = 2;
    
    // 获取调用链ID (存储在payload)
    uint64_t callchain_id;
    bpf_probe_read_user(&callchain_id, sizeof(callchain_id), (void *)PT_REGS_PARM2(ctx) + 32);
    event.callchain_id = callchain_id;
    
    nvtx_events.perf_submit(ctx, &event, sizeof(event));
    return 0;
}