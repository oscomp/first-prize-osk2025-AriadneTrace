// cupti_tracer/cupti_hook.cpp
// LD_PRELOAD wrapper for selected CUDA runtime APIs.
// Reads /dev/shm/trace_cfg_<pid>.json for log file paths and
// looks up /dev/shm/trace_map_<pid> for tid->trace_prefix mapping.
//
// Build: g++ -std=c++17 -fPIC -shared -o cupti_hook.so cupti_hook.cpp -ldl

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
#include <cerrno>

#include <cuda_runtime_api.h> // uses enum cudaMemcpyKind etc.

static pid_t g_pid = 0;
static int g_fd_event = -1;
static int g_fd_perfetto = -1;
static std::string g_event_path;
static std::string g_perfetto_path;
static std::string g_cfg_path;
static std::string g_map_path;
static int g_bucket_count = 65536;

// helper: replace {outdir} in path with environment or default
static std::string replace_outdir(const std::string &path) {
    const char *env_out = getenv("TRACE_OUTPUT_DIR");
    std::string outdir = env_out ? std::string(env_out) : "/tmp";
    std::string res = path;
    size_t pos = res.find("{outdir}");
    if (pos != std::string::npos) {
        res.replace(pos, 8, outdir);
    }
    return res;
}

// read /dev/shm/trace_cfg_<pid>.json into memory (once)
static bool load_cfg_once() {
    if (g_pid == 0) g_pid = getpid();
    if (!g_cfg_path.size()) {
        char buf[128];
        snprintf(buf, sizeof(buf), "/dev/shm/trace_cfg_%d.json", g_pid);
        g_cfg_path = std::string(buf);
    }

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

    std::ifstream ifs(g_cfg_path);
    if (ifs.good()) {
        std::string content((std::istreambuf_iterator<char>(ifs)), std::istreambuf_iterator<char>());
        auto find_and_extract = [&](const std::string &key) -> std::string {
            size_t pos = content.find("\"" + key + "\"");
            if (pos == std::string::npos) return "";
            size_t colon = content.find(":", pos);
            size_t quote1 = content.find("\"", colon);
            size_t quote2 = content.find("\"", quote1 + 1);
            if (quote1 == std::string::npos || quote2 == std::string::npos) return "";
            return content.substr(quote1 + 1, quote2 - quote1 - 1);
        };

        std::string ev_path = find_and_extract("events_log");
        std::string pf_path = find_and_extract("perfetto_log");
        if (!ev_path.empty()) g_event_path = replace_outdir(ev_path);
        if (!pf_path.empty()) g_perfetto_path = replace_outdir(pf_path);

        size_t pos = content.find("\"_bucket_count\"");
        if (pos != std::string::npos) {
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
    }

    if (!g_map_path.size()) {
        char mb[128];
        snprintf(mb, sizeof(mb), "/dev/shm/trace_map_%d", g_pid);
        g_map_path = std::string(mb);
    }

    if (g_fd_event < 0) {
        g_fd_event = open(g_event_path.c_str(), O_WRONLY | O_APPEND | O_CREAT, 0644);
        if (g_fd_event < 0) perror("open event log");
    }
    if (g_fd_perfetto < 0) {
        g_fd_perfetto = open(g_perfetto_path.c_str(), O_WRONLY | O_APPEND | O_CREAT, 0644);
        if (g_fd_perfetto < 0) perror("open perfetto log");
    }

    return true;
}

// get kernel tid
static inline pid_t gettid_wrap() { return syscall(SYS_gettid); }

// read trace prefix from /dev/shm/trace_map_<pid>
// table uses entries of 16 bytes: key (u64 tid), val (u64 prefix)
// simple linear-probing
static uint64_t lookup_trace_prefix(pid_t tid) {
    if (!g_map_path.size()) return 0;
    int fd = open(g_map_path.c_str(), O_RDONLY);
    if (fd < 0) return 0;
    uint64_t key = 0, val = 0;
    uint64_t bucket = (uint64_t)tid % (uint64_t)g_bucket_count;
    for (uint64_t i = 0; i < (uint64_t)g_bucket_count; ++i) {
        off_t off = ((bucket + i) % (uint64_t)g_bucket_count) * 16;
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

// write event JSON
static void write_event_json(const std::string &s) {
    if (g_fd_event < 0) load_cfg_once();
    if (g_fd_event >= 0) {
        std::string out = s + "\n";
        ssize_t w = write(g_fd_event, out.c_str(), out.size());
        (void)w;
    }
}

// write perfetto
static void write_perfetto_event(const std::string &s) {
    if (g_fd_perfetto < 0) load_cfg_once();
    if (g_fd_perfetto >= 0) {
        std::string out = s + "\n";
        ssize_t w = write(g_fd_perfetto, out.c_str(), out.size());
        (void)w;
    }
}

// now_ns
static inline uint64_t now_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

// memcpyKind helper
static inline const char* memcpyKindToStr(enum cudaMemcpyKind k) {
    switch (k) {
        case cudaMemcpyHostToHost: return "H2H";
        case cudaMemcpyHostToDevice: return "H2D";
        case cudaMemcpyDeviceToHost: return "D2H";
        case cudaMemcpyDeviceToDevice: return "D2D";
        case cudaMemcpyDefault: return "Default";
        default: return "Unknown";
    }
}

// wrapper macro
#define DEFINE_CUDA_WRAPPER(ret_type, name, proto_args, call_args, make_args_json) \
extern "C" ret_type name proto_args { \
    static ret_type (*real_##name) proto_args = nullptr; \
    if (!real_##name) { \
        real_##name = (ret_type (*) proto_args)dlsym(RTLD_NEXT, #name); \
        if (!real_##name) { /* not found, try to fallback silently */ } \
    } \
    uint64_t tstart = now_ns(); \
    pid_t tid = gettid_wrap(); \
    uint64_t prefix = lookup_trace_prefix(tid); \
    ret_type rc = real_##name call_args; \
    uint64_t tend = now_ns(); \
    try { \
        std::ostringstream _oss; \
        _oss << "{\"ts_ns\":" << tstart << ",\"dur_ns\":" << (tend - tstart) \
             << ",\"pid\":" << getpid() << ",\"tid\":" << tid \
             << ",\"name\":\"" #name "\""; \
        std::string _jargs = make_args_json; \
        if (!_jargs.empty()) _oss << ",\"args\":" << _jargs; \
        if (prefix) { \
            std::ostringstream _hex; _hex << std::hex << prefix; \
            _oss << ",\"trace_id\":\"" << _hex.str() << std::dec << "\""; \
        } \
        _oss << ",\"ret\":" << (long long)rc << "}"; \
        write_event_json(_oss.str()); \
        std::ostringstream _pf; \
        _pf << "{\"name\":\"" #name "\",\"cat\":\"cupti\",\"ph\":\"B\",\"ts\":" << (tstart/1000) \
            << ",\"pid\":" << getpid() << ",\"tid\":" << tid; \
        if (prefix) { std::ostringstream _hex2; _hex2 << std::hex << prefix; _pf << ",\"trace_id\":\"" << _hex2.str() << std::dec << "\""; } \
        _pf << ",\"args\":{} }"; \
        write_perfetto_event(_pf.str()); \
        std::ostringstream _pf2; \
        _pf2 << "{\"name\":\"" #name "\",\"cat\":\"cupti\",\"ph\":\"E\",\"ts\":" << (tend/1000) \
             << ",\"pid\":" << getpid() << ",\"tid\":" << tid; \
        if (prefix) { std::ostringstream _hex3; _hex3 << std::hex << prefix; _pf2 << ",\"trace_id\":\"" << _hex3.str() << std::dec << "\""; } \
        _pf2 << ",\"args\":{} }"; \
        write_perfetto_event(_pf2.str()); \
    } catch (...) { } \
    return rc; \
}

// wrappers
DEFINE_CUDA_WRAPPER(cudaError_t, cudaMalloc,
    (void **devPtr, size_t size),
    (devPtr, size),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << size << "}"; return __a.str(); }() )
)

DEFINE_CUDA_WRAPPER(cudaError_t, cudaFree,
    (void *devPtr),
    (devPtr),
    ([&](){ std::ostringstream __a; __a << "{\"ptr\":\"" << devPtr << "\"}"; return __a.str(); }() )
)

DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemcpy,
    (void *dst, const void *src, size_t count, enum cudaMemcpyKind kind),
    (dst, src, count, kind),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << count << ",\"kind\":\"" << memcpyKindToStr(kind) << "\"}"; return __a.str(); }() )
)

DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemcpyAsync,
    (void *dst, const void *src, size_t count, enum cudaMemcpyKind kind, cudaStream_t stream),
    (dst, src, count, kind, stream),
    ([&](){ std::ostringstream __a; __a << "{\"size\":" << count << ",\"kind\":\"" << memcpyKindToStr(kind) \
             << "\",\"stream\":\"" << stream << "\"}"; return __a.str(); }() )
)

DEFINE_CUDA_WRAPPER(cudaError_t, cudaMemset,
    (void *devPtr, int value, size_t count),
    (devPtr, value, count),
    ([&](){ std::ostringstream __a; __a << "{\"ptr\":\"" << devPtr << "\",\"value\":" << value << ",\"count\":" << count << "}"; return __a.str(); }() )
)

DEFINE_CUDA_WRAPPER(cudaError_t, cudaStreamSynchronize,
    (cudaStream_t stream),
    (stream),
    ([&](){ std::ostringstream __a; __a << "{\"stream\":\"" << stream << "\"}"; return __a.str(); }() )
)

#undef DEFINE_CUDA_WRAPPER
