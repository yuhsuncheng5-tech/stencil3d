# Stencil3D

**High-Performance 3D Reaction-Diffusion Solver**

Stencil3D uses a 3D S7 stencil and fused Gray–Scott reaction updates on two fields. The parallel programming project studies multicore CPU, single GPU, and staged CPU–GPU implementations on one node.

Read the [Traditional Chinese specification](SPEC.pdf) or the [English specification](SPEC.md).

## Build and run the baselines

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py run --backend sequential --suite smoke
python3 benchmark/runner.py run --backend gpu --suite smoke
```

`sequential` is native scalar FP32. `gpu` selects a CUDA kernel automatically. Use `STENCIL_GPU_KERNEL=naive` for the original one-launch-per-step GPU baseline. The runner checks both fields against the FP64 reference. Use `-DSTENCIL_ENABLE_CUDA=OFF` for CPU-only builds. For RTX 5090, configure with `-DCMAKE_CUDA_ARCHITECTURES=120` and a compatible CUDA toolkit. Pass `--exe` and `--reference-exe` for binaries in another build directory.

The full suite contains 54 regular, irregular, asymmetric, and long-running grid-and-step combinations. The largest regular grid is 768³. Cache files are generated in `data/gray-scott`. Results under `validation/` are historical runs of the earlier heat-equation solver. Gray–Scott uses a new two-field binary format and produces its own results in `results/gray-scott`.

## 2.5D streaming and temporal blocking

The `gpu` executable defaults to `STENCIL_GPU_KERNEL=auto`. The dispatcher chooses naive or the 32×8 three-stage streaming kernel from the grid and step count, using Bz=4 for large single-step grids and a shape-aware cost model for Bz=8 or 16 on multistep grids. The current model is calibrated on RTX 5090 and uses a fixed wave size of 680. Set `STENCIL_GPU_KERNEL=naive`, `streaming`, `temporal2`, or `b1`–`b4` / `c1`–`c4` to choose a kernel explicitly. Set `STENCIL_GPU_BZ` to 4, 8, or 16 to override the chunk for a tiled kernel. Explicit tiled modes default to Bz=8.

The temporal kernel reads a radius-two dependency region for both fields. It keeps three old-time planes and three intermediate planes in shared memory, preserves the physical faces in the intermediate time level, and commits only the two-step core. A final single step uses the streaming kernel when needed.

The RTX 5090 default uses `c1-trim` for tiled launches, including its single-step path for odd tails. Explicit `c1` and `temporal2` still select the original C1 arithmetic for comparison. The following variants keep C1's tile and three stages.

| Mode | Intermediate rows | Old plane pitch (floats) | Global load |
| --- | --- | ---: | --- |
| `c1-row` | One warp per row, two extra lanes for edges | 36 | Linear |
| `c1-row37` | Same as c1-row | 37 | Linear |
| `c1-split` | Linear | 36 | Separate core and halo |
| `c1-both` | Same as c1-row | 37 | Separate core and halo |
| `c1-group` | Warp 2 computes all 20 edge points | 37 | Separate core and halo |
| `c1-group36` | Warp 2 computes all 20 edge points | 36 | Separate core and halo |
| `c1-halo` | Same as c1-group | 37 | Warps 4 and 5 each load 24 halo points |
| `c1-halo-fma` | Same as c1-halo, with paired Laplacian and fused updates | 37 | Same as c1-halo |
| `c1-trim` | Same FMA math, skipping four unused intermediate corners | 37 | Warps 4 and 5 each load 18 side points |

The two halo modes split the 12 old-plane rows evenly across two warps for T=2. Each warp writes four columns per row. Their relative shared banks are `5*r + {0,1,2,3}` for rows 0 through 5. The FMA mode changes FP32 rounding for both the two-step kernel and the final single step. Compare its output against the FP64 reference, especially on long runs.

The `c1-trim` experiment restricts the old XY plane to points within Manhattan distance two of the 32×8 core. It loads 420 of 432 positions and computes 336 of 340 intermediate points. The remaining positions are never read. The single-step tail is unchanged from `c1-halo-fma`.

Set `STENCIL_GPU_PAD=1` to round device row strides up to 32 floats for tiled kernels. Files retain the compact layout. The reported `TIME_MS` excludes input packing and output unpacking. Include those costs separately when comparing layouts. Run `python3 benchmark/test_gpu_streaming.py --c1-variants` to exercise the nine variants with padding.

```bash
python3 benchmark/test_gpu_streaming.py
STENCIL_GPU_KERNEL=temporal2 STENCIL_GPU_BZ=8 python3 benchmark/runner.py run \
  --backend temporal2 --exe build/gpu --suite gpu_representative --repeat 5 \
  --results results/gray-scott/temporal2-bz8.json
