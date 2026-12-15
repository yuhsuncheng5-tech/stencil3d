// numpy-free replacement of benchmark/generate.py (bit-identical output).
//   gen_input NX NY NZ SEED OUTPUT
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <omp.h>

int main(int argc, char** argv) {
    if (argc != 6) { std::fprintf(stderr, "usage: gen_input NX NY NZ SEED OUTPUT\n"); return 2; }
    const int64_t nx = std::atoll(argv[1]), ny = std::atoll(argv[2]), nz = std::atoll(argv[3]);
    const uint64_t seed = std::strtoull(argv[4], nullptr, 10);
    const std::string out = argv[5], tmp = out + ".tmp";
    const int64_t n = nx * ny * nz, plane = nx * ny;
    const float scale = float(0.02 * (1.0 / 16777216.0));  // np.float32(0.02 * 2**-24)
    FILE* f = std::fopen(tmp.c_str(), "wb");
    if (!f) { std::perror("open"); return 1; }
    const int64_t chunk = int64_t(1) << 22;
    std::vector<float> u(chunk), v(chunk);
    for (int64_t off = 0; off < n; off += chunk) {
        const int64_t cnt = std::min(chunk, n - off);
#pragma omp parallel for schedule(static)
        for (int64_t k = 0; k < cnt; ++k) {
            const int64_t i = off + k;
            const bool in = std::llabs(i % nx - nx / 2) < std::max<int64_t>(1, nx / 10) &&
                            std::llabs(i / nx % ny - ny / 2) < std::max<int64_t>(1, ny / 10) &&
                            std::llabs(i / plane - nz / 2) < std::max<int64_t>(1, nz / 10);
            float uu = 1.0f, vv = 0.0f;
            if (in) {
                uint64_t h = uint64_t(i) + seed;
                h = (h ^ (h >> 30)) * 0xbf58476d1ce4e5b9ULL;
                h = (h ^ (h >> 27)) * 0x94d049bb133111ebULL;
                h ^= h >> 31;
                const float pert = float(uint32_t(h >> 40)) * scale;
                uu = 0.5f - pert;
                vv = 0.25f + pert;
            }
            u[k] = uu; v[k] = vv;
        }
        // U then V, each field contiguous (SoA)
        if (std::fseek(f, long(off * 4), SEEK_SET) || std::fwrite(u.data(), 4, size_t(cnt), f) != size_t(cnt) ||
            std::fseek(f, long((n + off) * 4), SEEK_SET) || std::fwrite(v.data(), 4, size_t(cnt), f) != size_t(cnt)) {
            std::perror("write"); return 1;
        }
    }
    if (std::fclose(f) != 0 || std::rename(tmp.c_str(), out.c_str()) != 0) { std::perror("close"); return 1; }
    return 0;
}
