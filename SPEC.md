# Stencil3D — Project Specification
Version 2.0 (S7 only) | Parallel Programming Final Project

## 1. Scope and responsibilities
Implement the same explicit 3D diffusion solver on multi-core/multi-node CPU, one CUDA GPU, and two CUDA GPUs. The research question is how spatiotemporal blocking reduces data movement across memory hierarchies. Speedup is a hypothesis, not a requirement. Each member owns a backend and contributes baseline, optimized implementation, correctness tests, ablations and profiling.

| Owner | Main method | Platform |
|---|---|---|
| A | Wavefront Diamond Temporal Blocking | Nova, MPI + OpenMP |
| B | Register/shared-memory hybrid temporal blocking (AN5D-inspired) | GPU4, one RTX 5090 |
| C | Wide-halo temporal blocking + communication overlap | GPU4, two RTX 5090 |

GPU4 allocation limit: two GPUs and four allocated CPUs per job; verify physical core binding, job duration and concurrent job limits before submitting. Nova allocation and GPU peer access remain unverified. Do not assume NVLink or access to all host cores. Use `sinfo`, `scontrol show job`, `lscpu`, `nvidia-smi topo -m`, and a peer-access probe inside an allocation.

## 2. Numerical contract
All backends use Jacobi (out-of-place) updates on a uniform Cartesian grid. The underlying equation is u_t = alpha * Laplacian(u). Let r = alpha*dt/h^2 = 0.1. For every interior point, compute the weighted sum of old values using the following coefficients. All coefficients are fixed; no in-place Gauss-Seidel updates.

$$u^{n+1}_{i,j,k}=0.4u^n_{i,j,k}+0.1\sum_{q\in N_1}u^n_q$$

![S7](docs/figures/stencils.svg)

S7 reads the six axis neighbors at distance one. Stability requires $0\le r\le 1/6$; r=0.1. Freeze the outermost layer on all six physical faces to its initial value. The deterministic FP32 initial field is in [0,1), seed 42. Advance exactly the requested steps. Internal partition boundaries are not physical boundaries.

## 3. Shared backend interface
Executable protocol (all backends):
```
backend OP NX NY NZ STEPS INPUT OUTPUT fp32
```
OP must be S7. Dimensions are X,Y,Z. Input and output are raw little-endian IEEE FP32, x contiguous, index = (z*NY+y)*NX+x, no header, including fixed boundaries. The reference accepts fp64 output and reads the same FP32 input. Use 64-bit offsets. Output must be the final global field in original order. Exit nonzero on failure. Print `TIME_MS=<positive milliseconds>` once, measuring solver only: include all time steps, halo exchange, packing and synchronization; exclude file I/O, initialization, allocation and initial/final host-device copies. Synchronize before stopping the timer. Report end-to-end time separately if desired. Runner falls back to wall time if timing is absent; do not compare mixed timing scopes. STENCIL_DEVICES is set by the runner (1 or 2). MPI launchers may be wrapped in an executable shell script forwarding all arguments. Only one rank writes output and timing.

Local GPU interface (team contract; implement in GPU backend): GridDesc and Region in include/stencil.hpp describe strides in elements, allocated local dimensions and halo width. Regions are half-open local coordinates. Agree on halo origin and global offsets before integration. Suggested functions `stencil_step(in,out,grid,region,op,stream)` and `stencil_temporal(in,out,grid,region,op,steps,stream)`. Temporal calls require valid input dependency cones and write only the requested valid region. Caller manages buffer parity, events and physical boundaries. C may use B's naive kernel before optimization is complete.

## 4. CPU roadmap
Required: serial baseline; OpenMP static spatial decomposition; MPI slab decomposition with nonblocking halo exchange; aligned x-major layout, SIMD and spatial cache blocking; overlapped temporal tiles. Main research: wavefront diamond blocking, compare with redundant overlapped tiles, tune thread groups and temporal depth. Low-level experiments: compiler vectorization versus AVX2/AVX-512 intrinsics, FMA, unroll, cache tile dimensions, padding, affinity, static versus dynamic scheduling, non-temporal stores (may hurt reuse). Optional: heterogeneous core scheduling, FP64 and reduced-precision storage. Measure DRAM bytes, cache misses, SIMD throughput and MPI wait time. Compare 1 core, multiple cores and multiple nodes where permitted. Keep a spatial-only fallback.

