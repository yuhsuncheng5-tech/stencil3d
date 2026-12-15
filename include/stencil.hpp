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
inline float gray_scott_laplacian(float center,
                                  float x_minus, float x_plus, float y_minus, float y_plus,
                                  float z_minus, float z_plus) {
    // Center each neighbor before accumulating so nearly uniform fields retain small differences.
    return ((x_minus - center) + (x_plus - center))
         + ((y_minus - center) + (y_plus - center))
         + ((z_minus - center) + (z_plus - center));
}

#ifdef __CUDACC__
__host__ __device__
#endif
inline void gray_scott_update(float u0, float v0, float lap_u, float lap_v,
                              float& next_u, float& next_v,
                              GrayScottParameters<float> parameters) {
    const float reaction = u0 * v0 * v0;
    const float du = parameters.diffusion_u * lap_u + (parameters.feed * (1.0f - u0) - reaction);
    const float dv = parameters.diffusion_v * lap_v + (reaction - (parameters.feed + parameters.kill) * v0);
    next_u = u0 + du;
    next_v = v0 + dv;
}

#ifdef __CUDACC__
__host__ __device__
#endif
inline void gray_scott_step(const float* u, const float* v, float& next_u, float& next_v,
                            std::size_t i, std::size_t sy, std::size_t sz,
                            GrayScottParameters<float> parameters) {
    const float u0 = u[i];
    const float v0 = v[i];
    const float lap_u = gray_scott_laplacian(u0, u[i - 1], u[i + 1], u[i - sy], u[i + sy],
                                            u[i - sz], u[i + sz]);
    const float lap_v = gray_scott_laplacian(v0, v[i - 1], v[i + 1], v[i - sy], v[i + sy],
                                            v[i - sz], v[i + sz]);
    gray_scott_update(u0, v0, lap_u, lap_v, next_u, next_v, parameters);
}
