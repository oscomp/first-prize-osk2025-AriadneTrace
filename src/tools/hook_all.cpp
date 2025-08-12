// hook_allreduce.cpp
#define _GNU_SOURCE
#include <dlfcn.h>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <inttypes.h>

// NVTX 函数指针类型（C 风格）
typedef int (*nvtxRangePushA_t)(const char *message);
typedef void (*nvtxRangePop_t)(void);

// 获取 nvtx 函数（延迟解析）
static nvtxRangePushA_t real_nvtxRangePushA = nullptr;
static nvtxRangePop_t  real_nvtxRangePop  = nullptr;

static void ensure_nvtx_resolved() {
    if (!real_nvtxRangePushA) {
        real_nvtxRangePushA = (nvtxRangePushA_t)dlsym(RTLD_NEXT, "nvtxRangePushA");
    }
    if (!real_nvtxRangePop) {
        real_nvtxRangePop = (nvtxRangePop_t)dlsym(RTLD_NEXT, "nvtxRangePop");
    }
}

// helper to push/pop range safely
static int nvtx_push(const char* msg) {
    ensure_nvtx_resolved();
    if (real_nvtxRangePushA) {
        return real_nvtxRangePushA(msg);
    }
    return 0;
}
static void nvtx_pop() {
    ensure_nvtx_resolved();
    if (real_nvtxRangePop) real_nvtxRangePop();
}

// Log helper
static void logmsg(const char* fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    fflush(stderr);
    va_end(ap);
}

/*
  你通过 `nm -D` 找到的 mangled names（示例）：
  _ZN4vllm15CustomAllreduce9allreduceIfEEvP11CUstream_stPT_S5_iii
  _ZN4vllm15CustomAllreduce9allreduceI6__halfEEvP11CUstream_stPT_S6_iii
  _ZN4vllm15CustomAllreduce9allreduceI13__nv_bfloat16EEvP11CUstream_stPT_S6_iii

  我们在下面用 asm("mangled") 给 wrapper 定义精确符号名，以覆盖原符号。
  参数使用 (void*, void*, void*, int, int, int) 并转发给 RTLD_NEXT 上的原符号。
*/

// Typedef for original functions (generic pointer signature)
typedef void (*orig_allreduce_t)(void*, void*, void*, int, int, int);

// Generic forwarder: resolve original by mangled name and call it
static void call_orig_by_name(const char* mangled, void* s, void* in, void* out, int a, int b, int c) {
    orig_allreduce_t orig = (orig_allreduce_t)dlsym(RTLD_NEXT, mangled);
    if (!orig) {
        logmsg("[allreduce-hook] WARNING: original symbol '%s' not found via RTLD_NEXT", mangled);
        return;
    }
    orig(s, in, out, a, b, c);
}

/* =============================
   float 版本（mangled name）
   ============================= */
extern "C" void custom_allreduce_float(void* s, void* in, void* out, int a, int b, int c)
    asm("_ZN4vllm15CustomAllreduce9allreduceIfEEvP11CUstream_stPT_S5_iii");

extern "C" void custom_allreduce_float(void* s, void* in, void* out, int a, int b, int c) {
    logmsg("[allreduce-hook] allreduce<float> called: stream=%p a=%d b=%d c=%d", s, a, b, c);
    nvtx_push("vllm::CustomAllreduce::allreduce<float>");
    call_orig_by_name("_ZN4vllm15CustomAllreduce9allreduceIfEEvP11CUstream_stPT_S5_iii", s, in, out, a, b, c);
    nvtx_pop();
}

/* =============================
   __half 版本（mangled name）
   ============================= */
extern "C" void custom_allreduce_half(void* s, void* in, void* out, int a, int b, int c)
    asm("_ZN4vllm15CustomAllreduce9allreduceI6__halfEEvP11CUstream_stPT_S6_iii");

extern "C" void custom_allreduce_half(void* s, void* in, void* out, int a, int b, int c) {
    logmsg("[allreduce-hook] allreduce<__half> called: stream=%p a=%d b=%d c=%d", s, a, b, c);
    nvtx_push("vllm::CustomAllreduce::allreduce<__half>");
    call_orig_by_name("_ZN4vllm15CustomAllreduce9allreduceI6__halfEEvP11CUstream_stPT_S6_iii", s, in, out, a, b, c);
    nvtx_pop();
}

/* =============================
   __nv_bfloat16 版本（mangled name）
   ============================= */
extern "C" void custom_allreduce_bf16(void* s, void* in, void* out, int a, int b, int c)
    asm("_ZN4vllm15CustomAllreduce9allreduceI13__nv_bfloat16EEvP11CUstream_stPT_S6_iii");

extern "C" void custom_allreduce_bf16(void* s, void* in, void* out, int a, int b, int c) {
    logmsg("[allreduce-hook] allreduce<__nv_bfloat16> called: stream=%p a=%d b=%d c=%d", s, a, b, c);
    nvtx_push("vllm::CustomAllreduce::allreduce<bf16>");
    call_orig_by_name("_ZN4vllm15CustomAllreduce9allreduceI13__nv_bfloat16EEvP11CUstream_stPT_S6_iii", s, in, out, a, b, c);
    nvtx_pop();
}

/* constructor for debugging */
__attribute__((constructor))
static void ctor() {
    logmsg("[allreduce-hook] loaded");
}
