# Stencil3D CPU–GPU 協同運算

此目錄收錄 [PP_FP e9fe63f](https://github.com/raeyu0714/PP_FP/tree/e9fe63feb5075f165b2b88c78215a7b54e5ed59e) 的求解器、建置設定、測試與量測腳本。請在此目錄獨立建置。上層的 CPU 和 GPU 程式保持原樣。

- [動態工作分配與常駐區](src/cuda_resident_tail.hpp) 將溢出區域切成 Z 軸區塊，支援固定比例、Work Stealing、Guided 和 Feedback。
- [核心串接](src/cuda_team.hpp) 與 [CPU 分批計算](include/tail_cpu.hpp) 使用既有的團隊核心。正式量測腳本自動抓取 CPU 3d9ff17、GPU 7ab53f4。
- [期末簡報、講稿與正式數據](../Final%20Project/Presentation/) 對應 64 GiB、12 步、兩核的五輪測試。
- [原始測量與執行紀錄](https://github.com/raeyu0714/PP_FP/tree/999c895/benchmark/results/gpu4-repair-focus-20261219) 保留於 PP_FP。需要歷史原始檔的 repair 指令請在完整 PP_FP checkout 執行。

## 本機檢查

從 stencil3d 根目錄進入 Hybrid。需要 CMake 3.18 以上、C++17、OpenMP、Python 及 NumPy。

```bash
cd Hybrid
cmake -S . -B build -DPPFP_CUDA=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build -j 2
ctest --test-dir build --output-on-failure
python3 tests/test_cooperation.py
bash scripts/cooperation.sh plan focus
```

## GPU4 正式實驗

在 Hybrid 目錄從 Slurm 提交節點執行。預設每次最多兩顆 CPU 核心、一張 GPU、96 GiB 主記憶體及五分鐘。先確認節點可用 CUDA 13.3 及 NumPy。

```bash
RESEARCH_NODE=gpu4 TEAM_MEM=96G bash scripts/cooperation.sh focus
```

腳本會獨立建置 CUDA 版本。兩種時間深度各比較 GPU-only、固定 30% 與 Work Stealing，每組五輪。檢查輸出的 summary.csv 是否有 30 筆 PASS，並參考 cooperation.csv 的配對中位數。其他測試見 [實驗說明](benchmark/COOPERATION.md)。
