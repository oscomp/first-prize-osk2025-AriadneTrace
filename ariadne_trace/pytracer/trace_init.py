# pytracer/trace_init.py
import os
import ctypes
from cupti_tracer.cupti_loader import init, set_trace_prefix

# ----------------------------
# 1️⃣ 初始化 cupti tracer
# ----------------------------
TRACE_CFG_PATH = "/root/ebpf_upload/project2721707-301273/configs/trace_cfg.json"
LOG_DIR = "/root/ebpf_upload/project2721707-301273/logs"
JSON_DIR = LOG_DIR
BUCKET_COUNT = 65536

init(TRACE_CFG_PATH,
     bucket_count=BUCKET_COUNT,
     log_dir=LOG_DIR,
     json_dir=JSON_DIR)

# ----------------------------
# 2️⃣ 获取当前线程 tid
# ----------------------------
libc = ctypes.CDLL("libc.so.6")
SYS_gettid = 186  # x86_64 Linux
tid = libc.syscall(SYS_gettid)

# ----------------------------
# 3️⃣ 设置 trace_prefix
#    可以使用顶层 trace_id 或随机值
# ----------------------------
# 示例：使用十六进制 trace_id（可以和 Python tracer 生成的 trace_id 对应）
trace_prefix = 0x1234567890abcdef

# 写入共享 map
set_trace_prefix(tid, trace_prefix)

print(f"[INFO] trace_map path created: /dev/shm/trace_map_{os.getpid()}")
print(f"[INFO] tid={tid} -> trace_prefix={trace_prefix:x}")
