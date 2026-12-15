import math
import struct
import tempfile
from pathlib import Path

from judge import compare


def main():
    u = [.25, .5, .75]
    v = [.125, .25, .375]
    checks = [
        (u + v, 'AC'),
        ([.25, .6, .75] + v, 'WA'),
        (u + [.125, .25, .5], 'WA'),
        (u + [.125, math.nan, .375], 'WA'),
        (u + v[:2], 'WA'),
        (v + u, 'WA'),
    ]
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / 'ref'
        output = Path(directory) / 'out'
        reference.write_bytes(struct.pack('<6d', *(u + v)))
        for values, expected in checks:
            output.write_bytes(struct.pack(f'<{len(values)}f', *values))
            assert compare(reference, output, 3)['status'] == expected

        reference.write_bytes(struct.pack('<6d', *u, 0, 0, 0))
        output.write_bytes(struct.pack('<6f', *u, 0, 1e-7, 0))
        assert compare(reference, output, 3)['status'] == 'AC'
        reference.write_bytes(struct.pack('>6d', *(u + v)))
        output.write_bytes(struct.pack('>6f', *(u + v)))
        assert compare(reference, output, 3, ref_dtype='>f8', out_dtype='>f4')['status'] == 'AC'
        print(f'{len(checks) + 2}/{len(checks) + 2} judge checks passed')


if __name__ == '__main__':
    main()
