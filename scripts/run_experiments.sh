#!/usr/bin/env bash
# Top-level experiment launcher for the CPU backend.
#
#   scripts/run_experiments.sh -e EXPERIMENTS [-p PARTITIONS] [options]
#
#   -e LIST    comma list of: sysinfo verify tune profile strong weak ladder loo perf prepare summary all
#              (all = sysinfo,verify,tune,strong,weak,ladder,loo,profile,perf,summary)
#   -p LIST    Slurm partitions, run one after the other: big,little,mixed (default mixed); "local" = this machine
#   -c N       use N cores instead of the partition default (big 4, little 4, mixed 8); never above what the node has
#   -o DIR     result root (default results/cpu; one subdirectory per partition; only small CSV/TXT files)
#   -d DIR     scratch dir for the few cases that need files (sequential baseline); default node-local /tmp/stencil_$USER
#   -b SEC     per srun step: stop starting new runs after SEC seconds (every step is resumable: run the same command again)
#   -l MODE    srun (default: ONE `srun -p P -N1 -n1 -c CORES` per partition x experiment) | direct (already inside an allocation)
#   -q         quick mode (fewer cases / repeats)         -n  dry run: only print the commands
#
# Correctness is checked in RAM (no disk quota used): ST_GEN generates the input, ST_VERIFY compares with an FP64 reference.
#
# Examples
#   scripts/run_experiments.sh -p mixed -e verify                  # correctness on the whole node
#   scripts/run_experiments.sh -p big,little,mixed -e strong,weak  # scaling on every core type, then the hetero comparison
#   scripts/run_experiments.sh -p mixed -e ladder,loo -q -b 240    # ablations with a short wall-time budget
#   scripts/run_experiments.sh -p big -e tune && cp results/cpu/big/tuned.inc src/cpu/tuned.inc && scripts/build.sh
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
EXPS=""; PARTS=mixed
while getopts "e:p:c:o:d:b:l:qnh" o; do
  case $o in
    e) EXPS=$OPTARG ;; p) PARTS=$OPTARG ;; c) CORES_OVERRIDE=$OPTARG ;; o) OUT_BASE=$(realpath -m "$OPTARG") ;; d) DATA=$OPTARG ;;
    b) BUDGET=$OPTARG ;; l) LAUNCH=$OPTARG ;; q) QUICK=1 ;; n) DRY=1 ;; *) sed -n '2,27p' "$0"; exit 0 ;;
  esac
done
[ -z "$EXPS" ] && { sed -n '2,27p' "$0"; exit 1; }
[ "$EXPS" = all ] && EXPS=sysinfo,verify,tune,strong,weak,ladder,loo,profile,perf,summary
export QUICK DRY
[ -n "${CORES_OVERRIDE:-}" ] && export CORES_OVERRIDE
source "$HERE/lib.sh"; source "$HERE/experiments.sh"
[ -x "$ROOT/build/cpu" ] || { echo "build first: scripts/build.sh"; exit 1; }
[ "${BUDGET:-0}" -gt 0 ] && [ "$LAUNCH" = direct ] && export DEADLINE=$(( $(date +%s) + BUDGET ))
dirs=()
for part in ${PARTS//,/ }; do
  set_partition "$part"; dirs+=("$OUT")
  echo "=============== partition=$PARTITION cores=$CORES out=$OUT ==============="
  for e in ${EXPS//,/ }; do
    [ "$e" = summary ] && continue
    declare -F "exp_$e" >/dev/null || { echo "unknown experiment: $e"; exit 1; }
    echo "--------------- $e ---------------"
    if [ "$LAUNCH" = srun ]; then      # one allocation per (partition, experiment): all runs of the experiment share it
      cmd=(srun -p "$PARTITION" -N"$NODES" -n"$NPROC" -c "$CORES" bash "$HERE/run_experiments.sh" -l direct -p "$PARTITION" -e "$e" -o "$OUT_BASE" -c "$CORES")
      [ -n "${DATA:-}" ] && cmd+=(-d "$DATA"); [ "${BUDGET:-0}" -gt 0 ] && cmd+=(-b "$BUDGET"); [ "$QUICK" = 1 ] && cmd+=(-q)
      if [ "$DRY" = 1 ]; then echo "[dry] ${cmd[*]}"; else "${cmd[@]}"; fi
    else
      "exp_$e"
    fi
  done
done
if [[ ",$EXPS," == *,summary,* && "$DRY" != 1 ]]; then python3 "$ROOT/scripts/summarize.py" "${dirs[@]}"; fi
