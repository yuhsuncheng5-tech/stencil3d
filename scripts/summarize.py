#!/usr/bin/env python3
"""Turn experiment CSVs into readable .txt (+ .csv) summaries.   summarize.py DIR [DIR ...]   (stdlib only)

DIR = a results directory (results/cpu/<partition>). Writes DIR/summary_*.txt for whatever it finds:
strong.csv, weak.csv, ladder.csv, loo.csv, profile.csv(+.prof.csv), tune_best.csv, verify_*.csv ; with several
DIRs that contain strong.csv (big, little, mixed) it also writes a heterogeneity comparison next to the first DIR.
"""
import csv, glob, os, sys
from collections import defaultdict
from pathlib import Path

OK = ('AC', 'RUN')


def read(path):
    if not os.path.exists(path):
        return []
    rows = []
    for r in csv.DictReader(open(path)):
        try:
            r['t'] = float(r['time_ms_median'])
            r['thr'] = int(r['threads'])
            r['upd'] = (int(r['nx']) - 2) * (int(r['ny']) - 2) * (int(r['nz']) - 2) * int(r['steps'])
        except (KeyError, ValueError):
            continue
        r['ok'] = r['status'] in OK and r['t'] == r['t']
        rows.append(r)
    return rows


def table(head, rows):
    if not rows:
        return '(no data)\n'
    w = [max(len(str(x)) for x in col) for col in zip(head, *rows)]
    fmt = lambda r: '  '.join(str(x).rjust(w[i]) if i else str(x).ljust(w[i]) for i, x in enumerate(r))
    return fmt(head) + '\n' + '  '.join('-' * x for x in w) + '\n' + '\n'.join(fmt(r) for r in rows) + '\n'


def gst(r):
    return r['upd'] / r['t'] / 1e6


def eqgb(r):  # compulsory traffic of an out-of-place step (16 B per pair update) per second
    return 16.0 * r['upd'] / (r['t'] * 1e-3) / 1e9


def write(d, name, txt, rows=None, head=None):
    Path(d, f'summary_{name}.txt').write_text(txt)
    if rows is not None:
        with open(Path(d, f'summary_{name}.csv'), 'w', newline='') as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)
    print(f'== {name}\n{txt}')


def strong(d):
    rows = read(f'{d}/strong.csv')
    if not rows:
        return
    seq = {r['case']: r for r in rows if r['label'] == 'seq' and r['ok']}
    g = defaultdict(list)
    for r in rows:
        if r['ok'] and r['label'] != 'seq':
            g[(r['label'], r['case'])].append(r)
    out, txt = [], ''
    for (label, case), lst in sorted(g.items()):
        lst.sort(key=lambda r: r['thr'])
        b = lst[0]
        for r in lst:
            sp = b['t'] / r['t']
            eff = sp / (r['thr'] / b['thr'])
            vs = seq[case]['t'] / r['t'] if case in seq else float('nan')
            out.append([label, case, f"{r['nx']}x{r['ny']}x{r['nz']}x{r['steps']}", r['thr'], f"{r['t']:.2f}", f'{gst(r):.3f}', f'{sp:.2f}',
                        f'{eff * 100:.0f}%', f'{vs:.1f}', f'{eqgb(r):.1f}'])
    head = ['label', 'case', 'grid x steps', 'thr', 'ms', 'GSt/s', 'speedup', 'eff', 'x vs seq', 'eqGB/s']
    txt = 'speedup/eff are relative to the smallest thread count of the same (label, case); eqGB/s = 16 B/update / time\n\n' + table(head, out)
    write(d, 'strong', txt, out, head)


def weak(d):
    rows = read(f'{d}/weak.csv')
    if not rows:
        return
    g = defaultdict(list)
    for r in rows:
        if r['ok']:
            g[r['label']].append(r)
    out = []
    for label, lst in sorted(g.items()):
        lst.sort(key=lambda r: r['thr'])
        b = lst[0]
        for r in lst:
            out.append([label, r['case'], f"{r['nx']}x{r['ny']}x{r['nz']}", r['thr'], f"{r['t']:.2f}", f'{gst(r):.3f}',
                        f"{b['t'] / r['t'] * 100:.0f}%", f"{gst(r) / gst(b):.2f}"])
    head = ['label', 'case', 'grid', 'thr', 'ms', 'GSt/s', 'weak eff (T1/Tp)', 'throughput x']
    write(d, 'weak', 'work per thread is constant; ideal efficiency 100% (on big+little mixes 100% is not reachable)\n\n' + table(head, out), out, head)


