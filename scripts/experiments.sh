# Experiment definitions (sourced by run_experiments.sh after lib.sh and set_partition).
# Every experiment writes CSVs under $OUT (= results/cpu/<partition>), is resumable and respects $BUDGET.

pick() { [ "$QUICK" = 1 ] && echo "$2" || echo "$1"; }   # pick FULL QUICK

exp_sysinfo() {   # machine description + sustained bandwidth per thread count (roofline input)
  launch env OUT="$OUT" PARTITION="$PARTITION" THREADS="$(thread_list)" bash "$ROOT/scripts/sysinfo.sh"
}

exp_verify() {    # correctness vs FP64 reference + slab-API self test
  local s
  for s in ${VERIFY_SUITES:-$(pick "smoke development precision" smoke)}; do
    bench run --suite "$s" --threads "$CORES" --repeat 1 --warmup 0 --verify all --label verify --csv "$OUT/verify_$s.csv"
  done
  launch env OMP_NUM_THREADS="$CORES" "$ROOT/build/test_api" | tee "$OUT/api_selftest.txt"
}

exp_tune() {      # coordinate-descent tuning -> tune_trials.csv, tune_best.csv (feeds make_tuned.py)
  local cases=${TUNE_CASES:-$(pick "R06,R10,R14,R18,R22,I12,A01,A03,A07,L03" "R10,R14,A01")}
  local t
  for t in $(thread_list | tr ',' ' '); do
    bench tune --cases "$cases" --threads "$t" --hetero "$HET" --tune-steps "${TUNE_STEPS:-12}" --repeat "$(pick 3 2)" \
          --csv "$OUT/tune_trials.csv" --best "$OUT/tune_best.csv" ${TUNE_SPACE:+--space "$TUNE_SPACE"}
  done
  [ "$DRY" = 1 ] || python3 "$ROOT/scripts/make_tuned.py" "$OUT/tune_best.csv" --out "$OUT/tuned.inc"
}

exp_profile() {   # time profile: per-thread compute vs wait, phase split, imbalance (+ barrier vs p2p vs dynamic ticket)
  local cases=${PROFILE_CASES:-$(pick "R10,R14,R18,R22,A01,A03" "R14,A01")} sy syncs="barrier p2p"
  [ "$HET" = 1 ] && syncs="barrier p2p p2p_dyn"
  for sy in $syncs; do
    bench run --cases "$cases" --threads "$([ "$CORES" = 1 ] && echo 1 || echo "1,$CORES")" --profile --repeat 3 --label "prof_$sy" --verify none \
          --env ST_SYNC=$sy --csv "$OUT/profile.csv"
  done
}

