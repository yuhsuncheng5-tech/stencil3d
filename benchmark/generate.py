import argparse
import json
import math
import os
from struct import Struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data' / 'gray-scott'
CASES = {case['id']: case for case in json.loads((ROOT / 'benchmark/cases.json').read_text())}
FP32 = Struct('<f')
UINT64_MASK = (1 << 64) - 1
SEED_SCALE = FP32.unpack(FP32.pack(0.02 * 2**-24))[0]


def generate(case, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    nx, ny, nz = case['dims']
    n = math.prod(case['dims'])
    plane = nx * ny
    u_bytes = n * FP32.size
    x_seed, y_seed, z_seed = (
        range(d // 2 - max(1, d // 10) + 1, d // 2 + max(1, d // 10))
        for d in (nx, ny, nz)
    )
    base_u = FP32.pack(1.0) * plane
    base_v = FP32.pack(0.0) * plane
    try:
        with temporary.open('wb') as file:
            for z in range(nz):
                plane_start = z * plane
                if z in z_seed:
                    u, v = bytearray(base_u), bytearray(base_v)
                    for y in y_seed:
                        for x in x_seed:
                            local_index = y * nx + x
                            hashed = (plane_start + local_index + case['seed']) & UINT64_MASK
                            hashed = ((hashed ^ (hashed >> 30)) * 0xbf58476d1ce4e5b9) & UINT64_MASK
                            hashed = ((hashed ^ (hashed >> 27)) * 0x94d049bb133111eb) & UINT64_MASK
                            hashed ^= hashed >> 31
                            perturbation = FP32.unpack(FP32.pack((hashed >> 40) * SEED_SCALE))[0]
                            offset = local_index * FP32.size
                            FP32.pack_into(u, offset, 0.5 - perturbation)
                            FP32.pack_into(v, offset, 0.25 + perturbation)
                else:
                    u, v = base_u, base_v
                file.seek(plane_start * FP32.size)
                file.write(u)
                file.seek(u_bytes + plane_start * FP32.size)
                file.write(v)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', required=True, choices=CASES)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    generate(CASES[args.case], args.output or DATA / f'{args.case}.input')
