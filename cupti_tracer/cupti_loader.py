# cupti_tracer/cupti_loader.py
import os
import json
import fcntl
import struct
import errno
from typing import Optional, Dict, Any

# default constants — 与 C++ wrapper 需保持一致
BUCKET_COUNT_DEFAULT = 65536
ENTRY_SIZE = 16  # 8 bytes key (tid), 8 bytes val (prefix)

_pid = os.getpid()
_shm_map_path = None
_cfg_shm_path = None
_bucket_count = BUCKET_COUNT_DEFAULT

def _map_file_path(pid: int) -> str:
    return f"/dev/shm/trace_map_{pid}"

def _cfg_file_path(pid: int) -> str:
    return f"/dev/shm/trace_cfg_{pid}.json"

# def init(config_path: str, bucket_count: int = BUCKET_COUNT_DEFAULT):
    """
    初始化共享映射与在 /dev/shm 中写入配置信息，供 cupti_hook.so 读取。
    调用方（Python 层）应在进程启动时尽早调用（在 LD_PRELOAD 的 wrapper 第一次执行前尽量就绪）。
    """
    global _shm_map_path, _cfg_shm_path, _bucket_count
    _bucket_count = bucket_count
    pid = os.getpid()
    _shm_map_path = _map_file_path(pid)
    _cfg_shm_path = _cfg_file_path(pid)

    # create or resize trace_map file
    size = _bucket_count * ENTRY_SIZE
    if not os.path.exists(_shm_map_path):
        # create and zero-fill
        fd = os.open(_shm_map_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.ftruncate(fd, size)
        finally:
            os.close(fd)
    else:
        fd = os.open(_shm_map_path, os.O_RDWR)
        try:
            cur = os.fstat(fd).st_size
            if cur < size:
                os.ftruncate(fd, size)
        finally:
            os.close(fd)

    # write config copy for C++ wrapper to read
    cfg = {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}

    cupti_cfg = cfg.get("cupti", {})
    # Add metadata for C++ wrapper (bucket_count)
    cupti_cfg["_bucket_count"] = _bucket_count
    with open(_cfg_shm_path, "w", encoding="utf-8") as f:
        json.dump(cupti_cfg, f, ensure_ascii=False)

    return {"map_path": _shm_map_path, "cfg_path": _cfg_shm_path}
def init(config_path: str,
         bucket_count: int = BUCKET_COUNT_DEFAULT,
         log_dir: Optional[str] = None,
         json_dir: Optional[str] = None):
    """
    初始化共享映射与在 /dev/shm 中写入配置信息，供 cupti_hook.so 读取。
    log_dir: cupti_events log 输出目录
    json_dir: cupti_perfetto json 输出目录
    """
    global _shm_map_path, _cfg_shm_path, _bucket_count
    _bucket_count = bucket_count
    pid = os.getpid()
    _shm_map_path = _map_file_path(pid)
    _cfg_shm_path = _cfg_file_path(pid)

    # create or resize trace_map file
    size = _bucket_count * ENTRY_SIZE
    if not os.path.exists(_shm_map_path):
        fd = os.open(_shm_map_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.ftruncate(fd, size)
        finally:
            os.close(fd)
    else:
        fd = os.open(_shm_map_path, os.O_RDWR)
        try:
            cur = os.fstat(fd).st_size
            if cur < size:
                os.ftruncate(fd, size)
        finally:
            os.close(fd)

    # load original config
    cfg = {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}

    cupti_cfg = cfg.get("cupti", {})

    # 替换 log 路径
    if "log_options" in cupti_cfg:
        logs = cupti_cfg["log_options"]
        pid_str = str(pid)
        if log_dir:
            logs["events_log"] = os.path.join(log_dir, f"cupti_events_{pid_str}.log")
        if json_dir:
            logs["perfetto_log"] = os.path.join(json_dir, f"cupti_perfetto_{pid_str}.json")

    # Add metadata for C++ wrapper (bucket_count)
    cupti_cfg["_bucket_count"] = _bucket_count

    # 写回 /dev/shm/trace_cfg_<pid>.json
    with open(_cfg_shm_path, "w", encoding="utf-8") as f:
        json.dump(cupti_cfg, f, ensure_ascii=False)

    print(f"[INFO] Final events_log: {cupti_cfg.get('log_options', {}).get('events_log')}")
    print(f"[INFO] Final perfetto_log: {cupti_cfg.get('log_options', {}).get('perfetto_log')}")

    return {"map_path": _shm_map_path, "cfg_path": _cfg_shm_path}


def _hash_index(tid: int) -> int:
    return tid % _bucket_count

def set_trace_prefix(tid: int, prefix: int):
    """写入 tid -> prefix (64-bit)"""
    if _shm_map_path is None:
        _shm_map_path = _map_file_path(os.getpid())
    index = _hash_index(tid)
    fd = os.open(_shm_map_path, os.O_RDWR)
    try:
        # lock region while writing to avoid tearing
        fcntl.flock(fd, fcntl.LOCK_EX)
        # linear probe to insert
        size = _bucket_count * ENTRY_SIZE
        for i in range(_bucket_count):
            off = ((index + i) % _bucket_count) * ENTRY_SIZE
            # read 16 bytes
            os.lseek(fd, off, os.SEEK_SET)
            data = os.read(fd, ENTRY_SIZE)
            if len(data) != ENTRY_SIZE:
                # treat as empty, try to write
                key = 0
                val = 0
            else:
                key, val = struct.unpack("QQ", data)
            if key == 0 or key == tid:
                # write key, val pair
                packed = struct.pack("QQ", tid, prefix)
                os.lseek(fd, off, os.SEEK_SET)
                os.write(fd, packed)
                return True
        # table full (unlikely)
        return False
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(fd)

def clear_trace_prefix(tid: int):
    """把对应 slot 的 key 清零（线性探测找到 tid 即清空）"""
    if _shm_map_path is None:
        _shm_map_path = _map_file_path(os.getpid())
    index = _hash_index(tid)
    fd = os.open(_shm_map_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        for i in range(_bucket_count):
            off = ((index + i) % _bucket_count) * ENTRY_SIZE
            os.lseek(fd, off, os.SEEK_SET)
            data = os.read(fd, ENTRY_SIZE)
            if len(data) != ENTRY_SIZE:
                continue
            key, val = struct.unpack("QQ", data)
            if key == tid:
                packed = struct.pack("QQ", 0, 0)
                os.lseek(fd, off, os.SEEK_SET)
                os.write(fd, packed)
                return True
        return False
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(fd)

def read_trace_prefix(tid: int) -> int:
    """读取 prefix (仅供 Python 层测试/确认)。返回 0 表示无映射。"""
    if _shm_map_path is None:
        _shm_map_path = _map_file_path(os.getpid())
    index = _hash_index(tid)
    try:
        fd = os.open(_shm_map_path, os.O_RDONLY)
    except Exception:
        return 0
    try:
        for i in range(_bucket_count):
            off = ((index + i) % _bucket_count) * ENTRY_SIZE
            os.lseek(fd, off, os.SEEK_SET)
            data = os.read(fd, ENTRY_SIZE)
            if len(data) != ENTRY_SIZE:
                continue
            key, val = struct.unpack("QQ", data)
            if key == tid:
                return val
        return 0
    finally:
        os.close(fd)
