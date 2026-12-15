#!/usr/bin/env bash
# Hardware counters + sampled hot spots for ONE case. Runs inside the allocation.
#   perf_run.sh CASE OUTDIR [threads] [mode]      (env ST_* are passed through)
CASE=${1:?case}; OUT=${2:?outdir}; T=${3:-${OMP_NUM_THREADS:-4}}; MODE=${4:-}
ROOT=$(cd "$(dirname "$0")/.." && pwd); cd "$ROOT"
read NX NY NZ STEPS < <(python3 - "$CASE" <<'PY'
import json,sys
c={x['id']:x for x in json.load(open('benchmark/cases.json'))}[sys.argv[1]]
print(*c['dims'],c['steps'])
PY
)
IN=-; export ST_GEN=42    # input generated in RAM: no files, no quota
export OMP_NUM_THREADS=$T OMP_PROC_BIND=${OMP_PROC_BIND:-close} OMP_PLACES=${OMP_PLACES:-cores}
[ -n "$MODE" ] && export ST_MODE=$MODE
TAG=$OUT/perf_${CASE}_t${T}${MODE:+_$MODE}; mkdir -p "$OUT"
CMD="build/cpu GS $NX $NY $NZ $STEPS $IN /dev/null fp32"
if ! command -v perf >/dev/null; then echo "perf not found: timing only"; $CMD; exit 0; fi
# generic events (portable), then whatever AMD cache-fill / DRAM events this CPU lists
perf stat -x, -o "$TAG.generic.csv" -e task-clock,cycles,instructions,cache-references,cache-misses,L1-dcache-loads,L1-dcache-load-misses,branch-misses $CMD || echo "perf stat failed (perf_event_paranoid?)"
EVENTS=$(perf list 2>/dev/null | grep -oE "(l2_cache_req_stat\.[a-z_]+|l2_cache_accesses_from_dc_misses|l2_cache_misses_from_dc_misses|ls_any_fills_from_sys\.[a-z_]+|ls_dmnd_fills_from_sys\.[a-z_]+|ls_hw_pf_dc_fills\.[a-z_]+)" | sort -u | head -12 | paste -sd,)
[ -n "$EVENTS" ] && perf stat -x, -o "$TAG.cache.csv" -e "$EVENTS" $CMD || echo "no AMD cache-fill events listed by perf"
perf record -F 499 -g -o "$TAG.data" $CMD >/dev/null 2>&1 && perf report -i "$TAG.data" --stdio --no-children 2>/dev/null | head -60 > "$TAG.hotspots.txt"
echo "perf outputs: $TAG.*"; cat "$TAG".generic.csv 2>/dev/null | head -20
