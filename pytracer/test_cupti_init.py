# test_cupti_init.py
import os, time
print("PID:", os.getpid())
try:
    from cupti_tracer.cupti_loader import init
    print("cupti_loader imported OK")
    cfg = "/root/ebpf_upload/project2721707-301273/configs/trace_cfg.json"
    print("calling init with", cfg)
    init(cfg, bucket_count=65536)
    print("init returned")
except Exception as e:
    print("cupti_loader import/init failed:", e)
time.sleep(30)  # 给你时间去在另一个终端检查 /dev/shm 或 /tmp
