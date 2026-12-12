/* ./rttime-kill RTTIME_US {none|thread|process}: shows RLIMIT_RTTIME=0 plus a thread CPU timer is a SIGKILL. */
#define _GNU_SOURCE
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/resource.h>
static void h(int s) { (void)s; }
int main(int argc, char **argv)
{
    long rt = atol(argv[1]); int clk = argv[2][0] == 't' ? CLOCK_THREAD_CPUTIME_ID : argv[2][0] == 'p' ? CLOCK_PROCESS_CPUTIME_ID : -1;
    if (rt >= 0) { struct rlimit rl = { rt, rt }; setrlimit(RLIMIT_RTTIME, &rl); }
    if (clk >= 0) {
        signal(SIGALRM, h);
        timer_t t; struct sigevent ev; memset(&ev, 0, sizeof ev); ev.sigev_notify = SIGEV_SIGNAL; ev.sigev_signo = SIGALRM;
        timer_create(clk, &ev, &t);
        struct itimerspec its = { { 0, 50000000 }, { 0, 50000000 } }; timer_settime(t, 0, &its, NULL);
    }
    time_t end = time(NULL) + 2; while (time(NULL) < end) ;
    puts("survived"); return 0;
}
