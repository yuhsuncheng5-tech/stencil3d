#pragma once

#include <cstddef>
#include <cstdint>

struct GridDesc {
    int nx, ny, nz;
    std::uint64_t stride_y, stride_z;
    int halo;
};

struct Region {
    int x0, x1, y0, y1, z0, z1;
};

template <typename Real>
struct GrayScottParameters {
    Real diffusion_u, diffusion_v, feed, kill;
};

// The benchmark uses unit grid spacing and a unit time step.
template <typename Real>
inline constexpr GrayScottParameters<Real> gray_scott_parameters{
    Real(0.16), Real(0.08), Real(0.035), Real(0.062)
};

#ifdef __CUDACC__
__host__ __device__
#endif
inline void gray_scott_step(const float* u, const float* v, float& next_u, float& next_v,
                            std::size_t i, std::size_t sy, std::size_t sz,
                            GrayScottParameters<float> parameters) {
    const float u0 = u[i];
    const float v0 = v[i];
    // Center each neighbor before accumulating so nearly uniform fields retain small differences.
    const float lap_u = ((u[i - 1] - u0) + (u[i + 1] - u0))
                      + ((u[i - sy] - u0) + (u[i + sy] - u0))
                      + ((u[i - sz] - u0) + (u[i + sz] - u0));
    const float lap_v = ((v[i - 1] - v0) + (v[i + 1] - v0))
                      + ((v[i - sy] - v0) + (v[i + sy] - v0))
                      + ((v[i - sz] - v0) + (v[i + sz] - v0));
    const float reaction = u0 * v0 * v0;
    const float du = parameters.diffusion_u * lap_u + (parameters.feed * (1.0f - u0) - reaction);
    const float dv = parameters.diffusion_v * lap_v + (reaction - (parameters.feed + parameters.kill) * v0);
    next_u = u0 + du;
    next_v = v0 + dv;
}
