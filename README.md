# Stencil3D

**High-Performance 3D Reaction-Diffusion Solver**

Stencil3D uses a 3D S7 stencil and fused Gray–Scott reaction updates on two fields. The parallel programming project studies multicore CPU, single GPU, and staged CPU–GPU implementations on one node.

Read the [Traditional Chinese specification](SPEC.pdf) or the [English specification](SPEC.md).

## Build and run the baselines

```bash
python3 -m pip install numpy
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py run --backend sequential --suite smoke
python3 benchmark/runner.py run --backend gpu --suite smoke
```

`sequential` is native scalar FP32. `gpu` is the fused native FP32 CUDA baseline with one kernel launch per step. The runner checks both fields against the FP64 reference. Use `-DSTENCIL_ENABLE_CUDA=OFF` for CPU-only builds. For RTX 5090, configure with `-DCMAKE_CUDA_ARCHITECTURES=120` and a compatible CUDA toolkit. Pass `--exe` and `--reference-exe` for binaries in another build directory.

The full suite contains 54 regular, irregular, asymmetric, and long-running grid-and-step combinations. The largest regular grid is 768³. Cache files are generated in `data/gray-scott`. Results under `validation/` are historical runs of the earlier heat-equation solver. Gray–Scott uses a new two-field binary format and produces its own results in `results/gray-scott`.
