// Slab API self-test: split-slab stepping == whole-domain stepping == scalar reference (dt = 1 and dt != 1).
//   test_api [NX NY NZ STEPS]
#include <omp.h>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

#include "stencil_cpu.hpp"

static void ref_step(const std::vector<float>& ui, const std::vector<float>& vi, std::vector<float>& uo, std::vector<float>& vo, int nx,
                     int ny, int nz, float rU, float rV, float dt, float F, float k) {
    const size_t sy = nx, sz = size_t(nx) * ny;
    for (int z = 1; z < nz - 1; ++z)
        for (int y = 1; y < ny - 1; ++y)
            for (int x = 1; x < nx - 1; ++x) {
                const size_t i = x + y * sy + z * sz;
                const float u0 = ui[i], v0 = vi[i];
                const float lu = ((ui[i - 1] - u0) + (ui[i + 1] - u0)) + ((ui[i - sy] - u0) + (ui[i + sy] - u0)) + ((ui[i - sz] - u0) + (ui[i + sz] - u0));
                const float lv = ((vi[i - 1] - v0) + (vi[i + 1] - v0)) + ((vi[i - sy] - v0) + (vi[i + sy] - v0)) + ((vi[i - sz] - v0) + (vi[i + sz] - v0));
                const float q = u0 * v0 * v0;
                uo[i] = u0 + (rU * lu + dt * (F * (1.0f - u0) - q));
                vo[i] = v0 + (rV * lv + dt * (q - (F + k) * v0));
            }
}

int main(int argc, char** argv) {
    const int nx = argc > 1 ? atoi(argv[1]) : 37, ny = argc > 2 ? atoi(argv[2]) : 29, nz = argc > 3 ? atoi(argv[3]) : 31;
    const int steps = argc > 4 ? atoi(argv[4]) : 8;
    int bad = 0;
    for (float dt : {1.0f, 0.7f}) {
        const float rU = 0.16f * dt, rV = 0.08f * dt, F = 0.035f, k = 0.062f;
        const size_t n = size_t(nx) * ny * nz;
        std::vector<float> u(n, 1.0f), v(n, 0.0f);
        for (size_t i = 0; i < n; ++i)
            if ((i * 2654435761u >> 7) % 5 == 0) { u[i] = 0.5f + 0.01f * float(i % 7); v[i] = 0.25f + 0.01f * float(i % 5); }
        std::vector<float> ru = u, rv = v, ru2 = u, rv2 = v;                // reference pair
        std::vector<float> au = u, av = v, au2 = u, av2 = v;                // whole-domain API pair
        std::vector<float> bu = u, bv = v, bu2 = u, bv2 = v;                // two-slab API pair
        const int split = 1 + (nz - 2) / 3;
        for (int s = 0; s < steps; ++s) {
            ref_step(ru, rv, ru2, rv2, nx, ny, nz, rU, rV, dt, F, k);
            stencil_cpu::step_gray_scott_cpu(au.data(), av.data(), au2.data(), av2.data(), nx, ny, nz, 1, nz - 1, rU, rV, dt, F, k);
            stencil_cpu::step_gray_scott_cpu(bu.data(), bv.data(), bu2.data(), bv2.data(), nx, ny, nz, 1, split, rU, rV, dt, F, k);
            stencil_cpu::step_gray_scott_cpu(bu.data(), bv.data(), bu2.data(), bv2.data(), nx, ny, nz, split, nz - 1, rU, rV, dt, F, k);
            ru.swap(ru2); rv.swap(rv2); au.swap(au2); av.swap(av2); bu.swap(bu2); bv.swap(bv2);
        }
        double e1 = 0, e2 = 0;
        for (size_t i = 0; i < n; ++i) {
            e1 = std::fmax(e1, std::fmax(std::fabs(au[i] - ru[i]), std::fabs(av[i] - rv[i])));
            e2 = std::fmax(e2, std::fmax(std::fabs(bu[i] - au[i]), std::fabs(bv[i] - av[i])));
        }
        std::printf("dt=%.1f threads=%d  whole-vs-ref max|diff|=%.2e   slabs-vs-whole max|diff|=%.2e\n", dt, omp_get_max_threads(), e1, e2);
        if (e1 > 1e-4 || e2 != 0.0) ++bad;
    }
    // inside a user parallel region: every thread calls, the loop binds to that team
    {
        const size_t n = size_t(nx) * ny * nz;
        std::vector<float> u(n, 1.0f), v(n, 0.1f), u2 = u, v2 = v, ru2 = u, rv2 = v;
        ref_step(u, v, ru2, rv2, nx, ny, nz, 0.16f, 0.08f, 1.0f, 0.035f, 0.062f);
#pragma omp parallel
        stencil_cpu::step_gray_scott_cpu(u.data(), v.data(), u2.data(), v2.data(), nx, ny, nz, 1, nz - 1, 0.16f, 0.08f, 1.0f, 0.035f, 0.062f);
        double e = 0;
        for (size_t i = 0; i < n; ++i) e = std::fmax(e, std::fabs(u2[i] - ru2[i]));
        std::printf("in-parallel-region call: max|diff|=%.2e\n", e);
        if (e > 1e-5) ++bad;
    }
    std::puts(bad ? "FAIL" : "PASS");
    return bad;
}
