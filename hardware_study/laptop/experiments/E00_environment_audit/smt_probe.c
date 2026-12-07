// SMT probe: K threads, each pinned to a vCPU, run a fixed amount of integer-multiply work at the same instant.
// The loop has 8 independent multiply chains, so one thread saturates a core's multiplier port: a second thread on the same
// physical core (SMT sibling) should roughly halve each thread's speed, while a thread on another core should not.
//
//   gcc -O2 -pthread -o smt_probe smt_probe.c
//   ./smt_probe ITERS cpu [cpu ...]      prints one line per thread:  <index> <cpu> <seconds>
#define _GNU_SOURCE
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static pthread_barrier_t bar;

typedef struct { int idx, cpu; long iters; double secs; uint64_t sink; } arg_t;

static void *run(void *p) {
    arg_t *a = (arg_t *)p;
    cpu_set_t s;
    CPU_ZERO(&s);
    CPU_SET(a->cpu, &s);
    pthread_setaffinity_np(pthread_self(), sizeof s, &s);
    uint64_t x0 = 1, x1 = 2, x2 = 3, x3 = 4, x4 = 5, x5 = 6, x6 = 7, x7 = 8;
    const uint64_t m = 6364136223846793005ULL;
    pthread_barrier_wait(&bar);
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (long i = 0; i < a->iters; i++) {
        x0 = x0 * m + 1; x1 = x1 * m + 3; x2 = x2 * m + 5; x3 = x3 * m + 7;
        x4 = x4 * m + 9; x5 = x5 * m + 11; x6 = x6 * m + 13; x7 = x7 * m + 15;
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    a->secs = (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) * 1e-9;
    a->sink = x0 ^ x1 ^ x2 ^ x3 ^ x4 ^ x5 ^ x6 ^ x7;  // keep the work alive
    return NULL;
}

int main(int argc, char **argv) {
    if (argc < 3) { fprintf(stderr, "usage: %s ITERS cpu [cpu ...]\n", argv[0]); return 2; }
    long iters = atol(argv[1]);
    int n = argc - 2;
    arg_t *args = calloc(n, sizeof(arg_t));
    pthread_t *th = calloc(n, sizeof(pthread_t));
    pthread_barrier_init(&bar, NULL, n);
    for (int i = 0; i < n; i++) {
        args[i].idx = i; args[i].cpu = atoi(argv[2 + i]); args[i].iters = iters;
        pthread_create(&th[i], NULL, run, &args[i]);
    }
    uint64_t sink = 0;
    for (int i = 0; i < n; i++) { pthread_join(th[i], NULL); sink ^= args[i].sink; }
    for (int i = 0; i < n; i++) printf("%d %d %.6f\n", args[i].idx, args[i].cpu, args[i].secs);
    if (sink == 42) fprintf(stderr, "x\n");
    return 0;
}
