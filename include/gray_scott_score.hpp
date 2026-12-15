#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace gray_scott_score {

struct Metrics {
    double rmse, rms_reference, rms_limit, max_error, max_limit, err_tol;
};

inline bool compare_field(std::istream& expected, const float* actual, std::size_t n,
                          std::vector<double>& chunk, Metrics& result) {
    constexpr double rtol = 2e-5, atol = 1.5e-4, l2_atol = 2e-6;
    double squared_error = 0.0, squared_reference = 0.0, max_error = 0.0, max_reference = 0.0;
    for (std::size_t offset = 0; offset < n; offset += chunk.size()) {
        const auto count = std::min(n - offset, chunk.size());
        if (!expected.read(reinterpret_cast<char*>(chunk.data()), count * sizeof(double))) {
            throw std::runtime_error("could not read FP64 judge input");
        }
        double sum_error = 0.0, sum_reference = 0.0;
        for (std::size_t i = 0; i < count; ++i) {
            const double target = chunk[i], observed = actual[offset + i];
            if (!std::isfinite(target) || !std::isfinite(observed)) return false;
            const double difference = std::abs(observed - target);
            sum_error += difference * difference;
            sum_reference += target * target;
            max_error = std::max(max_error, difference);
            max_reference = std::max(max_reference, std::abs(target));
        }
        squared_error += sum_error;
        squared_reference += sum_reference;
    }
    const double rmse = std::sqrt(squared_error / n);
    const double rms_reference = std::sqrt(squared_reference / n);
    const double rms_limit = l2_atol + rtol * rms_reference;
    const double max_limit = atol + rtol * max_reference;
    result = {rmse, rms_reference, rms_limit, max_error, max_limit,
              std::max(rmse / rms_limit, max_error / max_limit)};
    return true;
}

inline void print(const char* reference, const float* actual, std::size_t n) {
    std::ifstream expected(reference, std::ios::binary | std::ios::ate);
    if (expected.tellg() != std::streamoff(2 * n * sizeof(double))) {
        throw std::runtime_error("invalid FP64 judge input size");
    }
    expected.seekg(0);
    std::vector<double> chunk(std::min<std::size_t>(n, 1 << 20));
    std::array<Metrics, 2> result{};
    const std::array<const char*, 2> names{"u_", "v_"};
    for (std::size_t field = 0; field < result.size(); ++field) {
        if (!compare_field(expected, actual + field * n, n, chunk, result[field])) {
            std::cout << "SCORE_JSON={\"status\":\"WA\",\"reason\":\"nonfinite\",\"field\":\""
                      << names[field][0] << "\"}\n";
            return;
        }
    }

    const double worst = std::max(result[0].err_tol, result[1].err_tol);
    std::cout << std::setprecision(17) << "SCORE_JSON={\"status\":\"" << (worst <= 1.0 ? "AC" : "WA")
              << "\",\"err_tol\":" << worst;
    for (std::size_t field = 0; field < result.size(); ++field) {
        const auto& m = result[field];
        const auto prefix = names[field];
        std::cout << ",\"" << prefix << "err_tol\":" << m.err_tol
                  << ",\"" << prefix << "rmse\":" << m.rmse
                  << ",\"" << prefix << "rms_limit\":" << m.rms_limit
                  << ",\"" << prefix << "max_abs\":" << m.max_error
                  << ",\"" << prefix << "max_limit\":" << m.max_limit
                  << ",\"" << prefix << "relative_l2\":";
        if (m.rms_reference) {
            std::cout << m.rmse / m.rms_reference;
        } else if (m.rmse == 0.0) {
            std::cout << 0;
        } else {
            std::cout << "null";
        }
    }
    std::cout << "}\n";
}

}  // namespace gray_scott_score
