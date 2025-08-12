#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdint.h>
#include <inttypes.h>

/* minimal typedefs for CUDA Driver API */
typedef int CUresult;
typedef void *CUstream;
typedef void *CUfunction;
typedef void *CUdeviceptr;

/* nvtx typedefs */
typedef uint64_t nvtxRangeId_t;
typedef nvtxRangeId_t (*nvtxRangePushA_t)(const char*);
typedef void (*nvtxRangePop_t)(void);

/* CUDA driver prototypes (approx) */
typedef CUresult (*fn_cuLaunchKernel_t)(
    CUfunction f,
    unsigned int gridDimX, unsigned int gridDimY, unsigned int gridDimZ,
    unsigned int blockDimX, unsigned int blockDimY, unsigned int blockDimZ,
    unsigned int sharedMemBytes,
    CUstream hStream,
    void **kernelParams,
    void **extra
);

typedef CUresult (*fn_cuMemcpyHtoDAsync_t)(CUdeviceptr dstDevice, const void *srcHost, size_t byteCount, CUstream hStream);
typedef CUresult (*fn_cuMemcpyDtoHAsync_t)(void *dstHost, CUdeviceptr srcDevice, size_t byteCount, CUstream hStream);

/* real function pointers (resolved at runtime) */
static fn_cuLaunchKernel_t real_cuLaunchKernel = NULL;
static fn_cuMemcpyHtoDAsync_t real_cuMemcpyHtoDAsync = NULL;
static fn_cuMemcpyDtoHAsync_t real_cuMemcpyDtoHAsync = NULL;

static nvtxRangePushA_t real_nvtxRangePushA = NULL;
static nvtxRangePop_t real_nvtxRangePop = NULL;

static void resolve_nvtx() {
    if (!real_nvtxRangePushA) {
        real_nvtxRangePushA = (nvtxRangePushA_t)dlsym(RTLD_NEXT, "nvtxRangePushA");
    }
    if (!real_nvtxRangePop) {
        real_nvtxRangePop = (nvtxRangePop_t)dlsym(RTLD_NEXT, "nvtxRangePop");
    }
}

/* resolve CUDA functions lazily */
static void resolve_cuda() {
    if (!real_cuLaunchKernel) {
        real_cuLaunchKernel = (fn_cuLaunchKernel_t)dlsym(RTLD_NEXT, "cuLaunchKernel");
    }
    if (!real_cuMemcpyHtoDAsync) {
        real_cuMemcpyHtoDAsync = (fn_cuMemcpyHtoDAsync_t)dlsym(RTLD_NEXT, "cuMemcpyHtoDAsync");
    }
    if (!real_cuMemcpyDtoHAsync) {
        real_cuMemcpyDtoHAsync = (fn_cuMemcpyDtoHAsync_t)dlsym(RTLD_NEXT, "cuMemcpyDtoHAsync");
    }
}

/* constructor to show library loaded */
__attribute__((constructor))
static void ctor(void) {
    fprintf(stderr, "[cuda_inject_nvtx] loaded\n");
    fflush(stderr);
}

/* wrapper for cuLaunchKernel */
CUresult cuLaunchKernel(
    CUfunction f,
    unsigned int gridDimX, unsigned int gridDimY, unsigned int gridDimZ,
    unsigned int blockDimX, unsigned int blockDimY, unsigned int blockDimZ,
    unsigned int sharedMemBytes,
    CUstream hStream,
    void **kernelParams,
    void **extra
) {
    resolve_cuda();
    resolve_nvtx();

    if (real_nvtxRangePushA) {
        real_nvtxRangePushA("cuLaunchKernel");
    }

    CUresult res = CUresult(999); /* default unknown */
    if (real_cuLaunchKernel) {
        res = real_cuLaunchKernel(f, gridDimX, gridDimY, gridDimZ,
                                 blockDimX, blockDimY, blockDimZ,
                                 sharedMemBytes, hStream, kernelParams, extra);
    }

    if (real_nvtxRangePop) {
        real_nvtxRangePop();
    }
    return res;
}

/* wrappers for memcpy asyncs */
CUresult cuMemcpyHtoDAsync(CUdeviceptr dstDevice, const void *srcHost, size_t byteCount, CUstream hStream) {
    resolve_cuda();
    resolve_nvtx();
    if (real_nvtxRangePushA) real_nvtxRangePushA("cuMemcpyHtoDAsync");
    CUresult res = real_cuMemcpyHtoDAsync ? real_cuMemcpyHtoDAsync(dstDevice, srcHost, byteCount, hStream) : CUresult(999);
    if (real_nvtxRangePop) real_nvtxRangePop();
    return res;
}

CUresult cuMemcpyDtoHAsync(void *dstHost, CUdeviceptr srcDevice, size_t byteCount, CUstream hStream) {
    resolve_cuda();
    resolve_nvtx();
    if (real_nvtxRangePushA) real_nvtxRangePushA("cuMemcpyDtoHAsync");
    CUresult res = real_cuMemcpyDtoHAsync ? real_cuMemcpyDtoHAsync(dstHost, srcDevice, byteCount, hStream) : CUresult(999);
    if (real_nvtxRangePop) real_nvtxRangePop();
    return res;
}
