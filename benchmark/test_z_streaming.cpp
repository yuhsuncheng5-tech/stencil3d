#include "z_streaming.hpp"

#include <iostream>
#include <utility>
#include <vector>

namespace {

bool check_trimmed_plane() {
    using namespace z_streaming;
    const GridDesc grid{36, 12, 3, 36, 432, 0};
    const Tile tile{2, 2, 1, 2};
    Plane<C1Trimmed, 2> plane{};
    std::vector<float> fields(2 * 432 * 3);
    for (std::size_t i = 0; i < fields.size(); ++i) fields[i] = float(i + 1);
    for (int lane = 0; lane < 256; ++lane)
        load_plane<256>(plane, fields.data(), fields.data() + 1296, grid, tile, 1, lane);
    for (int y = 0; y < plane.height; ++y) {
        for (int x = 0; x < plane.width; ++x) {
            const int dx = x < 2 ? 2 - x : x > 33 ? x - 33 : 0;
            const int dy = y < 2 ? 2 - y : y > 9 ? y - 9 : 0;
            const int p = y * plane.pitch + x;
            const int i = 432 + y * 36 + x;
            if (plane.u[p] != (dx + dy <= 2 ? fields[i] : 0.0f) ||
                plane.v[p] != (dx + dy <= 2 ? fields[1296 + i] : 0.0f)) return false;
        }
    }
    return true;
}

void scalar_step(const GridDesc& grid, const std::vector<float>& current, std::vector<float>& next) {
    const auto n = std::size_t(grid.nz) * grid.stride_z;
    for (int z = 1; z < grid.nz - 1; ++z) {
        for (int y = 1; y < grid.ny - 1; ++y) {
            for (int x = 1; x < grid.nx - 1; ++x) {
                const auto i = (std::size_t(z) * grid.ny + y) * grid.nx + x;
                gray_scott_step(current.data(), current.data() + n, next[i], next[n + i],
                                i, grid.stride_y, grid.stride_z, gray_scott_parameters<float>);
            }
        }
    }
}

template <class Shape, int Steps>
void tiled_pass(const GridDesc& grid, int chunk, const std::vector<float>& current,
                std::vector<float>& next) {
    z_streaming::Scratch<Shape, Steps> scratch;
    for (int bz = 0; 1 + bz * chunk < grid.nz - 1; ++bz) {
        for (int by = 0; by * Shape::y < grid.ny - 1; ++by) {
            for (int bx = 0; bx * Shape::x < grid.nx - 1; ++bx) {
                const auto tile = z_streaming::make_tile<Shape>(grid, bx, by, bz, chunk);
                z_streaming::advance_tile<Shape, 1>(scratch, grid, tile, current.data(), next.data(),
                                                    0, gray_scott_parameters<float>);
            }
        }
    }
}

template <class Shape, int Depth>
bool check_case(const GridDesc& grid, int steps, int chunk) {
    const auto n = std::size_t(grid.nz) * grid.stride_z;
    std::vector<float> initial(2 * n);
    for (std::size_t i = 0; i < n; ++i) {
        // Vary both fields on the physical faces as well as the interior.
        initial[i] = 0.5f + float((i * 17 + 25) % 179) / 1024.0f;
        initial[n + i] = 0.125f + float((i * 31 + 52) % 113) / 2048.0f;
    }
    auto expected = initial;
    auto aux = initial;
    for (int step = 0; step < steps; ++step) {
        scalar_step(grid, expected, aux);
        expected.swap(aux);
    }

    auto actual = initial;
    aux = initial;
    for (int remaining = steps; remaining > 0;) {
        if (Depth == 2 && remaining >= 2) {
            tiled_pass<Shape, 2>(grid, chunk, actual, aux);
            remaining -= 2;
        } else {
            tiled_pass<Shape, 1>(grid, chunk, actual, aux);
            --remaining;
        }
        actual.swap(aux);
    }
    if (actual == expected) return true;
    std::cerr << "z-streaming mismatch for " << grid.nx << 'x' << grid.ny << 'x' << grid.nz
              << ", steps=" << steps << ", chunk=" << chunk << ", tile=" << Shape::x << 'x' << Shape::y
              << ", depth=" << Depth << ", stages=" << Shape::stages << '\n';
    return false;
}

}  // namespace

int main() {
    if (!check_trimmed_plane()) {
        std::cerr << "Incorrect trimmed halo coverage\n";
        return 1;
    }
    const GridDesc grids[]{
        {3, 3, 3, 3, 9, 0},
        {3, 7, 11, 3, 21, 0},
        {32, 8, 10, 32, 256, 0},
        {34, 10, 19, 34, 340, 0},
        {67, 19, 21, 67, 1273, 0},
    };
    int checked = 0;
    using namespace z_streaming;
    for (const auto& grid : grids) {
        for (int steps : {0, 1, 2, 3, 4, 7, 17}) {
            for (int chunk : {4, 8, 16}) {
                if (!(check_case<B1, 1>(grid, steps, chunk) && check_case<B2, 1>(grid, steps, chunk)
                      && check_case<B3, 1>(grid, steps, chunk) && check_case<B4, 1>(grid, steps, chunk)
                      && check_case<C1, 2>(grid, steps, chunk) && check_case<C2, 2>(grid, steps, chunk)
                      && check_case<C3, 2>(grid, steps, chunk) && check_case<C4, 2>(grid, steps, chunk))) return 1;
                checked += 8;
            }
        }
    }
    std::cout << checked << " host schedule checks matched scalar FP32 exactly\n";
}
