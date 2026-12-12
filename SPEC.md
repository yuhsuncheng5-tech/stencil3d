# Stencil3D

**High-Performance 3D Reaction-Diffusion Solver**

Parallel Programming Final Project · Specification v3.0

## 1. Scope

Solve the same three-dimensional Gray–Scott system with a multicore CPU backend, a single CUDA GPU backend, and a staged CPU–GPU backend on one node. The research question is how architecture-aware spatiotemporal blocking reduces data movement for a coupled two-field stencil. All backends share the numerical contract, test cases, timing, and judge.

| Owner | First optimization milestone | Main research target |
|---|---|---|
| A · Multicore CPU | OpenMP, SIMD, fused updates, cache blocking | Two-field wavefront diamond blocking, compared with overlapped tiles |
| B · Single GPU | Fused kernel, 2.5D tiling, register sliding window | Hybrid register/shared-memory temporal blocking and profile-guided dispatch |
| C · Staged CPU–GPU | Synchronous handoff between CPU and GPU tile stages | Host-resident tiling, tuned CPU/GPU work split and temporal depth |

The scalar C++ and naive CUDA implementations are the shared FP32 baselines. Optimized kernels and the staged CPU–GPU solver are project milestones. Profile on the assigned hardware within the actual CPU, GPU, and job-time allocation. Record the allocated CPU core count and usable GPU memory.

## 2. Numerical contract

The Gray–Scott model evolves two scalar fields, $U$ and $V$.

$$
\partial_t U = D_U \nabla^2 U - UV^2 + F(1-U), \qquad
\partial_t V = D_V \nabla^2 V + UV^2 - (F+k)V.
$$

Let $S(W)$ be the sum of the six distance-one axial neighbors of $W$ and let $r_W = D_W\Delta t/h^2$. Forward Euler uses the 3D S7 Laplacian to advance both fields.

$$
\begin{aligned}
q &= U^n (V^n)^2, \\
U^{n+1} &= U^n + r_U[S(U^n)-6U^n] + \Delta t[F(1-U^n)-q], \\
V^{n+1} &= V^n + r_V[S(V^n)-6V^n] + \Delta t[q-(F+k)V^n].
\end{aligned}
$$

| Parameter | Benchmark value |
|---|---:|
| Grid spacing $h$ and time step $\Delta t$ | 1 each |
| Diffusion $D_U$, $D_V$ | 0.16, 0.08 |
| Feed $F$ and kill $k$ | 0.035, 0.062 |

Both updates read the same old time level. Initialize both time buffers with the input, write both interior fields, and swap the buffer pairs after a timestep. Preserve the initial values of both fields on the outermost layer of all six physical faces. Subdomain interfaces exchange halo values at the correct time level. Execute exactly the requested step count, including zero steps. Baselines use FP32 state and arithmetic; each backend may use its usual FP32 FMA contraction. The update has no clipping or early termination. The linear diffusion bound $r_W \le 1/6$ is a check on the diffusion terms. The coupled explicit update is validated on the benchmark parameters and long runs.

![Six axial neighbors of the S7 stencil](docs/figures/stencils.svg)

### Deterministic benchmark input

The background is $(U,V)=(1,0)$. For each axis of length $d$, the center box satisfies $|i-\lfloor d/2\rfloor|<\max(1,\lfloor d/10\rfloor)$, where $i$ is the coordinate along that axis. Inside the box, set $(U,V)=(0.5-\eta,0.25+\eta)$. The generator derives $0\le\eta<0.02$ from the case seed and the 64-bit flat index and writes FP32 values. Files represent a prescribed initial condition for performance and correctness experiments.

## 3. Executable and file contract

```text
backend GS NX NY NZ STEPS INPUT OUTPUT fp32
```

- `GS` selects Gray–Scott with the fixed parameters above. All dimensions are at least 3 and `STEPS` is nonnegative.
- Let `N = NX * NY * NZ`. The file contains `N` values of `U` followed by `N` values of `V`, including physical boundaries. Each field has `x` contiguous and index `(z * NY + y) * NX + x`. Use 64-bit offsets. The binary is little-endian IEEE floating-point with no header.
- Input and candidate output are FP32, `8*N` bytes each. The reference also accepts `fp64` for `16*N` bytes of output. It always reads the same FP32 input.
- Print one `TIME_MS=<positive milliseconds>` after success. Include kernel launches, staging, host–device transfers **inside** the timestep or tile schedule, and final synchronization. Exclude allocation, initialization, file I/O, and one-time transfers outside the schedule. Exit nonzero on failure.

