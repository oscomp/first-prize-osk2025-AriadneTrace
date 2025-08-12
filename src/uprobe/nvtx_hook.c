// nvtx_hook_full.c
#define _GNU_SOURCE
#include <Python.h>
#include <nvtx3/nvToolsExt.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdatomic.h>

/* constructor to confirm library load */
__attribute__((constructor))
static void nvtx_hook_on_load(void) {
    fprintf(stderr, "[nvtx_hook] library loaded\n");
    fflush(stderr);
}

static _Atomic uint64_t next_callchain_id = 1;
static inline uint64_t gen_callchain_id(void) {
    return atomic_fetch_add(&next_callchain_id, 1);
}

/* 原始函数指针 */
typedef PyObject *(*pyobj_call_t)(PyObject*, PyObject*, PyObject*);
static pyobj_call_t real_PyObject_Call = NULL;

/* _PyObject_Vectorcall 原型（we will try to resolve via dlsym） */
typedef PyObject *(*pyobj_vectorcall_t)(PyObject*, PyObject *const*, size_t, PyObject*);
static pyobj_vectorcall_t real__PyObject_Vectorcall = NULL;

/* load originals */
static void ensure_orig_functions(void) {
    if (!real_PyObject_Call) {
        real_PyObject_Call = (pyobj_call_t)dlsym(RTLD_NEXT, "PyObject_Call");
        if (real_PyObject_Call) {
            fprintf(stderr, "[nvtx_hook] resolved PyObject_Call\n");
            fflush(stderr);
        }
    }
    if (!real__PyObject_Vectorcall) {
        /* try resolve vectorcall symbol if present */
        real__PyObject_Vectorcall = (pyobj_vectorcall_t)dlsym(RTLD_NEXT, "_PyObject_Vectorcall");
        if (real__PyObject_Vectorcall) {
            fprintf(stderr, "[nvtx_hook] resolved _PyObject_Vectorcall\n");
            fflush(stderr);
        }
    }
}

/* whether we should mark this callable — conservative heuristics */
static int is_target_callable(PyObject *callable) {
    int ok = 0;
    if (!callable) return 0;

    PyGILState_STATE gstate = PyGILState_Ensure();

    PyObject *mod = PyObject_GetAttrString(callable, "__module__");
    if (mod && PyUnicode_Check(mod)) {
        const char *m = PyUnicode_AsUTF8(mod);
        if (m && (strstr(m, "vllm") || strstr(m, "llm_engine") || strstr(m, "vllm_project"))) ok = 1;
    }
    Py_XDECREF(mod);
    if (ok) {
        PyGILState_Release(gstate);
        return 1;
    }
    PyObject *qual = PyObject_GetAttrString(callable, "__qualname__");
    if (qual && PyUnicode_Check(qual)) {
        const char *q = PyUnicode_AsUTF8(qual);
        if (q && (strstr(q, "LLMEngine") || strstr(q, "llm_engine") || strstr(q, "vllm"))) ok = 1;
    }
    Py_XDECREF(qual);
    PyGILState_Release(gstate);
    return ok;
}

/* make ascii message */
static void make_marker_msg(char *buf, size_t bufsz, PyObject *callable, uint64_t id) {
    const char *name = "<callable>";
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject *qual = PyObject_GetAttrString(callable, "__qualname__");
    if (qual && PyUnicode_Check(qual)) {
        const char *q = PyUnicode_AsUTF8(qual);
        if (q) name = q;
    }
    Py_XDECREF(qual);
    PyGILState_Release(gstate);
    snprintf(buf, bufsz, "%s callchain_id=%" PRIu64, name, id);
}