def ladder(d, name, prefix, base_label):
    rows = read(f'{d}/{name}.csv')
    if not rows:
        return
    g = defaultdict(dict)
    for r in rows:
        g[(r['case'], r['thr'])][r['label']] = r
    out, txt = [], ''
    for (case, thr), lab in sorted(g.items()):
        first = None
        prev = None
        for label in sorted(lab):
            r = lab[label]
            if not r['ok']:
                out.append([case, thr, label, 'FAIL', '', '', '', r['status']])
                continue
            if name == 'ladder':
                first = first or r
                out.append([case, thr, label, f"{r['t']:.2f}", f'{gst(r):.3f}', f"{prev['t'] / r['t']:.2f}" if prev else '-', f"{first['t'] / r['t']:.2f}", r['status']])
                prev = r
            else:
                full = lab.get(base_label)
                out.append([case, thr, label, f"{r['t']:.2f}", f'{gst(r):.3f}', f"{r['t'] / full['t']:.2f}" if full and full['ok'] else '-', '', r['status']])
    head = ['case', 'thr', 'level' if name == 'ladder' else 'variant', 'ms', 'GSt/s', 'x vs prev' if name == 'ladder' else 'slowdown vs full',
            'x cumulative' if name == 'ladder' else '', 'status']
    note = ('each row ADDS one technique to the row above (x vs prev = its own gain, x cumulative = total gain)\n' if name == 'ladder' else
            'each row REMOVES/changes one technique relative to the full configuration (slowdown > 1 means the technique helps)\n')
    write(d, name, note + '\n' + table(head, out), out, head)


def profile(d):
    pr = f'{d}/profile.prof.csv'
    if not os.path.exists(pr):
        return
    rows = list(csv.DictReader(open(pr)))
    out = []
    ph = defaultdict(lambda: [0.0] * 4)
    for r in rows:
        k = (r['label'], r['case'], r['threads'], r['env'])
        if r['kind'] == 'thread':
            for i in range(4):
                ph[k][i] += float(r[f'p{i + 1}_ms'] or 0)
    for r in rows:
        if r['kind'] != 'summary':
            continue
        k = (r['label'], r['case'], r['threads'], r['env'])
        c, w_, s = float(r['compute_ms']), float(r['wait_ms']), float(r['solve_ms'])
        tot = sum(ph[k]) or 1
        out.append([r['label'], r['case'], r['threads'], r['env'][:34], f'{s:.1f}', f'{c:.1f}', f'{w_:.1f}', f'{100 * w_ / max(1e-9, c + w_):.0f}%', r['imbalance'],
                    ' '.join(f'{100 * x / tot:.0f}' for x in ph[k]), r['load_ms']])
    head = ['label', 'case', 'thr', 'env', 'solve ms', 'compute avg', 'wait avg', 'wait %', 'imbalance(max/avg)', 'phase% P1 P2 P3 P4', 'load ms']
    write(d, 'profile', 'compute = time inside tile/row kernels, wait = barrier or dependency spin; phases P1..P4 = MxM, VxM, MxV, VxV tiles\n\n' + table(head, out), out, head)


def tune(d):
    rows = list(csv.DictReader(open(f'{d}/tune_best.csv'))) if os.path.exists(f'{d}/tune_best.csv') else []
    if rows:
        out = [[r['case'], f"{r['nx']}x{r['ny']}x{r['nz']}", r['threads'], r['time_ms'], r['status'], r['err_tol'], r['env']] for r in rows]
        write(d, 'tune', table(['case', 'grid', 'thr', 'ms', 'status', 'err_tol', 'best env'], out))


def verify(d):
    out = []
    for fn in sorted(glob.glob(f'{d}/verify_*.csv')):
        rows = read(fn)
        bad = [r for r in rows if r['status'] not in OK]
        errs = []
        for r in rows:
            try:
                if r['err_tol']:
                    errs.append(float(r['err_tol']))
            except ValueError:
                pass
        worst = max(errs, default=0)
        out.append([os.path.basename(fn), len(rows), len(bad), f'{worst:.3g}'])
    if out:
        write(d, 'verify', table(['file', 'rows', 'failed', 'worst err_tol'], out))



def hetero(dirs):
    data = {}
    for d in dirs:
        for r in read(f'{d}/strong.csv'):
            if r['ok'] and r['label'] == 'strong_default':
                data[(Path(d).name, r['case'], r['thr'])] = r
    cases = sorted({k[1] for k in data})
    out = []
    for c in cases:
        b4, l4 = data.get(('big', c, 4)), data.get(('little', c, 4))
        m8 = data.get(('mixed', c, 8))
        b1, l1 = data.get(('big', c, 1)), data.get(('little', c, 1))
        ideal = None
        if b4 and l4:
            ideal = 1 / (1 / b4['t'] + 1 / l4['t'])
        out.append([c, f"{b1['t']:.1f}" if b1 else '-', f"{l1['t']:.1f}" if l1 else '-', f"{b4['t']:.1f}" if b4 else '-', f"{l4['t']:.1f}" if l4 else '-',
                    f"{m8['t']:.1f}" if m8 else '-', f'{ideal:.1f}' if ideal else '-', f"{100 * ideal / m8['t']:.0f}%" if ideal and m8 else '-'])
    if out:
        head = ['case', 'big x1 ms', 'little x1 ms', 'big x4 ms', 'little x4 ms', 'mixed x8 ms', 'ideal mixed ms', 'mixed efficiency']
        write(str(dirs[0]), 'hetero', 'ideal = harmonic combination of the 4-big and 4-little throughputs (perfect big+little balance)\n\n' + table(head, out), out, head)


if __name__ == '__main__':
    dirs = sys.argv[1:] or ['results/cpu']
    for d in dirs:
        strong(d); weak(d); ladder(d, 'ladder', 'L', None); ladder(d, 'loo', 'loo_', 'loo_full'); profile(d); tune(d); verify(d)
    if len(dirs) > 1:
        hetero(dirs)