## 5. Single GPU roadmap
Required: naive coalesced Jacobi; 3D shared tile baseline; 2.5D XY-plane tile with Z streaming; register sliding window; overlapped multi-step temporal tile. Main research: AN5D-inspired register/shared-memory reuse; optional EBISU-inspired deeper temporal blocking. Do not require full paper framework reproduction.

| Layer | Candidates |
|---|---|
| Global memory | scalar/float2/float4, aligned coalescing, L2 reuse |
| Global to shared | synchronous vs cp.async, one/two stages |
| Shared | XY tiles 32x4, 32x8, 32x16; halo load; padding/swizzle |
| Registers | Z sliding window, unroll, 1/2/4 outputs per thread |
| Warp | shuffle for X neighbors, compare shared loads |
| Scheduling | 128/256/512 threads, register pressure, occupancy |
| Temporal | depths 1/2/4/8, shrinking valid region, redundant work |
| Precision | FP32 required; FP16/BF16 storage + FP32 arithmetic optional |

Use profiling to select candidates rather than exhaustive Cartesian search. Measure DRAM bytes/update, L2 hit rate, shared bank conflicts, registers/thread, occupancy and stall reasons. Tensor Core mapping is optional only after evidence of a compute bottleneck. Reduced precision is a separate experiment, not a replacement for FP32 correctness. Final output remains FP32; report error against FP64 reference at 10/100/500 steps. No relaxed official tolerance.

## 6. Multi-GPU roadmap
Required: two-device Z slab decomposition, synchronous host-staged halo exchange, pinned buffers, asynchronous copies and events, interior/boundary overlap. Main research: wide halo with temporal depth T, partition orientation and communication-aware scheduling. For radius R, exchange R*T layers before advancing T steps independently; shrink the valid region each step, including remainder steps. For a Z slab the halo is contiguous in x-major layout. Never overwrite a send buffer before transfer completes. Exchange the correct time level, not stale halos. Use a single-GPU kernel from B and separate orchestration.

Optional: CUDA P2P if supported, NCCL send/recv or CUDA-aware MPI, double-buffered halo, pipeline, X/Y partitions with packing, unequal partition, reduced-precision halo (separate accuracy experiment). Do not require all transports. Measure bidirectional bandwidth and latency, packing, exposed communication, total solver time and strong/weak scaling. Wide halos reduce message count, not necessarily bytes: model communication as messages*latency + bytes/bandwidth plus redundant work. Two GPUs permit 1-to-2 scaling only.

## 7. Benchmark design
GIRIH-inspired synthetic S7 suite. The exact 60 cases are in benchmark/cases.json. IDs are ordered by shape then step count within each category.

| Category | IDs | Shapes | Steps | Count |
|---|---|---|---|---:|
| Regular | R01–R24 | 32,64,128,256,512,768 cubed | 1,10,100,101 | 24 |
| Irregular | I01–I12 | Six irregular shapes in manifest | 17,65 | 12 |
| Asymmetric | A01–A12 | Six axis permutations in manifest | 10,100 | 12 |
| Long | L01–L06 | 64,128,256 cubed | 500,1000 | 6 |
| Capacity | C01–C06 | 1024 cubed,1536 cubed,2048x1024x2048 | 1,10 | 6 |

Smoke 6, development 18, full 60 (54 by default), profiling 6, precision 9, scaling 9. Capacity cases are opt-in. Largest cases require 32 GiB FP32 ping-pong, 64 GiB FP64 reference RAM, and 48 GiB cached input/reference disk before overhead. Not suitable for a single 32 GB GPU. Check allocation and disk space before generating large cases. No binary inputs are committed.

