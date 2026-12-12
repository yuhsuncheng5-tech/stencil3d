#include "baseline_io.hpp"
#include "stencil.hpp"

namespace {

double laplacian(const double* field, std::size_t i, std::size_t sy, std::size_t sz) {
    const double twice_center = 2.0 * field[i];
    return (field[i - 1] + field[i + 1] - twice_center)
         + (field[i - sy] + field[i + sy] - twice_center)
         + (field[i - sz] + field[i + sz] - twice_center);
}

template <bool RoundToFloat>
void solve(const Problem& problem, std::vector<double>& current, std::vector<double>& next) {
    const std::size_t sy = problem.nx;
    const std::size_t sz = sy * problem.ny;
    const auto parameters = gray_scott_parameters<double>;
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
                    const double reaction = u[i] * (v[i] * v[i]);
                    const double du = parameters.diffusion_u * laplacian(u, i, sy, sz)
                                    - reaction + parameters.feed * (1.0 - u[i]);
                    const double dv = parameters.diffusion_v * laplacian(v, i, sy, sz)
                                    + reaction - (parameters.feed + parameters.kill) * v[i];
                    next_u[i] = RoundToFloat ? double(float(u[i] + du)) : u[i] + du;
                    next_v[i] = RoundToFloat ? double(float(v[i] + dv)) : v[i] + dv;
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
