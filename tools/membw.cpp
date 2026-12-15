// Sustained memory bandwidth for the roofline: read-only sum, copy, and a 1-read/1-write sweep
// (the traffic shape of one out-of-place stencil step). Usage: membw [MiB per array = 1024]
// Run with OMP_NUM_THREADS=t and the same binding as the solver.
#include <omp.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <vector>

int main(int argc, char** argv) {
    const size_t n = (argc > 1 ? size_t(std::atol(argv[1])) : 1024) * (1 << 20) / sizeof(float);
    float* a = static_cast<float*>(std::aligned_alloc(2 << 20, n * 4));
    float* b = static_cast<float*>(std::aligned_alloc(2 << 20, n * 4));
#pragma omp parallel for schedule(static)
    for (size_t i = 0; i < n; ++i) { a[i] = 1.0f; b[i] = 2.0f; }
    auto bench = [&](const char* name, double bytes, auto&& fn) {
        double best = 1e30, sink = 0;
        for (int r = 0; r < 6; ++r) {
            const auto t0 = std::chrono::steady_clock::now();
            sink += fn();
            best = std::min(best, std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
        }
        std::printf("%-10s threads=%-3d %8.1f GB/s%s\n", name, omp_get_max_threads(), bytes / best / 1e9, sink < 0 ? "!" : "");
    };
    bench("read", n * 4.0, [&] {
        double total = 0;
#pragma omp parallel reduction(+ : total)
        {
            const size_t T = omp_get_num_threads(), t = omp_get_thread_num();
            const size_t lo = n / T * t, hi = t + 1 == T ? n : lo + n / T;
            float acc[16] = {};  // independent accumulators so the loop is bandwidth-, not latency-bound
            size_t i = lo;
            for (; i + 16 <= hi; i += 16)
                for (int k = 0; k < 16; ++k) acc[k] += a[i + k];
            for (int k = 0; k < 16; ++k) total += acc[k];
        }
        return total;
    });
    bench("copy", n * 8.0, [&] {
#pragma omp parallel for schedule(static)
        for (size_t i = 0; i < n; ++i) b[i] = a[i] * 1.0001f;
        return double(b[n / 2]);
    });
    std::printf("(copy counts read+write only; hardware also does a write-allocate read unless NT stores are used)\n");
}
