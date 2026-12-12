import argparse
import json
import math
import os
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data' / 'gray-scott'
CASES = {case['id']: case for case in json.loads((ROOT / 'benchmark/cases.json').read_text())}


def generate(case, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    nx, ny, nz = case['dims']
    n = math.prod(case['dims'])
    plane = nx * ny
    u_bytes = n * np.dtype('<f4').itemsize
    try:
        with temporary.open('wb') as file:
            for offset in range(0, n, 1 << 20):
                indices = np.arange(offset, min(n, offset + (1 << 20)), dtype=np.int64)
                seed_region = (
                    (abs(indices % nx - nx // 2) < max(1, nx // 10))
                    & (abs(indices // nx % ny - ny // 2) < max(1, ny // 10))
                    & (abs(indices // plane - nz // 2) < max(1, nz // 10))
                )
                u = np.ones(indices.size, dtype='<f4')
                v = np.zeros_like(u)
                hashed = indices[seed_region].astype(np.uint64) + np.uint64(case['seed'])
                hashed = (hashed ^ (hashed >> 30)) * np.uint64(0xbf58476d1ce4e5b9)
                hashed = (hashed ^ (hashed >> 27)) * np.uint64(0x94d049bb133111eb)
                hashed ^= hashed >> 31
                perturbation = (hashed >> 40).astype(np.float32) * np.float32(0.02 * 2**-24)
                u[seed_region] = np.float32(0.5) - perturbation
                v[seed_region] = np.float32(0.25) + perturbation

                file.seek(offset * u.itemsize)
                u.tofile(file)
                file.seek(u_bytes + offset * v.itemsize)
                v.tofile(file)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', required=True, choices=CASES)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    generate(CASES[args.case], args.output or DATA / f'{args.case}.input')