exp_strong() {    # strong scaling: fixed grid, 1..CORES threads, several kernel families + sequential baseline
  local cases=${STRONG_CASES:-$(pick "R14,R18,R22,A01,A03,A07" "R14,A01")} cfg name env
  bench run --cases "$cases" --exe "$ROOT/build/sequential" --threads 1 --repeat 3 --label seq --verify none --csv "$OUT/strong.csv"
  for cfg in "default|" "base|ST_MODE=base ST_NOTUNED=1" "blocked|ST_MODE=blocked ST_NOTUNED=1" "diamond_barrier|ST_SYNC=barrier ST_NOTUNED=1"; do
    name=${cfg%%|*}; env=${cfg#*|}
    mapfile -t E < <(envargs "$env")
    bench run --cases "$cases" --threads "$(thread_list)" --repeat "$(pick 5 3)" --label "strong_$name" "${E[@]}" --csv "$OUT/strong.csv"
  done
}

exp_weak() {      # weak scaling: work per thread constant (grid grows along Z with the thread count)
  local base=${WEAK_BASE:-256x256x64} steps=${WEAK_STEPS:-40} cfg name env t nx ny nz0
  IFS=x read -r nx ny nz0 <<< "$base"
  for cfg in "default|" "base|ST_MODE=base ST_NOTUNED=1"; do
    name=${cfg%%|*}; env=${cfg#*|}
    mapfile -t E < <(envargs "$env")
    for t in $(thread_list | tr ',' ' '); do
      bench run --custom "W$t:$nx,$ny,$((nz0 * t)),$steps" --threads "$t" --repeat "$(pick 5 3)" --label "weak_$name" "${E[@]}" \
            --verify "$([ "$t" = 1 ] && echo first || echo none)" --csv "$OUT/weak.csv"
    done
  done
}

# Cumulative ladder: each level ADDS one technique to the previous one (later env assignments override earlier ones).
LADDER=(
  "L01_omp_scalar|ST_MODE=base ST_KERNEL=scalar ST_PAD=0 ST_THP=0 ST_FTZ=0 ST_SYNC=barrier ST_NOTUNED=1 OMP_PROC_BIND=false"
  "L02_simd_vecext|ST_KERNEL=vec ST_PAD=1"
  "L03_ftz_daz|ST_FTZ=1"
  "L04_hugepages|ST_THP=1"
  "L05_avx512_intrin|ST_KERNEL=avx"
  "L06_row_blocking_r2|ST_KERNEL=avx_r2"
  "L07_cache_blocking|ST_MODE=blocked"
  "L08_overlap_temporal|ST_MODE=ot ST_D=2"
  "L09_diamond_barrier|ST_MODE=diamond ST_D=4 ST_SYNC=barrier"
  "L10_diamond_p2p|ST_SYNC=p2p"
  "L11_ticket_dynamic|ST_SYNC=p2p_dyn"
  "L12_nt_stores|ST_NT=1"
  "L13_proc_bind_close|OMP_PROC_BIND=close"
  "L14_tuned_table|RESET"
)
exp_ladder() {
  local cases=${LADDER_CASES:-$(pick "R10,R18,A01,I12,L03" "R10,R14")} th spec name delta acc E
  for th in ${LADDER_THREADS:-1 $CORES}; do
    [ "$th" = 1 ] && bench run --cases "$cases" --exe "$ROOT/build/sequential" --threads 1 --repeat 3 --label L00_sequential --verify none --csv "$OUT/ladder.csv"
    acc=""
    for spec in "${LADDER[@]}"; do
      name=${spec%%|*}; delta=${spec#*|}
      if [ "$delta" = RESET ]; then acc="OMP_PROC_BIND=close"; else acc="$acc $delta"; fi   # RESET: program defaults (tuned table active)
      mapfile -t E < <(envargs "$acc")
      bench run --cases "$cases" --threads "$th" --repeat "$(pick 5 3)" --label "$name" "${E[@]}" --csv "$OUT/ladder.csv"
    done
  done
}

# Leave-one-out ablation: start from the full default configuration and switch ONE technique off / change it.
LOO=(
  "full|"
  "no_intrinsics|ST_KERNEL=vec"
  "row_r2|ST_KERNEL=avx_r2"
  "row_r4|ST_KERNEL=avx_r4"
  "valign_shift|ST_KERNEL=avx_shift"
  "fewer_ops_l2|ST_KERNEL=avx_r2_l2"
  "no_ftz|ST_FTZ=0"
  "no_hugepages|ST_THP=0"
  "no_padding|ST_PAD=0"
  "no_p2p_barrier|ST_SYNC=barrier"
  "ticket_dynamic|ST_SYNC=p2p_dyn"
  "no_temporal|ST_MODE=blocked"
  "overlap_temporal|ST_MODE=ot"
  "depth_d1|ST_D=1"
  "depth_d2|ST_D=2"
  "depth_d8|ST_D=8"
  "x_chunk8|ST_BX=8"
  "nt_stores|ST_NT=1"
  "no_bind|OMP_PROC_BIND=false"
  "no_tuned|ST_NOTUNED=1"
)
exp_loo() {
  local cases=${LOO_CASES:-$(pick "R10,R18,A01,I12,L03" "R10,R14")} spec name env E
  for spec in "${LOO[@]}"; do
    name=${spec%%|*}; env=${spec#*|}
    mapfile -t E < <(envargs "$env")
    bench run --cases "$cases" --threads "$CORES" --repeat "$(pick 5 3)" --label "loo_$name" "${E[@]}" --csv "$OUT/loo.csv"
  done
}

exp_perf() {      # perf stat counters + hot spots (needs perf; see results/cpu/<p>/perf_*)
  local c
  for c in ${PERF_CASES:-$(pick "R10 R18" R14)}; do
    for m in base diamond; do launch bash "$ROOT/scripts/perf_run.sh" "$c" "$OUT" "$CORES" "$m"; done
  done
}

exp_prepare() {   # nothing to do: inputs are generated and verified in RAM (no disk, no quota); kept for --disk workflows
  bench prepare --suite "${PREP_SUITE:-development}"
}
