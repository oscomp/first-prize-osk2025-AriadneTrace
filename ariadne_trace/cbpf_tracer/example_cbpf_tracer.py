import os
import time

from .tracer import CPUTracer
from .context import TraceIdEnv
from .utils import get_logger

logger = get_logger("cbpf.example")

def do_workload():
    """
    这里写你要触发的 vLLM 调用。
    也可以空跑，或者只 import vllm。
    """
    try:
        from vllm import LLM, SamplingParams
        model = os.environ.get("VLLM_MODEL", "/root/ebpf_upload/project2721707-301273/src/opt-125m")
        llm = LLM(model=model)
        params = SamplingParams(max_tokens=16, temperature=0.8)
        outputs = llm.generate(["Hello, my name is"], params)
        logger.info("LLM.generate done.")
    except Exception as e:
        logger.warning(f"Workload failed or vllm not present: {e}")
        # 也可以随便触发点 libm 的 sin/cos，sanity:
        import math
        for _ in range(100000):
            _ = math.sin(0.5) + math.cos(0.5)
        logger.info("Fallback math workload done.")

def main():
    cfg = os.path.join(os.path.dirname(__file__), "config.json")
    tracer = CPUTracer(cfg)

    # 将 Python 层 trace id 注入 env，便于和 Python tracer 串联
    with TraceIdEnv() as tid:
        logger.info(f"Using trace_id={tid}")

        # 后台跑 tracer（这里简单起见，同进程阻塞运行）
        # 你也可以先起 tracer.run() 的线程，然后同时跑 workload
        # 为了保证能抓到，我们先起 tracer，然后尽快触发 workload。
        import threading
        t = threading.Thread(target=tracer.run, daemon=True)
        t.start()

        # 给 tracer 一点时间完成 attach
        time.sleep(1.0)

        # 触发一次 workload
        do_workload()

        # 等 tracer 自己跑满 config['run_seconds'] 退出
        t.join()

if __name__ == "__main__":
    main()
