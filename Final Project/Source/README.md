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

See the [reproduction guide](../README.md) for the final 54-case matrix and its scoring protocol. The controller requires a matching Slurm cluster and local scratch storage.
