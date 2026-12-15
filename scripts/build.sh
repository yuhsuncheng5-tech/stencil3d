#!/usr/bin/env bash
# Build everything the CPU experiments need without CMake (GCC + OpenMP only).
#   scripts/build.sh                    -> build/{cpu,sequential,reference_omp,gen_input,judge,membw,test_api,libstencil_cpu.a}
#   MARCH=znver4 scripts/build.sh       -> override -march (default native; use znver4 if your GCC does not know znver5 yet)
#   EXTRA="-DST_VL=8" scripts/build.sh  -> extra flags for the CPU backend (-DST_LAP=0|2 for the vec kernel)
# Build on the compute node type you will run on (-march=native).
set -euo pipefail
cd "$(dirname "$0")/.."
CXX=${CXX:-g++}; MARCH=${MARCH:-native}; EXTRA=${EXTRA:-}
mkdir -p build
FLAGS="-std=gnu++17 -O3 -fno-math-errno -Iinclude -Isrc/cpu"
CPUF="$FLAGS -march=$MARCH -ffp-contract=fast -fopenmp $EXTRA"
$CXX $CPUF src/cpu/cpu.cpp -o build/cpu
$CXX $CPUF -DSTENCIL_CPU_NO_MAIN -c src/cpu/cpu.cpp -o build/stencil_cpu.o && ar rcs build/libstencil_cpu.a build/stencil_cpu.o
$CXX $CPUF -DSTENCIL_CPU_NO_MAIN tools/test_api.cpp src/cpu/cpu.cpp -o build/test_api
$CXX $FLAGS -fno-tree-vectorize -ffp-contract=off src/serial/sequential.cpp -o build/sequential
$CXX $FLAGS -fopenmp benchmark/reference.cpp -o build/reference_omp
$CXX $FLAGS -ffp-contract=off -fopenmp tools/gen_input.cpp -o build/gen_input
$CXX $FLAGS -fopenmp tools/judge.cpp -o build/judge
$CXX $FLAGS -march=$MARCH -fopenmp tools/membw.cpp -o build/membw
echo "built: $(ls build | tr '\n' ' ')"
