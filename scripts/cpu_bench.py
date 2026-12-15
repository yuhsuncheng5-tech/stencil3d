#!/usr/bin/env python3
"""numpy-free experiment driver for the CPU backend (python3 standard library only).

Actions
  list      print the selected cases
  prepare   generate inputs + FP64 references (cached in --data)
  run       time (and verify) every (case x threads x env-setting); one CSV row each; resumable
  tune      coordinate-descent parameter search per case/thread count; writes trials + best.csv

Disk-free by default: inputs are generated in RAM (ST_GEN) and verified in RAM against an FP64 reference
(ST_VERIFY) -- nothing is written to the disk, which matters on quota-limited accounts. Use --disk to go through
files and the judge tool instead (needed for the sequential baseline, which only reads files).
Threads are always passed through the environment (OMP_NUM_THREADS, OMP_PROC_BIND=close, OMP_PLACES=cores);
requests for more threads than CPUs available to this process are skipped (no oversubscription).

Examples
  cpu_bench.py run --suite smoke --threads 4
  cpu_bench.py run --cases R14,R18 --threads 1,2,4 --label diamond --env ST_MODE=diamond --resume
  cpu_bench.py run --custom W4:256,256,256,40 --threads 4 --verify none
  cpu_bench.py run --suite profiling --profile --sweep ST_SYNC=barrier,p2p
  cpu_bench.py tune --cases R14 --threads 4 --tune-steps 12 --best results/tune_best.csv
"""
import argparse, csv, glob, hashlib, itertools, json, os, re, socket, statistics, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {c['id']: c for c in json.loads((ROOT / 'benchmark/cases.json').read_text())}
SUITES = json.loads((ROOT / 'benchmark/suites.json').read_text())
TIME = re.compile(r'^TIME_MS=([0-9.eE+-]+)$', re.M)
FIELDS = ['timestamp', 'host', 'partition', 'label', 'case', 'nx', 'ny', 'nz', 'steps', 'threads', 'env', 'exe', 'reps',
          'time_ms_median', 'time_ms_min', 'time_ms_all', 'gstencil_s', 'status', 'err_tol']
PROF_FIELDS = ['partition', 'label', 'case', 'threads', 'env', 'kind', 'thread', 'compute_ms', 'wait_ms', 'p1_ms', 'p2_ms',
               'p3_ms', 'p4_ms', 'tiles', 'solve_ms', 'imbalance', 'load_ms']
BEST_FIELDS = ['partition', 'hetero', 'case', 'nx', 'ny', 'nz', 'steps_tuned', 'threads', 'time_ms', 'status', 'err_tol', 'env']
ALLOWED = len(os.sched_getaffinity(0))


