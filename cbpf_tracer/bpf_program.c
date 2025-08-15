#include <uapi/linux/ptrace.h>
#include <linux/sched.h>
#include <linux/types.h>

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
// 形如：
// int uprobe_entry_1(struct pt_regs *ctx) { ... }
// int uprobe_ret_1(struct pt_regs *ctx)   { ... }
// ---------------------------------------------------------
