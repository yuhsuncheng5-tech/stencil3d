import argparse
import json
import math
import os
import random
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from gpu4_campaign import FINAL_LAYOUTS, LAYOUTS
from judge import compare
from runner import ROOT, command, executable_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe', type=Path, default=ROOT / 'build/gpu')
    parser.add_argument('--reference-exe', type=Path, default=ROOT / 'build/reference')
    parser.add_argument('--shard', type=int, choices=(0, 1), help='run half of the test grids')
    matrix = parser.add_mutually_exclusive_group()
    matrix.add_argument('--layout-matrix', action='store_true')
    matrix.add_argument('--final-matrix', action='store_true')
    matrix.add_argument('--c1-variants', action='store_true', help='test C1 variants with padded GPU rows')
    parser.add_argument('--gpu-reference-exe', type=Path)
    args = parser.parse_args()
    gpu = executable_path(args.exe)
    reference = executable_path(args.reference_exe)
    gpu_reference = executable_path(args.gpu_reference_exe) if args.gpu_reference_exe else None
    modes = LAYOUTS if args.layout_matrix else ('streaming', 'temporal2')
    if args.final_matrix:
        modes = FINAL_LAYOUTS
    if args.c1_variants:
        modes = ('c1-row', 'c1-row37', 'c1-split', 'c1-both', 'c1-group', 'c1-group36',
                 'c1-halo', 'c1-halo-fma', 'c1-trim')
    checks = 0
    worst_error = 0.0
    rng = random.Random(42)
    grids = ((3, 3, 3), (3, 7, 11), (34, 10, 19), (67, 19, 21))
    if args.shard is not None:
        grids = grids[args.shard::2]

    with TemporaryDirectory() as path:
        source = Path(path) / 'initial'
        expected = Path(path) / 'reference'
        actual = Path(path) / 'candidate'
        gpu_expected = Path(path) / 'gpu-reference'
        for nx, ny, nz in grids:
            n = nx * ny * nz
            values = (rng.uniform(lo, hi) for lo, hi in ((.54, .77), (.04, .27)) for _ in range(n))
            initial = struct.pack(f'<{2 * n}f', *values)
            source.write_bytes(initial)
            initial_words = memoryview(initial).cast('I')
            boundary = [((z * ny + y) * nx + x)
                        for z in range(nz) for y in range(ny) for x in range(nx)
                        if x in (0, nx - 1) or y in (0, ny - 1) or z in (0, nz - 1)]
            for steps in (0, 1, 2, 3, 4, 7, 17):
                case = {'op': 'GS', 'dims': (nx, ny, nz), 'steps': steps}
                subprocess.run(command(reference, case, source, expected, 'fp64'),
                               stdout=subprocess.DEVNULL, check=True, timeout=20)
                if gpu_reference is not None:
                    subprocess.run(command(gpu_reference, case, source, gpu_expected, 'fp64'),
                                   stdout=subprocess.DEVNULL, check=True, timeout=20)
                    if gpu_expected.read_bytes() != expected.read_bytes():
                        raise AssertionError(f'GPU FP64 reference differs from CPU FP64 for {case}')
                for mode in modes:
                    for chunk in ('4', '8', '16'):
                        env = dict(os.environ, STENCIL_GPU_KERNEL=mode, STENCIL_GPU_BZ=chunk,
                                   STENCIL_GPU_WARMUP='0', STENCIL_GPU_REPEAT='1')
                        if args.c1_variants:
                            env['STENCIL_GPU_PAD'] = '1'
                        subprocess.run(command(gpu, case, source, actual, 'fp32'),
                                       stdout=subprocess.DEVNULL, check=True, timeout=20, env=env)
                        context = f'{nx}x{ny}x{nz}, steps={steps}, {mode}, Bz={chunk}'
                        output = actual.read_bytes()
                        if len(output) != len(initial):
                            raise AssertionError(f'{context}: unexpected output length')
                        output_words = memoryview(output).cast('I')
                        for field_offset in (0, n):
                            for point in boundary:
                                index = field_offset + point
                                if output_words[index] != initial_words[index]:
                                    raise AssertionError(f'{context}: boundary changed at index {index}')
                        if steps == 0 and output != initial:
                            raise AssertionError(f'{context}: output changed at zero steps')
                        metrics = compare(expected, actual, n)
                        if metrics['status'] != 'AC':
                            raise AssertionError(f'{context}: {metrics}')
                        score_check = (args.layout_matrix and mode == 'c3') or (
                            args.final_matrix and mode == 'c1-halo-fma')
                        if score_check and steps == 3 and chunk == '8':
                            env['STENCIL_GPU_REFERENCE_FP64'] = str(expected)
                            proc = subprocess.run(command(gpu, case, source, actual, 'fp32'),
                                                  capture_output=True, text=True, check=True, timeout=20, env=env)
                            line = next(line for line in proc.stdout.splitlines() if line.startswith('SCORE_JSON='))
                            score = json.loads(line.split('=', 1)[1])
                            if score['status'] != 'AC' or not math.isclose(score['err_tol'], metrics['err_tol'],
                                                                           rel_tol=1e-10, abs_tol=1e-15):
                                raise AssertionError(f'{context}: native scorer disagrees with Python judge')
                        worst_error = max(worst_error, metrics['err_tol'])
                        checks += 1
    print(f'{checks} GPU correctness checks passed, worst err_tol={worst_error:.6f}')


if __name__ == '__main__':
    main()