## 8. Correctness and judge
Reference uses double arithmetic and double state throughout, with optional OpenMP across independent spatial points. Candidate output is FP32. Judge streams chunks of up to 2^20 elements; checks exact byte length and finite values, then relative L2 <= 2e-5 and maximum absolute error <= 5e-5 + 2e-5*max(abs(reference)). These are provisional engineering tolerances, not proven error bounds; calibrate with independent FP32 implementations before freezing. ERR/TOL is the maximum of the two normalized errors. SHA-256 validates cached reference integrity and provenance; it is not a floating-point correctness criterion. Different precision or FMA order can change hashes. No hash-only acceptance. For independent numerical checks use constant-field preservation, a sine eigenmode with homogeneous boundaries for S7, and small-grid hand calculations. The provided runner uses reference comparison; analytical checks are team extensions.

## 9. Build and usage
Requirements: Linux little-endian host, C++17 compiler, CMake >=3.16, Python 3 and NumPy. OpenMP optional. CUDA/MPI backends are team implementations, not included in starter. Run from repository root.
```
python3 -m pip install numpy
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 4
python3 benchmark/runner.py list
python3 benchmark/generate.py --case R01
python3 benchmark/runner.py reference --case R01
python3 benchmark/runner.py run --backend serial --suite smoke
python3 benchmark/runner.py run --backend gpu --exe build/gpu --suite smoke
python3 benchmark/runner.py run --backend multi_gpu --exe build/multi_gpu --devices 2 --suite scaling
python3 benchmark/runner.py run --backend cpu --exe build/cpu --case R05 --repeat 5
python3 benchmark/runner.py summary
```
Use --reference-exe build/reference_omp with OMP_NUM_THREADS set to the allocated CPU count for large reference generation. Reference generation can exceed job time limits; prepare it separately. Use --data and --results to isolate concurrent jobs; never share writable cache/output directories concurrently. --timeout is candidate wall timeout (default 300s), --reference-timeout is reference wall timeout (default 3600s); set below actual allocation limits. TIMEOUT is not a performance failure threshold. --include-capacity enables C01–C06 in full. --case C01 also enables it explicitly. Runner emits JSON lines and writes JSON/CSV after each case. AC/WA/ERROR/TIMEOUT/SKIP_CAPACITY are explicit statuses. Candidate output is deleted after comparison. To preserve output, invoke backend directly and use `python3 benchmark/judge.py REF OUTPUT --n N`. Reference cache includes input, executable and generator fingerprints and output SHA-256. No parallel writes to one cache directory.

## 10. Experimental protocol
Report median of at least five independent runs after warmup (warmup separately), same case and precision, hardware allocation, compiler flags and timing scope. Effective GStencil/s = (NX-2R)*(NY-2R)*(NZ-2R)*steps / seconds / 1e9. Do not count redundant halo updates. Compare each optimization against previous version and naive baseline. Report DRAM bytes per effective update and measured bandwidth; S7 single-step idealized FP32 traffic is 8 bytes/update, not a universal bound with cache or temporal reuse. Strong scaling uses fixed global shape; weak scaling increases global volume with device count at fixed local volume (add paired runs outside official suite if needed). Report speedup and efficiency; compare CPU/GPU only on identical numerical contract. Record failed experiments and resource limitations.

## 11. Milestones and integration
Phase 0: shared contract, reference, smoke, naive backends. Phase 1: spatial optimization and halo baseline. Phase 2: SIMD/register reuse and overlap. Phase 3: temporal blocking on all platforms. Phase 4: diamond/AN5D-inspired/wide-halo tuning. Phase 5 optional: mixed precision, deeper blocking and transport comparisons. Commit source and small result summaries; exclude build/data/results by default. Use separate branches and pull requests; agree on interface changes before merging. Do not claim speedups until measured.

