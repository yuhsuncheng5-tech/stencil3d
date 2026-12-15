import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

RTOL = 2e-5
ATOL = 1.5e-4
L2_ATOL = 2e-6


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def field_error(reference, output, n, rtol, atol, l2_atol, ref_dtype, out_dtype):
    squared_error = squared_reference = max_error = max_reference = 0.0
    for offset in range(0, n, 1 << 20):
        count = min(n - offset, 1 << 20)
        expected = np.fromfile(reference, dtype=ref_dtype, count=count).astype('f8')
        actual = np.fromfile(output, dtype=out_dtype, count=count).astype('f8')
        if expected.size != count or actual.size != count:
            return {'reason': 'size'}
        if not (np.isfinite(expected).all() and np.isfinite(actual).all()):
            return {'reason': 'nonfinite'}
        error = actual - expected
        squared_error += float(np.sum(np.square(error)))
        squared_reference += float(np.sum(np.square(expected)))
        max_error = max(max_error, float(np.max(np.abs(error))))
        max_reference = max(max_reference, float(np.max(np.abs(expected))))

    rmse = math.sqrt(squared_error / n)
    rms_reference = math.sqrt(squared_reference / n)
    rms_limit = l2_atol + rtol * rms_reference
    max_limit = atol + rtol * max_reference
    relative_l2 = rmse / rms_reference if rms_reference else (0.0 if rmse == 0 else None)
    return {
        'rmse': rmse,
        'rms_limit': rms_limit,
        'relative_l2': relative_l2,
        'max_abs': max_error,
        'max_limit': max_limit,
        'err_tol': max(rmse / rms_limit, max_error / max_limit),
    }


def compare(ref, out, n, rtol=RTOL, atol=ATOL, ref_dtype='<f8', out_dtype='<f4', l2_atol=L2_ATOL):
    if n <= 0 or not all(math.isfinite(t) and t > 0 for t in (rtol, atol, l2_atol)):
        raise ValueError('point count and tolerances must be positive')
    if (Path(ref).stat().st_size != 2 * n * np.dtype(ref_dtype).itemsize
            or Path(out).stat().st_size != 2 * n * np.dtype(out_dtype).itemsize):
        return {'status': 'WA', 'reason': 'size'}

    result = {}
    with open(ref, 'rb') as reference, open(out, 'rb') as output:
        for field in ('u', 'v'):
            metrics = field_error(reference, output, n, rtol, atol, l2_atol, ref_dtype, out_dtype)
            if 'reason' in metrics:
                return {'status': 'WA', 'reason': metrics['reason'], 'field': field}
            result.update({f'{field}_{name}': value for name, value in metrics.items()})
    result['err_tol'] = max(result['u_err_tol'], result['v_err_tol'])
    result['status'] = 'AC' if result['err_tol'] <= 1 else 'WA'
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('reference')
    parser.add_argument('output')
    parser.add_argument('--n', type=int, required=True, help='grid points per field')
    parser.add_argument('--rtol', type=float, default=RTOL)
    parser.add_argument('--atol', type=float, default=ATOL)
    parser.add_argument('--l2-atol', type=float, default=L2_ATOL)
    args = parser.parse_args()
    result = compare(args.reference, args.output, args.n, args.rtol, args.atol, l2_atol=args.l2_atol)
    print(json.dumps(result))
    raise SystemExit(result['status'] != 'AC')