/* emit NVTX mark+range + debug print */
static uint64_t emit_nvtx_mark(PyObject *callable) {
    uint64_t cid = gen_callchain_id();
    nvtxRangeId_t rid = nvtxRangeStartA("py_nvtx_range");

    nvtxEventAttributes_t attr;
    memset(&attr, 0, sizeof(attr));
    attr.version = NVTX_VERSION;
    attr.size = NVTX_EVENT_ATTRIB_STRUCT_SIZE;

    static __thread char msgbuf[256];
    make_marker_msg(msgbuf, sizeof(msgbuf), callable, cid);

    attr.messageType = NVTX_MESSAGE_TYPE_ASCII;
    attr.message.ascii = msgbuf;
    attr.payload.llValue = (uint64_t)cid;
    attr.payloadType = NVTX_PAYLOAD_TYPE_UNSIGNED_INT64;
    nvtxMarkEx(&attr);

    fprintf(stderr, "[nvtx_hook] nvtxMarkEx: %s id=%" PRIu64 "\n", msgbuf, cid);
    fflush(stderr);

    return (uint64_t)rid; /* return range id (cast) to end later */
}

/* wrapper for PyObject_Call */
PyObject *PyObject_Call(PyObject *callable, PyObject *args, PyObject *kw) {
    ensure_orig_functions();
    if (!real_PyObject_Call) {
        /* fallback: resolve again */
        real_PyObject_Call = (pyobj_call_t)dlsym(RTLD_NEXT, "PyObject_Call");
        if (!real_PyObject_Call) {
            fprintf(stderr, "[nvtx_hook] PyObject_Call not found\n"); fflush(stderr);
            return NULL;
        }
    }

    int do_mark = 0;
    if (PyCallable_Check(callable)) {
        do_mark = is_target_callable(callable);
    }

    if (!do_mark) {
        return real_PyObject_Call(callable, args, kw);
    }

    /* emit NVTX */
    uint64_t rid = emit_nvtx_mark(callable);
    PyObject *res = real_PyObject_Call(callable, args, kw);
    /* end range */
    nvtxRangeEnd((nvtxRangeId_t)rid);
    return res;
}

/* Attempt to wrap _PyObject_Vectorcall if present.
   We must avoid macro redefinition: undef the macro name (if macro exists) AFTER including Python.h. */
#ifdef _PyObject_Vectorcall
#undef _PyObject_Vectorcall
#endif

PyObject *_PyObject_Vectorcall(PyObject *callable, PyObject *const *args, size_t nargsf, PyObject *kwnames) {
    /* If the real vectorcall exists in the next object, call it; otherwise fallback to calling PyObject_Call */
    ensure_orig_functions();
    if (!real__PyObject_Vectorcall) {
        /* attempt to resolve */
        real__PyObject_Vectorcall = (pyobj_vectorcall_t)dlsym(RTLD_NEXT, "_PyObject_Vectorcall");
    }

    int do_mark = 0;
    if (PyCallable_Check(callable)) {
        do_mark = is_target_callable(callable);
    }

    if (!do_mark) {
        if (real__PyObject_Vectorcall) {
            return real__PyObject_Vectorcall(callable, args, nargsf, kwnames);
        }
        /* fallback: build tuple and call PyObject_Call */
        Py_ssize_t nargs = (Py_ssize_t)nargsf;
        PyObject *targs = PyTuple_New(nargs);
        for (Py_ssize_t i = 0; i < nargs; ++i) {
            Py_XINCREF(args[i]);
            PyTuple_SET_ITEM(targs, i, (PyObject*)args[i]);
        }
        PyObject *res = PyObject_Call(callable, targs, kwnames);
        Py_XDECREF(targs);
        return res;
    }

    /* do marking */
    uint64_t rid = emit_nvtx_mark(callable);
    PyObject *res = NULL;
    if (real__PyObject_Vectorcall) {
        res = real__PyObject_Vectorcall(callable, args, nargsf, kwnames);
    } else {
        /* fallback to PyObject_Call if we don't have the vectorcall symbol */
        Py_ssize_t nargs = (Py_ssize_t)nargsf;
        PyObject *targs = PyTuple_New(nargs);
        for (Py_ssize_t i = 0; i < nargs; ++i) {
            Py_XINCREF(args[i]);
            PyTuple_SET_ITEM(targs, i, (PyObject*)args[i]);
        }
        res = PyObject_Call(callable, targs, kwnames);
        Py_XDECREF(targs);
    }
    nvtxRangeEnd((nvtxRangeId_t)rid);
    return res;
}
