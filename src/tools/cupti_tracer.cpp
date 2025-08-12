#include <cupti.h>
#include <fstream>
#include <map>
#include <nlohmann/json.hpp>

using json = nlohmann::json;

std::ofstream trace_file;
std::map<uint32_t, std::string> correlation_map;
std::map<uint64_t, uint64_t> callchain_map; // correlation_id -> callchain_id

void CUPTIAPI bufferRequested(uint8_t **buffer, size_t *size, size_t *maxNumRecords) {
    *size = 64 * 1024; // 64KB buffer
    *buffer = new uint8_t[*size];
    *maxNumRecords = 0;
}

void CUPTIAPI bufferCompleted(CUcontext ctx, uint32_t streamId, uint8_t *buffer, size_t size, size_t validSize) {
    CUpti_Activity *record = NULL;
    CUptiResult status;
    
    while ((status = cuptiActivityGetNextRecord(buffer, validSize, &record)) == CUPTI_SUCCESS) {
        json event;
        
        switch (record->kind) {
            case CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL: {
                auto *kernel = reinterpret_cast<CUpti_ActivityKernel4 *>(record);
                event = {
                    {"type", "kernel"},
                    {"name", kernel->name},
                    {"start", kernel->start},
                    {"end", kernel->end},
                    {"correlation", kernel->correlationId},
                    {"callchain", callchain_map[kernel->correlationId]}
                };
                break;
            }
            case CUPTI_ACTIVITY_KIND_MEMCPY: {
                auto *memcpy = reinterpret_cast<CUpti_ActivityMemcpy *>(record);
                event = {
                    {"type", "memcpy"},
                    {"kind", memcpy->copyKind},
                    {"size", memcpy->bytes},
                    {"start", memcpy->start},
                    {"end", memcpy->end},
                    {"correlation", memcpy->correlationId},
                    {"callchain", callchain_map[memcpy->correlationId]}
                };
                break;
            }
            case CUPTI_ACTIVITY_KIND_NVTX: {
                auto *nvtx = reinterpret_cast<CUpti_ActivityNvtx *>(record);
                event = {
                    {"type", "nvtx"},
                    {"domain", nvtx->domainId},
                    {"message", nvtx->message},
                    {"start", nvtx->start},
                    {"end", nvtx->end},
                    {"correlation", nvtx->correlationId},
                    {"callchain", nvtx->payload.ullValue} // 直接存储调用链ID
                };
                // 存储关联关系
                if (nvtx->payload.ullValue != 0) {
                    callchain_map[nvtx->correlationId] = nvtx->payload.ullValue;
                }
                break;
            }
            case CUPTI_ACTIVITY_KIND_RUNTIME: {
                auto *runtime = reinterpret_cast<CUpti_ActivityAPI *>(record);
                correlation_map[runtime->correlationId] = runtime->functionName;
                break;
            }
        }
        
        if (!event.empty()) {
            trace_file << event.dump() << std::endl;
        }
    }
    
    delete[] buffer;
}

extern "C" void init_tracer() {
    trace_file.open("gpu_trace.json");
    cuptiActivityRegisterCallbacks(bufferRequested, bufferCompleted);
    cuptiActivityEnable(CUPTI_ACTIVITY_KIND_RUNTIME);
    cuptiActivityEnable(CUPTI_ACTIVITY_KIND_CONCURRENT_KERNEL);
    cuptiActivityEnable(CUPTI_ACTIVITY_KIND_MEMCPY);
    cuptiActivityEnable(CUPTI_ACTIVITY_KIND_NVTX);
}

extern "C" void flush_tracer() {
    cuptiActivityFlushAll(1);
    trace_file.close();
}