import argparse
import ctypes
import json
import math
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import time
import traceback
import uuid
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from gpu4_campaign import ROOT, SOFT_SECONDS, estimate, get_records, log, read_json
from gpu4_campaign import record_path, save_json, source_hashes


def cuda_gpu():
    driver = ctypes.CDLL('libcuda.so.1')
    count = ctypes.c_int()
    device = ctypes.c_int()
    name = ctypes.create_string_buffer(128)
    if (driver.cuInit(0) or driver.cuDeviceGetCount(ctypes.byref(count))
            or count.value != 1 or driver.cuDeviceGet(ctypes.byref(device), 0)
            or driver.cuDeviceGetName(name, len(name), device)):
        raise RuntimeError('expected one visible CUDA device in the Slurm allocation')
    gpu = name.value.decode()
    if 'RTX 5090' not in gpu:
        raise RuntimeError(f'expected an RTX 5090, got {gpu}')
    return gpu


def run_logged(args):
    log('EXEC ' + ' '.join(map(str, args)))
    subprocess.run(args, cwd=ROOT, check=True)


def build(attempt, matrix=False):
    from judge import sha

    gpu = attempt / 'gpu'
    reference = attempt / 'reference'
    flags = ['nvcc', '--threads=1', '--split-compile=1', '-std=c++17', '-O3', '-arch=sm_120', '-Iinclude']
    run_logged(['nvcc', '--version'])
    run_logged([*flags, '-Xptxas=-v', 'src/gpu/naive.cu', '-o', str(gpu)])
    run_logged(['g++', '-std=c++17', '-O3', '-ffp-contract=off', '-Iinclude', 'benchmark/reference.cpp', '-o', str(reference)])
    result = {'status': 'AC', 'gpu_binary': str(gpu), 'gpu_sha256': sha(gpu),
              'reference_binary': str(reference), 'reference_sha256': sha(reference)}
    if matrix:
        gpu_reference = attempt / 'gpu_reference'
        run_logged([*flags, '--fmad=false', 'benchmark/gpu4_fp64.cu', '-o', str(gpu_reference)])
        result.update(gpu_reference_binary=str(gpu_reference), gpu_reference_sha256=sha(gpu_reference))
    return result


def timings(stdout, repeat, time_line):
    medians = time_line.findall(stdout)
    matches = re.findall(r'^SAMPLES_MS=(.+)$', stdout, re.MULTILINE)
    if len(medians) != 1 or len(matches) != 1:
        raise RuntimeError('expected one TIME_MS and one SAMPLES_MS line')
    median = float(medians[0])
    samples = [float(value) for value in matches[0].split(',')]
    if (len(samples) != repeat or not all(math.isfinite(value) and value > 0 for value in samples)
            or not math.isclose(median, statistics.median(samples), rel_tol=1e-10)):
        raise RuntimeError('invalid solver timing samples')
    return median, samples


def native_score(stdout):
    matches = re.findall(r'^SCORE_JSON=(.+)$', stdout, re.MULTILINE)
    if len(matches) != 1:
        raise RuntimeError('expected one SCORE_JSON line')
    score = json.loads(matches[0])
    if score.get('status') not in ('AC', 'WA'):
        raise RuntimeError('invalid native score status')
    if score['status'] == 'AC' and not 0 <= score.get('err_tol', math.inf) <= 1:
        raise RuntimeError('invalid accepted native score')
    return score


