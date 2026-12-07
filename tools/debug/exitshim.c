#define _GNU_SOURCE
#include <dlfcn.h>
#include <execinfo.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>
#include <sys/prctl.h>

__attribute__((constructor)) static void allow_ptrace(void)
{
    prctl(PR_SET_PTRACER, (unsigned long)-1, 0, 0, 0);
}

static void report(const char *what, int code)
{
    void *frames[64];
    int n = backtrace(frames, 64);
    char head[128];
    int len = snprintf(head, sizeof head, "\n[exitshim] pid=%d %s(%d)\n", (int)getpid(), what, code);
    write(2, head, len);
    backtrace_symbols_fd(frames, n, 2);
    write(2, "[exitshim] end\n", 15);
}

int xcb_connection_has_error(void *c)
{
    static int (*real)(void *);
    static int reported;
    if (!real) real = dlsym(RTLD_NEXT, "xcb_connection_has_error");
    int err = real(c);
    if (err && reported < 3) {
        char msg[96];
        int len = snprintf(msg, sizeof msg, "\n[exitshim] pid=%d xcb_connection_has_error=%d conn=%p\n", (int)getpid(), err, c);
        write(2, msg, len);
        reported++;
    }
    return err;
}

void exit(int code)
{
    static void (*real)(int) __attribute__((noreturn));
    if (!real) real = dlsym(RTLD_NEXT, "exit");
    if (code != 0) report("exit", code);
    real(code);
    __builtin_unreachable();
}

void _exit(int code)
{
    static void (*real)(int) __attribute__((noreturn));
    if (!real) real = dlsym(RTLD_NEXT, "_exit");
    if (code != 0 && code != 1073) report("_exit", code);
    real(code);
    __builtin_unreachable();
}

#include <sys/syscall.h>
static void logf2(const char *fmt, void *a, void *b)
{
    char m[160];
    int n = snprintf(m, sizeof m, fmt, (long)syscall(SYS_gettid), a, b);
    write(2, m, n);
}

void *XOpenDisplay(const char *name)
{
    static void *(*real)(const char *);
    if (!real) real = dlsym(RTLD_NEXT, "XOpenDisplay");
    void *d = real(name);
    logf2("[exitshim] tid=%ld XOpenDisplay -> %p (%p)\n", d, d);
    return d;
}

int XCloseDisplay(void *d)
{
    static int (*real)(void *);
    if (!real) real = dlsym(RTLD_NEXT, "XCloseDisplay");
    logf2("[exitshim] tid=%ld XCloseDisplay(%p) %p\n", d, d);
    void *frames[12];
    int n = backtrace(frames, 12);
    backtrace_symbols_fd(frames, n, 2);
    return real(d);
}

int _XIOError(void *d)
{
    static int (*real)(void *);
    if (!real) real = dlsym(RTLD_NEXT, "_XIOError");
    logf2("[exitshim] tid=%ld _XIOError(%p) %p\n", d, d);
    {
        void *(*getc)(void *) = dlsym(RTLD_DEFAULT, "XGetXCBConnection");
        int (*err)(void *) = dlsym(RTLD_DEFAULT, "xcb_connection_has_error");
        if (!getc) { void *h = dlopen("libX11-xcb.so.1", RTLD_NOW); if (h) getc = dlsym(h, "XGetXCBConnection"); }
        if (getc && err) { void *c = getc(d); logf2("[exitshim] tid=%ld xcb_conn=%p has_error=%p\n", c, (void *)(long)err(c)); }
        else logf2("[exitshim] tid=%ld no getc/err %p %p\n", (void *)getc, (void *)err);
    }
    return real(d);
}
