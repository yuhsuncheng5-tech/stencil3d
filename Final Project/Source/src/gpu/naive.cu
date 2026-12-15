#include <cuda_runtime.h>

#include "baseline_io.hpp"
#include "gray_scott_score.hpp"
#include "gpu_dispatch.hpp"
#include "stencil.hpp"
#include "z_streaming.hpp"
#include <cstdlib>
#include <iomanip>
#include <string_view>
#include <utility>

namespace {

void check(cudaError_t result) {
    if (result != cudaSuccess) {
        throw std::runtime_error(cudaGetErrorString(result));
    }
}

struct DeviceBuffer {
    float* data = nullptr;

    explicit DeviceBuffer(std::size_t elements) {
        check(cudaMalloc(reinterpret_cast<void**>(&data), elements * sizeof(float)));
    }

    ~DeviceBuffer() { cudaFree(data); }
    DeviceBuffer(const DeviceBuffer&) = delete;
    DeviceBuffer& operator=(const DeviceBuffer&) = delete;
};

__global__ void update(const float* current, float* next, int nx, int ny, int nz,
                       std::size_t n, GrayScottParameters<float> parameters) {
    const std::size_t sy = nx;
    const std::size_t sz = sy * ny;
    const float* u = current;
    const float* v = current + n;
    float* next_u = next;
    float* next_v = next + n;
    const std::size_t stride = std::size_t(gridDim.x) * blockDim.x;
    for (std::size_t i = std::size_t(blockIdx.x) * blockDim.x + threadIdx.x; i < n; i += stride) {
        const int x = int(i % sy);
        const int y = int((i / sy) % ny);
        const int z = int(i / sz);
        if (x == 0 || x == nx - 1 || y == 0 || y == ny - 1 || z == 0 || z == nz - 1) {
            continue;
        }
        gray_scott_step(u, v, next_u[i], next_v[i], i, sy, sz, parameters);
    }
}

// Both fields are stacked along the row dimension. Reuse the idle ping-pong buffer.
__global__ void copy_rows(float* dst, std::size_t dp, const float* src, std::size_t sp,
                          int nx, std::size_t rows) {
    const auto x = blockIdx.x * blockDim.x + threadIdx.x;
    if (x >= nx) return;
    for (std::size_t row = blockIdx.y * blockDim.y + threadIdx.y; row < rows;
         row += blockDim.y * gridDim.y)
        dst[row * dp + x] = src[row * sp + x];
}

int z_chunk() {
    const char* setting = std::getenv("STENCIL_GPU_BZ");
    const std::string_view value = setting ? setting : "8";
    if (value == "4") return 4;
    if (value == "8") return 8;
    if (value == "16") return 16;
    throw std::runtime_error("STENCIL_GPU_BZ must be 4, 8, or 16");
}

int run_count(const char* name, int fallback, int minimum) {
    const char* setting = std::getenv(name);
    if (!setting) return fallback;
    const std::string value(setting);
    std::size_t parsed;
    const int count = std::stoi(value, &parsed);
    if (parsed != value.size() || count < minimum) {
        throw std::runtime_error(std::string("invalid ") + name);
    }
    return count;
}

dim3 streaming_blocks(const GridDesc& grid, int tile_x, int tile_y, int chunk) {
    const dim3 blocks(1 + (grid.nx - 2) / tile_x,
                      1 + (grid.ny - 2) / tile_y,
                      1 + (grid.nz - 3) / chunk);
    int device;
    check(cudaGetDevice(&device));
    cudaDeviceProp properties;
    check(cudaGetDeviceProperties(&properties, device));
    if (blocks.x > unsigned(properties.maxGridSize[0]) ||
        blocks.y > unsigned(properties.maxGridSize[1]) ||
        blocks.z > unsigned(properties.maxGridSize[2])) {
        throw std::runtime_error("grid exceeds streaming launch dimensions");
    }
    return blocks;
}

template <class Shape, int ChunkZ>
void run_streaming(float*& current, float*& next, GridDesc grid, dim3 blocks,
                   int steps, int depth) {
    const dim3 threads(Shape::threads_x, Shape::threads_y);
    for (int remaining = steps; remaining > 0;) {
        if (depth == 2 && remaining >= 2) {
            z_streaming::kernel<Shape, 2, ChunkZ><<<blocks, threads>>>(
                current, next, grid, gray_scott_parameters<float>);
            remaining -= 2;
        } else {
            z_streaming::kernel<Shape, 1, ChunkZ><<<blocks, threads>>>(
                current, next, grid, gray_scott_parameters<float>);
            --remaining;
        }
        check(cudaGetLastError());
        std::swap(current, next);
    }
}

template <class Shape>
void run_layout(float*& current, float*& next, GridDesc grid, dim3 blocks, int steps, int depth, int chunk) {
    switch (chunk) {
    case 4: return run_streaming<Shape, 4>(current, next, grid, blocks, steps, depth);
    case 8: return run_streaming<Shape, 8>(current, next, grid, blocks, steps, depth);
    case 16: return run_streaming<Shape, 16>(current, next, grid, blocks, steps, depth);
    default: throw std::runtime_error("invalid streaming chunk");
    }
}

struct KernelChoice {
    int x, y, depth;
    void (*launch)(float*&, float*&, GridDesc, dim3, int, int, int);
};

template <class Shape, int Depth>
constexpr KernelChoice choice{Shape::x, Shape::y, Depth, run_layout<Shape>};

KernelChoice select_kernel(const Problem& problem, int& chunk) {
    const char* setting = std::getenv("STENCIL_GPU_KERNEL");
    const std::string_view mode = setting ? setting : "auto";
    if (mode == "auto") {
        const auto selected = gpu_dispatch(problem.nx, problem.ny, problem.nz, problem.steps);
        if (selected.tiled) {
            chunk = selected.bz;
            return choice<z_streaming::C1Trimmed, 2>;
        }
        return {};
    }
    if (mode == "naive") return {};
    if (mode == "b1") return choice<z_streaming::B1, 1>;
    if (mode == "b2" || mode == "streaming") return choice<z_streaming::B2, 1>;
    if (mode == "b3") return choice<z_streaming::B3, 1>;
    if (mode == "b4") return choice<z_streaming::B4, 1>;
    if (mode == "c1" || mode == "temporal2") return choice<z_streaming::C1, 2>;
    if (mode == "c2") return choice<z_streaming::C2, 2>;
    if (mode == "c3") return choice<z_streaming::C3, 2>;
    if (mode == "c4") return choice<z_streaming::C4, 2>;
    if (mode == "c1-row") return choice<z_streaming::C1Variant<true, false, 0>, 2>;
    if (mode == "c1-row37") return choice<z_streaming::C1Variant<true, false, 1>, 2>;
    if (mode == "c1-split") return choice<z_streaming::C1Variant<false, true, 0>, 2>;
    if (mode == "c1-both") return choice<z_streaming::C1Variant<true, true, 1>, 2>;
    if (mode == "c1-group") return choice<z_streaming::C1Variant<true, true, 1, true>, 2>;
    if (mode == "c1-group36") return choice<z_streaming::C1Variant<true, true, 0, true>, 2>;
    if (mode == "c1-halo") return choice<z_streaming::C1Balanced<false>, 2>;
    if (mode == "c1-halo-fma") return choice<z_streaming::C1Balanced<true>, 2>;
    if (mode == "c1-trim") return choice<z_streaming::C1Trimmed, 2>;
    throw std::runtime_error("unknown STENCIL_GPU_KERNEL");
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Problem problem(argc, argv);
        if (std::getenv("STENCIL_GPU_REPORT_DISPATCH")) {
            const auto decision = gpu_dispatch(problem.nx, problem.ny, problem.nz, problem.steps);
            std::cout << "DISPATCH_BZ=" << decision.bz << '\n';
        }
        int chunk = 0;
        const auto kernel = select_kernel(problem, chunk);
        if (kernel.launch && std::getenv("STENCIL_GPU_BZ")) chunk = z_chunk();
        if (kernel.launch && chunk == 0) chunk = z_chunk();
        const int repeats = run_count("STENCIL_GPU_REPEAT", 1, 1);
        const int warmups = run_count("STENCIL_GPU_WARMUP", 0, 0);
        const auto nx = std::uint64_t(problem.nx);
        const int pad = run_count("STENCIL_GPU_PAD", 0, 0);
        if (pad > 1) throw std::runtime_error("STENCIL_GPU_PAD must be 0 or 1");
        const auto sy = kernel.launch && pad ? (nx + 31) / 32 * 32 : nx;
        const auto rows = problem.elements() / nx;
        if (rows > std::numeric_limits<std::size_t>::max() / sizeof(float) / sy)
            throw std::runtime_error("padded grid too large");
        const dim3 copy_grid((nx + 127) / 128, std::min<std::size_t>((rows + 1) / 2, 65535));
        const GridDesc grid{problem.nx, problem.ny, problem.nz, sy, sy * problem.ny, 0};
        const auto tiled_blocks = kernel.launch ? streaming_blocks(grid, kernel.x, kernel.y, chunk) : dim3{};
        auto host = problem.load<float>();
        const DeviceBuffer a(rows * sy);
        const DeviceBuffer b(rows * sy);
        const auto bytes = problem.elements() * sizeof(float);
        float* current = a.data;
        float* next = b.data;
        constexpr int threads = 256;
        const int blocks = int(std::min<std::size_t>((problem.n + threads - 1) / threads, 65535));
        std::vector<double> samples;
        samples.reserve(repeats);
        const auto tick = std::chrono::duration<double, std::milli>(
            std::chrono::steady_clock::duration(1)).count();
        for (std::int64_t trial = -std::int64_t(warmups); trial < repeats; ++trial) {
            current = a.data;
            next = b.data;
            check(cudaMemcpy(sy == nx ? current : next, host.data(), bytes, cudaMemcpyHostToDevice));
            if (sy != nx) {
                copy_rows<<<copy_grid, dim3(128, 2)>>>(current, sy, next, nx, problem.nx, rows);
                check(cudaGetLastError());
            }
            check(cudaMemcpy(next, current, rows * sy * sizeof(float), cudaMemcpyDeviceToDevice));
            check(cudaDeviceSynchronize());

            const auto start = std::chrono::steady_clock::now();
            if (kernel.launch) {
                kernel.launch(current, next, grid, tiled_blocks, problem.steps, kernel.depth, chunk);
            } else {
                for (int step = 0; step < problem.steps; ++step) {
                    update<<<blocks, threads>>>(current, next, problem.nx, problem.ny, problem.nz,
                                               problem.n, gray_scott_parameters<float>);
                    check(cudaGetLastError());
                    std::swap(current, next);
                }
            }
            check(cudaDeviceSynchronize());
            if (trial >= 0) {
                const auto elapsed = std::chrono::steady_clock::now() - start;
                samples.push_back(std::max(tick, std::chrono::duration<double, std::milli>(elapsed).count()));
            }
        }

        if (sy != nx) {
            copy_rows<<<copy_grid, dim3(128, 2)>>>(next, nx, current, sy, problem.nx, rows);
            check(cudaGetLastError());
            std::swap(current, next);
        }
        check(cudaMemcpy(host.data(), current, bytes, cudaMemcpyDeviceToHost));
        if (const char* reference = std::getenv("STENCIL_GPU_REFERENCE_FP64")) {
            gray_scott_score::print(reference, host.data(), problem.n);
        } else {
            problem.save(host);
        }
        std::cout << std::setprecision(12);
        if (std::getenv("STENCIL_GPU_REPEAT")) {
            std::cout << "SAMPLES_MS=";
            for (std::size_t i = 0; i < samples.size(); ++i) {
                if (i > 0) std::cout << ',';
                std::cout << samples[i];
            }
            std::cout << '\n';
        }
        std::sort(samples.begin(), samples.end());
        const auto middle = samples.size() / 2;
        const double median = samples.size() % 2 ? samples[middle] : (samples[middle - 1] + samples[middle]) / 2;
        std::cout << "TIME_MS=" << median << '\n';
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
