#include <cupti.h>
#include <cuda_runtime_api.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>

static std::string current_trace_id = "";
static std::mutex trace_mutex;

extern "C" void set_current_trace_id(const char* trace_id) {
    std::lock_guard<std::mutex> lock(trace_mutex);
    current_trace_id = trace_id;
}

// -------------------- example hook --------------------
// 注意：实际 hook 需要 LD_PRELOAD + CUPTI 注册回调
extern "C" cudaError_t cudaLaunchKernel(const void* func, dim3 gridDim,
                                        dim3 blockDim, void** args,
                                        size_t sharedMem, cudaStream_t stream) {
    // 这里可以写到日志文件 / ring buffer
    fprintf(stderr, "[CUPTI_HOOK] kernel launch trace_id=%s\n", current_trace_id.c_str());

    // 调用原函数
    static cudaError_t (*orig_cudaLaunchKernel)(const void*, dim3, dim3, void**, size_t, cudaStream_t) = nullptr;
    if (!orig_cudaLaunchKernel) {
        orig_cudaLaunchKernel = (cudaError_t(*)(const void*, dim3, dim3, void**, size_t, cudaStream_t))
            dlsym(RTLD_NEXT, "cudaLaunchKernel");
    }
    return orig_cudaLaunchKernel(func, gridDim, blockDim, args, sharedMem, stream);
}

extern "C" cudaError_t cudaMemcpy(void* dst, const void* src, size_t count, cudaMemcpyKind kind) {
    fprintf(stderr, "[CUPTI_HOOK] memcpy trace_id=%s size=%zu\n", current_trace_id.c_str(), count);
    static cudaError_t (*orig_cudaMemcpy)(void*, const void*, size_t, cudaMemcpyKind) = nullptr;
    if (!orig_cudaMemcpy) {
        orig_cudaMemcpy = (cudaError_t(*)(void*, const void*, size_t, cudaMemcpyKind))
            dlsym(RTLD_NEXT, "cudaMemcpy");
    }
    return orig_cudaMemcpy(dst, src, count, kind);
}
