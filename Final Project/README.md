# Stencil3D 期末專題｜閱讀與重現

先讀 [Report.md](Report.md)，再用瀏覽器開啟 [54 題互動圖表](Results/index.html)。圖表可離線搜尋題號、尺寸和分派差距。中文[規格 PDF](Source/SPEC.pdf) 與[英文規格](Source/SPEC.md) 描述團隊規劃，實際完成範圍以報告為準。

## 原始碼與測試

在 Linux 或 WSL 的專題根目錄執行。需要 Python 3、C++17，以及支援目標 GPU 的 CUDA Toolkit。下列架構值 120 適用於本次 RTX 5090。

### 直接編譯

以下流程可在沒有 CMake 的環境執行。若 CUDA 安裝於其他目錄，請調整 nvcc 路徑。

```bash
cd Source
mkdir -p build
g++ -O3 -std=c++17 -ffp-contract=off -Iinclude benchmark/reference.cpp -o build/reference
g++ -O3 -std=c++17 -ffp-contract=off -fno-tree-vectorize -Iinclude src/serial/sequential.cpp -o build/sequential
g++ -O2 -std=c++17 -Iinclude -Isrc/gpu benchmark/test_z_streaming.cpp -o build/test_z
g++ -O2 -std=c++17 -Iinclude benchmark/test_gpu_dispatch.cpp -o build/test_dispatch
./build/test_z && ./build/test_dispatch
/usr/local/cuda/bin/nvcc -O3 -std=c++17 -arch=sm_120 -Iinclude src/gpu/naive.cu -o build/gpu
python3 benchmark/runner.py run --backend gpu --case R14 --repeat 7
```

### 使用 CMake

```bash
cd Source
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES=120
cmake --build build -j 2
ctest --test-dir build --output-on-failure
python3 benchmark/test_judge.py
python3 benchmark/test_gpu4_campaign.py
python3 benchmark/test_gpu_streaming.py --final-matrix
python3 benchmark/runner.py run --backend gpu --case R14 --repeat 7
```

僅驗證 CPU 時設定 `-DSTENCIL_ENABLE_CUDA=OFF`，省略 GPU 測試，將最後一行的 backend 換成 `sequential`。單題 runner 用於功能檢查。正式計時在同一程序內完成暖機及七次量測。

| 要查的內容 | 入口 |
|---|---|
| FP32 算式、格點資料與循序版 | [stencil.hpp](Source/include/stencil.hpp) · [sequential.cpp](Source/src/serial/sequential.cpp) |
| CUDA 執行入口及各版本選擇 | [naive.cu](Source/src/gpu/naive.cu) · [版本表](Source/README.md) |
| Z 串流、共享記憶體、Halo、FMA、Trim | [z_streaming.hpp](Source/src/gpu/z_streaming.hpp) |
| 分派公式與測資 | [gpu_dispatch.hpp](Source/include/gpu_dispatch.hpp) · [cases.json](Source/benchmark/cases.json) |
| 參考解與誤差檢查 | [CPU FP64](Source/benchmark/reference.cpp) · [GPU FP64](Source/benchmark/gpu4_fp64.cu) · [評分](Source/benchmark/judge.py) |

## 正式實驗

限具備相同 Slurm 分區與 GPU4 節點的環境。從一份全新解壓的 `Source` 目錄啟動，節點的 `/tmp` 須至少有 11 GiB 可用空間。每個 job 申請 1 CPU、1 GPU、上限 300 秒，軟預算 278 秒，同帳號最多兩個排隊或執行中的 job。每題完成後釋放輸入及 FP64 參考陣列。

```bash
bash benchmark/gpu4_final.sh start
bash benchmark/gpu4_final.sh watch
```

以 Ctrl+C 離開監看。若 controller 中斷，可用 `bash benchmark/gpu4_final.sh resume` 續跑。看到 `FINISHED scan_pass=540/540` 後執行 `bash benchmark/gpu4_final.sh pack`，取得 `results.zip`。下載並驗證結果後，`clean` 子命令可搭配本機結果檔的 SHA256 清除遠端封裝及空暫存目錄，保留 checkpoint。

## 結果檔案

| 檔案 | 用途 |
|---|---|
| [layouts-1350.csv](Results/layouts-1350.csv) | 第一輪 54 題 × 25 配置，含 Naive 與 B1–B4、C1–C4 各三種 Bz。 |
| [final-540.csv](Results/final-540.csv) | 最終輪每組的中位數、速度、誤差與 GPU 型號。 |
| [samples.csv](Results/samples.csv) | 每組七次計時，單位 ms。 |
| [cases.csv](Results/cases.csv) | 每題十種時間，另列最快配置、最終分派、加速與誤差。 |
| [RTX5060](Results/RTX5060/) | 本機 SASS 熱點及各輪 profile 摘要。檔名中的 variants、group36、halo-fma、trim 依實驗順序排列。模式末尾的 + 表示開啟全域列補齊。 |

原始計時輪分別指定各 kernel，當時 auto 的分塊路徑仍是 C1。繳交版已改為 Trim，Bz 公式不變。`loss_pct` 為分派時間除以該題最佳時間後減一、再乘 100。`speedup` 為同題 Naive 時間除以分派時間。`gstencil_s` 每次計入一對 U、V 的有效更新，排除邊界與重複 halo 工作。