def execute(out, plan, unit, attempt, candidate=None):
    from judge import compare, sha
    from runner import TIME_LINE, command, read_metadata, reference

    task = plan['tasks'][unit]
    kind = task['kind']
    matrix = plan['config'].get('layout_matrix', False)
    if kind == 'build':
        return build(attempt, matrix)
    built = read_json(record_path(out, 'build'))
    binaries = ('gpu', 'reference', 'gpu_reference') if matrix else ('gpu', 'reference')
    for binary in binaries:
        if sha(built[f'{binary}_binary']) != built[f'{binary}_sha256']:
            raise RuntimeError(f'{binary} executable changed after the build')
    if kind == 'gate':
        args = [sys.executable, 'benchmark/test_gpu_streaming.py', '--exe', built['gpu_binary'],
                '--reference-exe', built['reference_binary'], '--shard', str(task['shard'])]
        if matrix:
            gate = '--final-matrix' if plan['config'].get('final_matrix') else '--layout-matrix'
            args.extend([gate, '--gpu-reference-exe', built['gpu_reference_binary']])
        run_logged(args)
        return {'status': 'AC', 'shard': task['shard']}
    case = plan['cases'][task['case']]
    if kind == 'reference':
        binary = 'gpu_reference' if matrix else 'reference'
        directory = Path(plan['config']['scratch_dir']) / task['case'] if matrix else attempt
        source, expected = reference(case, Path(built[f'{binary}_binary']), directory, SOFT_SECONDS,
                                     plan['sources']['benchmark/generate.py'], built[f'{binary}_sha256'])
        result = {'status': 'AC', 'input': str(source), 'expected': str(expected)}
        if matrix:
            result.update(reference_storage='scratch', input_sha256=read_metadata(source.with_suffix('.input.json'))['sha'],
                          expected_sha256=read_metadata(expected.with_suffix('.meta.json'))['sha'])
        return result
    prep = read_json(record_path(out, task['needs'][0]))
    output = candidate if candidate is not None else attempt / 'candidate.fp32'
    repeat = plan['config']['repeat']
    env = dict(os.environ, STENCIL_GPU_KERNEL=task['mode'], STENCIL_GPU_BZ=str(task['bz'] or 8),
               STENCIL_GPU_WARMUP='1', STENCIL_GPU_REPEAT=str(repeat))
    if matrix:
        env['STENCIL_GPU_REFERENCE_FP64'] = prep['expected']
    if plan['config'].get('final_matrix'):
        env.update(STENCIL_GPU_PAD='0', STENCIL_GPU_REPORT_DISPATCH='1')
    command_line = command(built['gpu_binary'], case, prep['input'], output, 'fp32')
    proc = subprocess.run(command_line, env=env, text=True, capture_output=True)
    print(proc.stdout, end='')
    print(proc.stderr, end='', file=sys.stderr)
    proc.check_returncode()
    median, samples = timings(proc.stdout, repeat, TIME_LINE)
    score = native_score(proc.stdout) if matrix else compare(prep['expected'], output, math.prod(case['dims']))
    updates = math.prod(d - 2 for d in case['dims']) * case['steps']
    result = {**score, 'time_ms': median, 'samples_ms': samples, 'gstencil_s': updates / median / 1e6}
    if plan['config'].get('final_matrix'):
        result['dispatch_bz'] = int(re.search(r'^DISPATCH_BZ=(0|4|8|16)$', proc.stdout, re.MULTILINE)[1])
    if matrix:
        result['output_storage'] = 'in-memory comparison'
    elif candidate is None:
        result['output'] = str(output)
    else:
        result['output_storage'] = 'temporary'
    return result


def candidate_workspace(case):
    required = 8 * math.prod(case['dims'])
    roots = [Path('/tmp')]
    if os.environ.get('SLURM_TMPDIR'):
        roots.insert(0, Path(os.environ['SLURM_TMPDIR']))
    for root in roots:
        if root.is_dir() and shutil.disk_usage(root).free >= required:
            return TemporaryDirectory(prefix='stencil3d-candidate-', dir=root)
    raise RuntimeError(f'no compute-node temporary directory has {required} free bytes for the FP32 output')


def stop_process(process):
    for sig, limit in ((signal.SIGTERM, 2), (signal.SIGKILL, 2)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=limit)
            return
        except subprocess.TimeoutExpired:
            continue
    raise RuntimeError('timed-out task did not exit after SIGKILL')