def sha(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()[:16]


def sh(cmd, env=None, timeout=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, env=e, timeout=timeout)


def use_inline(a, exe):
    return not a.disk and 'sequential' not in Path(exe).name and 'reference' not in Path(exe).name


def time_up(a, start):
    return bool((a.budget and time.time() - start > a.budget) or (a.deadline and time.time() > a.deadline))


def env_str(env):
    return ' '.join(f'{k}={v}' for k, v in sorted(env.items()))


def parse_env(items):
    return dict(kv.split('=', 1) for kv in items)


# ------------------------------------------------------------------ data
def ensure_input(case, a):
    nx, ny, nz = case['dims']
    path = a.data / f"in_{nx}x{ny}x{nz}_s{case['seed']}.bin"
    if not path.is_file() or path.stat().st_size != 8 * nx * ny * nz:
        r = sh([a.gen, nx, ny, nz, case['seed'], path])
        if r.returncode:
            raise RuntimeError('gen_input failed: ' + r.stderr)
    return path


def ensure_ref(case, inp, a):
    nx, ny, nz = case['dims']
    n = nx * ny * nz
    path = a.data / f"ref_{nx}x{ny}x{nz}_s{case['seed']}_t{case['steps']}.f64"
    mark = path.with_suffix('.ok')
    key = f"{sha(a.ref_exe)}-{sha(ROOT / 'include/stencil.hpp')}-{sha(a.gen)}"
    if path.is_file() and path.stat().st_size == 16 * n and mark.is_file() and mark.read_text() == key:
        return path
    tmp = path.with_suffix('.tmp')
    mark.unlink(missing_ok=True)
    t = time.time()
    r = sh([a.ref_exe, case['op'], nx, ny, nz, case['steps'], inp, tmp, 'fp64'], {'OMP_NUM_THREADS': str(a.ref_threads)}, timeout=a.ref_timeout)
    if r.returncode or tmp.stat().st_size != 16 * n:
        raise RuntimeError('reference failed: ' + r.stderr)
    os.replace(tmp, path)
    mark.write_text(key)
    print(f"  [ref {case['id']} ready in {time.time() - t:.0f}s]", flush=True)
    return path


def select_cases(a):
    out = []
    if a.custom:
        for spec in a.custom:
            name, rest = spec.split(':')
            nx, ny, nz, st = [int(x) for x in rest.split(',')]
            out.append({'id': name, 'op': 'GS', 'dims': [nx, ny, nz], 'steps': st, 'seed': 42})
    if a.cases or not a.custom:
        ids = a.cases.split(',') if a.cases else SUITES[a.suite]
        for i in ids:
            if i not in CASES:
                sys.exit(f'unknown case {i}')
            out.append(CASES[i])
    return out


# ------------------------------------------------------------------ one measurement
def run_env(threads, env):
    e = dict(env)
    e['OMP_NUM_THREADS'] = str(threads)
    e.setdefault('OMP_PROC_BIND', 'close')
    e.setdefault('OMP_PLACES', 'cores')
    return e


def one_run(a, exe, case, inp, target, env):
    nx, ny, nz = case['dims']
    r = sh([exe, case['op'], nx, ny, nz, case['steps'], inp, target, 'fp32'], env, a.timeout)
    m = TIME.search(r.stdout)
    if r.returncode or not m:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300])
    return float(m[1]), r.stderr


def judge(a, ref, out, n):
    j = json.loads(sh([a.judge, ref, out, n]).stdout)
    out.unlink(missing_ok=True)
    return j['status'], f"{j.get('err_tol', float('nan')):.4g}"


VERIFY = re.compile(r'^VERIFY status=(\w+) err_tol=([0-9.eE+-]+)', re.M)


def measure(a, exe, case, inp, ref, threads, env, verify, repeat, warmup):
    """Returns (times, status, err). verify: 'first' | 'all' | 'none'."""
    n = case['dims'][0] * case['dims'][1] * case['dims'][2]
    inline = use_inline(a, exe)
    if verify != 'none' and inline and 48 * n / 1e9 > a.max_verify_gb:
        print(f"  (verification of {case['id']} skipped: needs ~{48 * n / 1e9:.0f} GB RAM > --max-verify-gb {a.max_verify_gb})")
        verify = 'none'
    out = a.data / f"cand_{case['id']}_{os.getpid()}.out"
    times, status, err = [], ('RUN' if verify == 'none' else 'AC'), ''
    renv = run_env(threads, env)
    if inline:
        renv['ST_GEN'] = str(case['seed'])
    for k in range(warmup + repeat):
        v = verify == 'all' or (verify == 'first' and k == 0)
        if inline:
            t, stderr = one_run(a, exe, case, '-', '/dev/null', {**renv, 'ST_VERIFY': '1'} if v else renv)
            if v:
                m = VERIFY.search(stderr)
                status, err = (m[1], m[2]) if m else ('ERROR', 'no VERIFY line')
        else:
            t, _ = one_run(a, exe, case, inp, out if v else '/dev/null', renv)
            if v:
                status, err = judge(a, ref, out, n)
        if k >= warmup:
            times.append(t)
        if v and status != 'AC':
            break
    return times, status, err


def threads_ok(exe, t):
    if t > ALLOWED:
        print(f'  (skip threads={t}: only {ALLOWED} CPUs available; oversubscription is not allowed)')
        return False
    if 'sequential' in Path(exe).name and t != 1:
        return False
    return True


