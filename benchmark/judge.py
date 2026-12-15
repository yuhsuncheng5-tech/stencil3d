import argparse
import hashlib
import json
import math
import sys
from array import array
from pathlib import Path

RTOL = 2e-5
ATOL = 1.5e-4
L2_ATOL = 2e-6


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def float_layout(dtype):
    order = dtype[0] if dtype[:1] in ('<', '>', '=') else '='
    precision = dtype[1:] if dtype[:1] in ('<', '>', '=') else dtype
    codes = {'f4': 'f', 'float32': 'f', 'f8': 'd', 'float64': 'd'}
    if precision not in codes:
        raise ValueError(f'unsupported float format: {dtype}')
    swap = (order == '<' and sys.byteorder == 'big') or (order == '>' and sys.byteorder == 'little')
    return codes[precision], swap


def read_floats(file, count, layout):
    code, swap = layout
    values = array(code)
    data = file.read(count * values.itemsize)
    if len(data) != count * values.itemsize:
        return None
    values.frombytes(data)
    if swap:
        values.byteswap()
    return values


def field_error(reference, output, n, rtol, atol, l2_atol, ref_layout, out_layout):
    squared_error = squared_reference = max_error = max_reference = 0.0
    for offset in range(0, n, 1 << 20):
        count = min(n - offset, 1 << 20)
        expected = read_floats(reference, count, ref_layout)
        actual = read_floats(output, count, out_layout)
        if expected is None or actual is None:
            return {'reason': 'size'}
        chunk_error = chunk_reference = 0.0
        for target, observed in zip(expected, actual):
            if not (math.isfinite(target) and math.isfinite(observed)):
                return {'reason': 'nonfinite'}
            error = abs(observed - target)
            chunk_error += error * error
            chunk_reference += target * target
            if error > max_error:
                max_error = error
            magnitude = abs(target)
            if magnitude > max_reference:
                max_reference = magnitude
        squared_error += chunk_error
        squared_reference += chunk_reference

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
    ref_layout, out_layout = float_layout(ref_dtype), float_layout(out_dtype)
    if (Path(ref).stat().st_size != 2 * n * array(ref_layout[0]).itemsize
            or Path(out).stat().st_size != 2 * n * array(out_layout[0]).itemsize):
        return {'status': 'WA', 'reason': 'size'}

    result = {}
    with open(ref, 'rb') as reference, open(out, 'rb') as output:
        for field in ('u', 'v'):
            metrics = field_error(reference, output, n, rtol, atol, l2_atol, ref_layout, out_layout)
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
