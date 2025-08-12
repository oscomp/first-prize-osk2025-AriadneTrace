#define _GNU_SOURCE
#include <dlfcn.h>
#include <nvtx3/nvToolsExt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <stdatomic.h>

// 线程局部存储，用于传递调用链ID
static __thread uint64_t callchain_id = 0;

// 定义要拦截的函数类型
typedef void (*LLMEngine_add_request_t)(void* self, const char* request_id, ...);
typedef void (*LLMEngine_step_t)(void* self);
typedef void (*Sequence_append_token_id_t)(void* self, int token_id, ...);

// 原始函数指针
static LLMEngine_add_request_t real_LLMEngine_add_request = NULL;
static LLMEngine_step_t real_LLMEngine_step = NULL;
static Sequence_append_token_id_t real_Sequence_append_token_id = NULL;

// 生成唯一调用链ID
static uint64_t generate_callchain_id() {
    static _Atomic uint64_t next_id = 1;
    return atomic_fetch_add(&next_id, 1);
}

// 包装函数：LLMEngine.add_request
void wrapped_LLMEngine_add_request(void* self, const char* request_id, ...) {
    // 保存当前调用链ID
    uint64_t parent_id = callchain_id;
    
    // 创建新调用链
    callchain_id = generate_callchain_id();
    
    // 创建NVTX范围
    nvtxRangeId_t range = nvtxRangeStartA("LLMEngine.add_request");
    nvtxEventAttributes_t attrs = {
        .version = NVTX_VERSION,
        .size = NVTX_EVENT_ATTRIB_STRUCT_SIZE,
        .messageType = NVTX_MESSAGE_TYPE_ASCII,
        .message.ascii = request_id,
        .payload.llValue = callchain_id,
        .payloadType = NVTX_PAYLOAD_TYPE_UNSIGNED_INT64
    };
    nvtxMarkEx(&attrs);
    
    // 调用原始函数
    real_LLMEngine_add_request(self, request_id);
    
    // 结束NVTX范围
    nvtxRangeEnd(range);
    
    // 恢复父调用链ID
    callchain_id = parent_id;
}

// 包装函数：LLMEngine.step
void wrapped_LLMEngine_step(void* self) {
    nvtxRangeId_t range = nvtxRangeStartA("LLMEngine.step");
    
    // 添加调用链ID到NVTX标记
    if (callchain_id != 0) {
        nvtxEventAttributes_t attrs = {
            .version = NVTX_VERSION,
            .size = NVTX_EVENT_ATTRIB_STRUCT_SIZE,
            .payload.llValue = callchain_id,
            .payloadType = NVTX_PAYLOAD_TYPE_UNSIGNED_INT64
        };
        nvtxMarkEx(&attrs);
    }
    
    // 调用原始函数
    real_LLMEngine_step(self);
    
    nvtxRangeEnd(range);
}

// 包装函数：Sequence.append_token_id
void wrapped_Sequence_append_token_id(void* self, int token_id, ...) {
    nvtxRangeId_t range = nvtxRangeStartA("Sequence.append_token_id");
    
    // 添加调用链ID到NVTX标记
    if (callchain_id != 0) {
        nvtxEventAttributes_t attrs = {
            .version = NVTX_VERSION,
            .size = NVTX_EVENT_ATTRIB_STRUCT_SIZE,
            .payload.llValue = callchain_id,
            .payloadType = NVTX_PAYLOAD_TYPE_UNSIGNED_INT64
        };
        nvtxMarkEx(&attrs);
    }
    
    // 调用原始函数
    real_Sequence_append_token_id(self, token_id);
    
    nvtxRangeEnd(range);
}

// 初始化函数 - 在库加载时运行
__attribute__((constructor)) void init() {
    // 解析原始函数地址
    real_LLMEngine_add_request = (LLMEngine_add_request_t)dlsym(RTLD_NEXT, "LLMEngine_add_request");
    real_LLMEngine_step = (LLMEngine_step_t)dlsym(RTLD_NEXT, "LLMEngine_step");
    real_Sequence_append_token_id = (Sequence_append_token_id_t)dlsym(RTLD_NEXT, "Sequence_append_token_id");
    
    if (!real_LLMEngine_add_request || !real_LLMEngine_step || !real_Sequence_append_token_id) {
        fprintf(stderr, "Error resolving symbols: %s\n", dlerror());
        return;
    }
    
    printf("NVTX Injector: Successfully hooked vLLM functions\n");
}