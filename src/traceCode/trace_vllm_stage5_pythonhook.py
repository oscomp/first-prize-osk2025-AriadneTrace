#!/usr/bin/env python3
# trace/trace_vllm_stage5_pythonhook.py
import os, sys, ctypes, threading, time, traceback, json


sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


from src.utils.trace_aggregator import TraceAggregator
from src.tools import Tracer

# ---- NVTX helpers via ctypes (nvtx3 API) ----
_libnvtx = None
try:
    _libnvtx = ctypes.CDLL("libnvToolsExt.so.1")  
except Exception as e:
    try:
        _libnvtx = ctypes.CDLL("libnvidia-ml.so.1")  
    except:
        _libnvtx = None

# nvtxRangeId_t nvtxRangeStartA(const char* msg)
def nvtx_range_start(msg: str):
    if not _libnvtx: return 0
    _libnvtx.nvtxRangeStartA.argtypes = [ctypes.c_char_p]
    _libnvtx.nvtxRangeStartA.restype = ctypes.c_uint32
    return _libnvtx.nvtxRangeStartA(msg.encode())

def nvtx_range_end(rid):
    if not _libnvtx: return
    _libnvtx.nvtxRangeEnd.argtypes = [ctypes.c_uint32]
    _libnvtx.nvtxRangeEnd.restype = None
    _libnvtx.nvtxRangeEnd(rid)

# nvtxMarkEx (we'll construct NVTX event attrs struct manually)
class nvtxEventAttributes_t(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("size", ctypes.c_uint32),
        ("colorType", ctypes.c_uint32),
        ("color", ctypes.c_uint32),
        ("payloadType", ctypes.c_uint32),
        ("payload", ctypes.c_uint64),  # use 64-bit union area for payload.llValue
        ("messageType", ctypes.c_uint32),
        ("message", ctypes.c_char_p)
    ]

def nvtx_mark_payload_ll(payload_ll):
    if not _libnvtx: return
    # build attributes - minimal fields used
    attrs = nvtxEventAttributes_t()
    attrs.version = 1  # NVTX_VERSION (1)
    attrs.size = ctypes.sizeof(nvtxEventAttributes_t)
    attrs.payloadType = 3  # NVTX_PAYLOAD_TYPE_UNSIGNED_INT64 = 3 (approx)
    attrs.payload = ctypes.c_uint64(payload_ll)
    attrs.messageType = 0  # NVTX_MESSAGE_TYPE_NONE
    # call nvtxMarkEx(&attrs)
    _libnvtx.nvtxMarkEx.argtypes = [ctypes.POINTER(nvtxEventAttributes_t)]
    _libnvtx.nvtxMarkEx.restype = None
    _libnvtx.nvtxMarkEx(ctypes.byref(attrs))

# ---- callchain id generator (thread-local) ----
_thread_local = threading.local()
def new_callchain_id():
    # naive counter (process-wide)
    if not hasattr(new_callchain_id, "counter"):
        new_callchain_id.counter = 1
    cid = new_callchain_id.counter
    new_callchain_id.counter += 1
    return cid

def set_callchain_id(cid):
    _thread_local.callchain_id = cid

def get_callchain_id():
    return getattr(_thread_local, "callchain_id", 0)

# ---- Monkeypatch vllm LLMEngine ----
def monkeypatch_vllm():
    try:
        import vllm.engine.llm_engine as llm_engine
    except Exception:
        print("failed import vllm.engine.llm_engine; adjust import path to your vllm installation")
        return False

    # store originals
    orig_add_request = getattr(llm_engine.LLMEngine, "add_request", None)
    orig_step = getattr(llm_engine.LLMEngine, "step", None)

    if orig_add_request is None:
        print("LLMEngine.add_request not found - check vllm version")
        return False

    # wrapper for add_request: create callchain id, mark NVTX
    def wrapped_add_request(self, request_id, *args, **kwargs):
        parent = get_callchain_id()
        cid = new_callchain_id()
        set_callchain_id(cid)
        rid = nvtx_range_start(f"LLMEngine.add_request:{request_id}")
        # also mark payload
        nvtx_mark_payload_ll(cid)
        try:
            return orig_add_request(self, request_id, *args, **kwargs)
        finally:
            nvtx_range_end(rid)
            set_callchain_id(parent)

    # wrapper for step: attach nvtx mark with existing callchain id
    if orig_step:
        def wrapped_step(self, *args, **kwargs):
            rid = nvtx_range_start("LLMEngine.step")
            cid = get_callchain_id()
            if cid:
                nvtx_mark_payload_ll(cid)
            try:
                return orig_step(self, *args, **kwargs)
            finally:
                nvtx_range_end(rid)
        llm_engine.LLMEngine.step = wrapped_step

    llm_engine.LLMEngine.add_request = wrapped_add_request
    print("monkeypatch_vllm: patched LLMEngine.add_request and step (if exists)")
    return True

# ---- main flow: similar to your Stage5 ----
def main():
    print("[debug] cwd:", os.getcwd())
    # aggregator + tracer
    aggregator = TraceAggregator()
    tracer = Tracer(log_level="info")

    # monkeypatch vllm api
    ok = monkeypatch_vllm()
    if not ok:
        print("monkeypatch failed; aborting")
        return

    # load cupti lib if present (optional)
    cupti_path = os.path.abspath("src/tools/cupti_tracer.so")
    cupti = None
    if os.path.exists(cupti_path):
        try:
            cupti = ctypes.CDLL(cupti_path)
            if hasattr(cupti, "init_tracer"):
                cupti.init_tracer.argtypes = []
                cupti.init_tracer.restype = None
                cupti.init_tracer()
                print("[cupti] init_tracer() ok")
        except Exception:
            traceback.print_exc()

    # run tracer (eBPF) in this process
    tracer.run()
    time.sleep(0.2)

    # --- Now run vllm usage in-process (example) ---
    # You must replace the following with how you actually call vllm to run inference.
    # Example (pseudo):
    try:
        # Example: create engine and run one request, *adapt to your code*
        import vllm
        # create engine according to vllm docs; this is placeholder pseudocode:
        # engine = vllm.LLMEngine(model="/path/to/model", ...)  # adapt
        # engine.add_request("req1", prompt="Hello")
        # engine.step()  # or engine.run() depending on vllm API
        print(">>> Replace this part with actual vllm usage to run inference (engine.add_request/step/run etc.)")
    except Exception:
        traceback.print_exc()

    # stop tracer
    tracer.close()

    if cupti and hasattr(cupti, "flush_tracer"):
        try:
            cupti.flush_tracer()
        except Exception:
            traceback.print_exc()

    # save perf files
    tracer.savePerf("vllm_ebpf_trace.json")

    # ingest gpu_trace.json if created
    if os.path.exists("gpu_trace.json"):
        with open("gpu_trace.json","r") as f:
            for line in f:
                try:
                    evt = json.loads(line)
                    aggregator.add_cupti_event(evt)
                except:
                    pass
    aggregator.save_trace("vllm_full_trace.json")
    print("done. files: vllm_ebpf_trace.json, gpu_trace.json (if any), vllm_full_trace.json")

if __name__ == "__main__":
    main()
