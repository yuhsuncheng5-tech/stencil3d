import argparse
import csv
import getpass
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOFT_SECONDS = 278
PACK_SECONDS = 260
MAX_OUTSTANDING = 2
REAP_GRACE = 75
MAX_INTERRUPTS = 2
SUITE = 'gpu_representative'
LAYOUTS = ('b1', 'b2', 'b3', 'b4', 'c1', 'c2', 'c3', 'c4')
FINAL_LAYOUTS = ('c1', 'c1-halo-fma', 'c1-trim')
TERMINAL_SLURM = {'BOOT_FAIL', 'CANCELLED', 'COMPLETED', 'DEADLINE', 'FAILED',
                  'NODE_FAIL', 'OUT_OF_MEMORY', 'PREEMPTED', 'REVOKED', 'TIMEOUT'}
SOURCES = (
    'CMakeLists.txt', 'README.md',
    'include/baseline_io.hpp', 'include/stencil.hpp', 'include/gray_scott_score.hpp', 'include/gpu_dispatch.hpp',
    'src/gpu/naive.cu', 'src/gpu/z_streaming.hpp', 'src/serial/sequential.cpp',
    'benchmark/gpu4_campaign.py', 'benchmark/gpu4_worker.py', 'benchmark/gpu4_job.sh',
    'benchmark/cases.json', 'benchmark/suites.json', 'benchmark/generate.py',
    'benchmark/judge.py', 'benchmark/reference.cpp', 'benchmark/reference_step.hpp',
    'benchmark/gpu4_fp64.cu', 'benchmark/runner.py',
    'benchmark/test_gpu_streaming.py', 'benchmark/test_z_streaming.cpp', 'benchmark/gpu4_final.sh',
    'benchmark/test_gpu_dispatch.cpp',
)
CONTROLLER_FILES = {'benchmark/gpu4_campaign.py', 'benchmark/gpu4_job.sh'}
WORKER_FILE = 'benchmark/gpu4_worker.py'
PRE_BUILD_FILES = {'benchmark/generate.py', 'benchmark/judge.py', 'benchmark/test_gpu_streaming.py'}
JUDGE_VALUES_PER_SECOND = 4_000_000


def log(message):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), message, flush=True)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default


def atomic_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    with temporary.open('w', encoding='utf-8', newline='') as output:
        output.write(value)
    os.replace(temporary, path)


def save_json(path, value):
    atomic_text(path, json.dumps(value, indent=2, allow_nan=False) + '\n')


def source_hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in SOURCES}


def make_plan(config):
    ids = read_json(ROOT / 'benchmark/suites.json')[config.get('suite', SUITE)]
    manifest = {case['id']: case for case in read_json(ROOT / 'benchmark/cases.json')}
    matrix = config.get('layout_matrix', False)
    if matrix:
        ids = sorted(ids, key=lambda name: manifest[name]['steps'] != 1)
    cases = {name: manifest[name] for name in ids}
    tasks = {'build': {'kind': 'build', 'needs': []}}
    gates = [f'gate-{shard}' for shard in range(2)]
    for shard, gate in enumerate(gates):
        tasks[gate] = {'kind': 'gate', 'shard': shard, 'needs': ['build']}
    for name, case in cases.items():
        points = math.prod(case['dims'])
        updates = math.prod(d - 2 for d in case['dims']) * case['steps']
        prep = f'ref-{name}'
        reference_rate = 2_000_000_000 if matrix else 65_000_000
        tasks[prep] = {'kind': 'reference', 'case': name, 'needs': gates,
                       'fallback_s': 8 + updates / reference_rate + 24 * points / 350_000_000}
        modes = LAYOUTS if matrix else ('streaming', 'temporal2')
        if config.get('final_matrix'):
            modes = FINAL_LAYOUTS
        variants = [('naive', None)] + [(mode, bz) for mode in modes for bz in config['chunks']]
        for mode, bz in variants:
            key = f'{name}-{mode}' + ('' if bz is None else f'-bz{bz}')
            tasks[key] = {'kind': 'scan', 'case': name, 'mode': mode, 'bz': bz, 'needs': [prep],
                          'fallback_s': 6 + 40 * points / 350_000_000
                          + (config['repeat'] + 1) * updates / 1_500_000_000}
            if matrix:
                tasks[key]['fallback_s'] = 2 + 24 * points / 500_000_000 + (config['repeat'] + 1) * updates / 20_000_000_000
                tasks[key]['effective_depth'] = 2 if mode.startswith('c') and case['steps'] >= 2 else 1
    return {'version': 1, 'root': str(ROOT), 'sources': source_hashes(), 'config': config,
            'cases': cases, 'tasks': tasks}


