#include "baseline_io.hpp"
#include "reference_step.hpp"

#include <cuda_runtime.h>
#include <utility>

namespace {

void check(cudaError_t result) {
    if (result != cudaSuccess) throw std::runtime_error(cudaGetErrorString(result));
}

struct Buffer {
    double* data = nullptr;

    explicit Buffer(std::size_t elements) {
        check(cudaMalloc(reinterpret_cast<void**>(&data), elements * sizeof(double)));
    }
    ~Buffer() { cudaFree(data); }
    Buffer(const Buffer&) = delete;
    Buffer& operator=(const Buffer&) = delete;
};

__global__ void reference_update(const double* current, double* next, GridDesc grid, std::size_t n) {
    const auto stride = std::size_t(gridDim.x) * blockDim.x;
    for (std::size_t i = std::size_t(blockIdx.x) * blockDim.x + threadIdx.x; i < n; i += stride) {
        const auto x = i % grid.stride_y;
        const auto y = (i / grid.stride_y) % grid.ny;
        const auto z = i / grid.stride_z;
        if (x == 0 || x == grid.nx - 1 || y == 0 || y == grid.ny - 1 || z == 0 || z == grid.nz - 1) {
            continue;
        }
        reference_step::update<false>(current, current + n, next[i], next[n + i], i,
                                      grid.stride_y, grid.stride_z);
    }
}

void upload(const Problem& problem, double* device) {
    std::ifstream input(problem.input, std::ios::binary | std::ios::ate);
    if (input.tellg() != std::streamoff(problem.elements() * sizeof(float))) {
        throw std::runtime_error("invalid FP32 reference input size");
    }
    input.seekg(0);
    std::vector<float> source(std::min<std::size_t>(problem.elements(), 1 << 20));
    std::vector<double> converted(source.size());
    for (std::size_t offset = 0; offset < problem.elements(); offset += source.size()) {
        const auto count = std::min(source.size(), problem.elements() - offset);
        if (!input.read(reinterpret_cast<char*>(source.data()), count * sizeof(float))) {
            throw std::runtime_error("could not read FP32 reference input");
        }
        std::copy_n(source.data(), count, converted.data());
        check(cudaMemcpy(device + offset, converted.data(), count * sizeof(double), cudaMemcpyHostToDevice));
    }
}

void download(const Problem& problem, const double* device) {
    std::ofstream output(problem.output, std::ios::binary);
    std::vector<double> chunk(std::min<std::size_t>(problem.elements(), 1 << 20));
    for (std::size_t offset = 0; offset < problem.elements(); offset += chunk.size()) {
        const auto count = std::min(chunk.size(), problem.elements() - offset);
        check(cudaMemcpy(chunk.data(), device + offset, count * sizeof(double), cudaMemcpyDeviceToHost));
        if (!output.write(reinterpret_cast<const char*>(chunk.data()), count * sizeof(double))) {
            throw std::runtime_error("could not write FP64 reference output");
        }
    }
    output.close();
    if (!output) throw std::runtime_error("could not finish FP64 reference output");
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Problem problem(argc, argv, true);
        if (problem.precision != "fp64") throw std::runtime_error("GPU reference requires fp64 output");
        const Buffer first(problem.elements()), second(problem.elements());
        auto* current = first.data;
        auto* next = second.data;
        upload(problem, current);
        check(cudaMemcpy(next, current, problem.elements() * sizeof(double), cudaMemcpyDeviceToDevice));
        constexpr int threads = 256;
        const int blocks = int(std::min<std::size_t>((problem.n + threads - 1) / threads, 65535));
        const auto nx = std::uint64_t(problem.nx);
        const GridDesc grid{problem.nx, problem.ny, problem.nz, nx, nx * problem.ny, 0};
        for (int step = 0; step < problem.steps; ++step) {
            reference_update<<<blocks, threads>>>(current, next, grid, problem.n);
            check(cudaGetLastError());
            std::swap(current, next);
        }
        check(cudaDeviceSynchronize());
        download(problem, current);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