For integration between B and C, use `GridDesc` and `Region` in `include/stencil.hpp` for local strides, halo width, and half-open regions. Agree on the tile origin and global offsets, and pass separate old/new U and V pointers and the CUDA stream. The caller manages transfers, events, physical boundaries, and buffer parity. A temporal kernel reads a valid dependency region and writes only the requested tile core.

## 4. Implementations and optimization

### Scalar and naive CUDA baselines

The sequential baseline walks Z, Y, and contiguous X with one thread. The CUDA baseline uses 256 threads per block, a grid-stride loop, and one fused update kernel launch per timestep. One logical thread computes both fields at the same point from global-memory input and reuses $q$. Each implementation holds two generations of two fields. The CUDA data stays on the device between the initial upload and the final download.

### Multicore CPU

Parallelize independent spatial tiles with OpenMP and vectorize the contiguous X loop. Compare fused SIMD updates, tile sizes, alignment, affinity, and SoA versus alternative layouts. Use an overlapped temporal tile as a control before attempting wavefront diamond scheduling. Measure cache misses, DRAM traffic, and scaling from one core. MPI slabs and node scaling are extensions when allocations permit.

### Single GPU

| Kernel family | Main design variables |
|---|---|
| Direct fused SIMT | Launch geometry, coalescing, small-grid overhead |
| Shared-memory spatial tiling | XY/XYZ tile shape, halo loads, shared-memory footprint |
| 2.5D register streaming | Streaming axis, sliding window, registers per thread |
| Overlapped temporal tiling | Temporal depth, work on expanded halos, boundary and tail handling |
| Hybrid temporal blocking | Register/shared placement of both fields, pipeline stages, occupancy |

Compare separate diffusion/reaction kernels with the fused baseline if measuring fusion in isolation. Profile DRAM bytes, cache hit rates, registers, spills, shared-memory traffic, and occupancy. Use representative small, irregular, asymmetric, and long cases to choose which kernel families and configurations to retain. Tune tile shape and temporal depth within register and shared-memory limits, then dispatch by grid shape, working set, and step count. Persistent execution, deep software pipelines, and mixed-precision storage are optional research. Evaluate them against the same FP64 reference and retain the FP32 baseline.

### Staged CPU–GPU

Keep two global time levels in host RAM and use device buffers for one tile at a time. Start with depth $T=1$ and contiguous Z tiles. The CPU computes its assigned tiles, prepares both input fields for the remaining tiles, and dispatches them to B's kernel on one GPU. The GPU returns only the updated cores, which the CPU joins with its own results. Each tile reads the same old host time level and writes a disjoint core of the next time level. Swap host buffers only after every core is committed.

![Synchronous CPU and GPU tile handoff](docs/figures/halo.svg)

For a batch of depth $d=\min(T,\text{steps remaining})$, load each tile core plus a $d$-cell dependency margin in both fields, clipped to the global grid. Each local step shrinks the valid region by one cell where it meets another tile. Preserve fixed physical faces throughout. The same rules apply to CPU and GPU tiles. For a GPU tile with $E$ points in the expanded input and $I$ points returned in its core, the FP32 transport is $8E$ bytes H2D and $8I$ bytes D2H, excluding overhead. A GPU tile's two local time levels need up to $16E$ bytes before staging overhead.

Compare the synchronous handoff with pinned staging, configurable tile sizes and work shares, and optional double buffering to overlap adjacent tile transfers and computation. Measure CPU pack and compute, H2D/D2H, GPU kernel, commit, and end-to-end solver time. Compare with the CPU-only backend and the device-resident GPU backend when the workload fits. Keep the full host and reference RAM budgets explicit for grids beyond GPU memory.

![Example of two staged GPU tiles overlapped with separate buffers](docs/figures/overlap.svg)

## 5. Benchmark cases and memory

The 60 geometries and step counts are listed in `benchmark/cases.json`. The IDs carry over to the new workload. Caches and timings for the older heat-equation suite belong to that workload.

| Category | IDs | Geometry | Steps |
|---|---|---|---|
| Regular | R01–R24 | 32³, 64³, 128³, 256³, 512³, 768³ | 1, 10, 100, 101 |
| Irregular | I01–I12 | Six irregular shapes | 17, 65 |
| Asymmetric | A01–A12 | Six axis permutations | 10, 100 |
| Long | L01–L06 | 64³, 128³, 256³ | 500, 1000 |
| Capacity | C01–C06 | 1024³, 1536³, 2048×1024×2048 | 1, 10 |

Smoke has 6 cases, development 18, profiling 6, precision 9, scaling 9, and full 60. Use scaling for CPU thread counts and CPU/GPU work-share and transfer experiments. Full runs skip capacity cases by default. Use `--include-capacity` or select a capacity case explicitly after sizing the job.

