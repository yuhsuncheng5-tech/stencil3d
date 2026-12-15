#include "baseline_io.hpp"
#include "reference_step.hpp"

namespace {

template <bool RoundToFloat>
void solve(const Problem& problem, std::vector<double>& current, std::vector<double>& next) {
    const std::size_t sy = problem.nx;
    const std::size_t sz = sy * problem.ny;
    for (int step = 0; step < problem.steps; ++step) {
        const double* u = current.data();
        const double* v = u + problem.n;
        double* next_u = next.data();
        double* next_v = next_u + problem.n;
#ifdef _OPENMP
#pragma omp parallel for collapse(2) schedule(static)
#endif
        for (int z = 1; z < problem.nz - 1; ++z) {
            for (int y = 1; y < problem.ny - 1; ++y) {
                const std::size_t row = std::size_t(z) * sz + std::size_t(y) * sy;
                for (std::size_t i = row + 1; i < row + sy - 1; ++i) {
                    reference_step::update<RoundToFloat>(u, v, next_u[i], next_v[i], i, sy, sz);
                }
            }
        }
        current.swap(next);
    }
}

}  // namespace

int main(int argc, char** argv) {
    try {
        const Problem problem(argc, argv, true);
        auto current = problem.load<double>();
        auto next = current;
        const auto start = std::chrono::steady_clock::now();
        if (problem.precision == "fp32") {
            solve<true>(problem, current, next);
        } else {
            solve<false>(problem, current, next);
        }
        const auto elapsed = std::chrono::steady_clock::now() - start;
        problem.save(current);
        print_solver_time(elapsed);
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
