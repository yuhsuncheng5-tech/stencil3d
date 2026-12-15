# CPU 後端（多核心，含 big/little 異質核心）

## 重點
- 可執行檔 `build/cpu`：介面同基準 `./cpu GS NX NY NZ STEPS IN OUT fp32`。
- 整合 API（slab 局部更新）：`include/stencil_cpu.hpp`，連結 `libstencil_cpu.a`（CMake target `stencil_cpu`）：

      stencil_cpu::step_gray_scott_cpu(U_in, V_in, U_out, V_out, NX, NY, NZ, z_start, z_end, rU, rV, dt, F, k);   // 稠密 layout
      stencil_cpu::step_gray_scott_cpu_region(U_in, V_in, U_out, V_out, GridDesc, Region, rU, rV, dt, F, k);       // 任意 stride，y/z 範圍

  只寫 slab 內部點（`[z_start,z_end)`，x∈[1,NX-2]），讀取多一層 halo；邊界不動；`dt != 1` 也支援。
- **執行緒數與綁核完全不在程式內決定**：只看 `OMP_NUM_THREADS`、`OMP_PROC_BIND=close`、`OMP_PLACES=cores`。
  程式只「讀取」被分到的 CPU 的最高頻率來偵測 big+little 混合（`ST_HETERO=0/1` 可強制），
  混合時自動改用動態 ticket 排程（`p2p_dyn`、`OMP_SCHEDULE=dynamic`）。

## 建置
    scripts/build.sh                      # g++，-march=native（請在目標節點型別上編譯；舊 GCC 不認得 znver5 時 MARCH=znver4）
    cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j4   # 也可（含 stencil_cpu、test_api、工具）

## 實驗
    scripts/run_experiments.sh -e EXPS -p big,little,mixed [-q] [-b SEC] [-c N] [-l srun|direct] [-n]
      EXPS: sysinfo verify tune profile strong weak ladder loo perf prepare summary all
- 預設**每個（partition, 實驗）只開一次 `srun -p P -N1 -n1 -c CORES`**，該實驗的所有量測共用這個 allocation；`-b SEC` 是每個 srun 的時間預算（超過就不再開新量測），
  所有 CSV 可續跑：重跑同一指令會跳過已完成的列。
- **完全不使用磁碟配額**：輸入由程式在 RAM 內生成（`ST_GEN=42`，與 `gen_input` 逐位元相同），驗證在 RAM 內與 FP64 reference 比對
  （`ST_VERIFY=1`，容許值與 `judge` 相同；768³ 約需 22 GB RAM，超過 `--max-verify-gb 24` 會自動略過驗證）。
  唯一會寫檔的是 sequential 基準（只吃檔案，限 ≤17M 點，寫在節點本機 `/tmp/stencil_$USER`）。結果目錄只有小型 CSV/TXT。
每個 partition 一個結果目錄 `results/cpu/<partition>/`。

| 實驗 | 檔案 | 內容 |
|---|---|---|
| sysinfo | sysinfo.txt, membw.csv | CPU/頻率/快取、各執行緒數的持續記憶體頻寬（roofline） |
| verify | verify_*.csv, api_selftest.txt | 對 FP64 reference 驗證、slab API 自測 |
| tune | tune_trials.csv, tune_best.csv, tuned.inc | 座標下降調參（kernel/sync/D/By/Bz/Bx/NT）＋準確度閘門 |
| profile | profile.csv, profile.prof.csv | 每執行緒 compute/wait、P1–P4 phase、imbalance（barrier vs p2p vs ticket） |
| strong | strong.csv | 固定網格，1..N 執行緒；base/blocked/diamond(barrier)/default；含 sequential 基準 |
| weak | weak.csv | 每執行緒工作量固定（Z 軸隨執行緒數增長） |
| ladder | ladder.csv | 技術逐項「疊加」：omp_scalar → SIMD → FTZ → THP → AVX-512 → row blocking → cache blocking → OT → diamond → p2p → ticket → NT → bind → tuned |
| loo | loo.csv | 完整設定下逐項「移除/更換」一個技術 |
| perf | perf_*.{csv,txt} | perf stat 計數器與熱點（需要 perf） |
| summary | summary_*.txt/.csv | 以上全部的整理表（speedup、efficiency、ladder 增益、wait%…；多 partition 時多一份 hetero 比較） |

把調參結果烘進程式：

    scripts/run_experiments.sh -p big -e tune
    python3 scripts/make_tuned.py results/cpu/big/tune_best.csv results/cpu/mixed/tune_best.csv --out src/cpu/tuned.inc
    scripts/build.sh        # ST_* 環境變數仍可覆蓋；ST_NOTUNED=1 關閉查表

## 執行期開關（皆為環境變數，預設值即最佳猜測）
`ST_MODE` base|blocked|ot|diamond ・ `ST_KERNEL` scalar|vec|avx|avx_r2|avx_r4|avx_shift|avx_r2_l2|avx_r4_l2 ・
`ST_SYNC` barrier|p2p|p2p_dyn ・ `ST_D/ST_BY/ST_BZ/ST_BX` ・ `ST_NT` ・ `ST_PAD` ・ `ST_THP` ・ `ST_FTZ` ・
`ST_HETERO` ・ `ST_PROFILE=1`（stderr 輸出 PROFILE 行）・ `ST_VERBOSE=1`
