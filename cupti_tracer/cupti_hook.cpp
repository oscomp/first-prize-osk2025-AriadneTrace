// cupti_tracer/cupti_hook.cpp
#include <dlfcn.h>
#include <unistd.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <sys/mman.h>

#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <string>
#include <sstream>
#include <fstream>
#include <iostream>
#include <vector>

#include <errno.h>

// include CUDA runtime types
#include <cuda_runtime.h>

static pid_t g_pid = 0;
static int g_fd_event = -1;
static int g_fd_perfetto = -1;
static std::string g_event_path;
static std::string g_perfetto_path;
static std::string g_cfg_path;
static std::string g_map_path;
static int g_bucket_count = 65536;

// read /dev/shm/trace_cfg_<pid>.json into memory (simple)
static bool load_cfg_once() {
    if (g_pid == 0) g_pid = getpid();
    if (!g_cfg_path.size()) {
        char buf[128];
        snprintf(buf, sizeof(buf), "/dev/shm/trace_cfg_%d.json", g_pid);
        g_cfg_path = std::string(buf);
    }
    // open perfetto/event paths default if not set
    if (!g_event_path.size()) {
        char eb[128];
        snprintf(eb, sizeof(eb), "/tmp/cupti_events_%d.log", g_pid);
        g_event_path = std::string(eb);
    }
    if (!g_perfetto_path.size()) {
        char pb[128];
        snprintf(pb, sizeof(pb), "/tmp/cupti_perfetto_%d.json", g_pid);
        g_perfetto_path = std::string(pb);
    }
    // open append file descriptors
    if (g_fd_event < 0) {
        g_fd_event = open(g_event_path.c_str(), O_WRONLY | O_APPEND | O_CREAT, 0644);
    }
    if (g_fd_perfetto < 0) {
        g_fd_perfetto = open(g_perfetto_path.c_str(), O_WRONLY | O_APPEND | O_CREAT, 0644);
    }

    // try to get bucket_count from cfg file if exists
    std::ifstream ifs(g_cfg_path);
    if (!ifs.good()) {
        // not fatal; maybe Python hasn't created it yet
        return true;
    }
    std::string content((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
    size_t pos = content.find("\"_bucket_count\"");
    if (pos != std::string::npos) {
        // crude parse: find colon after key
        size_t colon = content.find(":", pos);
        if (colon != std::string::npos) {
            size_t start = content.find_first_of("0123456789", colon);
            if (start != std::string::npos) {
                size_t end = start;
                while (end < content.size() && isdigit((unsigned char)content[end])) end++;
                std::string num = content.substr(start, end - start);
                g_bucket_count = atoi(num.c_str());
            }
        }
    }
    // also allow map file path default
    if (!g_map_path.size()) {
        char mb[128];
        snprintf(mb, sizeof(mb), "/dev/shm/trace_map_%d", g_pid);
        g_map_path = std::string(mb);
    }
    return true;
}

// get kernel tid
static inline pid_t gettid_wrap() {
    return syscall(SYS_gettid);
}

// read trace prefix for tid from shared map: file layout: bucket_count entries of (uint64_t key_tid, uint64_t val_prefix)
static uint64_t lookup_trace_prefix(pid_t tid) {
    if (!g_map_path.size()) return 0;
    int fd = open(g_map_path.c_str(), O_RDONLY);
    if (fd < 0) return 0;
    uint64_t key = 0, val = 0;
    uint64_t bucket = (uint64_t)tid % (uint64_t)g_bucket_count;
    off_t off = bucket * 16;
    // linear probe up to bucket_count
    for (uint64_t i = 0; i < (uint64_t)g_bucket_count; ++i) {
        off = ((bucket + i) % (uint64_t)g_bucket_count) * 16;
        ssize_t r = pread(fd, &key, sizeof(uint64_t), off);
        if (r != sizeof(uint64_t)) continue;
        r = pread(fd, &val, sizeof(uint64_t), off + 8);
        if (r != sizeof(uint64_t)) continue;
        if (key == (uint64_t)tid) {
            close(fd);
            return val;
        }
        if (key == 0) {
            // empty slot -> not found
            close(fd);
            return 0;
        }
    }
    close(fd);
    return 0;
}

static void write_event_json(const std::string &s) {
    if (g_fd_event < 0) {
        load_cfg_once();
    }
    if (g_fd_event >= 0) {
        // append newline
        std::string out = s + "\n";
        ssize_t w = write(g_fd_event, out.c_str(), out.size());
        (void)w;
    }
}

static void write_perfetto_event(const std::string &s) {
    if (g_fd_perfetto < 0) {
        load_cfg_once();
    }
    if (g_fd_perfetto >= 0) {
        std::string out = s + "\n";
        ssize_t w = write(g_fd_perfetto, out.c_str(), out.size());
        (void)w;
    }
}

// time ns
static inline uint64_t now_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

// helper: convert cudaMemcpyKind to string
static inline const char* memcpyKindToStr(cudaMemcpyKind k) {
    switch (k) {
        case cudaMemcpyHostToHost: return "H2H";
        case cudaMemcpyHostToDevice: return "H2D";
        case cudaMemcpyDeviceToHost: return "D2H";
        case cudaMemcpyDeviceToDevice: return "D2D";
        case cudaMemcpyDefault: return "Default";
        default: return "Unknown";
    }
}

// Macro to create wrapper functions more succinctly
#define DEFINE_CUDA_WRAPPER(ret_type, name, proto_args, call_args, make_args_json) \
extern "C" ret_type name proto_args { \
    static ret_type (*real_##name) proto_args = nullptr; \
    if (!real_##name) { \
        real_##name = (ret_type (*) proto_args)dlsym(RTLD_NEXT, #name); \
        if (!real_##name) { /* can't resolve real symbol */ } \
    } \
    uint64_t tstart = now_ns(); \
    pid_t pid = getpid(); pid = pid; /* just ensure used */ \
    pid_t tid = gettid_wrap(); \
    uint64_t prefix = lookup_trace_prefix(tid); \
    /* call real */ \
    ret_type rc = real_##name call_args; \
    uint64_t tend = now_ns(); \
    /* create JSON */ \
    try { \
        std::ostringstream _oss; \
        _oss << "{\"ts_ns\":" << tstart << ",\"dur_ns\":" << (tend - tstart) \
             << ",\"pid\":" << getpid() << ",\"tid\":" << tid << ",\"name\":\"" #name "\""; \
        std::string _jargs = make_args_json; \
        if (!_jargs.empty()) _oss << ",\"args\":" << _jargs; \
        if (prefix) _oss << ",\"trace_prefix\":\"" << std::hex << prefix << std::dec << "\""; \
        _oss << ",\"ret\":" << (long long)rc << "}"; \
        write_event_json(_oss.str()); \
        /* perfetto event (B/E) minimal pair */ \
        std::ostringstream _pf; \
        _pf << "{\"name\":\"" #name "\",\"cat\":\"cupti\",\"ph\":\"B\",\"ts\":" << (tstart/1000) << ",\"pid\":" << getpid() << ",\"tid\":" << tid << ",\"args\":{} }"; \
        write_perfetto_event(_pf.str()); \
        std::ostringstream _pf2; \
        _pf2 << "{\"name\":\"" #name "\",\"cat\":\"cupti\",\"ph\":\"E\",\"ts\":" << (tend/1000) << ",\"pid\":" << getpid() << ",\"tid\":" << tid << ",\"args\":{} }"; \
        write_perfetto_event(_pf2.str()); \
    } catch (...) { } \
    return rc; \
}

//
// Implement wrappers for common functions
//

// cudaMalloc
DEFINE_CUDA_WRAPPER(cudaError_t, cudaMalloc,
    (void **devPtr, size_t size),
    (devPtr, size),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << size << "}"; return __a.str(); }() )
)

// cudaFree
DEFINE_CUDA_WRAPPER(cudaError_t, cudaFree,
    (void *devPtr),
    (devPtr),
    ([&](){ std::ostringstream __a; __a << "{\"ptr\":\"" << devPtr << "\"}"; return __a.str(); }() )
)

// cudaMemcpy (blocking)
DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemcpy,
    (void *dst, const void *src, size_t count, enum cudaMemcpyKind kind),
    (dst, src, count, kind),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << count << ",\"kind\":\"" << memcpyKindToStr(kind) << "\"}"; return __a.str(); }() )
)

// cudaMemcpyAsync
DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemcpyAsync,
    (void *dst, const void *src, size_t count, enum cudaMemcpyKind kind, cudaStream_t stream),
    (dst, src, count, kind, stream),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << count << ",\"kind\":\"" << memcpyKindToStr(kind) << "\",\"stream\":\"" << stream << "\"}"; return __a.str(); }() )
)

// cudaMemset
DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemset,
    (void *devPtr, int value, size_t count),
    (devPtr, value, count),
    ([&](){ std::ostringstream __a; __a << "{\"ptr\":\"" << devPtr << "\",\"value\":" << value << ",\"count\":" << count << "}"; return __a.str(); }() )
)

// cudaStreamSynchronize
DEFINE_CUDA_WRAPPER(cudaError_t, cudaStreamSynchronize,
    (cudaStream_t stream),
    (stream),
    ([&](){ std::ostringstream __a; __a << "{\"stream\":\"" << stream << "\"}"; return __a.str(); }() )
)

#undef DEFINE_CUDA_WRAPPER