def record_path(out, unit):
    return out / 'records' / f'{unit}.json'


def get_records(out):
    return {path.stem: read_json(path) for path in (out / 'records').glob('*.json')}


def fallback_time(task, plan):
    seconds = task['fallback_s']
    if task['kind'] == 'scan' and not plan['config'].get('layout_matrix'):
        points = math.prod(plan['cases'][task['case']]['dims'])
        seconds += 2 * points / JUDGE_VALUES_PER_SECOND
    return seconds


def estimate(unit, plan, records):
    task = plan['tasks'][unit]
    if task['kind'] in ('build', 'gate'):
        return PACK_SECONDS
    fallback = fallback_time(task, plan)
    samples = []
    for key, record in records.items():
        other = plan['tasks'][key]
        if record['status'] != 'AC' or other['kind'] != task['kind']:
            continue
        if other.get('mode') != task.get('mode'):
            continue
        ratio = fallback / fallback_time(other, plan)
        if 0.25 <= ratio <= 4:
            samples.append((key, ratio * record['wall_s']))
    same_case = [value for key, value in samples if plan['tasks'][key]['case'] == task['case']]
    values = same_case or [value for _, value in samples]
    return max(4, 4 + 1.35 * statistics.median(values)) if values else fallback


def select_batch(ready, plan, records, interruptions, allow_reserve):
    candidates = sorted(ready, key=lambda key: (-estimate(key, plan, records), key))
    first, *rest = candidates
    chosen = [first]
    used = estimate(first, plan, records)
    if first in interruptions or plan['tasks'][first]['kind'] in ('build', 'gate'):
        return chosen
    for unit in rest:
        cost = estimate(unit, plan, records)
        if unit not in interruptions and used + cost <= PACK_SECONDS:
            chosen.append(unit)
            used += cost
    if allow_reserve:
        extras = [u for u in reversed(rest) if u not in chosen and u not in interruptions
                  and estimate(u, plan, records) <= 35]
        chosen.extend(extras[:2])
    return chosen


def shell(args):
    return subprocess.run(args, text=True, capture_output=True, timeout=15, check=False)


def queue():
    response = shell(['squeue', '--all', '--array', '--states=all', '--noheader',
                      '--user', getpass.getuser(), '--format', '%i|%j|%T'])
    if response.returncode:
        raise RuntimeError(response.stderr.strip() or 'squeue failed')
    active = {}
    for line in response.stdout.splitlines():
        parts = [value.strip() for value in line.split('|')]
        if len(parts) != 3 or not parts[0]:
            raise RuntimeError(f'unexpected squeue output: {line!r}')
        job, name, state = parts
        if state not in TERMINAL_SLURM:
            active[job] = name
    return active


def accounting(name, entry):
    if not shutil.which('sacct'):
        return None
    args = ['sacct', '-n', '-P', '-o', 'JobID,State%32']
    if entry['job']:
        args += ['-j', entry['job']]
    else:
        start = datetime.fromtimestamp(entry['submitted'] - 300).isoformat(timespec='seconds')
        args += ['-S', start, '-u', getpass.getuser(), '--job-name', name]
    try:
        response = shell(args)
    except subprocess.TimeoutExpired:
        log(f'ACCOUNTING_WAIT {entry["job"] or name}: sacct timed out')
        return None
    if response.returncode:
        log(f'ACCOUNTING_WAIT {entry["job"] or name}: {response.stderr.strip()}')
        return None
    rows = {}
    for line in response.stdout.splitlines():
        parts = [part.strip() for part in line.split('|')]
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].split():
            if not entry['job'] or parts[0] == entry['job']:
                rows[parts[0]] = parts[1].split()[0].rstrip('+')
    return rows


