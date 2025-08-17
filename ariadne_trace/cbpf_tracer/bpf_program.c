#include <uapi/linux/ptrace.h>
#include <linux/sched.h>
#include <linux/types.h>

#include <linux/ptrace.h>
#include <linux/sched.h>

// ---- 新增：trace_id map ----
// key: tid, value: trace_id
BPF_HASH(trace_id_map, u32, u64);

struct event_t {
    u64 ts;          // ns
    u32 pid;
    u32 tid;
    u32 func_id;
    u8  type;        // 0 = entry, 1 = exit
    u64 trace_hash;  // user-supplied trace id hash (0 if none)
    char comm[16];
};

BPF_PERF_OUTPUT(events);

// ---- 动态拼接区域（Python 会为每个 func_id 生成 entry/exit 函数）----
// 每个 entry probe 自动读取 trace_id_map 获取 trace_id
// 示例模板：
/*
int uprobe_entry_1(struct pt_regs *ctx) {
    u32 tid = bpf_get_current_pid_tgid() >> 32;

    u64 *trace_id_p = trace_id_map.lookup(&tid);
    u64 trace_id = trace_id_p ? *trace_id_p : 0;

    struct event_t evt = {};
    evt.ts = bpf_ktime_get_ns();
    evt.pid = bpf_get_current_pid_tgid();
    evt.tid = tid;
    evt.func_id = 1;      // 对应 func_id
    evt.type = 0;         // entry
    evt.trace_hash = trace_id;
    bpf_get_current_comm(&evt.comm, sizeof(evt.comm));

    events.perf_submit(ctx, &evt, sizeof(evt));
    return 0;
}

int uprobe_ret_1(struct pt_regs *ctx) {
    u32 tid = bpf_get_current_pid_tgid() >> 32;

    u64 *trace_id_p = trace_id_map.lookup(&tid);
    u64 trace_id = trace_id_p ? *trace_id_p : 0;

    struct event_t evt = {};
    evt.ts = bpf_ktime_get_ns();
    evt.pid = bpf_get_current_pid_tgid();
    evt.tid = tid;
    evt.func_id = 1;      // 对应 func_id
    evt.type = 1;         // exit
    evt.trace_hash = trace_id;
    bpf_get_current_comm(&evt.comm, sizeof(evt.comm));

    events.perf_submit(ctx, &evt, sizeof(evt));
    return 0;
}
*/
// 你 Python 层会动态生成多个类似 entry/exit probe 并插入这里
