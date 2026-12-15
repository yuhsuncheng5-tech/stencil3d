#!/usr/bin/env bash
# Runs INSIDE the allocation. Env: OUT, THREADS (comma list), PARTITION. Output is kept short (grouped by CPU type).
OUT=${OUT:-results/cpu/local}; mkdir -p "$OUT"
ROOT=$(cd "$(dirname "$0")/.." && pwd)
{
  echo "## date / host / partition"; date; hostname; echo "partition=${PARTITION:-?}"
  echo "## lscpu (key lines)"
  lscpu | grep -E "Model name|^CPU\(s\)|Thread|Core\(s\)|Socket|NUMA node\(s\)|L1d|L2|L3|max MHz|min MHz|Virtualization"
  lscpu | grep -oE "avx512[a-z_0-9]*|avx2|fma|avx_vnni" | sort -u | paste -sd' ' | sed 's/^/isa: /'
  echo "## CPUs available to this job, grouped by (max MHz, L2, L3, SMT siblings) -- big and compact cores show up as different groups"
  python3 - <<'PY'
import os
from collections import defaultdict
def rd(p):
    try: return open(p).read().strip()
    except OSError: return '?'
def ranges(v):
    v = sorted(v); out = []; a = b = v[0]
    for x in v[1:]:
        if x == b + 1: b = x
        else: out.append((a, b)); a = b = x
    out.append((a, b))
    return ','.join(str(a) if a == b else f'{a}-{b}' for a, b in out)
allowed = sorted(os.sched_getaffinity(0)); g = defaultdict(list)
for c in allowed:
    b = f'/sys/devices/system/cpu/cpu{c}'
    g[(rd(b+'/cpufreq/cpuinfo_max_freq'), rd(b+'/cache/index2/size'), rd(b+'/cache/index3/size'), rd(b+'/topology/thread_siblings_list').count(',') + 1)].append(c)
print(f'{len(allowed)} CPUs allowed')
for (f, l2, l3, smt), cpus in sorted(g.items()):
    print(f'  max_khz={f} L2={l2} L3={l3} threads_per_core={smt}: cpus {ranges(cpus)} ({len(cpus)})')
if len(allowed) <= 16:
    for c in allowed:
        print(f"  cpu{c}: cur_khz={rd(f'/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_cur_freq')}")
print('heterogeneous (detected by max MHz):', len({k[0] for k in g}) > 1)
PY
  echo "## memory"; free -g | head -2
  echo "## THP / perf"; cat /sys/kernel/mm/transparent_hugepage/enabled; echo "perf_event_paranoid=$(cat /proc/sys/kernel/perf_event_paranoid)"; command -v perf || echo "perf: not found"
  echo "## compiler"; g++ --version | head -1; g++ -march=native -Q --help=target 2>/dev/null | grep -E "^\s+-march=|avx512f " | head -2
  echo "## env"; env | grep -E "^(OMP_|SLURM_(JOB_ID|CPUS|PARTITION|NODELIST))" | sort
  echo "## disk (where results / scratch go)"; df -h "$OUT" 2>/dev/null | tail -1; df -h "${TMPDIR:-/tmp}" 2>/dev/null | tail -1; quota -s 2>/dev/null | head -4
} 2>&1 | tee "$OUT/sysinfo.txt"
echo "partition,threads,read_GBs,copy_GBs" > "$OUT/membw.csv"
for t in ${THREADS//,/ }; do
  res=$(OMP_NUM_THREADS=$t OMP_PROC_BIND=close OMP_PLACES=cores "$ROOT/build/membw" 1024)
  echo "$res" | head -2
  echo "${PARTITION:-?},$t,$(echo "$res" | awk '/^read/{print $3}'),$(echo "$res" | awk '/^copy/{print $3}')" >> "$OUT/membw.csv"
done
