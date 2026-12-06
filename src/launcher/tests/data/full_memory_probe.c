// Private regression fixture. Build with the x86 MSVC compiler; never ship it.
// Arguments: existing output directory. Parent owns/reaps this process and releases stdin.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

#ifndef _M_IX86
#error This fixture must be compiled for x86 to exercise the WOW64 capture path.
#endif

static const char *out_dir;
static unsigned char *heap_bytes;
static volatile unsigned char *stack_bytes;

static int capture(EXCEPTION_POINTERS *ep) {
    char path[32768];
    FILE *f;
    snprintf(path, sizeof(path), "%s/probe.marker.ctx32", out_dir);
    f = fopen(path, "wb");
    if (!f) ExitProcess(4);
    if (fwrite(ep->ExceptionRecord, sizeof(*ep->ExceptionRecord), 1, f) != 1 ||
        fwrite(ep->ContextRecord, sizeof(*ep->ContextRecord), 1, f) != 1 ||
        fclose(f) != 0) ExitProcess(5);
    snprintf(path, sizeof(path), "%s/probe.marker", out_dir);
    f = fopen(path, "wb");
    if (!f) ExitProcess(6);
    fprintf(f, "mh_crash=1\ncode=0x%08lx\nflags=0\npid=%lu\ntid=%lu\n"
               "address=0x%08lx\npointers=0x%08lx\nctx=1\n",
            ep->ExceptionRecord->ExceptionCode, GetCurrentProcessId(), GetCurrentThreadId(),
            (unsigned long)(uintptr_t)ep->ExceptionRecord->ExceptionAddress,
            (unsigned long)(uintptr_t)ep);
    if (fclose(f) != 0) ExitProcess(7);
    printf("%lu %lu %lu %lu %lu\n", GetCurrentProcessId(), GetCurrentThreadId(),
           (unsigned long)(uintptr_t)heap_bytes, (unsigned long)(uintptr_t)stack_bytes,
           ep->ContextRecord->Eip);
    fflush(stdout);
    // Keep fault context and both allocations alive until both captures are complete.
    if (getchar() != 'x') ExitProcess(8);
    return EXCEPTION_EXECUTE_HANDLER;
}

int main(int argc, char **argv) {
    volatile unsigned char stack[4096];
    size_t i;
    if (argc != 2) return 2;
    out_dir = argv[1];
    heap_bytes = (unsigned char *)malloc(256 * 1024);
    if (!heap_bytes) return 3;
    stack_bytes = stack;
    for (i = 0; i < 256 * 1024; ++i) heap_bytes[i] = (unsigned char)((i * 37 + 11) % 251);
    for (i = 0; i < sizeof(stack); ++i) stack[i] = (unsigned char)((i * 19 + 7) % 253);
    __try {
        *(volatile unsigned char *)(uintptr_t)0 = 1;
    } __except (capture(GetExceptionInformation())) {
        // Recovery exists solely to allow a clean parent-controlled rundown without WER.
    }
    free(heap_bytes);
    return 0;
}