## 12. References
- StencilProbe: https://github.com/shoaibkamil/stencilprobe
- GIRIH: https://github.com/ecrc/girih
- Malas et al., Multicore-Optimized Wavefront Diamond Blocking: https://arxiv.org/abs/1410.3060
- AN5D, Automated Stencil Framework for High-Degree Temporal Blocking on GPUs: https://arxiv.org/abs/2001.01473
- EBISU, Revisiting Temporal Blocking Stencil Optimizations: https://arxiv.org/abs/2305.07390
- NVIDIA multi-GPU programming models: https://github.com/NVIDIA/multi-gpu-programming-models
- CUDA programming guide: https://docs.nvidia.com/cuda/cuda-c-programming-guide/
- NCCL user guide: https://docs.nvidia.com/deeplearning/nccl/user-guide/docs/
- Rodinia (optional application benchmark): https://rodinia.cs.virginia.edu/

These are implementation starting points, not claims of reproduced performance. External repositories and paper implementations have not been built or verified on the course cluster. Cite upstream code and respect its license if reused.


## 13. Algorithm guide (informative)
### Numerical update
For a uniform mesh, forward Euler applied to $u_t=\alpha\nabla^2u$ gives $u^{n+1}=u^n+r h^2\nabla_h^2u^n$, where $r=\alpha\Delta t/h^2=0.1$. S7 uses centered second differences along each axis. The normative weights in section 2 are unchanged.

![Stencil geometry](docs/figures/stencils.svg)

Jacobi reads only the previous time level. Initialize both buffers with the fixed boundary values, update the interior, then swap pointers. Never update in place.

![Ping-pong](docs/figures/pingpong.svg)

### CPU: spatial and temporal blocking
Spatial blocking visits small XYZ tiles so neighboring updates reuse cache lines; vectorize the contiguous X loop. Temporal blocking loads an expanded tile and advances several steps in cache. For radius R and depth T, expand by R*T, shrink the valid region by R per step, and commit only the final core. Overlapped tiles duplicate halo computation. Wavefront diamond blocking instead schedules space-time tiles in dependency order and shares intermediate boundaries; the diagram is a conceptual 1D slice, not the full GIRIH schedule. Compare against overlapped tiles before adding thread groups.

![Temporal dependency](docs/figures/temporal.svg)
![Diamond slice](docs/figures/diamond.svg)

### GPU: 2.5D and temporal blocking
Map threads to contiguous X and Y; stream Z planes. For S7 keep axial Z neighbors in registers and stage XY neighbors in shared memory. Synchronize before shared tile reuse. Compare against direct global loads because caches may already capture reuse. For temporal depth T, start with an expanded tile, compute shrinking regions and commit only the core. AN5D-inspired work reduces register/shared-memory pressure through plane streaming and data reuse; EBISU-inspired work explores deeper blocking even at lower occupancy. Neither label implies full reproduction. Measure redundant work, barriers, spills and DRAM traffic. FP16/BF16 storage converts to FP32 before arithmetic and rounds on storage; compare accumulated error and keep the official FP32 path.

![Sliding window](docs/figures/sliding.svg)

### Multi-GPU: communication avoidance
Split Z into slabs; exchange old-time halos before computing boundary points. With asynchronous transfers, compute independent interior while communication proceeds, wait on transfer events, then compute boundary and swap. For T steps exchange R*T layers and shrink the valid region at each step; physical boundary layers stay fixed. If the slab is too thin, reduce T. For one direction and plane area A, bytes per exchange = 4*A*R*T in FP32. Over K steps the total bytes are approximately 4*A*R*K (exact with remainder handling), while message count becomes ceil(K/T). Compare exposed communication and redundant computation, not just transfer time.

![Halo exchange](docs/figures/halo.svg)
![Overlap timeline](docs/figures/overlap.svg)

### Shared pseudocode
```text
initialize A and B with input
for each time block of depth d = min(T, remaining):
    obtain valid dependency region (halo width R*d)
    for s = 1..d:
        update shrinking valid interior from old buffer
        preserve physical boundaries; swap local buffers
    commit only owned output region
    advance time by d
```
For T=1 this is the baseline; tile-local buffers must not overwrite input needed by other tiles. The official benchmark and judge are unchanged. The synthetic suite measures throughput, not physical application accuracy; use independent smooth-field convergence tests separately.

**Reference smoke limitation:** fp32 mode uses double arithmetic with per-step FP32 rounding, not native FP32 arithmetic. Do not use its timing as the optimized CPU baseline.
