#pragma once

#include "stencil.hpp"

#ifdef __CUDACC__
#define STENCIL_REFERENCE_HD __host__ __device__
#else
#define STENCIL_REFERENCE_HD
#endif

namespace reference_step {

STENCIL_REFERENCE_HD inline double laplacian(const double* field, std::size_t i,
                                              std::size_t sy, std::size_t sz) {
    const double twice_center = 2.0 * field[i];
    return (field[i - 1] + field[i + 1] - twice_center)
         + (field[i - sy] + field[i + sy] - twice_center)
         + (field[i - sz] + field[i + sz] - twice_center);
}

template <bool RoundToFloat>
STENCIL_REFERENCE_HD void update(const double* u, const double* v, double& next_u, double& next_v,
                                 std::size_t i, std::size_t sy, std::size_t sz) {
    constexpr auto parameters = gray_scott_parameters<double>;
    const double reaction = u[i] * (v[i] * v[i]);
    const double du = parameters.diffusion_u * laplacian(u, i, sy, sz)
                    - reaction + parameters.feed * (1.0 - u[i]);
    const double dv = parameters.diffusion_v * laplacian(v, i, sy, sz)
                    + reaction - (parameters.feed + parameters.kill) * v[i];
    next_u = RoundToFloat ? double(float(u[i] + du)) : u[i] + du;
    next_v = RoundToFloat ? double(float(v[i] + dv)) : v[i] + dv;
}

}  // namespace reference_step

#undef STENCIL_REFERENCE_HD
