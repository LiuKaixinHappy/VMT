# 在另一台机器运行 VMT 沙箱评测

## 从 GitHub 一键复现

安装 Git 和 Docker，启动 Docker 的 Linux 容器服务。在 macOS、Linux 或 Windows 的 WSL 内打开 Bash，执行下面三行。已克隆仓库时，只需在仓库根目录执行最后一行。

```bash
git clone --depth 1 https://github.com/LiuKaixinHappy/VMT.git
cd VMT
bash sandbox.command --reproduce
```

启动脚本按 Docker 服务端架构选择仓库中的 ARM64 或 x86-64 模拟器，核对 SHA-256。首次使用时自动拉取与该二进制匹配的 Python 镜像。之后直接复用 Docker 缓存。无需单独下载压缩包、编译 gem5 或在宿主安装 Python。运行仿真时容器禁止联网，程序目录只读。Docker 需要能挂载当前目录，路径中不能含冒号。

**成功标志**为终端打印 `PASS: both sandbox suites verified.`。在 `results/<UTC 时间>-<随机串>/` 生成以下内容。

| 相对路径 | 用途 |
|---|---|
| `report.html` | 总览，显示两次复核的状态和详细报告入口 |
| `verification.json` | 机器可读的复核状态，成功时 `verified` 为 true |
| `standard/report.html` | 8 组标准负载，152 次仿真，两个进程数和 30 档输入速率 |
| `order/report.html` | 4 组排队顺序，76 次仿真，固定 9 ms 目标和 16 档输入速率 |

桌面环境会尝试自动打开总览。服务器运行可以加 `VMT_OPEN=0`，按终端最后显示的 `Report:` 路径把整个结果目录拷回本机。只拷贝某个详细报告 HTML 也能离线查看图表和试算 SLO，保留其他文件才能使用 CSV、统计和日志链接。完整结果约 145 MiB。

每次复现先从原始统计、指令数、输出和日志复核每次仿真，再重算排队模型。标准组额外比对 40 条历史与补充记录。两组共比对 [120 条沙箱参考记录](../reference/sandbox.csv)，包括周期、换出次数、最大慢化、延迟门槛、最高合格档和固定速率的 P99。标准组的固定速率取本行 FIFO 服务率的 80%，入队顺序组取 1750 QPS。整数计数必须一致，浮点允许 `1e-9` 的相对或绝对误差。复核失败时返回非零状态，在总览显示出错项目。

## 换用自己的负载

将可信的静态 AArch64 Linux ELF、可选的清单或切片放在仓库的 [inputs/](../inputs/) 下，双击 macOS 上的 **`sandbox.command`**，或执行 `bash sandbox.command`。脚本优先使用自定义输入，空目录时自动运行上述完整复现。自定义负载和单独运行的一套实验各生成一份独立的 `report.html`。默认使用 4 和 8 个逻辑进程，共用一颗 2 GHz ARM O3 核的两个执行槽。

| 想做的事 | 命令 |
|---|---|
| 换用一个已有负载目录 | `bash sandbox.command "/path/to/my workloads"` |
| 复现全部 8 组、4 和 8 进程共 16 组对比 | `bash sandbox.command workloads` |
| 只跑长短任务的入队顺序实验 | `bash sandbox.command --order` |
| 只跑 4 进程，缩短试跑时间 | `bash sandbox.command "/path/to/my workloads" 4` |
| 测带 START 和 END 标记的切片 | `bash sandbox.command tests/roi 4 --roi` |
| 读取每个程序的 ksim 边界 | `bash sandbox.command tests/ksim 4` |
| 指定每个切片 START 后的提交指令数 | `bash sandbox.command "/path/to/slices" 4 --ksim --insts 385`，385 仅为示例 |
| 服务器上复现，避免弹窗 | `VMT_OPEN=0 bash sandbox.command --reproduce` |
| 用原来的脚本开启同一套评测 | `bash run.sh inputs --sandbox` |
| 仅运行原来的 SMT2、FIFO 和 VMT 周期对比 | `bash run.sh inputs` |

## 只配置测试负载

**直接放 ELF**。没有 `batches.json` 时递归发现 ELF，每个文件独立成组，重复装入 N 个私有进程。支持静态、非 PIE、小端、64 位的 Linux AArch64 ELF。宿主为 x86-64 时，待测程序仍应为 AArch64。普通程序需能独立完成并返回 0。当前状态搬运仅覆盖整数和条件码，请使用确定性、单线程、无动态加载器、无 SIMD/浮点目的寄存器的程序。总模拟内存 512 MiB。

**混合队列**。将 `batches.json` 放在输入目录根部。以下示例依次装入两个长任务和两个短任务，8 进程时重复该顺序。程序、工作目录和标准输入均用相对路径。清单存在时只跑清单中的任务。

```json
{
  "workloads": {
    "long-first": ["long.elf", "long.elf", "short.elf", "short.elf"],
    "alternating": ["long.elf", "short.elf"]
  }
}
```

