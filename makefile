# 根目录 Makefile
all:
	cd test/file && make
	cd src/bpf && make
	cd src/uprobe && make  
	cd src/tools && make   
	make whl

whl:
	python setup.py sdist

.PHONY: clean install_pub install_dev uninstall docs

clean:
	rm -rf test/file/build
	cd src/bpf && make clean
	cd src/uprobe && make clean  
	cd src/tools && make clean   
	sudo rm -rf .cuTracer gpu_trace.json vllm_*.json

install_pub:
	sudo pip3 install dist/cutracer-0.4.0.tar.gz

install:
	sudo pip3 install -Ue .

uninstall:
	sudo pip3 uninstall cuTracer
	sudo rm -rf cuTracer.egg-info dist

docs:
	cd docs && mkdocs serve -a 127.0.0.1:5500

# ---- Trace ----
trace_all:
	make trace_python
	make trace_c_cuda
	make trace_py_cuda
	make trace_torch_cpu
	make trace_torch_cuda
	make trace_vllm

trace_vllm:
	sudo OMP_NUM_THREADS=8 torchrun --nproc_per_node=2 trace/trace_vllm.py

# ---- Build Rules ----
# 构建 nvtx_injector
nvtx_injector:
	cd src/uprobe && make

# 构建 cupti_tracer
cupti_tracer:
	cd src/tools && make

# ---- Test ----
test_all:

	make test_vllm_trace  # 新增

# 测试 vLLM 追踪
test_vllm_trace:
	make trace_vllm
	python3 -c "import json; data = json.load(open('vllm_full_trace.json')); print('Callchains:', len(data['callchains']))"