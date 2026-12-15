#pragma once
// Multicore CPU backend: slab-update API for the CPU+GPU integration.
//
// Layout: element (x,y,z) of every field lives at x + y*stride_y + z*stride_z (dense: stride_y = NX,
// stride_z = NX*NY). One call advances the two fields by ONE time step on the interior points
// x in [1,NX-2], y in [r.y0,r.y1), z in [r.z0,r.z1) and reads/writes nothing else:
//   - it reads *_in on the slab plus one halo layer on each side (z_start-1 and z_end) and in X/Y,
//   - it writes *_out only inside the slab; boundary columns / rows / planes of *_out are NOT touched,
//     so the caller keeps them initialised (the benchmark initialises both buffers of a pair).
// Threads: the calling thread's OpenMP environment decides (OMP_NUM_THREADS, OMP_PROC_BIND=close,
// OMP_PLACES=cores). If the call is made from inside a parallel region, its worksharing loop binds to
// that team (all threads of the team must call it); otherwise it opens its own team.
// Kernel choice: ST_KERNEL (default: AVX-512 2-row kernel, scalar if AVX-512 is not compiled in).
#include <cstdint>

#include "stencil.hpp"

namespace stencil_cpu {

// z_start/z_end: half-open interior plane range, 1 <= z_start <= z_end <= NZ-1 (clamped).
// rU = DU*dt/h^2, rV = DV*dt/h^2; benchmark values: rU = 0.16, rV = 0.08, dt = 1, F = 0.035, k = 0.062.
void step_gray_scott_cpu(const float* U_in, const float* V_in, float* U_out, float* V_out, int NX, int NY, int NZ,
                         int z_start, int z_end, float rU, float rV, float dt, float F, float k);

// Same with the project's GridDesc (strides) and Region (y/z ranges; the x range must cover the interior).
void step_gray_scott_cpu_region(const float* U_in, const float* V_in, float* U_out, float* V_out, const GridDesc& g,
                                const Region& r, float rU, float rV, float dt, float F, float k);

}  // namespace stencil_cpu
