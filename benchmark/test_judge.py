import tempfile
from pathlib import Path

import numpy as np

from judge import compare


def main():
    u = [.25, .5, .75]
    v = [.125, .25, .375]
    checks = [
        (u + v, 'AC'),
        ([.25, .6, .75] + v, 'WA'),
        (u + [.125, .25, .5], 'WA'),
        (u + [.125, np.nan, .375], 'WA'),
        (u + v[:2], 'WA'),
        (v + u, 'WA'),
    ]
    with tempfile.TemporaryDirectory() as directory:
        reference = Path(directory) / 'ref'
        output = Path(directory) / 'out'
        np.array(u + v, dtype='<f8').tofile(reference)
        for values, expected in checks:
            np.array(values, dtype='<f4').tofile(output)
            assert compare(reference, output, 3)['status'] == expected

        np.array(u + [0, 0, 0], dtype='<f8').tofile(reference)
        np.array(u + [0, 1e-7, 0], dtype='<f4').tofile(output)
        assert compare(reference, output, 3)['status'] == 'AC'
        print(f'{len(checks) + 1}/{len(checks) + 1} judge checks passed')


if __name__ == '__main__':
    main()
