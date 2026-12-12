import argparse
import csv
import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import time
from pathlib import Path

from generate import CASES, DATA, ROOT, generate
from judge import compare, sha

SUITES = json.loads((ROOT / 'benchmark/suites.json').read_text())
CACHE_FORMAT = 'gray-scott-soa-v1'
TIME_LINE = re.compile(r'^TIME_MS=([0-9.eE+-]+)$', re.MULTILINE)


def command(executable, case, source, output, precision):
    return [
        str(executable), case['op'], *map(str, case['dims']), str(case['steps']),
        str(source), str(output), precision,
    ]


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def read_metadata(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def cached_digest(path, metadata, size, key):
    if not path.is_file() or path.stat().st_size != size:
        return None
    recorded = read_metadata(metadata)
    if isinstance(recorded, dict) and recorded.get('key') == key:
        digest = sha(path)
        if recorded.get('sha') == digest:
            return digest
    return None


def executable_path(path):
    if os.name == 'nt' and not path.suffix and path.with_suffix('.exe').is_file():
        path = path.with_suffix('.exe')
    return path.resolve()


def reference(case, executable, data, timeout, generator_version, reference_version):
    case_id = case['id']
    source = data / f'{case_id}.input'
    output = data / f'{case_id}.ref64'
    source_meta = data / f'{case_id}.input.json'
    output_meta = data / f'{case_id}.meta.json'
    n = math.prod(case['dims'])
    source_key = fingerprint(CACHE_FORMAT, case, generator_version)
    source_digest = cached_digest(source, source_meta, 8 * n, source_key)
    if source_digest is None:
        generate(case, source)
        source_digest = sha(source)
        source_meta.write_text(json.dumps({'key': source_key, 'sha': source_digest}))

    reference_key = fingerprint(source_key, source_digest, reference_version)
    if cached_digest(output, output_meta, 16 * n, reference_key) is None:
        temporary = output.with_name(output.name + '.tmp')
        try:
            subprocess.run(
                command(executable, case, source, temporary, 'fp64'),
                capture_output=True, text=True, check=True, timeout=timeout,
            )
            if temporary.stat().st_size != 16 * n:
                raise ValueError('reference output has an invalid size')
            os.replace(temporary, output)
            output_meta.write_text(json.dumps({'key': reference_key, 'sha': sha(output)}))
        finally:
            temporary.unlink(missing_ok=True)
    return source, output


def run_candidate(case, executable, source, expected, output, timeout, repeat):
    times = []
    timing = None
    n = math.prod(case['dims'])
    for _ in range(repeat):
        output.unlink(missing_ok=True)
        start = time.perf_counter()
        completed = subprocess.run(
            command(executable, case, source, output, 'fp32'),
            capture_output=True, text=True, check=True, timeout=timeout,
        )
        wall_ms = (time.perf_counter() - start) * 1000
        reported = TIME_LINE.search(completed.stdout)
        scope = 'solver' if reported else 'wall'
        if timing is not None and timing != scope:
            raise ValueError('inconsistent timing scope between runs')
        timing = scope
        milliseconds = float(reported[1]) if reported else wall_ms
        if not math.isfinite(milliseconds) or milliseconds <= 0:
            raise ValueError('invalid timing')
        result = compare(expected, output, n)
        times.append(milliseconds)
        if result['status'] != 'AC':
            break

    median = statistics.median(times)
    updates = math.prod(dimension - 2 for dimension in case['dims']) * case['steps']
    result.update(time_ms=median, timing=timing, gstencil_s=updates / median / 1e6)
    return result


def save_results(rows, path):
    path.write_text(json.dumps(rows, indent=2))
    with path.with_suffix('.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=sorted(set().union(*(row.keys() for row in rows))))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['list', 'reference', 'run', 'summary'])
    parser.add_argument('--case', choices=CASES)
    parser.add_argument('--suite', choices=SUITES, default='smoke')
    parser.add_argument('--backend', default='sequential')
    parser.add_argument('--exe', type=Path)
    parser.add_argument('--reference-exe', type=Path, default=ROOT / 'build/reference')
    parser.add_argument('--data', type=Path, default=DATA)
    parser.add_argument('--results', type=Path, default=ROOT / 'results/gray-scott/latest.json')
    parser.add_argument('--timeout', type=float, default=300)
    parser.add_argument('--reference-timeout', type=float, default=3600)
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--include-capacity', action='store_true')
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    if args.action == 'list':
        for case in CASES.values():
            print(case)
        return 0
    if args.action == 'summary':
        print(args.results.read_text())
        return 0

    args.data.mkdir(parents=True, exist_ok=True)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    backend_exe = 'sequential' if args.backend == 'serial' else args.backend
    executable = executable_path(args.exe or ROOT / 'build' / backend_exe)
    reference_exe = executable_path(args.reference_exe)
    ids = [args.case] if args.case else SUITES[args.suite]
    rows = []
    generator_version = sha(ROOT / 'benchmark/generate.py')
    if not reference_exe.is_file():
        parser.error(f'reference executable not found: {reference_exe}')
    if args.action == 'run' and not executable.is_file():
        parser.error(f'backend executable not found: {executable}')
    reference_version = fingerprint(sha(reference_exe), sha(ROOT / 'include/stencil.hpp'))

    for case_id in ids:
        case = CASES[case_id]
        row = {'case': case_id, 'op': case['op'], 'backend': args.backend}
        if case.get('capacity') and not (args.include_capacity or args.case):
            row['status'] = 'SKIP_CAPACITY'
        else:
            candidate = args.data / f'{case_id}.candidate'
            try:
                source, expected = reference(
                    case, reference_exe, args.data, args.reference_timeout,
                    generator_version, reference_version,
                )
                if args.action == 'reference':
                    row['status'] = 'REFERENCE_READY'
                else:
                    row.update(run_candidate(
                        case, executable, source, expected, candidate, args.timeout, args.repeat,
                    ))
            except subprocess.TimeoutExpired:
                row['status'] = 'TIMEOUT'
            except subprocess.CalledProcessError as error:
                row.update(status='ERROR', reason=error.stderr.strip() or str(error))
            except (OSError, ValueError) as error:
                row.update(status='ERROR', reason=str(error))
            finally:
                if args.action == 'run':
                    candidate.unlink(missing_ok=True)
        rows.append(row)
        print(json.dumps(row), flush=True)
        save_results(rows, args.results)

    return int(any(row['status'] not in ('AC', 'REFERENCE_READY', 'SKIP_CAPACITY') for row in rows))


if __name__ == '__main__':
    raise SystemExit(main())