```

The correctness gate uses independent FP64 answers and nonuniform fixed faces on small grids, including partial tiles, zero steps, and odd tails. The `gpu_representative` suite selects ten of the 54 cases for larger comparisons.

## GPU4 campaign

Run the upload commands from WSL. The archive includes the current solver and benchmark source files.

```bash
cd /path/to/stencil3d
: "${GPU4_HOST:?Set GPU4_HOST to your SSH user@host}"
: "${GPU4_PORT:?Set GPU4_PORT to your SSH port}"
archive="stencil3d-gpu4-$(date +%Y%m%d-%H%M%S).zip"
python3 benchmark/gpu4_campaign.py pack --output "build/$archive" &&
scp -P "$GPU4_PORT" "build/$archive" "$GPU4_HOST":~/ &&
ssh -p "$GPU4_PORT" "$GPU4_HOST" bash -s -- "$archive" <<'GPU4'
set -euo pipefail
work=$(mktemp -d "$HOME/stencil3d-5090.XXXXXX")
python3 -m zipfile -e "$HOME/$1" "$work"
cd "$work"
out="$work/run"
mkdir -p "$out"
nohup python3 -u benchmark/gpu4_campaign.py run --out "$out" \
  >> "$out/controller.log" 2>&1 < /dev/null &
pid=$!
printf '%s\n' "$pid" > "$out/controller.pid"
sleep 1
if ! kill -0 "$pid" 2>/dev/null; then
  cat "$out/controller.log"
  exit 1
fi
printf 'PID %s\nRun %s\nLog %s/controller.log\n' "$pid" "$out" "$out"
GPU4
```

The controller builds on a Slurm worker with one RTX 5090 and one CPU, then runs the two independent shards of the `T=2` correctness gate. Both shards must pass before the ten representative cases are prepared and scanned. Each case runs naive, T=1 streaming, and T=2 temporal blocking, with Z chunks 4, 8, and 16 for the tiled kernels. Each configuration uses one warmup and five measured solves from the same initial state, writes a single candidate file, and checks it against the cached FP64 answer.

GPU4 must provide Python 3, a C++17 host compiler, and a CUDA toolkit for `sm_120`. The benchmark scripts use the Python standard library. The controller defaults to partition `nvidia` and GRES `gpu:nvidia:1`. The batch script checks the active `nvcc` for `sm_120` support, then checks available CUDA modules if needed. Use `--cuda-module` to select a specific module. If GPU4 uses different partition or GRES identifiers, set them with `--partition` or `--gres` on a new run.

Jobs request `00:05:00` and use a 278-second soft deadline. The controller counts all outstanding jobs under the account, including other projects, and polls every three seconds to refill available slots. Completed tasks have atomic records. Resume an interrupted controller with `resume --out /path/to/run` after the old controller exits. To apply a controller repair, first wait for its outstanding Slurm jobs to finish, then update the required scripts and use the same resume command. For a failed build, add `--retry-build` to archive the failed build and blocked records under `controller-backups` and submit a new build. A CUDA module override is allowed before the first successful build.

On GPU4, use `squeue -u "$USER"` and `tail -f /path/to/run/controller.log` to watch progress. The run directory contains `controller.pid`, `summary.csv`, `verdict.json`, per-job Slurm logs under `batches/`, and retained outputs and logs under `attempts/`. The default sweep generates about 22.5 GiB of inputs, references, and candidate outputs before logs or retries.

The full layout matrix uses `run --suite full --layout-matrix --scratch-dir /path/to/empty/scratch --out /path/to/run`. It tests naive and B1 through C4 at Z chunks 4, 8, and 16 for all 54 cases. The six single-step cases run first and exercise each layout's one-step path. Timing still includes the solver only. The matrix checks its independent GPU FP64 implementation against the CPU FP64 reference in the correctness gate. Scan jobs compare their final FP32 array in memory against the current case's FP64 file. Generated arrays use a fresh compute-node scratch directory and are released after that case finishes. The controller retains timing and accuracy records, reference hashes, and per-job logs. Allocate at least 11 GiB of free storage for scratch on the requested node, which defaults to `gpu4`.