def batch_dir(out, name):
    return out / 'batches' / name


def reap(out, state, active, now):
    for name, entry in list(state['active'].items()):
        matches = [job for job, job_name in active.items() if job_name == name]
        if len(matches) > 1:
            raise RuntimeError(f'more than one Slurm job matches {name}')
        if matches:
            if entry['job'] and entry['job'] != matches[0]:
                raise RuntimeError(f'job ID changed for {name}')
            if not entry['job']:
                log(f'RECOVER {name} job={matches[0]}')
            entry['job'] = matches[0]
            entry.pop('missing_since', None)
            continue
        missing = entry.setdefault('missing_since', now)
        directory = batch_dir(out, name)
        done = read_json(directory / 'done.json')
        slurm_state = None
        if done is not None:
            if entry['job'] and entry['job'] != done['job']:
                raise RuntimeError(f'worker checkpoint job ID does not match Slurm for {name}')
            entry['job'] = done['job']
        if done is None:
            if now - missing < 12:
                continue
            rows = accounting(name, entry)
            if rows:
                if len(rows) != 1:
                    raise RuntimeError(f'ambiguous Slurm accounting for {name}')
                job_id, slurm_state = next(iter(rows.items()))
                entry['job'] = job_id
                if slurm_state not in TERMINAL_SLURM:
                    if now - missing >= REAP_GRACE:
                        raise RuntimeError(f'{name} remains {slurm_state} in sacct but is absent from squeue')
                    continue
            elif now - missing < REAP_GRACE:
                continue
            elif entry['job'] or rows is None:
                raise RuntimeError(f'cannot reconcile {name} with Slurm; inspect {directory} before resuming')
            else:
                log(f'CLEAR unsubmitted intent {name}')
                del state['active'][name]
                continue
        started = read_json(directory / 'started.json')
        if started is None:
            state['setup_failures'] += 1
        else:
            state['setup_failures'] = 0
        for unit in started or []:
            if record_path(out, unit).exists():
                continue
            retry = state['interruptions'].get(unit, 0) + 1
            state['interruptions'][unit] = retry
            if retry >= MAX_INTERRUPTS:
                save_json(record_path(out, unit), {'status': 'INTERRUPTED', 'job': entry['job'],
                          'error': 'twice interrupted before a result was written'})
            else:
                log(f'RETRY {unit} alone after job={entry["job"]}')
        status = f' slurm_state={slurm_state}' if slurm_state else ''
        log(f'REAP {name} job={entry["job"]} worker_done={done is not None}{status}')
        del state['active'][name]


def submit(out, state, plan, units):
    name = f'stencil3d-{uuid.uuid4().hex[:12]}'
    directory = batch_dir(out, name)
    manifest = directory / 'batch.json'
    save_json(manifest, {'name': name, 'units': units})
    entry = {'job': None, 'units': units, 'submitted': time.time()}
    state['active'][name] = entry
    save_json(out / 'state.json', state)
    config = plan['config']
    args = [
        'sbatch', '--parsable', '--nodes=1', '--ntasks=1', '--cpus-per-task=1',
        '--time=00:05:00', f'--partition={config["partition"]}', f'--gres={config["gres"]}',
        f'--chdir={ROOT}', f'--job-name={name}', f'--output={directory}/slurm-%j.log',
        str(ROOT / 'benchmark/gpu4_job.sh'), str(out), str(manifest), config['cuda_module'],
    ]
    if config.get('layout_matrix'):
        args.insert(1, f'--nodelist={config["node"]}')
    try:
        response = shell(args)
    except subprocess.TimeoutExpired:
        log(f'SUBMIT uncertain {name}; waiting for Slurm reconciliation')
        return
    if response.returncode:
        if re.search(r'(MaxSubmitJob|job submit limit|accounting/QOS policy)', response.stderr, re.I):
            del state['active'][name]
            save_json(out / 'state.json', state)
            log(f'SUBMIT_WAIT {response.stderr.strip()}')
            return
        raise RuntimeError(f'sbatch failed for {name}: {response.stderr.strip()}')
    job = response.stdout.strip().split(';', 1)[0]
    if not job.isdigit():
        raise RuntimeError(f'unexpected sbatch response for {name}: {response.stdout.strip()!r}')
    entry['job'] = job
    save_json(out / 'state.json', state)
    log(f'SUBMIT job={job} batch={name} tasks={",".join(units)}')