def prof_rows(stderr, a, label, case, threads, env):
    rows = []
    for line in stderr.splitlines():
        if line.startswith('PROFILE_SUMMARY'):
            kv = dict(x.split('=') for x in line.split()[1:])
            rows.append(dict(kind='summary', thread=-1, solve_ms=kv['solve_ms'], imbalance=kv['imbalance'], load_ms=kv['load_ms'],
                             compute_ms=kv['compute_avg_ms'], wait_ms=kv['wait_avg_ms']))
        elif line.startswith('PROFILE '):
            kv = dict(x.split('=') for x in line.split()[1:])
            rows.append(dict(kind='thread', thread=kv['thread'], compute_ms=kv['compute_ms'], wait_ms=kv['wait_ms'], p1_ms=kv['p1_ms'],
                             p2_ms=kv['p2_ms'], p3_ms=kv['p3_ms'], p4_ms=kv['p4_ms'], tiles=kv['tiles']))
    for r in rows:
        r.update(partition=a.partition, label=label, case=case['id'], threads=threads, env=env_str(env))
    return rows


def settings(a):
    fixed = parse_env(a.env)
    sweeps = [[(k, v) for v in vs.split(',')] for k, vs in (s.split('=', 1) for s in a.sweep)]
    for t in [int(x) for x in a.threads.split(',')]:
        for combo in itertools.product(*sweeps):
            yield t, {**fixed, **dict(combo)}


