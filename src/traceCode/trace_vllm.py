import os
import sys
import ctypes
import json
import torch
import torch.distributed as dist
from torch.nn.parallel import DistributedDataParallel as DDP

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from src.utils.trace_aggregator import TraceAggregator
from src.tools import Tracer

try:
    cupti_tracer = ctypes.CDLL(os.path.abspath("src/tools/cupti_tracer.so"))
    cupti_tracer.init_tracer.argtypes = []
    cupti_tracer.init_tracer.restype = None
    cupti_tracer.flush_tracer.argtypes = []
    cupti_tracer.flush_tracer.restype = None
except Exception as e:
    print(f"Failed to load CUPTI tracer: {e}")
    cupti_tracer = None

def setup_distributed_env():
    # dist.init_process_group(backend='nccl')
    # torch.cuda.set_device(dist.get_rank())
    # return
    print("Single process mode, skip dist init")

def cleanup_distributed_env():
    dist.destroy_process_group()
    return

class GPT(torch.nn.Module):
    def __init__(self, vocab_size, max_seq_len, n_layers, n_heads, d_model, d_ff):
        super(GPT, self).__init__()
        self.embedding = torch.nn.Embedding(vocab_size, d_model)
        self.positional_encoding = torch.nn.Parameter(torch.zeros(1, max_seq_len, d_model))
        self.layers = torch.nn.ModuleList([
            torch.nn.TransformerEncoderLayer(d_model, nhead=n_heads, dim_feedforward=d_ff) for _ in range(n_layers)
        ])
        self.ln_f = torch.nn.LayerNorm(d_model)
        self.head = torch.nn.Linear(d_model, vocab_size)
        return

    def forward(self, x):
        batch_size, seq_len = x.size()
        x = self.embedding(x) + self.positional_encoding[:, :seq_len, :]
        for layer in self.layers:
            x = layer(x)
        x = self.ln_f(x)
        logits = self.head(x)
        return logits

gpt_config = {
    "GPT-2 Small": {
        "vocab_size": 50257,
        "max_seq_len": 1024,
        "n_layers": 12,
        "n_heads": 12,
        "d_model": 768,
        "d_ff": 3072,
        "mem": 2048
    },
    "GPT-3 Large": {
        "vocab_size": 50257,
        "max_seq_len": 2048,
        "n_layers": 24,
        "n_heads": 20,
        "d_model": 1280,
        "d_ff": 5120,
        "mem": 16384
    }
}

def main():
    setup_distributed_env()
    

    aggregator = TraceAggregator()
    

    def ebpf_callback(event):
        if event['type'] == 'nvtx':

            parts = event['msg'].split()
            if len(parts) < 2:
                return
                
            subtype = parts[1]
            name = " ".join(parts[2:]) if len(parts) > 2 else ""
            

            callchain_id = 0
            if "callchain_id=" in name:
                try:
                    name, id_str = name.split("callchain_id=")
                    callchain_id = int(id_str)
                except:
                    pass
            
            aggregator.add_ebpf_event({
                'type': 'nvtx',
                'subtype': subtype,
                'name': name.strip(),
                'callchain_id': callchain_id,
                'timestamp': event['timestamp']
            })

    tracer = Tracer(log_level="info")
    tracer.set_callback(ebpf_callback)
    tracer.run()


    model_name = "GPT-3 Large"
    model_config = gpt_config[model_name]
    model = GPT(
        model_config["vocab_size"],
        model_config["max_seq_len"],
        model_config["n_layers"],
        model_config["n_heads"],
        model_config["d_model"],
        model_config["d_ff"],
    ).eval().cuda()
    

    if dist.get_world_size() > 1:
        model = DDP(model, device_ids=[dist.get_rank()])


    for i in range(8):
        input_ids = torch.randint(0, model_config["vocab_size"], (2, 128)).cuda()
        output_logits = model(input_ids)
        if i == 0:
            print(f"Output shape: {output_logits.shape}")

    tracer.close()
    

    if cupti_tracer:
        cupti_tracer.flush_tracer()


    tracer.savePerf("vllm_ebpf_trace.json")
    

    if os.path.exists("gpu_trace.json"):
        print("Processing GPU trace...")
        with open("gpu_trace.json") as f:
            for line in f:
                try:
                    event = json.loads(line)
                    aggregator.add_cupti_event(event)
                except json.JSONDecodeError:
                    continue
        os.remove("gpu_trace.json")


    aggregator.save_trace("vllm_full_trace.json")
    print("Saved full trace to vllm_full_trace.json")
 
    cleanup_distributed_env()

if __name__ == "__main__":

    try:
        nvtx_injector_path = os.path.abspath("src/uprobe/libnvtx_injector.so")
        os.environ["LD_PRELOAD"] = f"{nvtx_injector_path}:{os.environ.get('LD_PRELOAD', '')}"
        print(f"Injecting NVTX tracer: {nvtx_injector_path}")
    except Exception as e:
        print(f"Failed to inject NVTX tracer: {e}")
    

    os.environ["LD_LIBRARY_PATH"] = f"{os.environ.get('CUDA_HOME', '')}/extras/CUPTI/lib64:{os.environ.get('LD_LIBRARY_PATH', '')}"
