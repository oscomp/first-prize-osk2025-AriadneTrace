# cupti_tracer/cupti_loader.py
# Python helper for creating /dev/shm/trace_map_<pid> and writing tid->prefix.
# Usage:
#   cupti_tracer.cupti_loader.init(config_path, bucket_count=65536, log_dir=..., json_dir=...)
#   cupti_tracer.cupti_loader.set_trace_prefix(tid, prefix)
#   cupti_tracer.cupti_loader.clear_trace_prefix(tid)
#   cupti_tracer.cupti_loader.read_trace_prefix(tid)

import os
import json
import fcntl
import struct
import errno
from typing import Optional, Dict, Any

BUCKET_COUNT_DEFAULT = 65536
ENTRY_SIZE = 16  # 8 bytes key (u64), 8 bytes val (u64)

_pid = os.getpid()
_shm_map_path: Optional[str] = None
_cfg_shm_path: Optional[str] = None
_bucket_count = BUCKET_COUNT_DEFAULT

def _map_file_path(pid: int) -> str:
    return f"/dev/shm/trace_map_{pid}"

def _cfg_file_path(pid: int) -> str:
    return f"/dev/shm/trace_cfg_{pid}.json"

def init(config_path: str,
         bucket_count: int = BUCKET_COUNT_DEFAULT,
         log_dir: Optional[str] = None,
         json_dir: Optional[str] = None) -> Dict[str, str]:
    """
    Prepare /dev/shm/trace_map_<pid> (zero-filled, size = bucket_count * ENTRY_SIZE)
    and write cupti config to /dev/shm/trace_cfg_<pid>.json for the LD_PRELOAD wrapper to read.
    """
    global _shm_map_path, _cfg_shm_path, _bucket_count
    _bucket_count = bucket_count
    pid = os.getpid()
    _shm_map_path = _map_file_path(pid)
    _cfg_shm_path = _cfg_file_path(pid)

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

    cfg = {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}

    cupti_cfg = cfg.get("cupti", {})

    # replace log paths if requested
    if "log_options" in cupti_cfg:
        logs = cupti_cfg["log_options"]
        pid_str = str(pid)
        if log_dir:
            logs["events_log"] = os.path.join(log_dir, f"cupti_events_{pid_str}.log")
        if json_dir:
            logs["perfetto_log"] = os.path.join(json_dir, f"cupti_perfetto_{pid_str}.json")

    cupti_cfg["_bucket_count"] = _bucket_count

    with open(_cfg_shm_path, "w", encoding="utf-8") as f:
        json.dump(cupti_cfg, f, ensure_ascii=False)

    return {"map_path": _shm_map_path, "cfg_path": _cfg_shm_path}

def _hash_index(tid: int) -> int:
    return tid % _bucket_count

def set_trace_prefix(tid: int, prefix: int) -> bool:
    """Write tid->prefix (both uint64) into shared map. Returns True on success."""
    global _shm_map_path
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
                key = 0
                val = 0
            else:
                key, val = struct.unpack("QQ", data)
            if key == 0 or key == tid:
                packed = struct.pack("QQ", tid, prefix)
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

def clear_trace_prefix(tid: int) -> bool:
    """Clear mapping by zeroing the slot."""
    global _shm_map_path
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
    """Read prefix (0 means none)."""
    global _shm_map_path
    if _shm_map_path is None:
        _shm_map_path = _map_file_path(os.getpid())
    try:
        fd = os.open(_shm_map_path, os.O_RDONLY)
    except Exception:
        return 0
    try:
        index = _hash_index(tid)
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
