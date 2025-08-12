# ebpf_uprobe_request.py  (依赖 bcc)
from bcc import BPF
import ctypes
import time
import os

# 1) BPF program
bpf_text = r"""
#include <uapi/linux/ptrace.h>
BPF_HASH(req_map, u64, u64);
BPF_PERF_OUTPUT(events);

struct req_event_t {
    u64 pid_tid;
    u64 req_id;
    u64 ts;
};

int probe_entry(struct pt_regs *ctx) {
    u64 pid = bpf_get_current_pid_tgid() >> 32;
    u64 tid = bpf_get_current_pid_tgid() & 0xffffffff;
    u64 key = (pid << 32) | tid;

    // generate req id: use monotonic timestamp + tid (simple)
    u64 ts = bpf_ktime_get_ns();
    u64 req_id = ts ^ tid;

    req_map.update(&key, &req_id);

    struct req_event_t ev = {};
    ev.pid_tid = key;
    ev.req_id = req_id;
    ev.ts = ts;
    events.perf_submit(ctx, &ev, sizeof(ev));
    return 0;
}

int probe_exit(struct pt_regs *ctx) {
    u64 pid = bpf_get_current_pid_tgid() >> 32;
    u64 tid = bpf_get_current_pid_tgid() & 0xffffffff;
    u64 key = (pid << 32) | tid;
    req_map.delete(&key);
    return 0;
}
"""

b = BPF(text=bpf_text)

# 2) attach uprobe (把 symbol 路径替换成你找到的 target)
binary_path = "/root/miniconda3/envs/vllm_310/lib/python3.10/site-packages/vllm/_C.cpython-310-x86_64-linux-gnu.so"
sym_name = "_ZN4vllm...YourSymbol..."  # 用 nm 找到的 C++ 函数名 (mangled 或 unmangled)
b.attach_uprobe(name=binary_path, sym=sym_name, fn_name="probe_entry")
# 也 attach uprobe on return if you want
b.attach_uretprobe(name=binary_path, sym=sym_name, fn_name="probe_exit")

# 3) user-space perf event handler: write mapping to tmp file for wrapper
import json
def print_event(cpu, data, size):
    class ReqEv(ctypes.Structure):
        _fields_ = [("pid_tid", ctypes.c_uint64),
                    ("req_id", ctypes.c_uint64),
                    ("ts", ctypes.c_uint64)]
    ev = ctypes.cast(data, ctypes.POINTER(ReqEv)).contents
    pid = ev.pid_tid >> 32
    tid = ev.pid_tid & 0xffffffff
    # create per-tid file
    path = f"/tmp/vllm_req_map/{pid}-{tid}"
    os.makedirs("/tmp/vllm_req_map", exist_ok=True)
    with open(path, "w") as f:
        f.write(str(ev.req_id))

b["events"].open_perf_buffer(print_event)

print("uProbe request watcher running...")
while True:
    try:
        b.perf_buffer_poll()
    except KeyboardInterrupt:
        break
