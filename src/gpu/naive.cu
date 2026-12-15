#include <cuda_runtime.h>

#include "baseline_io.hpp"
#include "stencil.hpp"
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

}  // namespace

int main(int argc, char** argv) {
    try {
        const Problem problem(argc, argv);
        auto host = problem.load<float>();
        const DeviceBuffer a(problem.elements());
        const DeviceBuffer b(problem.elements());
        const auto bytes = problem.elements() * sizeof(float);
        check(cudaMemcpy(a.data, host.data(), bytes, cudaMemcpyHostToDevice));
        check(cudaMemcpy(b.data, a.data, bytes, cudaMemcpyDeviceToDevice));

        float* current = a.data;
        float* next = b.data;
        constexpr int threads = 256;
        const int blocks = int(std::min<std::size_t>((problem.n + threads - 1) / threads, 65535));
        check(cudaDeviceSynchronize());
        const auto start = std::chrono::steady_clock::now();
        for (int step = 0; step < problem.steps; ++step) {
            update<<<blocks, threads>>>(current, next, problem.nx, problem.ny, problem.nz,
                                       problem.n, gray_scott_parameters<float>);
            check(cudaGetLastError());
            std::swap(current, next);
        }
        check(cudaDeviceSynchronize());
        const auto elapsed = std::chrono::steady_clock::now() - start;

        check(cudaMemcpy(host.data(), current, bytes, cudaMemcpyDeviceToHost));
        problem.save(host);
        print_solver_time(elapsed);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
