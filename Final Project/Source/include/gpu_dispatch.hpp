#pragma once

#include <cstdint>

struct GpuDispatch {
    bool tiled;
    int bz;
};

inline double gpu_dispatch_cost(int nx, int ny, int nz, int bz) {
    const std::uint64_t x_blocks = (std::uint64_t(nx) + 30) / 32;
    const std::uint64_t y_blocks = (std::uint64_t(ny) + 6) / 8;
    const std::uint64_t inner_z = std::uint64_t(nz) - 2;
    const std::uint64_t z_blocks = (inner_z + bz - 1) / bz;
    const std::uint64_t ctas = x_blocks * y_blocks * z_blocks;
    constexpr std::uint64_t wave = 680;
    const double wave_penalty = double((ctas + wave - 1) / wave * wave) / ctas;
    const double halo_penalty = 1.0 + 4.0 / bz;
    const double remainder_penalty = double(z_blocks * bz) / inner_z;
    return wave_penalty * halo_penalty * remainder_penalty;
}

inline GpuDispatch gpu_dispatch(int nx, int ny, int nz, int steps) {
    const std::uint64_t points = std::uint64_t(nx) * ny * nz;
    if (steps == 0 || (steps == 1 && points <= 256ULL * 256 * 256)
            || (steps >= 2 && points <= 2200000)) {
        return {false, 0};
    }
    if (steps == 1) return {true, 4};
    const double offset = std::uint64_t(ny) >= 2ULL * nx && std::uint64_t(nz) >= 2ULL * nx ? 0.24 : 0.0;
    return {true, gpu_dispatch_cost(nx, ny, nz, 8) < gpu_dispatch_cost(nx, ny, nz, 16) + offset ? 8 : 16};
}
