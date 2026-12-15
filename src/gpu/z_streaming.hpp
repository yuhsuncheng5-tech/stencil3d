#pragma once

#include "stencil.hpp"
#include <cmath>

#ifdef __CUDACC__
#define STENCIL_STREAMING_HD __host__ __device__
#else
#define STENCIL_STREAMING_HD
#endif

namespace z_streaming {

template <int X, int Y, int ThreadsX, int ThreadsY, int Stages>
struct Layout {
    static constexpr int x = X, y = Y;
    static constexpr int threads_x = ThreadsX, threads_y = ThreadsY;
    static constexpr int stages = Stages;
    static constexpr bool row_middle = false, split_load = false;
    static constexpr bool balanced_halo = false, use_fma = false;
    static constexpr bool trim_corners = false;
    static constexpr int padding = 0;
};

using B1 = Layout<32, 16, 32, 8, 3>;
using B2 = Layout<32, 8, 32, 8, 3>;
using B3 = Layout<32, 16, 32, 8, 2>;
using B4 = Layout<64, 8, 64, 4, 3>;
using C1 = B2;
using C2 = Layout<32, 16, 32, 16, 3>;
using C3 = Layout<32, 8, 32, 8, 2>;
using C4 = Layout<16, 16, 16, 16, 3>;

template <bool RowMiddle, bool SplitLoad, int Padding, bool GroupHalo = false>
struct C1Variant : C1 {
    static constexpr bool row_middle = RowMiddle, split_load = SplitLoad;
    static constexpr bool group_halo = GroupHalo;
    static constexpr int padding = Padding;
};

template <bool Fused>
struct C1Balanced : C1Variant<true, true, 1, true> {
    static constexpr bool balanced_halo = true, use_fma = Fused;
};

struct C1Trimmed : C1Balanced<true> {
    static constexpr bool trim_corners = true;
};

template <class Shape, int Halo>
struct Plane {
    static constexpr int width = Shape::x + 2 * Halo;
    static constexpr int height = Shape::y + 2 * Halo;
    static constexpr int size = width * height;
    static constexpr int pitch = width + (Halo == 2 ? Shape::padding : 0);
    float u[pitch * height];
    float v[pitch * height];
};

template <class Shape, int Steps>
struct Scratch;

template <class Shape>
struct Scratch<Shape, 1> {
    Plane<Shape, 1> old[Shape::stages];
};

template <class Shape>
struct Scratch<Shape, 2> {
    Plane<Shape, 2> old[Shape::stages];
    Plane<Shape, 1> middle[Shape::stages];
};

struct Tile {
    std::int64_t x, y, z_begin, z_end;
};

template <class Shape>
STENCIL_STREAMING_HD Tile make_tile(const GridDesc& grid, std::int64_t bx, std::int64_t by,
                                    std::int64_t bz, int chunk_z) {
    const auto z_begin = 1 + bz * chunk_z;
    const auto z_end = z_begin + chunk_z;
    return {bx * Shape::x, by * Shape::y, z_begin, z_end < grid.nz - 1 ? z_end : grid.nz - 1};
}

STENCIL_STREAMING_HD inline void sync_block() {
#ifdef __CUDA_ARCH__
    __syncthreads();
#endif
}

STENCIL_STREAMING_HD inline std::size_t index(const GridDesc& grid, std::int64_t x,
                                              std::int64_t y, std::int64_t z) {
    return std::size_t(z) * grid.stride_z + std::size_t(y) * grid.stride_y + std::size_t(x);
}

STENCIL_STREAMING_HD inline bool is_interior(const GridDesc& grid, std::int64_t x,
                                            std::int64_t y, std::int64_t z) {
    return x > 0 && x < grid.nx - 1 && y > 0 && y < grid.ny - 1 && z > 0 && z < grid.nz - 1;
}

template <class Shape, int Halo>
STENCIL_STREAMING_HD void load_cell(Plane<Shape, Halo>& plane, const float* u, const float* v,
                                    const GridDesc& grid, const Tile& tile, std::int64_t z, int sx, int sy) {
    const int p = sy * plane.pitch + sx;
    const auto x = tile.x + sx - Halo;
    const auto y = tile.y + sy - Halo;
    if (x >= 0 && x < grid.nx && y >= 0 && y < grid.ny && z >= 0 && z < grid.nz) {
        const auto i = index(grid, x, y, z);
        plane.u[p] = u[i];
        plane.v[p] = v[i];
    } else {
        plane.u[p] = plane.v[p] = 0.0f;
    }
}

template <int Lanes, class Shape, int Halo>
STENCIL_STREAMING_HD void load_plane(Plane<Shape, Halo>& plane, const float* u, const float* v,
                                     const GridDesc& grid, const Tile& tile, std::int64_t z, int lane) {
    if constexpr (Shape::split_load && Halo == 2) {
        static_assert(Shape::x == 32);
        for (int i = lane; i < 32 * plane.height; i += Lanes)
            load_cell(plane, u, v, grid, tile, z, 2 + i % 32, i / 32);
        if constexpr (Shape::balanced_halo && Lanes == 256) {
            static_assert(plane.height == 12 && plane.pitch == 37);
            // Warps 4 and 5 have no second core row. Each writes six rows:
            // relative banks 5*r + {0,1,2,3}, r=0..5, with no wrap or overlap.
            const int warp = lane / 32, col = lane % 32;
            if constexpr (Shape::trim_corners) {
                // The two-step 7-point stencil needs Manhattan distance <= 2.
                // Load four side columns for rows 2..9 and only the inner two
                // for rows 1 and 10. The unused corners are never read.
                if ((warp == 4 || warp == 5) && col < 18) {
                    const int side = col < 16 ? col % 4 : col - 15;
                    const int row = warp == 4 ? 5 - col / 4 : 6 + col / 4;
                    load_cell(plane, u, v, grid, tile, z, side < 2 ? side : side + 32, row);
                }
            } else if ((warp == 4 || warp == 5) && col < 24) {
                const int side = col % 4;
                const int row = (warp - 4) * 6 + col / 4;
                load_cell(plane, u, v, grid, tile, z, side < 2 ? side : side + 32, row);
            }
        } else {
            for (int i = lane; i < 4 * plane.height; i += Lanes) {
                const int side = i % 4;
                load_cell(plane, u, v, grid, tile, z, side < 2 ? side : side + 32, i / 4);
            }
        }
    } else {
        for (int p = lane; p < plane.size; p += Lanes)
            load_cell(plane, u, v, grid, tile, z, p % plane.width, p / plane.width);
    }
}

// Pairing neighbors before subtracting the center changes FP32 rounding.
// Keep this arithmetic opt-in and leave the reference and baseline untouched.
STENCIL_STREAMING_HD inline float paired_laplacian(float c, const float* a, int pitch,
                                                   float lower, float upper) {
    const float dx = fmaf(-2.0f, c, a[-1] + a[1]);
    const float dy = fmaf(-2.0f, c, a[-pitch] + a[pitch]);
    const float dz = fmaf(-2.0f, c, lower + upper);
    return (dx + dy) + dz;
}

template <class Shape, int Halo>
STENCIL_STREAMING_HD void update_point(float lower_u, float lower_v,
                                       const Plane<Shape, Halo>& center, const Plane<Shape, Halo>& upper,
                                       int p, float& next_u, float& next_v,
                                       GrayScottParameters<float> parameters) {
    constexpr int width = Plane<Shape, Halo>::pitch;
    const float u = center.u[p];
    const float v = center.v[p];
    if constexpr (Shape::use_fma) {
        const float lu = paired_laplacian(u, center.u + p, width, lower_u, upper.u[p]);
        const float lv = paired_laplacian(v, center.v + p, width, lower_v, upper.v[p]);
        const float uv = u * v;
        const float ru = fmaf(parameters.feed, 1.0f - u, fmaf(-uv, v, u));
        const float rv = fmaf(uv - (parameters.feed + parameters.kill), v, v);
        next_u = fmaf(parameters.diffusion_u, lu, ru);
        next_v = fmaf(parameters.diffusion_v, lv, rv);
        return;
    }
    const float lap_u = gray_scott_laplacian(u, center.u[p - 1], center.u[p + 1],
                                             center.u[p - width], center.u[p + width], lower_u, upper.u[p]);
    const float lap_v = gray_scott_laplacian(v, center.v[p - 1], center.v[p + 1],
                                             center.v[p - width], center.v[p + width], lower_v, upper.v[p]);
    gray_scott_update(u, v, lap_u, lap_v, next_u, next_v, parameters);
}

template <class Shape>
STENCIL_STREAMING_HD void update_middle(float lower_u, float lower_v,
                                        const Plane<Shape, 2>& center, const Plane<Shape, 2>& upper,
                                        Plane<Shape, 1>& middle, int p, int input,
                                        const GridDesc& grid, const Tile& tile, std::int64_t z,
                                        GrayScottParameters<float> parameters) {
    constexpr int width = Plane<Shape, 1>::width;
    if (is_interior(grid, tile.x + p % width - 1, tile.y + p / width - 1, z)) {
        update_point(lower_u, lower_v, center, upper, input, middle.u[p], middle.v[p], parameters);
    } else {
        middle.u[p] = center.u[input];
        middle.v[p] = center.v[input];
    }
}

template <class Shape>
STENCIL_STREAMING_HD void update_core(float lower_u, float lower_v,
                                      const Plane<Shape, 1>& center, const Plane<Shape, 1>& upper,
                                      float* next_u, float* next_v, int p, int input,
                                      const GridDesc& grid, const Tile& tile, std::int64_t z,
                                      GrayScottParameters<float> parameters) {
    const auto x = tile.x + p % Shape::x;
    const auto y = tile.y + p / Shape::x;
    if (is_interior(grid, x, y, z)) {
        const auto i = index(grid, x, y, z);
        update_point(lower_u, lower_v, center, upper, input, next_u[i], next_v[i], parameters);
    }
}

template <class Shape, int Lanes>
STENCIL_STREAMING_HD void write_core(const Plane<Shape, 1>& lower, const Plane<Shape, 1>& center,
                                     const Plane<Shape, 1>& upper, float* next_u, float* next_v,
                                     const GridDesc& grid, const Tile& tile, std::int64_t z, int lane,
                                     GrayScottParameters<float> parameters) {
    for (int p = lane; p < Shape::x * Shape::y; p += Lanes) {
        const int input = (p / Shape::x + 1) * Plane<Shape, 1>::width + p % Shape::x + 1;
        update_core(lower.u[input], lower.v[input], center, upper, next_u, next_v,
                    p, input, grid, tile, z, parameters);
    }
}

template <class Shape, int Lanes, int Steps>
STENCIL_STREAMING_HD void advance_three(Scratch<Shape, Steps>& scratch, const GridDesc& grid,
                                        const Tile& tile, const float* current, float* next,
                                        int lane, GrayScottParameters<float> parameters) {
    const auto points = std::size_t(grid.nz) * grid.stride_z;
    const auto first = tile.z_begin - Steps;
    const auto planes = tile.z_end - tile.z_begin + 2 * Steps;
    for (int p = 0; p < planes; ++p) {
        const auto z = first + p;
        load_plane<Lanes>(scratch.old[p % 3], current, current + points, grid, tile, z, lane);
        sync_block();
        if (p >= 2) {
            const auto& lower = scratch.old[(p - 2) % 3];
            const auto& center = scratch.old[(p - 1) % 3];
            const auto& upper = scratch.old[p % 3];
            if constexpr (Steps == 1) {
                write_core<Shape, Lanes>(lower, center, upper, next, next + points, grid, tile, z - 1, lane, parameters);
            } else {
                auto& middle = scratch.middle[(p - 2) % 3];
                constexpr int width = Plane<Shape, 1>::width;
                if constexpr (Shape::row_middle && Lanes == 256) {
                    // lane is the flattened CTA index, not threadIdx.x.
                    for (int row = lane / 32; row < middle.height; row += Lanes / 32) {
                        const int x = lane % 32 + 1;
                        const int base = (row + 1) * center.pitch + 1;
                        update_middle(lower.u[base + x], lower.v[base + x], center, upper, middle,
                                      row * width + x, base + x, grid, tile, z - 1, parameters);
                        if (!Shape::group_halo && lane % 32 < 2) {
                            const int h = lane % 32 == 0 ? 0 : width - 1;
                            update_middle(lower.u[base + h], lower.v[base + h], center, upper, middle,
                                          row * width + h, base + h, grid, tile, z - 1, parameters);
                        }
                    }
                    // Warp 2 has no second core row. Let it compute both edges of all rows.
                    // No core point reads a diagonal corner of the middle plane.
                    constexpr int skip = Shape::trim_corners ? 2 : 0;
                    if (Shape::group_halo && lane >= 64 + skip && lane < 64 + 2 * middle.height - skip) {
                        const int row = (lane - 64) / 2;
                        const int h = lane % 2 == 0 ? 0 : width - 1;
                        const int input = (row + 1) * center.pitch + 1 + h;
                        update_middle(lower.u[input], lower.v[input], center, upper, middle,
                                      row * width + h, input, grid, tile, z - 1, parameters);
                    }
                } else {
                    for (int i = lane; i < middle.size; i += Lanes) {
                        const int input = (i / width + 1) * center.pitch + i % width + 1;
                        update_middle(lower.u[input], lower.v[input], center, upper, middle,
                                      i, input, grid, tile, z - 1, parameters);
                    }
                }
                sync_block();
                if (p >= 4) {
                    write_core<Shape, Lanes>(scratch.middle[(p - 4) % 3], scratch.middle[(p - 3) % 3],
                                             middle, next, next + points, grid, tile, z - 2, lane, parameters);
                }
            }
        }
        sync_block();
    }
}

template <class Shape, int Lanes, int Steps>
STENCIL_STREAMING_HD void advance_two(Scratch<Shape, Steps>& scratch, const GridDesc& grid,
                                      const Tile& tile, const float* current, float* next,
                                      int lane, GrayScottParameters<float> parameters) {
    constexpr int core_width = Shape::x;
    constexpr int core_size = Shape::x * Shape::y;
    constexpr int core_slots = (core_size + Lanes - 1) / Lanes;
    constexpr int mid_width = Plane<Shape, 1>::width;
    constexpr int mid_size = Plane<Shape, 1>::size;
    constexpr int mid_slots = (mid_size + Lanes - 1) / Lanes;
    constexpr int old_slots = Steps == 1 ? core_slots : mid_slots;
    float old_u[old_slots], old_v[old_slots];
    float mid_u[core_slots], mid_v[core_slots];

    const auto points = std::size_t(grid.nz) * grid.stride_z;
    const auto first = tile.z_begin - Steps;
    const auto planes = tile.z_end - tile.z_begin + 2 * Steps;
    for (int p = 0; p < planes; ++p) {
        const auto z = first + p;
        auto& upper = scratch.old[p % 2];
        load_plane<Lanes>(upper, current, current + points, grid, tile, z, lane);
        sync_block();
        if (p >= 1) {
            const auto& center = scratch.old[(p - 1) % 2];
            if constexpr (Steps == 1) {
#ifdef __CUDA_ARCH__
#pragma unroll
#endif
                for (int slot = 0; slot < core_slots; ++slot) {
                    const int i = lane + slot * Lanes;
                    if (i >= core_size) continue;
                    const int input = (i / core_width + 1) * mid_width + i % core_width + 1;
                    if (p >= 2) {
                        update_core(old_u[slot], old_v[slot], center, upper, next, next + points,
                                    i, input, grid, tile, z - 1, parameters);
                    }
                    old_u[slot] = center.u[input];
                    old_v[slot] = center.v[input];
                }
            } else {
#ifdef __CUDA_ARCH__
#pragma unroll
#endif
                for (int slot = 0; slot < mid_slots; ++slot) {
                    const int i = lane + slot * Lanes;
                    if (i >= mid_size) continue;
                    const int input = (i / mid_width + 1) * Plane<Shape, 2>::width + i % mid_width + 1;
                    if (p >= 2) {
                        update_middle(old_u[slot], old_v[slot], center, upper, scratch.middle[(p - 2) % 2],
                                      i, input, grid, tile, z - 1, parameters);
                    }
                    old_u[slot] = center.u[input];
                    old_v[slot] = center.v[input];
                }
                if (p >= 2) sync_block();
                if (p >= 3) {
                    const auto& mid_center = scratch.middle[(p - 3) % 2];
                    const auto& mid_upper = scratch.middle[(p - 2) % 2];
#ifdef __CUDA_ARCH__
#pragma unroll
#endif
                    for (int slot = 0; slot < core_slots; ++slot) {
                        const int i = lane + slot * Lanes;
                        if (i >= core_size) continue;
                        const int input = (i / core_width + 1) * mid_width + i % core_width + 1;
                        if (p >= 4) {
                            update_core(mid_u[slot], mid_v[slot], mid_center, mid_upper, next, next + points,
                                        i, input, grid, tile, z - 2, parameters);
                        }
                        mid_u[slot] = mid_center.u[input];
                        mid_v[slot] = mid_center.v[input];
                    }
                }
            }
        }
        // The next iteration reuses the shared slot for the previous lower plane.
        sync_block();
    }
}

template <class Shape, int Lanes, int Steps>
STENCIL_STREAMING_HD void advance_tile(Scratch<Shape, Steps>& scratch, const GridDesc& grid,
                                       const Tile& tile, const float* current, float* next, int lane,
                                       GrayScottParameters<float> parameters) {
    if constexpr (Shape::stages == 2) {
        advance_two<Shape, Lanes>(scratch, grid, tile, current, next, lane, parameters);
    } else {
        advance_three<Shape, Lanes>(scratch, grid, tile, current, next, lane, parameters);
    }
}

#ifdef __CUDACC__
template <class Shape, int Steps, int ChunkZ>
__global__ void kernel(const float* current, float* next, GridDesc grid,
                       GrayScottParameters<float> parameters) {
    __shared__ Scratch<Shape, Steps> scratch;
    const auto tile = make_tile<Shape>(grid, blockIdx.x, blockIdx.y, blockIdx.z, ChunkZ);
    const int lane = int(threadIdx.y * blockDim.x + threadIdx.x);
    advance_tile<Shape, Shape::threads_x * Shape::threads_y>(scratch, grid, tile, current, next, lane, parameters);
}
#endif

}  // namespace z_streaming

#undef STENCIL_STREAMING_HD
