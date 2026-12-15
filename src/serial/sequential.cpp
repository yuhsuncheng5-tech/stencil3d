#include "baseline_io.hpp"
#include "stencil.hpp"

int main(int argc, char** argv) {
    try {
        const Problem problem(argc, argv);
        auto current = problem.load<float>();
        auto next = current;
        const std::size_t sy = problem.nx;
        const std::size_t sz = sy * problem.ny;
        const auto parameters = gray_scott_parameters<float>;

        const auto start = std::chrono::steady_clock::now();
        for (int step = 0; step < problem.steps; ++step) {
            const float* u = current.data();
            const float* v = u + problem.n;
            float* next_u = next.data();
            float* next_v = next_u + problem.n;
            for (int z = 1; z < problem.nz - 1; ++z) {
                for (int y = 1; y < problem.ny - 1; ++y) {
                    const std::size_t row = std::size_t(z) * sz + std::size_t(y) * sy;
                    for (std::size_t i = row + 1; i < row + sy - 1; ++i) {
                        gray_scott_step(u, v, next_u[i], next_v[i], i, sy, sz, parameters);
                    }
                }
            }
            current.swap(next);
        }
        const auto elapsed = std::chrono::steady_clock::now() - start;
        problem.save(current);
        print_solver_time(elapsed);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
