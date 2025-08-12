#!/usr/bin/env python3
# trace/trace_vllm_stage5.py
import os
import sys
import ctypes
import json
import torch
import traceback

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from src.utils.trace_aggregator import TraceAggregator
from src.tools import Tracer

# GPT same as stage4
class GPT(torch.nn.Module):
    def __init__(self, vocab_size, max_seq_len, n_layers, n_heads, d_model, d_ff):
        super().__init__()
        self.embedding = torch.nn.Embedding(vocab_size, d_model)
        self.positional_encoding = torch.nn.Parameter(torch.zeros(1, max_seq_len, d_model))
        self.layers = torch.nn.ModuleList([
            torch.nn.TransformerEncoderLayer(d_model, nhead=n_heads, dim_feedforward=d_ff)
            for _ in range(n_layers)
        ])
        self.ln_f = torch.nn.LayerNorm(d_model)
        self.head = torch.nn.Linear(d_model, vocab_size)
    def forward(self, x):
        x = self.embedding(x) + self.positional_encoding[:, :x.size(1), :]
        for layer in self.layers:
            x = layer(x)
        x = self.ln_f(x)
        return self.head(x)

gpt_config = {
    "GPT-3 Large": {"vocab_size":50257, "max_seq_len":2048, "n_layers":24, "n_heads":20, "d_model":1280, "d_ff":5120}
}

def try_load_cupti(path):
    if not os.path.exists(path):
        print(f"[cupti] not found: {path}")
        return None
    try:
        lib = ctypes.CDLL(path)
        if hasattr(lib, "init_tracer"):
            lib.init_tracer.argtypes = []
            lib.init_tracer.restype = None
        if hasattr(lib, "flush_tracer"):
            lib.flush_tracer.argtypes = []
            lib.flush_tracer.restype = None
        return lib
    except Exception as e:
        print(f"[cupti] load error: {e}")
        return None

def main():
    print("=== Stage 5: full tracer run + model inference ===")
    # 1) aggregator
    try:
        aggregator = TraceAggregator()
        print("[agg] TraceAggregator initialized")
    except Exception:
        print("[agg] TraceAggregator init failed")
        traceback.print_exc()
        return

    # 2) tracer
    try:
        tracer = Tracer(log_level="info")
        print("[tracer] Tracer initialized")
    except Exception:
        print("[tracer] Tracer init failed")
        traceback.print_exc()
        return

    # 3) load cupti library (optional)
    cupti_path = os.path.abspath("src/tools/cupti_tracer.so")
    cupti = try_load_cupti(cupti_path)
    if cupti:
        try:
            print("[cupti] calling init_tracer()")
            cupti.init_tracer()
            print("[cupti] init_tracer() ok")
        except Exception:
            print("[cupti] init_tracer() raised:")
            traceback.print_exc()

    # 4) start tracer
    try:
        print("[tracer] starting tracer.run() ...")
        tracer.run()
        print("[tracer] tracer.run() returned")
    except Exception:
        print("[tracer] tracer.run() raised:")
        traceback.print_exc()
        # If tracer.run() crashes (C-level), process may segfault — gdb needed

    # 5) model inference
    try:
        cfg = gpt_config["GPT-3 Large"]
        model = GPT(**cfg).eval().cuda()
        print("[model] model to cuda")
        for i in range(8):
            x = torch.randint(0, cfg["vocab_size"], (2, 128)).cuda()
            y = model(x)
            if i == 0:
                print("[model] output shape", y.shape)
    except Exception:
        print("[model] inference error:")
        traceback.print_exc()

    # 6) stop tracer and close
    try:
        tracer.close()
        print("[tracer] tracer.close() ok")
    except Exception:
        print("[tracer] tracer.close() raised:")
        traceback.print_exc()

    # 7) cupti flush (if available)
    if cupti:
        try:
            if hasattr(cupti, "flush_tracer"):
                print("[cupti] calling flush_tracer() ...")
                cupti.flush_tracer()
                print("[cupti] flush_tracer() ok")
            else:
                print("[cupti] flush_tracer not found, skip")
        except Exception:
            print("[cupti] flush_tracer() raised:")
            traceback.print_exc()

    # 8) save traces
    try:
        print("[tracer] saving perf to vllm_ebpf_trace.json")
        tracer.savePerf("vllm_ebpf_trace.json")
    except Exception:
        print("[tracer] savePerf raised:")
        traceback.print_exc()

    # 9) process gpu_trace.json if exists (like your original)
    if os.path.exists("gpu_trace.json"):
        print("[gpu] processing gpu_trace.json")
        try:
            with open("gpu_trace.json") as f:
                for line in f:
                    try:
                        evt = json.loads(line)
                        aggregator.add_cupti_event(evt)
                    except Exception:
                        continue
            os.remove("gpu_trace.json")
        except Exception:
            print("[gpu] processing failed:")
            traceback.print_exc()

    # 10) save aggregated trace
    try:
        aggregator.save_trace("vllm_full_trace.json")
        print("[agg] saved vllm_full_trace.json")
    except Exception:
        print("[agg] save_trace failed:")
        traceback.print_exc()

    print("=== Stage 5 finished ===")

if __name__ == "__main__":
    main()
