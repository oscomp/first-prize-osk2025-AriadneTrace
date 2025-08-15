# cbpf_tracer/tracer.py
import os
import time
import ctypes
import traceback
from typing import Dict, List, Tuple
from bcc import BPF

from .utils import (
    get_logger, load_json, save_json, resolve_symbols, demangle, us_time_from_ns
)

logger = get_logger("cbpf.tracer")

EVENTS_JSON = "cbpf_traces.json"
PERFETTO_JSON = "cbpf_perfetto.json"

class CPUTracer:
    def __init__(self, config_path: str) -> None:
        self.cfg = load_json(config_path)
        self.targets = self.cfg.get("targets", [])
        self.exit_after_sec = float(self.cfg.get("run_seconds", 10.0))
        self.demangle = bool(self.cfg.get("demangle", True))
        self.pid_filter = int(self.cfg.get("pid", -1))  # -1 means any pid

        # func_id -> (mangled, pretty)
        self.func_map: Dict[int, Tuple[str, str]] = {}
        # list of (so, mangled_symbol, func_id)
        self.attach_entries: List[Tuple[str, str, int]] = []
        self.events = []
        self.perfetto = []

        self.bpf: BPF = None
        self.tid_to_trace_id: Dict[int, int] = {}  # tid -> trace_id



    def _resolve_and_prepare(self):
        """
        Fill self.func_map and self.attach_entries based on config targets.
        Ensures each mangled symbol gets exactly one func_id.
        """
        next_id = 1
        seen_syms = {}  # mangled -> func_id

        for t in self.targets:
            so = t.get("path") or t.get("so") or t.get("file")  # support variants
            if not so or not os.path.exists(so):
                logger.warning(f"Target SO not found: {so}")
                continue
            patterns = t.get("patterns", [])
            treat_as_regex = bool(t.get("regex", True))

            resolved = resolve_symbols(so, patterns, treat_as_regex)
            if not resolved:
                logger.warning(f"No symbols resolved for {so} with patterns={patterns}")
                continue

            for sym in resolved:
                if sym in seen_syms:
                    func_id = seen_syms[sym]
                else:
                    func_id = next_id
                    seen_syms[sym] = func_id
                    pretty = demangle(sym) if self.demangle else sym
                    self.func_map[func_id] = (sym, pretty)
                    next_id += 1

                # For each resolved symbol we will attach both entry and return probes later
                self.attach_entries.append((so, sym, func_id))

        if not self.attach_entries:
            raise RuntimeError("No function symbols resolved to attach. Check config patterns and so paths.")

        logger.info(f"Resolved {len(self.func_map)} unique symbols, {len(self.attach_entries)} attach entries total.")

    def _build_bpf_text(self) -> str:
        base_path = os.path.join(os.path.dirname(__file__), "bpf_program.c")
        base = open(base_path, "r", encoding="utf-8").read()

        # generate one entry/ret pair per func_id (iterate func_map keys to avoid duplicates)
        code_blocks = []
        for func_id in sorted(self.func_map.keys()):
            block = f"""
// ---- func_id {func_id} ----
int uprobe_entry_{func_id}(struct pt_regs *ctx) {{
    struct event_t e = {{}};
    e.ts = bpf_ktime_get_ns();
    u64 pid_tgid = bpf_get_current_pid_tgid();
    e.pid = (u32)(pid_tgid >> 32);
    e.tid = (u32)pid_tgid;
    e.func_id = {func_id};
    e.type = 0;
    bpf_get_current_comm(&e.comm, sizeof(e.comm));
    events.perf_submit(ctx, &e, sizeof(e));
    return 0;
}}

int uretprobe_entry_{func_id}(struct pt_regs *ctx) {{
    struct event_t e = {{}};
    e.ts = bpf_ktime_get_ns();
    u64 pid_tgid = bpf_get_current_pid_tgid();
    e.pid = (u32)(pid_tgid >> 32);
    e.tid = (u32)pid_tgid;
    e.func_id = {func_id};
    e.type = 1;
    bpf_get_current_comm(&e.comm, sizeof(e.comm));
    events.perf_submit(ctx, &e, sizeof(e));
    return 0;
}}
"""
            code_blocks.append(block)

        return base + "\n".join(code_blocks)

    def _attach_all(self):
        # Build BPF text and compile
        bpf_text = self._build_bpf_text()
        try:
            self.bpf = BPF(text=bpf_text, cflags=["-Wno-macro-redefined", "-w"])
        except Exception as e:
            logger.error("Failed to compile BPF program. Compiler output follows.")
            # Try to print more info if available
            tb = traceback.format_exc()
            logger.error(tb)
            # If possible, also try to write the generated C to a file for offline debugging
            try:
                dump_path = os.path.join(os.getcwd(), "cbpf_generated.c")
                with open(dump_path, "w", encoding="utf-8") as f:
                    f.write(bpf_text)
                logger.error(f"Wrote generated BPF C to {dump_path} for debugging.")
            except Exception:
                pass
            raise

        # Attach probes: for each (so, sym, func_id) attach uprobe and uretprobe pointing to generated functions
        attached = 0
        for so, sym, func_id in self.attach_entries:
            try:
                # entry -> uprobe_entry_funcid
                self.bpf.attach_uprobe(name=so, sym=sym, fn_name=f"uprobe_entry_{func_id}", pid=self.pid_filter)
                # ret -> uretprobe_entry_funcid
                self.bpf.attach_uretprobe(name=so, sym=sym, fn_name=f"uretprobe_entry_{func_id}", pid=self.pid_filter)
                attached += 1
                logger.info(f"Attached {sym} in {so} as func_id={func_id}")
            except Exception as e:
                logger.warning(f"Failed to attach symbol {sym} in {so}: {e}")

        if attached == 0:
            logger.warning("No successful attaches. Check symbols and permissions (need root).")

        # define event struct for Python mapping
        class Event(ctypes.Structure):
            _fields_ = [
                ("ts", ctypes.c_ulonglong),
                ("pid", ctypes.c_uint),
                ("tid", ctypes.c_uint),
                ("func_id", ctypes.c_uint),
                ("type", ctypes.c_ubyte),
                ("comm", ctypes.c_char * 16),
            ]

        def on_event(cpu, data, size):
            ev = ctypes.cast(data, ctypes.POINTER(Event)).contents
            self._handle_event(ev)

        self.bpf["events"].open_perf_buffer(on_event)

    def _handle_event(self, ev):
        ts_us = us_time_from_ns(ev.ts)
        func_id = int(ev.func_id)
        mangled, pretty = self.func_map.get(func_id, (f"func_{func_id}", f"func_{func_id}"))
        phase = "B" if ev.type == 0 else "E"
        pid, tid = int(ev.pid), int(ev.tid)
        comm = ev.comm.split(b"\x00", 1)[0].decode("utf-8", "ignore")

        # 查 tid -> trace_id
        trace_id = self.tid_to_trace_id.get(tid, 0)
        args = {}
        if trace_id:
            args["trace_id"] = f"{trace_id:016x}"

        # raw event
        self.events.append({
            "ts_ns": int(ev.ts),
            "ts_us": ts_us,
            "pid": pid,
            "tid": tid,
            "comm": comm,
            "func_id": func_id,
            "symbol": mangled,
            "pretty": pretty,
            "phase": phase,
        })

        # perfetto
        self.perfetto.append({
            "name": pretty,
            "cat": "cxx",
            "ph": phase,
            "ts": ts_us,
            "pid": pid,
            "tid": tid,
            "args": args,
        })

        ts_us = us_time_from_ns(ev.ts)
        func_id = int(ev.func_id)
        mangled, pretty = self.func_map.get(func_id, (f"func_{func_id}", f"func_{func_id}"))
        phase = "B" if ev.type == 0 else "E"
        pid, tid = int(ev.pid), int(ev.tid)
        comm = ev.comm.split(b"\x00", 1)[0].decode("utf-8", "ignore")

        # raw event
        self.events.append({
            "ts_ns": int(ev.ts),
            "ts_us": ts_us,
            "pid": pid,
            "tid": tid,
            "comm": comm,
            "func_id": func_id,
            "symbol": mangled,
            "pretty": pretty,
            "phase": phase,
        })

        # perfetto event, optionally include trace id from env
        trace_id = os.environ.get("PYTRACER_TRACE_ID")
        args = {}
        if trace_id:
            args["trace_id"] = trace_id

        self.perfetto.append({
            "name": pretty,
            "cat": "cxx",
            "ph": phase,
            "ts": ts_us,
            "pid": pid,
            "tid": tid,
            "args": args,
        })

    def run(self):
        # 1) resolve symbols and prepare maps
        self._resolve_and_prepare()

        # 2) build + attach bpf probes
        self._attach_all()

        logger.info(f"Start polling perf buffer for up to {self.exit_after_sec}s ...")
        t0 = time.time()
        try:
            while True:
                self.bpf.perf_buffer_poll(timeout=100)
                if (time.time() - t0) > self.exit_after_sec:
                    break
        except KeyboardInterrupt:
            logger.info("Interrupted by user.")
        finally:
            self._finalize()

    def _finalize(self):
        save_json(EVENTS_JSON, self.events)
        save_json(PERFETTO_JSON, self.perfetto)
        logger.info(f"Saved raw events -> {EVENTS_JSON}")
        logger.info(f"Saved perfetto   -> {PERFETTO_JSON}")

    def update_trace_id(self, tid: int, trace_id: int):
        """在 Python 层调用，用于更新当前线程 tid 对应的 trace_id"""
        if trace_id == 0:
            # 清理
            self.tid_to_trace_id.pop(tid, None)
        else:
            self.tid_to_trace_id[tid] = trace_id
