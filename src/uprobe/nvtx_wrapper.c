// nvtx_wrapper.c
#define _GNU_SOURCE
#include <stdio.h>
#include <dlfcn.h>
#include <stdint.h>
#include <inttypes.h>

/* 不包含 nvToolsExt.h，使用最小类型定义 */
typedef uint64_t nvtxRangeId_t;

/* NVTX 函数指针类型（近似） */
typedef nvtxRangeId_t (*fn_nvtxRangePushA_t)(const char *message);
typedef void (*fn_nvtxRangePop_t)(void);
typedef nvtxRangeId_t (*fn_nvtxRangeStartA_t)(const char *message);
typedef void (*fn_nvtxRangeEnd_t)(nvtxRangeId_t id);
typedef void (*fn_nvtxMarkEx_t)(const void *event);

/* 存放真实函数指针（延迟解析） */
static fn_nvtxRangePushA_t real_nvtxRangePushA = NULL;
static fn_nvtxRangePop_t  real_nvtxRangePop  = NULL;
static fn_nvtxRangeStartA_t real_nvtxRangeStartA = NULL;
static fn_nvtxRangeEnd_t  real_nvtxRangeEnd   = NULL;
static fn_nvtxMarkEx_t    real_nvtxMarkEx     = NULL;

/* 延迟解析真实符号的内部函数 */
static void resolve_real_symbols(void) {
    if (!real_nvtxRangePushA) {
        real_nvtxRangePushA = (fn_nvtxRangePushA_t)dlsym(RTLD_NEXT, "nvtxRangePushA");
    }
    if (!real_nvtxRangePop) {
        real_nvtxRangePop = (fn_nvtxRangePop_t)dlsym(RTLD_NEXT, "nvtxRangePop");
    }
    if (!real_nvtxRangeStartA) {
        real_nvtxRangeStartA = (fn_nvtxRangeStartA_t)dlsym(RTLD_NEXT, "nvtxRangeStartA");
    }
    if (!real_nvtxRangeEnd) {
        real_nvtxRangeEnd = (fn_nvtxRangeEnd_t)dlsym(RTLD_NEXT, "nvtxRangeEnd");
    }
    if (!real_nvtxMarkEx) {
        real_nvtxMarkEx = (fn_nvtxMarkEx_t)dlsym(RTLD_NEXT, "nvtxMarkEx");
    }
}

/* constructor: 加载时打印信息，便于调试 */
__attribute__((constructor))
static void wrapper_ctor(void) {
    fprintf(stderr, "[nvtx_wrapper] loaded\n");
    fflush(stderr);
}

/* nvtxRangePushA wrapper */
nvtxRangeId_t nvtxRangePushA(const char *message) {
    resolve_real_symbols();
    fprintf(stderr, "[nvtx_wrapper] nvtxRangePushA called: msg=\"%s\"\n", message ? message : "(null)");
    fflush(stderr);
    if (real_nvtxRangePushA) {
        return real_nvtxRangePushA(message);
    }
    return (nvtxRangeId_t)0;
}

/* nvtxRangePop wrapper */
void nvtxRangePop(void) {
    resolve_real_symbols();
    fprintf(stderr, "[nvtx_wrapper] nvtxRangePop called\n");
    fflush(stderr);
    if (real_nvtxRangePop) {
        real_nvtxRangePop();
    }
}

/* nvtxRangeStartA wrapper */
nvtxRangeId_t nvtxRangeStartA(const char *message) {
    resolve_real_symbols();
    fprintf(stderr, "[nvtx_wrapper] nvtxRangeStartA called: msg=\"%s\"\n", message ? message : "(null)");
    fflush(stderr);
    if (real_nvtxRangeStartA) {
        return real_nvtxRangeStartA(message);
    }
    return (nvtxRangeId_t)0;
}

/* nvtxRangeEnd wrapper */
void nvtxRangeEnd(nvtxRangeId_t id) {
    resolve_real_symbols();
    fprintf(stderr, "[nvtx_wrapper] nvtxRangeEnd called: id=%" PRIu64 "\n", (uint64_t)id);
    fflush(stderr);
    if (real_nvtxRangeEnd) {
        real_nvtxRangeEnd(id);
    }
}

/* nvtxMarkEx wrapper (opaque pointer) */
void nvtxMarkEx(const void *event) {
    resolve_real_symbols();
    fprintf(stderr, "[nvtx_wrapper] nvtxMarkEx called: event_ptr=%p\n", event);
    fflush(stderr);
    if (real_nvtxMarkEx) {
        real_nvtxMarkEx(event);
    }
}