def worker(out, manifest):
    job = os.environ['SLURM_JOB_ID']
    batch = read_json(manifest)
    if batch['name'] != os.environ.get('SLURM_JOB_NAME'):
        raise RuntimeError('batch manifest does not match the current Slurm job')
    plan = read_json(out / 'plan.json')
    if plan['sources'] != source_hashes():
        raise RuntimeError('source snapshot changed after the plan was created')
    started_at = float(os.environ['STENCIL_BATCH_START'])
    end = min(started_at + SOFT_SECONDS, float(os.environ.get('SLURM_JOB_END_TIME', 'inf')) - 12)
    deadline = time.monotonic() + max(0, end - time.time())
    gpu = cuda_gpu()
    shell_start = manifest.parent / 'started.json'
    started = read_json(shell_start, [])
    save_json(shell_start, started)
    log(f'WORKER job={job} node={socket.gethostname()} gpu={gpu} budget={deadline - time.monotonic():.1f}s')
    remaining = [u for u in batch['units'] if not record_path(out, u).exists()]
    count = 0
    while remaining:
        records = get_records(out)
        available = deadline - time.monotonic() - 5
        if available < 8:
            break
        if count == 0:
            unit = remaining[0]
        else:
            unit = next((u for u in remaining if estimate(u, plan, records) <= available), None)
            if unit is None:
                break
        remaining.remove(unit)
        if unit not in started:
            started.append(unit)
            save_json(shell_start, started)
        attempt = out / 'attempts' / unit / f'{job}-{uuid.uuid4().hex[:8]}'
        attempt.mkdir(parents=True)
        log(f'START {unit} available={available:.1f}s')
        args = [sys.executable, '-u', str(Path(__file__).resolve()), 'task', '--out', str(out),
                '--unit', unit, '--attempt', str(attempt), '--gpu', gpu]
        count += 1
        with ExitStack() as scope:
            output = scope.enter_context((attempt / 'task.log').open('w'))
            task = plan['tasks'][unit]
            if task['kind'] == 'scan' and plan['config'].get('scratch_candidates'):
                directory = scope.enter_context(candidate_workspace(plan['cases'][task['case']]))
                candidate = Path(directory) / 'candidate.fp32'
                print(f'Temporary candidate output {candidate}', file=output, flush=True)
                args.extend(['--candidate', str(candidate)])
            process = subprocess.Popen(args, stdout=output, stderr=subprocess.STDOUT,
                                       start_new_session=True, cwd=ROOT)
            try:
                process.wait(timeout=max(1, deadline - time.monotonic() - 5))
            except subprocess.TimeoutExpired:
                stop_process(process)
                save_json(attempt / 'budget.json', {'status': 'DEFERRED', 'job': job})
                log(f'DEFER {unit} because the job budget is exhausted')
                remaining.insert(0, unit)
                break
        result = read_json(record_path(out, unit))
        if result is None:
            result = {'status': 'ERROR', 'job': job, 'attempt': str(attempt),
                      'error': f'task exited with {process.returncode} without a checkpoint'}
            save_json(record_path(out, unit), result)
        log(f'RESULT {unit} {result["status"]}')
    save_json(manifest.parent / 'done.json', {'job': job, 'deferred': remaining})


def run_task(out, unit, attempt, gpu, candidate=None):
    plan = read_json(out / 'plan.json')
    start = time.monotonic()
    try:
        if plan['sources'] != source_hashes():
            raise RuntimeError('source snapshot changed after the plan was created')
        record = execute(out, plan, unit, attempt, candidate)
    except Exception as error:
        traceback.print_exc()
        record = {'status': 'ERROR', 'error': str(error)}
    record.update(job=os.environ['SLURM_JOB_ID'], node=socket.gethostname(), gpu=gpu,
                  attempt=str(attempt), wall_s=time.monotonic() - start)
    save_json(record_path(out, unit), record)
    return int(record['status'] != 'AC')


def main():
    parser = argparse.ArgumentParser(description='Run a short allocation for the GPU4 campaign')
    parser.add_argument('action', choices=('batch', 'task'))
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--batch', type=Path)
    parser.add_argument('--unit')
    parser.add_argument('--attempt', type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--gpu')
    args = parser.parse_args()
    if args.action == 'batch':
        worker(args.out, args.batch)
        return 0
    return run_task(args.out, args.unit, args.attempt, args.gpu, args.candidate)


if __name__ == '__main__':
    raise SystemExit(main())
