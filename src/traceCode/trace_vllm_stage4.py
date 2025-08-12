#!/usr/bin/env python3
# trace/trace_vllm_stage4.py
import os
import sys
import ctypes
import json
import torch
import traceback

# 项目根加入路径
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

# 只导入最小需要的工具（避免自动触发可能有问题的代码）
from src.utils.trace_aggregator import TraceAggregator
from src.tools import Tracer

# GPT minimal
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
        print(f"[cupti] file not found: {path}")
        return None
    try:
        lib = ctypes.CDLL(path)
    except Exception as e:
        print(f"[cupti] ctypes.CDLL failed: {e}")
        return None
    # try set prototypes safely if exist
    try:
        if hasattr(lib, "init_tracer"):
            lib.init_tracer.argtypes = []
            lib.init_tracer.restype = None
        if hasattr(lib, "flush_tracer"):
            lib.flush_tracer.argtypes = []
            lib.flush_tracer.restype = None
    except Exception as e:
        print(f"[cupti] set argtypes error: {e}")
    return lib

def main():
    print("=== Stage 4: load cupti_tracer.init_tracer() (no tracer.run) ===")
    # aggregator init (just to replicate normal script flow)
    try:
        aggregator = TraceAggregator()
        print("[agg] TraceAggregator initialized")
    except Exception as e:
        print("[agg] TraceAggregator init FAILED:", e)
        traceback.print_exc()

    # load cupti tracer
    cupti_path = os.path.abspath("src/tools/cupti_tracer.so")
    cupti = try_load_cupti(cupti_path)
    if cupti:
        print(f"[cupti] loaded {cupti_path}")
        # 显式调用 init_tracer
        try:
            print("[cupti] Before init_tracer() call")
            cupti.init_tracer()
            print("[cupti] After init_tracer() call")
        except Exception:
            print("[cupti] exception during init_tracer():")
            traceback.print_exc()
    else:
        print("[cupti] not loaded; skipping init_tracer()")

    # minimal model inference to ensure model side is OK
    try:
        model_cfg = gpt_config["GPT-3 Large"]
        model = GPT(**model_cfg).eval().cuda()
        print("[model] model moved to cuda")
        for i in range(2):
            x = torch.randint(0, model_cfg["vocab_size"], (2, 128)).cuda()
            y = model(x)
            print(f"[model] iter {i} output shape {y.shape}")
    except Exception:
        print("[model] inference failed:")
        traceback.print_exc()

    print("=== Stage 4 finished ===")

if __name__ == "__main__":
    main()