| Shape | Two FP32 time levels | Two FP64 time levels | Cached input and FP64 answer |
|---|---:|---:|---:|
| 768³ | 6.75 GiB | 13.5 GiB | 10.125 GiB |
| 1024³ | 16 GiB | 32 GiB | 24 GiB |
| 1536³ | 54 GiB | 108 GiB | 81 GiB |
| 2048×1024×2048 | 64 GiB | 128 GiB | 96 GiB |

Allow additional working space for the candidate file, temporary cache files, program overhead, and staged GPU tiles. The device-resident baseline requires all four FP32 field arrays to fit on one GPU. The staged solver can target cases beyond device memory when host RAM holds both global FP32 time levels and the FP64 answer can be generated separately.

## 6. Correctness

The reference independently evaluates the two S7 Laplacians with FP64 arithmetic and keeps FP64 state for official comparisons. The optional `reference_omp` parallelizes its spatial loops. The reference's `fp32` mode rounds each time level to FP32 and is for diagnostics. The native scalar executable is the CPU performance baseline.

The judge checks exact lengths and finite values, then streams U and V separately. Both checks must pass for each field with reference values $w$ and error $e$.

$$
\operatorname{RMS}(e) \le 2\times10^{-6}+2\times10^{-5}\operatorname{RMS}(w),
\qquad
\max |e| \le 1.5\times10^{-4}+2\times10^{-5}\max |w|.
$$

`err_tol` is the worst error-to-limit ratio across both metrics and both fields. The absolute RMS term covers nearly zero fields. Relative L2 is also reported and is undefined for a zero reference norm with nonzero error. The tolerance is an engineering threshold for this workload. Check native FP32 results on the target GPU before freezing it across architectures. Cached file hashes track provenance and integrity. They do not decide numerical correctness.

Recommended independent checks include the $(1,0)$ equilibrium, a hand-calculated single interior point, exact boundary preservation, zero steps, odd and even steps, and the long cases that expose cumulative FP32 error.

## 7. Build and run

Use a little-endian host with C++17, CMake 3.16 or later, Python 3, and NumPy. CUDA requires a compatible toolkit and C++ host compiler. OpenMP is optional.

```bash
python3 -m pip install numpy
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py list
python3 benchmark/runner.py run --suite smoke
python3 benchmark/runner.py run --backend gpu --suite smoke
python3 benchmark/runner.py run --backend sequential --case L02 --repeat 5
```

The executables are `reference`, `reference_omp`, `sequential`, and `gpu` when CUDA is available. Use `-DSTENCIL_ENABLE_CUDA=OFF` for CPU-only builds or `-DCMAKE_CUDA_ARCHITECTURES=120` for RTX 5090 when the toolkit supports it. Pass `--exe` and `--reference-exe` for executables elsewhere, including multi-config build directories. To generate input alone, use `python3 benchmark/generate.py --case R01`.

Use `--reference-exe build/reference_omp` and set `OMP_NUM_THREADS` to the allocated core count for large references. The runner stores caches under `data/gray-scott` and JSON/CSV results under `results/gray-scott` by default. Use separate `--data` and `--results` paths for concurrent jobs. Use `--timeout` and `--reference-timeout` to fit the job allocation. Direct invocation preserves a candidate output for `python3 benchmark/judge.py REF CANDIDATE --n N`, with `N` the point count of one field. The runner's `summary` action prints a saved JSON result.

## 8. Experimental protocol

- Report the median of at least five timed runs after warmup. Record the hardware, allocation, compiler flags, case, precision, and timing scope. Use the same scope within each comparison. The runner labels wall-time fallback separately.
- Effective GStencil/s counts one **pair update** per interior point per timestep. Use `(NX-2)*(NY-2)*(NZ-2)*STEPS / seconds / 1e9` and exclude duplicated halo work.
- A single timestep that reads and writes each FP32 field once has an idealized traffic model of 16 bytes per pair update. A perfectly reused batch of depth $T$ amortizes that amount to $16/T$ before halo loads and redundant work. Compare the model with measured DRAM bytes.
- Establish the baseline and reference, measure spatial optimizations, then study temporal blocking. Report intermediate variants and resource constraints along with the fastest result. For CPU thread scaling hold global geometry fixed. For CPU–GPU experiments vary the CPU tile share and device tile depth at a fixed geometry first, then increase the working set across the device-memory limit.

## 9. Implementation references

- [GIRIH](https://github.com/ecrc/girih) and [Multicore-Optimized Wavefront Diamond Blocking](https://arxiv.org/abs/1410.3060)
- [AN5D](https://arxiv.org/abs/2001.01473) and [EBISU](https://arxiv.org/abs/2305.07390)
- [CUDA C++ Programming Guide](https://docs.nvidia.com/cuda/cuda-c-programming-guide/)
