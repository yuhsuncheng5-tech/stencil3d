# Stencil3D v2.0 — S7 only
Start with [SPEC.pdf](SPEC.pdf) (Traditional Chinese) or [SPEC.md](SPEC.md) (English). This is a fresh project; old case IDs and cached outputs are incompatible.

```bash
python3 -m pip install numpy
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py list
python3 benchmark/runner.py run --suite smoke
```

60 defined cases; full skips six capacity cases unless `--include-capacity`. Generate only cases that fit RAM, GPU memory, disk and allocation time. CPU/GPU/multi-GPU directories are placeholders for team implementations. Reference FP32 mode rounds double arithmetic to FP32 each step; it is a correctness smoke path, not a native FP32 performance baseline. See SPEC for executable protocol and timing. Keep separate `--data` and `--results` for concurrent jobs. No large binary data is included.

## Native FP32 baselines (v2.1)
`src/serial/sequential.cpp` is scalar single-thread C++; `src/gpu/naive.cu` is a global-memory CUDA baseline (256 threads/block, grid-stride loop, one update per point per timestep). Both preserve fixed boundaries and use ping-pong buffers. Timing excludes allocation, initialization, file I/O and GPU transfers, but includes timestep launches and final synchronization. The original reference remains unchanged.

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py run --backend sequential --exe build/sequential --suite smoke --results results/sequential.json
python3 benchmark/runner.py run --backend gpu --exe build/gpu --suite smoke --results results/gpu.json
```
On RTX 5090 with a compatible CUDA toolkit, configure with `-DCMAKE_CUDA_ARCHITECTURES=120`. Without CUDA, CMake skips the GPU target. Use `-DSTENCIL_ENABLE_CUDA=OFF` for CPU-only builds. The GPU baseline is not a multi-GPU implementation. SPEC and case definitions remain unchanged.