def open_csv(path, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    f = path.open('a', newline='')
    w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
    if new:
        w.writeheader()
    return f, w


def done_keys(path):
    if not path.exists():
        return set()
    with path.open() as f:
        return {(r['label'], r['case'], r['threads'], r['env'], r['exe']) for r in csv.DictReader(f) if r['status'] in ('AC', 'RUN')}


# ------------------------------------------------------------------ run
def do_run(a):
    cases = select_cases(a)
    a.data.mkdir(parents=True, exist_ok=True)
    start = time.time()
    seen = done_keys(a.csv) if a.resume else set()
    f, w = open_csv(a.csv, FIELDS)
    pf, pw = (open_csv(a.csv.with_suffix('.prof.csv'), PROF_FIELDS) if a.profile else (None, None))
    bad = 0
    for c in cases:
        if time_up(a, start):
            print('time budget exhausted; stopping before', c['id'])
            break
        nx, ny, nz = c['dims']
        n = nx * ny * nz
        inline = use_inline(a, a.exe)
        if not inline and 'sequential' in a.exe.name and n > a.seq_max_points:
            print(f"{c['id']}: sequential baseline skipped ({n} points > --seq-max-points; it needs an {8 * n / 1e6:.0f} MB input file)")
            continue
        try:
            inp = None if inline else ensure_input(c, a)
            ref = ensure_ref(c, inp, a) if (not inline and a.verify != 'none') else None
        except Exception as e:  # noqa: BLE001
            print(f"{c['id']}: {e}")
            bad += 1
            continue
        updates = (nx - 2) * (ny - 2) * (nz - 2) * c['steps']
        for threads, env in settings(a):
            if time_up(a, start):
                break
            if not threads_ok(a.exe, threads):
                continue
            key = (a.label, c['id'], str(threads), env_str(env), a.exe.name)
            if key in seen:
                print(f"{c['id']:4s} t={threads:<3d} {a.label}: already done (resume)")
                continue
            try:
                times, status, err = measure(a, a.exe, c, inp, ref, threads, env, a.verify, a.repeat, a.warmup)
            except subprocess.TimeoutExpired:
                times, status, err = [], 'TIMEOUT', ''
            except Exception as e:  # noqa: BLE001
                times, status, err = [], 'ERROR', str(e)
            med = statistics.median(times) if times else float('nan')
            w.writerow(dict(timestamp=time.strftime('%F %T'), host=socket.gethostname(), partition=a.partition, label=a.label, case=c['id'],
                            nx=nx, ny=ny, nz=nz, steps=c['steps'], threads=threads, env=env_str(env), exe=a.exe.name, reps=len(times),
                            time_ms_median=f'{med:.3f}', time_ms_min=f'{min(times):.3f}' if times else '',
                            time_ms_all=' '.join(f'{t:.2f}' for t in times), gstencil_s=f'{updates / med / 1e6:.4f}' if times else '',
                            status=status, err_tol=err))
            f.flush()
            if status not in ('AC', 'RUN'):
                bad += 1
            print(f"{c['id']:4s} {nx}x{ny}x{nz} s={c['steps']:<4d} t={threads:<2d} {a.label:<18s} {med:10.2f} ms "
                  f"{(updates / med / 1e6 if times else 0):7.3f} GSt/s {status} {err}", flush=True)
            if a.profile and status in ('AC', 'RUN'):
                try:
                    penv = run_env(threads, {**env, 'ST_PROFILE': '1', **({'ST_GEN': str(c['seed'])} if inline else {})})
                    _, stderr = one_run(a, a.exe, c, '-' if inline else ensure_input(c, a), '/dev/null', penv)
                    for r in prof_rows(stderr, a, a.label, c, threads, env):
                        pw.writerow(r)
                    pf.flush()
                except Exception as e:  # noqa: BLE001
                    print('  profile failed:', e)
    return 1 if bad else 0


# ------------------------------------------------------------------ tune
def do_tune(a):
    cases = select_cases(a)
    space = [(k, v.split(',')) for k, v in (s.split('=', 1) for s in a.space.split(';') if s)]
    a.data.mkdir(parents=True, exist_ok=True)
    start = time.time()
    f, w = open_csv(a.csv, FIELDS)
    have = set()
    if a.best.exists():
        have = {(r['case'], r['threads']) for r in csv.DictReader(a.best.open())}
    bf, bw = open_csv(a.best, BEST_FIELDS)
    for c0 in cases:
        c = dict(c0)
        if a.tune_steps:
            c['steps'] = min(c0['steps'], a.tune_steps)
        nx, ny, nz = c['dims']
        updates = (nx - 2) * (ny - 2) * (nz - 2) * c['steps']
        inline = use_inline(a, a.exe)
        inp = None if inline else ensure_input(c, a)
        for threads in [int(x) for x in a.threads.split(',')]:
            if not threads_ok(a.exe, threads):
                continue
            if (c['id'], str(threads)) in have:
                print(f"[tune {c['id']} t={threads}] already tuned (resume)")
                continue
            cur = {'ST_NOTUNED': '1', **parse_env(a.env)}
            cache = {}

            def trial(cfg, stage):
                k = env_str(cfg)
                if k in cache:
                    return cache[k]
                try:
                    times, _, _ = measure(a, a.exe, c, inp, None, threads, cfg, 'none', a.repeat, a.warmup)
                    t = statistics.median(times)
                except Exception as e:  # noqa: BLE001
                    print('   trial failed', k, str(e)[:80])
                    t = float('inf')
                cache[k] = t
                w.writerow(dict(timestamp=time.strftime('%F %T'), host=socket.gethostname(), partition=a.partition, label=f'tune:{stage}',
                                case=c['id'], nx=nx, ny=ny, nz=nz, steps=c['steps'], threads=threads, env=k, exe=a.exe.name, reps=a.repeat,
                                time_ms_median=f'{t:.3f}', gstencil_s=f'{updates / t / 1e6:.4f}' if t < float('inf') else '', status='RUN'))
                f.flush()
                return t

            best = trial(cur, 'start')
            print(f"[tune {c['id']} t={threads}] start {best:.2f} ms", flush=True)
            for rnd in range(a.rounds):
                changed = False
                for key, vals in space:
                    if time_up(a, start):
                        break
                    for v in vals:
                        if cur.get(key) == v:
                            continue
                        cfg = {**cur, key: v}
                        t = trial(cfg, key)
                        if t < best * 0.98:  # 2% margin against noise
                            best, cur, changed = t, cfg, True
                            print(f"   {key}={v}: {t:.2f} ms (best)", flush=True)
                if not changed or time_up(a, start):
                    break
            # accuracy gate: the chosen configuration must pass the judge on the full-length case
            status, err = 'RUN', ''
            if a.verify_best:
                ref = None if inline else ensure_ref(c, inp, a)
                try:
                    _, status, err = measure(a, a.exe, c, inp, ref, threads, cur, 'first', 1, 0)
                except Exception as e:  # noqa: BLE001
                    status = 'ERROR'
                    print('   verify failed', e)
            final = {k: v for k, v in cur.items() if k != 'ST_NOTUNED'}
            bw.writerow(dict(partition=a.partition, hetero=a.hetero, case=c['id'], nx=nx, ny=ny, nz=nz, steps_tuned=c['steps'], threads=threads,
                             time_ms=f'{best:.3f}', status=status, err_tol=err, env=env_str(final)))
            bf.flush()
            print(f"[tune {c['id']} t={threads}] best {best:.2f} ms  {env_str(final)}  {status} {err}", flush=True)
            if time_up(a, start):
                print('time budget exhausted')
                return 0
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=['list', 'prepare', 'run', 'tune'])
    ap.add_argument('--suite', default='smoke', choices=list(SUITES))
    ap.add_argument('--cases')
    ap.add_argument('--custom', action='append', help='NAME:nx,ny,nz,steps (ad-hoc case, e.g. for weak scaling)')
    ap.add_argument('--exe', type=Path, default=ROOT / 'build/cpu')
    ap.add_argument('--gen', type=Path, default=ROOT / 'build/gen_input')
    ap.add_argument('--judge', type=Path, default=ROOT / 'build/judge')
    ap.add_argument('--ref-exe', type=Path, default=ROOT / 'build/reference_omp')
    ap.add_argument('--data', type=Path, default=Path(os.environ.get('STENCIL_DATA') or (Path(os.environ.get('TMPDIR', '/tmp')) / f"stencil_{os.environ.get('USER', 'u')}")))
    ap.add_argument('--csv', type=Path, default=ROOT / 'results/cpu/latest.csv')
    ap.add_argument('--best', type=Path, default=ROOT / 'results/cpu/tune_best.csv')
    ap.add_argument('--threads', default=str(ALLOWED), help='list, e.g. 1,2,4,8')
    ap.add_argument('--partition', default=os.environ.get('PARTITION', 'local'))
    ap.add_argument('--hetero', type=int, default=0, help='tune: 1 if the partition mixes big and compact cores')
    ap.add_argument('--label', default='run')
    ap.add_argument('--env', action='append', default=[], metavar='K=V')
    ap.add_argument('--sweep', action='append', default=[], metavar='K=v1,v2')
    ap.add_argument('--space', default='ST_KERNEL=avx,avx_r2,avx_r4;ST_SYNC=p2p,barrier;ST_D=2,3,4,6,8;ST_BY=8,12,16,24,32;'
                                       'ST_BZ=8,16,32,64;ST_BX=0,8;ST_NT=0,1', help='tune: "K=v1,v2;K2=..." in search order')
    ap.add_argument('--rounds', type=int, default=2)
    ap.add_argument('--tune-steps', type=int, default=12, help='tune on min(case steps, N) steps; result applies to any step count')
    ap.add_argument('--no-verify-best', dest='verify_best', action='store_false')
    ap.add_argument('--repeat', type=int, default=5)
    ap.add_argument('--warmup', type=int, default=1)
    ap.add_argument('--verify', choices=['first', 'all', 'none'], default='first')
    ap.add_argument('--resume', action='store_true', help='skip (label,case,threads,env,exe) rows already in the CSV')
    ap.add_argument('--profile', action='store_true', help='one extra ST_PROFILE=1 run per row -> <csv>.prof.csv')
    ap.add_argument('--ref-threads', type=int, default=ALLOWED)
    ap.add_argument('--ref-timeout', type=float, default=7200)
    ap.add_argument('--timeout', type=float, default=900)
    ap.add_argument('--budget', type=float, default=0, help='stop starting new runs after this many seconds (0 = unlimited)')
    ap.add_argument('--deadline', type=float, default=0, help='absolute epoch seconds after which no new run is started (set by run_experiments.sh)')
    ap.add_argument('--disk', action='store_true', help='use input/reference/output files + the judge tool instead of the RAM-only path')
    ap.add_argument('--max-verify-gb', type=float, default=24, help='skip in-RAM verification above this RAM estimate (48 B per grid point)')
    ap.add_argument('--seq-max-points', type=int, default=17_000_000, help='largest grid the sequential baseline is run on (it needs a file)')
    a = ap.parse_args()
    if a.action == 'list':
        for c in select_cases(a):
            print(c['id'], c['dims'], c['steps'])
        return 0
    if a.action == 'prepare':
        if not a.disk:
            print('nothing to prepare: inputs are generated and verified in RAM (use --disk for file-based data)')
            return 0
        a.data.mkdir(parents=True, exist_ok=True)
        for c in select_cases(a):
            ensure_ref(c, ensure_input(c, a), a)
            print(f"{c['id']}: ready", flush=True)
        return 0
    return do_run(a) if a.action == 'run' else do_tune(a)


if __name__ == '__main__':
    sys.exit(main())