def summary(out, plan, records):
    from io import StringIO

    fields = ('case', 'mode', 'bz', 'effective_depth', 'status', 'time_ms', 'speedup', 'gstencil_s',
              'u_err_tol', 'v_err_tol', 'err_tol', 'wall_s', 'job', 'node', 'gpu', 'error')
    stream = StringIO()
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
    writer.writeheader()
    for unit, task in plan['tasks'].items():
        if task['kind'] != 'scan':
            continue
        record = records.get(unit, {'status': 'PENDING'})
        row = {**task, **record}
        baseline = records.get(f'{task["case"]}-naive', {})
        if row['status'] == baseline.get('status') == 'AC':
            row['speedup'] = baseline['time_ms'] / row['time_ms']
        writer.writerow(row)
    atomic_text(out / 'summary.csv', stream.getvalue())


def dispatch_summary(out, plan, records):
    """Look up measured times for the choices made by the compiled dispatcher."""
    from io import StringIO
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(['case', 'steps', 'best', 'best_ms', 'current', 'current_ms',
                     'same_rule_fma', 'fma_ms', 'current_loss_pct', 'fma_loss_pct',
                     'best_fma_family', 'fma_rule_loss_pct', 'naive_over_fma',
                     'original_c1', 'original_c1_ms', 'naive_over_current'])
    for name, case in plan['cases'].items():
        times = {key[len(name)+1:]: records[key]['time_ms'] for key, task in plan['tasks'].items()
                 if task.get('case') == name and task['kind'] == 'scan'}
        bz = records[f'{name}-naive']['dispatch_bz']
        current = f'c1-trim-bz{bz}' if bz else 'naive'
        original = f'c1-bz{bz}' if bz else 'naive'
        fma = f'c1-halo-fma-bz{bz}' if bz else 'naive'
        best = min(times, key=times.get)
        family = min((k for k in times if k == 'naive' or k.startswith('c1-halo-fma-')), key=times.get)
        def loss(k, ref):
            return round(100 * (times[k] / times[ref] - 1), 5)
        writer.writerow([name, case['steps'], best, times[best], current, times[current],
                         fma, times[fma], loss(current, best), loss(fma, best), family,
                         loss(fma, family), times['naive'] / times[fma],
                         original, times[original], times['naive'] / times[current]])
    atomic_text(out / 'dispatcher.csv', stream.getvalue())


def resolve_tasks(out, plan, records):
    ready = []
    for unit, task in plan['tasks'].items():
        if unit in records:
            continue
        dependencies = [records.get(key) for key in task['needs']]
        failed = [key for key, row in zip(task['needs'], dependencies)
                  if row is not None and row['status'] != 'AC']
        if failed:
            record = {'status': 'BLOCKED', 'error': f'failed prerequisite: {", ".join(failed)}'}
            save_json(record_path(out, unit), record)
            records[unit] = record
        elif all(row is not None for row in dependencies):
            ready.append(unit)
    return ready


