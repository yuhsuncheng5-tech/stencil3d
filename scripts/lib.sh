# Shared settings for the experiment scripts (sourced by run_experiments.sh).
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
declare -A PCORES=([big]=4 [little]=4 [mixed]=8)      # Ryzen AI 7 350 course nodes: partition -> physical cores
NODES=${NODES:-1}; NPROC=${NPROC:-1}                   # srun -p $PARTITION -N$NODES -n$NPROC -c $CORES ...
LAUNCH=${LAUNCH:-srun}                                 # srun: wrap every experiment step | direct: already inside an allocation / local box
DATA=${DATA:-${STENCIL_DATA:-${TMPDIR:-/tmp}/stencil_${USER:-u}}}   # only the sequential baseline / --disk mode write files here (node-local /tmp by default)
OUT_BASE=${OUT_BASE:-$ROOT/results/cpu}
BUDGET=${BUDGET:-0}                                    # seconds per srun step after which no new run is started (0 = unlimited); steps are resumable
QUICK=${QUICK:-0}; DRY=${DRY:-0}
export OMP_PROC_BIND=${OMP_PROC_BIND:-close} OMP_PLACES=${OMP_PLACES:-cores}   # placement only through the environment

set_partition() {
  PARTITION=$1
  CORES=${CORES_OVERRIDE:-${PCORES[$PARTITION]:-$(nproc)}}
  OUT=$OUT_BASE/$PARTITION
  HET=0; [ "$PARTITION" = mixed ] && HET=1
  mkdir -p "$OUT" "$DATA"
}
launch() {
  if [ "$DRY" = 1 ]; then echo "[dry] $*"; return 0; fi
  if [ "$LAUNCH" = srun ]; then srun -p "$PARTITION" -N"$NODES" -n"$NPROC" -c "$CORES" "$@"; else "$@"; fi
}
# thread counts 1,2,4,.. up to CORES (CORES always included; never more than CORES: no oversubscription)
thread_list() { local t=1 l=""; while [ "$t" -lt "$CORES" ]; do l+="$t,"; t=$((t * 2)); done; echo "${l}${CORES}"; }
bench() {
  launch python3 "$ROOT/scripts/cpu_bench.py" "$@" --data "$DATA" --partition "$PARTITION" --resume ${DEADLINE:+--deadline "$DEADLINE"}
}
envargs() { local kv; for kv in $1; do printf -- '--env\n%s\n' "$kv"; done; }   # "A=1 B=2" -> --env A=1 --env B=2
