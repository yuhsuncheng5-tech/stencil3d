// numpy-free replacement of benchmark/judge.py (same tolerances, same metrics).
//   judge REF_FP64 OUT_FP32 N      -> one JSON line, exit 0 iff status == AC
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

static const double RTOL = 2e-5, ATOL = 1.5e-4, L2_ATOL = 2e-6;

static const void* map(const char* path, size_t bytes) {
    const int fd = open(path, O_RDONLY);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) != 0 || size_t(st.st_size) != bytes) return nullptr;
    void* p = mmap(nullptr, bytes, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    return p == MAP_FAILED ? nullptr : p;
}

int main(int argc, char** argv) {
    if (argc != 4) { std::fprintf(stderr, "usage: judge REF_FP64 OUT_FP32 N\n"); return 2; }
    const size_t n = std::strtoull(argv[3], nullptr, 10);
    const double* ref = static_cast<const double*>(map(argv[1], 2 * n * 8));
    const float* out = static_cast<const float*>(map(argv[2], 2 * n * 4));
    if (!ref || !out) { std::printf("{\"status\": \"WA\", \"reason\": \"size\"}\n"); return 1; }
    double worst = 0, tol[2];
    double rmse[2], maxe[2];
    for (int f = 0; f < 2; ++f) {
        const double* w = ref + f * n;
        const float* c = out + f * n;
        double se = 0, sr = 0, me = 0, mr = 0;
        bool bad = false;
#pragma omp parallel for schedule(static) reduction(+ : se, sr) reduction(max : me, mr) reduction(|| : bad)
        for (size_t i = 0; i < n; ++i) {
            const double a = w[i], b = c[i];
            if (!std::isfinite(a) || !std::isfinite(b)) { bad = true; continue; }
            const double e = b - a;
            se += e * e; sr += a * a;
            me = std::fmax(me, std::fabs(e)); mr = std::fmax(mr, std::fabs(a));
        }
        if (bad) { std::printf("{\"status\": \"WA\", \"reason\": \"nonfinite\", \"field\": \"%c\"}\n", f ? 'v' : 'u'); return 1; }
        rmse[f] = std::sqrt(se / n);
        maxe[f] = me;
        const double rms_ref = std::sqrt(sr / n);
        tol[f] = std::fmax(rmse[f] / (L2_ATOL + RTOL * rms_ref), me / (ATOL + RTOL * mr));
        worst = std::fmax(worst, tol[f]);
    }
    std::printf("{\"status\": \"%s\", \"err_tol\": %.6g, \"u_err_tol\": %.6g, \"v_err_tol\": %.6g, "
                "\"u_rmse\": %.4g, \"v_rmse\": %.4g, \"u_max_abs\": %.4g, \"v_max_abs\": %.4g}\n",
                worst <= 1 ? "AC" : "WA", worst, tol[0], tol[1], rmse[0], rmse[1], maxe[0], maxe[1]);
    return worst <= 1 ? 0 : 1;
}