def matrix_scratch(out, config):
    root = Path(config['scratch_dir']).resolve()
    marker = root / '.stencil3d-owner'
    if not marker.exists():
        if not root.is_dir() or any(root.iterdir()):
            raise RuntimeError('the layout matrix requires a fresh empty scratch directory')
        marker.write_text(str(out), encoding='utf-8')
    if marker.read_text(encoding='utf-8') != str(out):
        raise RuntimeError('this scratch directory belongs to a different run')
    return root


def matrix_ready(plan, state, records, ready):
    root = Path(plan['config']['scratch_dir'])
    active_cases = {plan['tasks'][unit].get('case') for entry in state['active'].values() for unit in entry['units']}
    tasks_by_case = {case: [] for case in plan['cases']}
    for unit, task in plan['tasks'].items():
        if 'case' in task:
            tasks_by_case[task['case']].append(unit)
    for case, units in tasks_by_case.items():
        if case in active_cases or any(unit not in records for unit in units):
            return [unit for unit in ready if plan['tasks'][unit].get('case') in (None, case)]
        # Scratch contains only generated arrays for this run. Keep the durable records and hashes.
        directory = root / case
        if directory.is_dir() and not directory.is_symlink():
            for suffix in ('input', 'input.json', 'input.tmp', 'ref64', 'ref64.tmp', 'meta.json'):
                (directory / f'{case}.{suffix}').unlink(missing_ok=True)
            if not any(directory.iterdir()):
                directory.rmdir()
            log(f'RELEASE_SCRATCH case={case}')
    return ready


def archive_records(out, backup, units):
    archived = backup / 'records'
    archived.mkdir()
    for file in ('summary.csv', 'verdict.json'):
        path = out / file
        if path.exists():
            path.replace(backup / file)
    for unit in units:
        path = record_path(out, unit)
        path.replace(archived / path.name)
    return archived


def output_write_failures(out, plan):
    failed = []
    for unit, record in get_records(out).items():
        if plan['tasks'][unit]['kind'] != 'scan' or record['status'] != 'ERROR' or not record.get('attempt'):
            continue
        task_log = out / 'attempts' / unit / Path(record['attempt']).name / 'task.log'
        if task_log.is_file():
            with task_log.open(encoding='utf-8', errors='replace') as stream:
                if any(line.strip() == 'output write failed' for line in stream):
                    failed.append(unit)
    return sorted(failed)


def resume_config(out, cuda_module, retry_build=False, retry_output_errors=False):
    previous = read_json(out / 'plan.json')
    if previous is None:
        raise RuntimeError(f'no existing campaign at {out}')
    config = dict(previous['config'])
    if cuda_module is not None:
        config['cuda_module'] = cuda_module
    if retry_output_errors:
        config['scratch_candidates'] = True

    plan = make_plan(config)
    planned_change = {**previous, 'sources': dict(previous['sources']), 'config': config}
    changed_benchmark = any(previous['sources'][file] != plan['sources'][file] for file in PRE_BUILD_FILES)
    allowed_files = CONTROLLER_FILES | PRE_BUILD_FILES
    if retry_output_errors:
        allowed_files.add(WORKER_FILE)
    for file in allowed_files:
        planned_change['sources'][file] = plan['sources'][file]
    if planned_change != plan:
        raise RuntimeError('only the controller scripts and the files allowed by the selected repair may change when resuming')
    build = read_json(record_path(out, 'build'), {})
    if config['cuda_module'] != previous['config']['cuda_module'] and build.get('status') == 'AC':
        raise RuntimeError('CUDA module may change only before a successful build')
    records = {}
    if changed_benchmark or retry_build:
        records = get_records(out)
        if build.get('status') not in (None, 'ERROR', 'INTERRUPTED') or any(
            unit != 'build' and result['status'] != 'BLOCKED' for unit, result in records.items()
        ):
            raise RuntimeError('a benchmark repair or build retry requires a run without a successful build or test results')
        if records and not retry_build:
            raise RuntimeError('use --retry-build to archive the failed build and blocked tasks before applying the repair')
        if records and not build:
            raise RuntimeError('blocked records exist without a build checkpoint')

    scan_retries = []
    if retry_output_errors:
        if build.get('status') != 'AC':
            raise RuntimeError('retrying scan output errors requires a successful build')
        scan_retries = output_write_failures(out, plan)

    state = read_json(out / 'state.json')
    reset_setup = state is not None and state['setup_failures'] > 0
    if previous != plan or reset_setup or records or scan_retries:
        active = queue()
        if state is not None and any(
            name in active.values() or entry['job'] in active
            for name, entry in state['active'].items()
        ):
            raise RuntimeError('wait for active Slurm jobs from this campaign before applying the repair')
        backup = out / 'controller-backups' / uuid.uuid4().hex[:12]
        save_json(backup / 'plan.json', previous)
        if state is not None:
            save_json(backup / 'state.json', state)
            state['setup_failures'] = 0
            if retry_build:
                state['interruptions'].pop('build', None)
            for unit in scan_retries:
                state['interruptions'].pop(unit, None)
            save_json(out / 'state.json', state)
        save_json(out / 'plan.json', plan)
        if records:
            # Leave the failed build in place until its dependent records are archived.
            archived = archive_records(out, backup, [*sorted(records.keys() - {'build'}), 'build'])
            log(f'RETRY_BUILD archived {len(records)} task records in {archived}')
        if scan_retries:
            archived = archive_records(out, backup, scan_retries)
            log(f'RETRY_OUTPUT_ERRORS archived {len(scan_retries)} task records in {archived}')
        log(f'RESUME previous controller metadata saved in {backup}')
    if retry_output_errors and not scan_retries:
        log('RETRY_OUTPUT_ERRORS no matching scan errors to archive')
    return config