每组可写 1 至 8 项，程序名可替换为 `{"elf":"short.elf","args":["--count","32"],"stdin":"in.txt","cwd":"."}`。可选 `expected_stdout`、`expected_insts` 和 `sha256` 做独立校验。参考 `tests/io/batches.json`。命令行参数、时间戳、输出和路径会存入结果，请勿传入敏感信息。

**控制入队顺序**。使用 `--order` 时，每四个任务分别按长短长短、短长短长、长长短短、短短长长排队。相同 N 的四组使用相同程序集合和相同到达序列，固定 9 ms 示例目标和 250 至 4000 QPS 的 16 档输入。详见 [任务顺序](../workloads/order.batches.json) 与 [速率配置](../workloads/order.sandbox.json)。

**切片**。有 `ksim.json` 时，沙箱入口自动选择 ksim，按实际提交的 START 和声明的计数、PC 或标记结束。缺失可靠终点时请向采集端确认，不要用任意指令数代替完整区域。普通 ROI 默认识别 `0xff410110` → `0xff400110`。所有进程先到达起点屏障再统一计时，独占参照使用自己的屏障。若只想双击运行 ROI，可在输入目录放 `sandbox.json`，内容为 `{"measurement":"roi"}`。

## 可选的负载和 SLO 参数

无需提供 `sandbox.json`。默认按整批泊松到达，使用每行 FIFO 批次时长的 4 倍作为示例 P99 目标。**有真实目标时，建议填写固定的 `slo_us`，或在报告顶部输入统一门槛试算**。阈值单位是微秒，1 ms 等于 1000 µs。试算沿用保存的分位数，只改变页面上的判定，无法反推新目标下精确的逐请求达标率，因此试算时停用达标率图。原始文件和 CSV 保持不变。

以下是可直接修改的 `sandbox.json` 示例。

```json
{
  "measurement": "auto",
  "slo_us": 1000,
  "rr_cycles": [512, 4096],
  "arrival": "burst",
  "loads": [0.2, 0.4, 0.6, 0.8, 0.9, 1, 1.2, 1.5, 2],
  "samples": 10000,
  "warmup": 1000,
  "seeds": [11, 29, 47]
}
```

| 字段 | 含义 |
|---|---|
| `measurement` | `auto`、`exit`、`roi`、`roi-reverse` 或 `ksim`。默认 auto 优先看命令行，其次看 ksim.json，否则按正常退出。显式配置不能和命令行冲突。 |
| `rr_cycles` | 1 至 6 个不重复的正整数，单位为模拟核周期。默认 512 和 4096，分别是 0.256 和 2.048 µs。用于比较硬件调度时机。 |
| `loads` | 相对每行 FIFO 满载服务率的倍率。每档所有策略使用相同的绝对输入速率。省略时从 5% 到 100% 每 5 个百分点一档，再从 110% 到 200% 每 10 个百分点一档。 |
| `rates_qps` | 可用 `"rates_qps":[200,500,800,1000]` 替代 loads，直接指定每秒请求数。两者只能选一个。最多 64 档。 |
| `arrival` | `burst` 使 N 个请求同时到达，相邻批次间隔服从指数分布。`poisson` 逐个请求到达，按输入顺序凑齐 N 个，低负载时可能因凑批等待导致超时。 |
| `arrival: trace` | 同时填写 `"trace_us":"times.json"`。文件是从小到大、可重复、非负的请求到达时间戳数组，单位 µs，至少 warmup + samples 个。保留前缀内的相对间隔和同时到达关系，按各档 QPS 缩放，按顺序凑批，只使用一条序列。只提供时间戳，不改变清单里的程序顺序。 |
| `samples`、`warmup` | 每档每种子回放的计入请求数与预热请求数。分别至少 1000、0，均为 8 的倍数且不超过 100 万。 |
| `seeds` | 1 至 16 个不同的 32 位非负整数。每个种子对应一条共享的随机到达序列。 |

## 报告应该怎样读

**首先看最高达标档位，再看代价由谁承担。** 选一行对比 VMT、FIFO 和两档 RR。在“逐档分析”选择相同的输入速率，查看两者的 P99、是否达标和变化幅度。默认选择最接近 FIFO 满载服务率 80% 的一档。点击图中圆点或表中输入 QPS 也能切换。再查看每个任务的完成时间与 slowdown，检查关键任务是否推迟。若最高测试速率仍达标，可加密或提高扫描档位。没有合格档位时不会用 0 当分母算收益。

### gem5 直接测量

| 对照 | 用途 |
|---|---|
| SOLO | 同一条目单独运行，独占 O3 资源。每个不同的 ELF、参数、输入、工作目录和切片配置组合在本组中单测一次。 |
| SMT2 | 只运行队列开头两个进程，作为旧报告中的双线程参考，不参与 N 进程收益计算。 |
| FIFO | 只在退出或切片结束时补位。 |
| RR | 时间片从获得执行槽开始。到期后若有候补，在可重放的 ROB 队首换出。微操作、不可重放指令、没有候补或尚未取得必要进展时允许推迟。和 VMT 共用真实冲刷、排空、2 周期 ASID 成本以及共享缓存内的寄存器搬运。 |
| VMT | 队首符合条件的在途读已等待至少 32 周期，且有就绪候补时换出。 |
| IDEAL | VMT 的状态搬运消融。保留相同的物理页布局，取消 ASID 交接成本和寄存器流量。仍要冲刷、排空和重取，执行次序也可能改变，结果不保证是上界。 |

