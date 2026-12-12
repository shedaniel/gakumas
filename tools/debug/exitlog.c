/* LD_PRELOAD shim that records how every Wine/game process ends. Usage: docs/display.md, Game killed by RLIMIT_RTTIME. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <execinfo.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/syscall.h>
#include <sys/prctl.h>
#include <sys/wait.h>

static void note_bt(const char *what, long a, long b, long c, int bt)
{
    char comm[64] = "?", m[320];
    int fd = open("/proc/self/comm", O_RDONLY);
    if (fd >= 0) { int n = read(fd, comm, sizeof comm - 1); if (n > 0) comm[n - 1] = 0; close(fd); }
    struct timespec ts; clock_gettime(CLOCK_REALTIME, &ts);
    struct tm tm; localtime_r(&ts.tv_sec, &tm);
    int n = snprintf(m, sizeof m, "%02d:%02d:%02d.%03ld pid=%d tid=%ld ppid=%d comm=%s %s(%ld,%ld,%ld)\n",
                     tm.tm_hour, tm.tm_min, tm.tm_sec, ts.tv_nsec / 1000000, getpid(), (long)syscall(SYS_gettid),
                     getppid(), comm, what, a, b, c);
    const char *path = getenv("GK_EXITLOG");
    fd = open(path ? path : "/tmp/gk-exitlog.txt", O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd >= 0) {
        write(fd, m, n);
        if (bt) { void *f[24]; int k = backtrace(f, 24); backtrace_symbols_fd(f, k, fd); }
        close(fd);
    }
}

static int interesting(int sig) { return sig == SIGKILL || sig == SIGQUIT || sig == SIGTERM || sig == SIGABRT; }

static int reaper;
static int is_comm(const char *want)
{
    char comm[64] = ""; int fd = open("/proc/self/comm", O_RDONLY);
    if (fd < 0) return 0;
    int n = read(fd, comm, sizeof comm - 1); close(fd);
    if (n > 0) comm[n - 1] = 0;
    return strcmp(comm, want) == 0;
}
__attribute__((constructor)) static void init_reaper(void)
{
    if (getenv("GK_REAPER") && is_comm("python3")) { prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0); reaper = 1; }
}
static void reap_all(void)
{
    char m[512];
    for (;;) {
        siginfo_t si; memset(&si, 0, sizeof si);
        if (waitid(P_ALL, 0, &si, WEXITED | WNOWAIT) < 0) break;
        char path[64], comm[64] = "?"; snprintf(path, sizeof path, "/proc/%d/comm", si.si_pid);
        int fd = open(path, O_RDONLY); if (fd >= 0) { int n = read(fd, comm, sizeof comm - 1); if (n > 0) comm[n - 1] = 0; close(fd); }
        snprintf(m, sizeof m, "%s si_code=%d(%s) status=%d", comm, si.si_code,
                 si.si_code == CLD_EXITED ? "exited" : si.si_code == CLD_KILLED ? "KILLED" : si.si_code == CLD_DUMPED ? "DUMPED" : "?", si.si_status);
        note_bt(m, si.si_pid, si.si_status, si.si_code, 0);
        siginfo_t s2; waitid(P_PID, si.si_pid, &s2, WEXITED);
    }
}

void exit(int code)
{
    static void (*real)(int) __attribute__((noreturn));
    if (!real) real = dlsym(RTLD_NEXT, "exit");
    note_bt("exit", code, 0, 0, 0);
    if (reaper) { reaper = 0; note_bt("reaper-wait", 0, 0, 0, 0); reap_all(); note_bt("reaper-done", 0, 0, 0, 0); }
    real(code);
}

void _exit(int code)
{
    static void (*real)(int) __attribute__((noreturn));
    if (!real) real = dlsym(RTLD_NEXT, "_exit");
    note_bt("_exit", code, 0, 0, 0);
    real(code);
}

int kill(pid_t pid, int sig)
{
    static int (*real)(pid_t, int);
    if (!real) real = dlsym(RTLD_NEXT, "kill");
    if (interesting(sig)) note_bt("kill", pid, sig, 0, 1);
    return real(pid, sig);
}

long syscall(long n, ...)
{
    static long (*real)(long, ...);
    if (!real) real = dlsym(RTLD_NEXT, "syscall");
    va_list ap; va_start(ap, n);
    long a = va_arg(ap, long), b = va_arg(ap, long), c = va_arg(ap, long);
    long d = va_arg(ap, long), e = va_arg(ap, long), f = va_arg(ap, long);
    va_end(ap);
    if ((n == SYS_tgkill && interesting((int)c)) || (n == SYS_tkill && interesting((int)b)) ||
        (n == SYS_kill && interesting((int)b)))
        note_bt(n == SYS_tgkill ? "tgkill" : n == SYS_tkill ? "tkill" : "sys_kill", a, b, c, 1);
    return real(n, a, b, c, d, e, f);
}