def run_controller(out, config=None, cuda_module=None, retry_build=False, retry_output_errors=False):
    import fcntl

    out.mkdir(parents=True, exist_ok=True)
    # This also prevents two runs of this controller under the same account
    # from taking the same slot concurrently.
    with (Path.home() / '.stencil3d-gpu4.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if config is None:
            config = resume_config(out, cuda_module, retry_build, retry_output_errors)
        return drive(out, config)


def drive(out, config):
    plan = make_plan(config)
    previous = read_json(out / 'plan.json')
    if previous is not None and previous != plan:
        raise RuntimeError('resume requires the same source snapshot and run options; use a new output directory')
    if config.get('layout_matrix'):
        scratch = matrix_scratch(out, config)
        if previous is None:
            required = max(24 * math.prod(case['dims']) for case in plan['cases'].values()) + (128 << 20)
            free = shutil.disk_usage(scratch).free
            if free < required:
                raise RuntimeError(f'scratch needs at least {required} free bytes on {scratch}, found {free}')
    save_json(out / 'plan.json', plan)
    state = read_json(out / 'state.json', {'active': {}, 'interruptions': {}, 'setup_failures': 0})
    log(f'CONTROLLER pid={os.getpid()} out={out} cases={len(plan["cases"])}')
    last = None
    while True:
        try:
            active = queue()
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            log(f'QUEUE_WAIT {error}')
            time.sleep(10)
            continue
        reap(out, state, active, time.time())
        save_json(out / 'state.json', state)
        if state['setup_failures'] >= MAX_INTERRUPTS:
            raise RuntimeError('two allocations did not reach the worker; inspect the batch Slurm logs')
        records = get_records(out)
        ready = resolve_tasks(out, plan, records)
        if config.get('layout_matrix'):
            ready = matrix_ready(plan, state, records, ready)
        progress = (len(records), len(state['active']), len(active))
        if progress != last:
            summary(out, plan, records)
            log(f'PROGRESS completed={len(records)}/{len(plan["tasks"])} owned={len(state["active"])} user_jobs={len(active)}')
            last = progress
        if not state['active'] and len(records) == len(plan['tasks']):
            scan = [records[key]['status'] for key, task in plan['tasks'].items() if task['kind'] == 'scan']
            good = sum(status == 'AC' for status in scan)
            if config.get('final_matrix') and good == len(scan):
                dispatch_summary(out, plan, records)
            save_json(out / 'verdict.json', {'passed': good, 'total': len(scan), 'controller_pid': os.getpid()})
            log(f'FINISHED scan_pass={good}/{len(scan)}')
            return int(good != len(scan))
        reserved = {unit for entry in state['active'].values() for unit in entry['units']}
        ready = [unit for unit in ready if unit not in reserved]
        own_ids = {entry['job'] for entry in state['active'].values() if entry['job']}
        uncertain = sum(entry['job'] is None for entry in state['active'].values())
        occupied = len(set(active) | own_ids) + uncertain
        if ready and occupied < MAX_OUTSTANDING:
            units = select_batch(ready, plan, records, state['interruptions'],
                                 allow_reserve=bool(state['active']))
            submit(out, state, plan, units)
        time.sleep(3)


def main():
    parser = argparse.ArgumentParser(description='Run Gray-Scott benchmark campaigns on GPU4')
    commands = parser.add_subparsers(dest='action', required=True)
    pack = commands.add_parser('pack')
    pack.add_argument('--output', type=Path, required=True)
    run = commands.add_parser('run')
    run.add_argument('--out', type=Path, required=True)
    run.add_argument('--partition', default='nvidia')
    run.add_argument('--gres', default='gpu:nvidia:1')
    run.add_argument('--cuda-module', default='')
    run.add_argument('--repeat', type=int, default=5)
    run.add_argument('--chunks', nargs='+', type=int, choices=(4, 8, 16), default=[4, 8, 16])
    run.add_argument('--suite', default=SUITE, choices=tuple(read_json(ROOT / 'benchmark/suites.json')))
    matrices = run.add_mutually_exclusive_group()
    matrices.add_argument('--layout-matrix', action='store_true')
    matrices.add_argument('--final-matrix', action='store_true', help='full 54-case C1, FMA and Trim comparison')
    run.add_argument('--scratch-dir', type=Path)
    run.add_argument('--node', default='gpu4')
    resume = commands.add_parser('resume')
    resume.add_argument('--out', type=Path, required=True)
    resume.add_argument('--cuda-module')
    retries = resume.add_mutually_exclusive_group()
    retries.add_argument('--retry-build', action='store_true', help='archive a failed build and its blocked tasks, then retry')
    retries.add_argument('--retry-output-errors', action='store_true',
                         help='retry scans that failed to write output, using temporary compute-node storage')
    args = parser.parse_args()
    if args.action == 'pack':
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(args.output, mode='x', compression=zipfile.ZIP_DEFLATED) as archive:
            for name in SOURCES:
                data = (ROOT / name).read_bytes()
                if name.endswith('.sh'):
                    data = data.replace(b'\r\n', b'\n')
                archive.writestr(name, data)
        print(args.output.resolve())
        return 0
    if args.action == 'resume':
        return run_controller(args.out.resolve(), cuda_module=args.cuda_module, retry_build=args.retry_build,
                              retry_output_errors=args.retry_output_errors)
    if args.repeat < 1 or not re.fullmatch(r'gpu(?::[\w-]+)?:1', args.gres):
        parser.error('repeat must be positive and gres must request exactly one GPU')
    config = {'partition': args.partition, 'gres': args.gres, 'cuda_module': args.cuda_module,
              'repeat': args.repeat, 'chunks': sorted(set(args.chunks))}
    if args.suite != SUITE:
        config['suite'] = args.suite
    if args.final_matrix:
        if config['chunks'] != [4, 8, 16]:
            parser.error('--final-matrix needs all three chunks to evaluate the dispatcher')
        config.update(final_matrix=True, suite='full')
    if args.layout_matrix or args.final_matrix:
        if args.scratch_dir is None:
            parser.error('matrix runs require --scratch-dir pointing to empty compute-node storage')
        config.update(layout_matrix=True, scratch_dir=str(args.scratch_dir.resolve()), node=args.node)
    return run_controller(args.out.resolve(), config)


if __name__ == '__main__':
    raise SystemExit(main())