- 批次加速为 FIFO 整核周期 ÷ 策略整核周期。批次服务率为 N × 2 GHz ÷ 整核周期。每周期 500 tick，1 µs 为 2000 周期。普通退出模式总周期含第 0 拍，任务延迟按实际退出 tick 计算，两者可差 1 拍。
- 任务延迟从启动或共用起点屏障到该进程完成。首次获槽等待从第一个可用周期到首次获得执行槽，不包含后续换出时间。slowdown 为本任务延迟 ÷ 相同输入的独占延迟。独占时的预热、地址布局和缓存状态可能不同。
- 先校验每种策略的工作量、输出、窗口、槽预算和切换记录，再比较。独占运行可以有不同 PID 和预热时刻。任何必要对照缺失或不等价，该档不生成沙箱汇总。原始 FIFO/VMT 周期配对单独校验。
- 4、8 个同步任务的最近秩 P99 都等于最大值，直接测量只列平均值、最大值、逐任务结果和提前或推迟数。

### 到达流估算

同一行中各策略复用相同的输入顺序和到达时间。上批释放前不接纳下一批。每批从上批释放与本批最后到达的较晚时刻开始。用模拟器记录的整批周期确定释放时刻，用各进程完成偏移确定请求完成时刻。每个请求从自己的到达时刻计时，包含凑批和排队。预热结束保留积压，测量队列全部排空，不丢弃超时的样本。

每条序列按最近秩计算分位数。各档汇总取跨种子的最大 P50、P95、P99、P99 首次获槽等待和 P99 slowdown，达标率取最小值。完成 QPS 从首个计入请求到达到最后一批释放计算，再对种子取平均。最高合格档位必须同时满足 **每条序列 P99 ≤ SLO** 且 **输入速率严格小于该策略满载服务率**。只在实际扫描点中取最大值，不对档位间插值。

这个模型适用于按批放行的单核服务。每次回放复用固定批次的服务时间，不模拟跨批缓存变化、连续补位、真实 Linux 抢占、虚拟化、网络或外部 I/O。增加随机种子只能增加到达流样本。**这些 P99 和 QPS 是假设下的估算，不能直接承诺生产沙箱性能。**

## 输出与复核

- `report.html` 离线查看，`sandbox_metrics.csv` 按策略汇总，`sandbox_requests.csv` 是 gem5 逐任务延迟。后者的 `delta_vs_fifo_cycles` 为策略减 FIFO，正数代表变慢。
- `sandbox_sweep.csv` 每个策略和输入速率一行，`stable` 为输入低于满载服务率，`passed` 还要求 P99 达标。`sandbox_trials.csv` 保存每条到达序列的结果。
- `summary.csv`、`pairs.csv` 保留原来的周期对比。`runs.csv`、`processes.csv` 包括所有控制组，`raw/` 保存每次仿真命令、输入清单、日志和统计。汇总输入与结果见 `settings.json`、`results.json`。
- 失败时退出码非零。查看 `errors.csv` 和相应的 `raw/*/*/gem5.log`。输入错误请先核对目录、文件格式、标记和终点。运行超时可调整 `VMT_MAX_TICKS` 和 `VMT_TIMEOUT`，默认每次仿真 50000000000 tick 和 3600 秒。默认 `VMT_WORKERS=2` 控制宿主上并行的独立仿真数。

如需独立复核或仅重建报告，可使用 Python 3.9+ 标准库。将 RUN 换成单次详细报告所在目录，例如完整复现下的 `standard/` 或 `order/`。

```bash
RUN="results/your-run-directory"
python3 -B scripts/check_run.py "$RUN"
python3 -B runner/report.py "$RUN"
```

若使用了完整的 `workloads` 套件，还可执行 `python3 -B scripts/check_run.py "$RUN" --reference`，同时对照原有 SMT2、FIFO、VMT 的周期、时钟 tick、提交指令和切换次数。


## 首次运行遇到问题

- 若提示 Docker 未就绪，先用 `docker info` 检查 Linux 容器服务。Windows 请在已启用 Docker 集成的 WSL 终端运行。
- 脚本先尝试 Docker Hub，再尝试 Google 的镜像缓存，两个来源使用[同一固定摘要](../scripts/docker-runtime.sh)。两者都不可达时，请配置 Docker 服务的网络或代理。可在目标机已有兼容镜像时设置 `VMT_IMAGE`。ARM64 用 Python 3.12，x86-64 用 Python 3.13，均为 Debian trixie。
- 内存紧张时可用 `VMT_WORKERS=1 bash sandbox.command --reproduce` 串行执行。切换结果盘可用 `VMT_OUTPUT_DIR="/path/to/results" bash sandbox.command --reproduce`。每次运行生成新的目录。
- 完整复现固定使用仓库自带的 `workloads/`。自定义数据请放在 `inputs/`，保留原始负载及清单以便核对。
