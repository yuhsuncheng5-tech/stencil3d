#!/usr/bin/env bash
set -euo pipefail

export STENCIL_BATCH_START=$(date +%s)
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1

out=$1
batch=$2
cuda_module=${3:-}

supports_rtx5090() {
    local codes
    command -v nvcc >/dev/null 2>&1 &&
        codes=$(nvcc --list-gpu-code 2>/dev/null) &&
        grep -Eq '(^|[[:space:],])sm_120([[:space:],]|$)' <<<"$codes"
}

init_modules() {
    if ! type module >/dev/null 2>&1; then
        for path in /etc/profile.d/lmod.sh /etc/profile.d/modules.sh; do
            if [[ -r "$path" ]]; then
                source "$path"
                break
            fi
        done
    fi
    if ! type module >/dev/null 2>&1; then
        echo "No nvcc with sm_120 support found and the module command is unavailable" >&2
        return 1
    fi
}

if [[ -n "$cuda_module" ]] || ! supports_rtx5090; then
    set +u
    init_modules
    if [[ -n "$cuda_module" ]]; then
        module load "$cuda_module"
    else
        mapfile -t candidates < <(
            module -t avail cuda 2>&1 |
                awk '$1 ~ /^[Cc][Uu][Dd][Aa]\/[^[:space:]()]+$/ {print $1}' |
                sort -Vru
        )
        for candidate in "${candidates[@]}"; do
            if (module load "$candidate" >/dev/null 2>&1 && supports_rtx5090); then
                module load "$candidate"
                cuda_module=$candidate
                break
            fi
            echo "CUDA module $candidate does not provide a usable sm_120 compiler"
        done
    fi
    set -u
fi
if ! supports_rtx5090; then
    echo "No CUDA compiler with sm_120 support found. Check 'module spider cuda' and pass --cuda-module." >&2
    exit 1
fi
echo "CUDA compiler: $(command -v nvcc) (module ${cuda_module:-inherited})"
exec python3 -u benchmark/gpu4_worker.py batch --out "$out" --batch "$batch"
