#pragma once

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <vector>

struct Problem {
    int nx, ny, nz, steps;
    std::size_t n;
    std::string input, output, precision;

    explicit Problem(int argc, char** argv, bool allow_fp64 = false) {
        if (argc != 9 || std::string(argv[1]) != "GS") {
            throw std::runtime_error(usage(allow_fp64));
        }
        precision = argv[8];
        if (precision != "fp32" && !(allow_fp64 && precision == "fp64")) {
            throw std::runtime_error(usage(allow_fp64));
        }
        nx = integer(argv[2]);
        ny = integer(argv[3]);
        nz = integer(argv[4]);
        steps = integer(argv[5]);
        if (nx < 3 || ny < 3 || nz < 3 || steps < 0) {
            throw std::runtime_error("invalid dimensions or step count");
        }
        constexpr auto max_points = std::min(
            std::size_t(std::numeric_limits<std::streamsize>::max()),
            std::numeric_limits<std::size_t>::max()) / (2 * sizeof(double));
        n = 1;
        for (int dimension : {nx, ny, nz}) {
            if (n > max_points / std::size_t(dimension)) {
                throw std::runtime_error("grid too large");
            }
            n *= dimension;
        }
        input = argv[6];
        output = argv[7];
    }

    std::size_t elements() const { return 2 * n; }

    template <typename Real>
    std::vector<Real> load() const {
        std::ifstream file(input, std::ios::binary | std::ios::ate);
        if (file.tellg() != std::streamoff(elements() * sizeof(float))) {
            throw std::runtime_error("cannot read input or invalid input size");
        }
        file.seekg(0);
        std::vector<Real> fields(elements());
        if constexpr (std::is_same_v<Real, float>) {
            read(file, fields.data(), fields.size());
        } else {
            std::vector<float> chunk(std::min(elements(), chunk_elements));
            for (std::size_t offset = 0; offset < elements(); offset += chunk.size()) {
                const auto count = std::min(chunk.size(), elements() - offset);
                read(file, chunk.data(), count);
                std::copy_n(chunk.data(), count, fields.data() + offset);
            }
        }
        return fields;
    }

    template <typename Real>
    void save(const std::vector<Real>& fields) const {
        std::ofstream file(output, std::ios::binary);
        if constexpr (std::is_same_v<Real, float>) {
            write(file, fields.data(), fields.size());
        } else {
            if (precision == "fp64") {
                write(file, fields.data(), fields.size());
            } else {
                std::vector<float> chunk(std::min(elements(), chunk_elements));
                for (std::size_t offset = 0; offset < elements(); offset += chunk.size()) {
                    const auto count = std::min(chunk.size(), elements() - offset);
                    std::copy_n(fields.data() + offset, count, chunk.data());
                    write(file, chunk.data(), count);
                }
            }
        }
        file.close();
        if (!file) {
            throw std::runtime_error("output write failed");
        }
    }

private:
    static constexpr std::size_t chunk_elements = 1 << 20;

    static const char* usage(bool allow_fp64) {
        return allow_fp64 ? "usage: solver GS NX NY NZ STEPS INPUT OUTPUT fp32|fp64"
                          : "usage: solver GS NX NY NZ STEPS INPUT OUTPUT fp32";
    }

    static int integer(const char* argument) {
        const std::string value(argument);
        std::size_t parsed;
        const int result = std::stoi(value, &parsed);
        if (parsed != value.size()) {
            throw std::runtime_error("invalid integer argument");
        }
        return result;
    }

    static void read(std::ifstream& file, float* data, std::size_t count) {
        while (count > 0) {
            const auto size = std::min(count, chunk_elements);
            if (!file.read(reinterpret_cast<char*>(data), size * sizeof(float))) {
                throw std::runtime_error("input read failed");
            }
            data += size;
            count -= size;
        }
    }

    template <typename Real>
    static void write(std::ofstream& file, const Real* data, std::size_t count) {
        while (count > 0) {
            const auto size = std::min(count, chunk_elements);
            if (!file.write(reinterpret_cast<const char*>(data), size * sizeof(Real))) {
                throw std::runtime_error("output write failed");
            }
            data += size;
            count -= size;
        }
    }
};

inline void print_solver_time(std::chrono::steady_clock::duration elapsed) {
    const double milliseconds = std::chrono::duration<double, std::milli>(elapsed).count();
    const double tick_ms = std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::duration(1)).count();
    std::cout << "TIME_MS=" << std::max(milliseconds, tick_ms) << '\n';
}
