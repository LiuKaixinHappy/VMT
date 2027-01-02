# 跨进程 VMT · gem5 ARM O3

[共享二级 TLB 索引与切换开销拆解](docs/vmt-index.md) · [B 组报告](docs/vmt-index-b/report.html) · [A 组报告](docs/vmt-index-a/report.html)

[唤醒与驻留实验结论](docs/vmt-wake.md) · [A/B 加速比与归因](docs/vmt-wake.html) · [B 组明细](docs/vmt-wake-cost-b/report.html)

[寄存器交接成本实验](docs/vmt-transfer.md) · [B 组交接报告](docs/vmt-transfer-b/report.html) · [A 组交接报告](docs/vmt-transfer-a/report.html)

[切换成本预测与收益分析](docs/vmt-next.md) · [B 组新实验](docs/vmt-next-b/report.html) · [关闭访存换出对照](docs/vmt-control-b/report.html)

[跨进程 VMT 调度器优化与消融实验](docs/vmt-policy.md) · [B 组报告](docs/vmt-policy-b/report.html)

[新版沙箱负载与分层抽样](sandbox/README.md) · [两批共 18 组对照报告](docs/sandbox.html)

[统一负载对照实验 · SWE-bench 计算与工具进程通信](docs/fs-agent.md) · [九组实测报告](docs/rms-agent/report.html)

> **新版跨进程硬件调度**　[物理 RMS、非队首切换、回滚和 EEVDF 记账](docs/fs-rms.md) · [SWE-bench 16 条切片](swe16/README.md)。运行 `./run-fs.sh tests/ksim --roi --rms --only chase --only mixed --workers 16 --jobs 9`。

> **组内硬件调度原型**　[两批九组实测报告](docs/fs-group-results/report.html) · [复测与适用限制](docs/fs-group.md)。运行 `./run-fs.sh tests/ksim --roi --hw-group --workers 16 --jobs 9 --only mixed`。下文未带此参数的 VMT 实验保留旧版内核重选路径。

> **当前分支 · Linux FS 切片九组实验**　[另一台机器的执行说明](docs/fs-slices.md)　从仓库根运行 `./run-fs.sh tests/ksim --roi --only mixed --workers 16`。使用自己的目录请看说明里的 ROI 选项。根目录 `run.sh` 是另一套 SE 双槽对照。

> **ARM64 快速切换 · 硬件评审稿**　[打开离线交互页](docs/arm64-context-shadow.html) · [设计与复现说明](hardware/arm64-context/README.md) · [SystemVerilog](hardware/arm64-context/context_shadow.sv) · [早期软件对照](docs/arm64-fast-switch.md)
>
> 在仓库根目录运行 `./hardware/arm64-context/verify.sh` 可验证每硬件线程 1、2、4 份寄存器副本。当前结果为独立 RTL 功能测试和结构综合，尚未接入 Linux 或 gem5。下文的 `run.sh` 仍运行原有跨进程 VMT 实验。

在单核 ARM O3、两个执行槽上，测量同一批进程分别采用 FIFO 和 VMT 时的总周期。可直接运行仓库里的 8 组合成负载，也可以换成自己的 AArch64 程序。

## 第一次运行

安装 Git 和 Docker，启动 Docker 的 Linux 容器服务。在 macOS、Linux 或 WSL 的 Bash 终端执行以下命令。

```bash
git clone https://github.com/LiuKaixinHappy/VMT.git
cd VMT
./run.sh workloads 4 8
```

常规运行不需要准备 gem5 源码、交叉编译器或 Git LFS。脚本会使用锁定摘要的 Linux ARM64 Python 3.12 镜像，解压并核对仓库内的 gem5 25.1.0.1，再启动仿真。首次拉取镜像需要网络，仿真阶段关闭容器网络。

| 目标 | 命令 |
|---|---|
| 只看 4 进程 | `./run.sh workloads 4` |
| 只看 8 进程 | `./run.sh workloads 8` |
| 两档一起跑 | `./run.sh workloads 4 8`，也可以省略两档数字或写 `4,8` |
| 跑自己的程序 | `./run.sh "/path/to/my workloads" 4 8` |
| 跑没有 Linux 退出调用的标记切片 | `./run.sh "/path/to/my slices" 4 8 --roi` |
| 检查 ksim 的入口和可加载终点 | `python3 -B scripts/inspect_ksim.py "/path/to/slices"` |
| 按采集端给出的每进程指令数测 ksim | `./run.sh "/path/to/slices" 4 8 --ksim --insts N` |
| 跑内置 ksim 合成验证 | `./run.sh tests/ksim 4 8 --ksim` |
| 验证普通指令入口、启动代码和无标记切片 | `./run.sh tests/ksim-start 4 8 --ksim` |

**4 和 8 是一批内的逻辑进程总数**，分别为两个执行槽的 2 倍、4 倍。每次均模拟一个 CPU 核。脚本只把相互独立的仿真并行提交，不会用并行的宿主进程充当模拟的进程。

## ksim 的入口、起点和终点

先用 `python3 -B scripts/inspect_ksim.py 切片目录` 检查 ELF。已有仿真结果时，再用 `python3 -B scripts/inspect_ksim.py --logs 结果目录` 看配置和每个进程实际提交的起点、恢复 PC、终点。两条命令均只读，不运行 ELF。

ELF 入口允许是普通指令。例如 `0xd2a00817` 是 `mov x23, #0x400000`，会在模拟核上正常执行。默认 `--ksim` 以每个进程**第一次实际提交的 `0xff410110`** 为 START。标记可以在入口，也可以在启动代码之后。标记之前的指令写入 `pre_insts`，不占用工作指令预算。

若没有可达的 `0xff400110`，可用采集端提供的每进程指令数或终止 PC。下列数字仅对应内置用例。

```bash
# 每个进程从 START 后提交 385 条架构指令
./run.sh "/path/to/count-slices" 4 8 --ksim --insts 385
# 仅当确认没有 START 且入口首条指令就属于测量窗口时使用
./run.sh "/path/to/unmarked" 4 8 --ksim --start-at-entry --insts 392
# 每个进程第 97 次提交 PC 0x401280 的普通指令时停止，包含该指令
./run.sh "/path/to/pc-slices" 4 8 --ksim --end-pc 0x401280 --end-hits 97
# 每个文件的窗口不同，或要恢复非 PT_LOAD 页、寄存器和真实 END
./run.sh tests/ksim 4 8 --ksim
```

有的文件含启动代码，有的文件完全没有 START 时，按文件在 [ksim.json](tests/ksim-start/ksim.json) 指定 `start_at_entry`。没有可靠终点时，任意 N 只能用于探测前缀。**不能将前缀收益外推到整段原始 ROI**。如果程序依赖 ksim 恢复现场，先按导出格式提供映射与状态，避免把引导代码当成目标程序。见 [ksim 适配和排查指南](docs/ksim.md) 与 [高地址恢复示例](tests/ksim/ksim.json)。

## 按 ROI 起止标记计时

对同一批独立切片，用 **完成相同 ROI 所需的整核周期** 计算加速比。若固定周期后比较提交指令数，测到的是该时间窗口的整核 IPC。调度可能让不同进程推进到不同位置，甚至进入尾部自旋，因此这个数不能直接表示完成整批切片的加速比。

```bash
./run.sh tests/roi 4 8 --roi
./run.sh "/path/to/my slices" 4 8 --roi
```

第一条运行三个内置无退出用例。第二条用自己的静态 AArch64 ELF 目录或下文的 `batches.json`。每个进程都应执行同一约定的一对 32 位 AArch64 指令，标记在 O3 提交时生效。无需修改原 ELF。每个进程只测第一段完整 ROI。

| 运行选项 | START 指令 | END 指令 | 完成条件 |
|---|---|---|---|
| `--roi` 或环境变量 `VMT_ROI=1` | `0xff410110` | `0xff400110` | 每个进程都提交 END |
| `--roi=reset-dump` | `0xff400110` | `0xff410110` | 兼容按相反顺序标记的切片 |
| 默认 | 保留 gem5 原指令行为 | 保留 gem5 原指令行为 | 每个进程均以 Linux 状态码 0 退出 |

1. **预热**。FIFO、VMT 都按相同的两槽 FIFO 顺序运行到各进程的 START。先到的进程暂停并让出槽。所有进程就绪后统一清零一次统计，保留寄存器、内存、缓存、TLB 和预测器状态。
2. **计时**。按原队列顺序释放两个执行槽。FIFO 在 END 补位，VMT 还可因长延迟读取主动切换。各进程提交 END 后停止推进，终点后的循环不执行。整批在最后一个 END 时结束，不要求调用 `exit(0)`。
3. **比较**。同一档中的 FIFO 和 VMT 必须逐进程匹配标记 PC、预热状态记录、提交指令数和输出，才能计算 `FIFO 周期 / VMT 周期`。指令数排除预热、两个标记和尾部。周期计入放行后的取指、切换及 END 提交开销。SMT2 只测前两个进程。

报告和 `pairs.csv` 的 `roi_insts` 是两次运行各自完成的同一份工作量。`runs.csv` 提供整批的 `barrier_tick`、`final_tick`，在当前 2 GHz 配置下，`cycles = (final_tick − barrier_tick) / 500`。`processes.csv` 保存每进程的 `roi_start_pc`、`roi_end_pc`、`roi_start_tick`、`roi_end_tick`、预热指令数 `pre_insts` 和区间指令数 `insts`，`exit_tick` 留空。个别进程的 START 到达时刻早于统一计时点，不能对各进程的时间直接求和。

用 [slice.S](tests/roi/slice.S) 生成的三组切片在 END 后都紧跟无限循环。以下是默认配置的合成验证结果，尚未测量真实 agent 切片。

| 负载 | 进程数 | ROI 指令 | FIFO 周期 | VMT 周期 | 吞吐变化 |
|---|---:|---:|---:|---:|---:|
| compute 整数循环 | 4 | 12,320 | 16,764 | 16,764 | 0.000% |
| compute | 8 | 24,640 | 33,402 | 33,402 | 0.000% |
| chase 512 KiB 依赖读 | 4 | 98,332 | 2,154,121 | 1,277,405 | +68.633% |
| chase | 8 | 196,664 | 4,319,351 | 2,998,378 | +44.056% |
| mixed 交替排队 | 4 | 55,326 | 1,047,478 | 1,060,481 | −1.226% |
| mixed | 8 | 110,652 | 2,163,009 | 1,300,847 | +66.277% |

切片应能独立到达 START 和 END。若某进程的预热依赖另一进程先执行 ROI 内的代码，起点屏障会阻止它继续。标记缺失、顺序错误、空区间、提前退出或达到 `VMT_MAX_TICKS` 上限时，相应运行失败。上限覆盖预热与测量的总和。请核对 `errors.csv` 和各运行的 `gem5.log`。普通运行也不会把超时当作有效收益。如曾手工指定旧的 `VMT_GEM5` 或 `VMT_NATIVE_IMAGE`，请改用随仓库提供的版本或重新编译。

## 读结果

终端首部会打印新目录 `results/<UTC 时间>-<随机串>/`。打开其中的 **`report.html`**，悬停或用 Tab 聚焦可查看数值含义和本行算式。点表头跳到页尾的字段说明，点负载名看程序顺序，点总周期看原始 `stats.txt`。页尾还用本次实测值演算吞吐变化和时间节省。**`summary.csv`** 将每个负载的各档结果放在同一行。

`run.sh` 通过 [report.py](runner/report.py) 自动生成报告。[report_html.py](runner/report_html.py) 定义字段说明和算式，[HTML 模板](runner/report.html.in) 控制页面布局。已有结果可以单独更新 HTML。将下面的路径换成含 `results.json` 的结果目录，命令只替换该目录的 `report.html`，保留 CSV 和原始统计，无需启动 Docker 或重跑 gem5。

```bash
python3 -B runner/report.py "results/your-run-directory"
```

| 指标 | 计算方法 |
|---|---|
| `smt2_cycles` | 普通双线程 O3 只跑队列的头两个程序，作为两进程参考 |
| `fifo_cycles_4`、`fifo_cycles_8` | 同一核处理相应的 N 个进程，两个槽只在进程退出或提交 ROI 终点后按队列补位 |
| `vmt_cycles_4`、`vmt_cycles_8` | 执行相同的 N 个进程，长延迟读阻塞时可以主动换入候补进程 |
| `speedup_N` | `FIFO(N) / VMT(N)`，大于 1 表示加速 |
| `throughput_gain_pct_N` | `100 × (FIFO(N) / VMT(N) − 1)`，正值为吞吐提升 |
| `time_saved_pct_N` | `100 × (1 − VMT(N) / FIFO(N))`，正值为周期节省 |
| `switches_N` | VMT 主动换出次数，另在 `runs.csv` 的 `exit_refills` 记录进程退出或 ROI 完成后的补位 |
| `roi_insts_N` | 仅 ROI 模式提供，每档逐进程核验一致后报告的指令总数 |

总周期取 **`system.cpu.numCycles`**，两个槽共同经历的周期只算一次。默认统计启动到末次退出，`--roi` 统计统一放行到末次 END。FIFO 约束的是进程补位顺序，槽内依然使用乱序发射。每一档都以同样数量、顺序和输入的 FIFO 批次为基线。4 进程和 8 进程完成的工作量不同，两进程参考不参与收益计算。

### 内置示例的参考结果

下表用单核 2 GHz、L2 256 KiB、内存 50 ns、VMT 触发阈值 32 周期运行。收益列为吞吐变化，负值表示回退。共 40 次仿真，208 次进程退出，16 组配对。这些数值适用于合成程序，实际 agent 工作负载需单独测量。

| 负载 | SMT2 | FIFO4 | VMT4 | 收益 4 | FIFO8 | VMT8 | 收益 8 |
|---|---:|---:|---:|---:|---:|---:|---:|
| cpu | 30,807 | 61,600 | 61,600 | +0.00% | 123,229 | 123,280 | -0.04% |
| mem | 98,729 | 234,677 | 603,523 | -61.12% | 547,351 | 1,119,024 | -51.09% |
| sym | 71,246 | 141,440 | 142,365 | -0.65% | 285,919 | 627,410 | -54.43% |
| large | 2,306,130 | 4,562,139 | 3,056,957 | +49.24% | 9,097,484 | 6,823,785 | +33.32% |
| mix | 83,696 | 124,921 | 117,061 | +6.71% | 251,848 | 635,191 | -60.35% |
| lookup | 87,810 | 278,546 | 408,186 | -31.76% | 377,556 | 786,156 | -51.97% |
| bigmix | 2,072,198 | 2,294,519 | 2,312,514 | -0.78% | 4,568,727 | 3,064,606 | +49.08% |
| biglookup | 2,149,773 | 2,317,428 | 2,408,022 | -3.76% | 4,603,728 | 3,284,795 | +40.15% |

`cpu` 是整数计算，`mem` 和 `large` 分别追踪 128 KiB 和 512 KiB 的依赖链，`sym` 查找散列表。`mix` 和 `lookup` 将 `mem` 分别与 `cpu` 和 `sym` 交错，`bigmix` 和 `biglookup` 将其中的 `mem` 换成 `large`。程序源文件在 [task.c](workloads/task.c)，顺序与预期值在 [batches.json](workloads/batches.json)。

### 其他输出

- `pairs.csv` 每档一行，含 `saved_cycles = FIFO − VMT`。`runs.csv` 每次仿真一行，`processes.csv` 每个进程一行，包含退出时间、指令数、换出次数和校验值。
- `settings.json` 保存仿真器和配置文件摘要、参数及运行限制。`results.json` 是结构化结果。`raw/序号/` 下保存任务清单以及 `smt2`、`fifo4`、`vmt4`、`fifo8`、`vmt8` 各自的命令、配置、日志、标准输出、错误输出和统计。
- 失败时脚本返回非零状态。出现超时、非零退出、进程数错误、输出或提交指令数不一致、槽预算或状态搬运核对失败时，相应配对不计算收益。可看 `errors.csv` 和对应的 `gem5.log`。两进程参考单独校验。

## 换成自己的负载

**目录模式**。将编译好的静态、非 PIE、64 位小端 Linux AArch64 ELF 放入同一个目录，程序可以没有扩展名。脚本递归发现 ELF，每个文件生成一行。每行把同一程序分别装载为 N 个独立的 gem5 `Process`，PID 为 101 起的连续整数，地址空间和输出相互独立。

**清单模式**。要混排不同的程序或指定参数，在负载目录根部加入 `batches.json`。只运行其中列出的负载。例如目录中有 `bin/a`、`bin/b`、`input.txt` 时可使用以下清单。

```json
{
  "workloads": {
    "only-a": ["bin/a"],
    "mixed": [
      {"elf": "bin/a", "args": ["--count", "32"], "cwd": "."},
      {"elf": "bin/b", "stdin": "input.txt"}
    ]
  },
  "descriptions": {
    "mixed": "交替运行带计数参数的 a 和从标准输入读取文件的 b。"
  }
}
```

可选的 `descriptions` 将负载名映射到一段说明。脚本将说明写入 `results.json`，以后重建报告仍会使用当时的文字。省略说明时，报告会按实际程序名展示队列顺序。

每一组可列 1 到 8 个条目，按顺序循环补足或截断到 N。例如 `mixed` 的 4 进程队列为 A、B、A、B。可直接写满 8 个条目控制每个位置。`elf`、`cwd`、`stdin` 都相对负载根目录，默认工作目录为根目录。`args` 不含程序本身。可选检查字段为 `sha256`、`expected_insts` 和 `expected_stdout`，标准输出需包含实际换行。

在 ROI 模式下，`expected_insts` 按单进程实测区间填写，`expected_stdout` 覆盖进程从启动到提交 END 产生的全部标准输出。参考[标记切片清单](tests/roi/batches.json)。

要先试输入文件，运行 `./run.sh tests/io 4 8`。这个[小例子](tests/io/batches.json)用同一个 ELF 交替接收两套参数、标准输入和工作目录。各进程实际读取文件，输出应交替为 `A:v1a` 和 `B:v2b`。

**模型边界**。gem5 使用 SE 系统调用模拟。当前寄存器搬运模型覆盖整数和条件码，建议先用单线程、确定性、无动态加载器的标量程序，例如 `-static -no-pie` 的独立入口程序。浮点、SIMD、SVE 等未建模的目的寄存器会触发核验失败。程序需要在 SE 下独立运行并正常退出或提交指定的 ROI 终点，模拟内存共 512 MiB。动态链接程序、直接提交的 trace、检查点、容器镜像以及依赖完整 Linux 内核的沙箱都需要先适配。

输入目录只读挂载，只运行可信程序。输出目录含输入路径、命令行和进程输出，默认被 Git 忽略。不要把密钥或敏感参数作为测试输入。

## 运行环境与复核

- **Apple Silicon 或 Linux ARM64** 直接运行仓库中的 Linux ARM64 模拟器。实测整个示例结果目录约 28 MiB。建议预留至少 1 GiB 磁盘给仓库、镜像和一次标准结果，Docker 虚拟机自身另计。
- **其他宿主架构** 优先使用本机已有的 `arm-o3-vmt:25.1.0.1`，否则先试 Docker 的 Linux ARM64 运行支持。若不可用，脚本调用 [build.sh](build.sh) 在 Docker 中编译适配宿主的 gem5。此路径还需要 `curl`、可访问 GitHub 和 Debian 的网络，建议准备 10 GiB 以上磁盘和 8 GiB 以上内存，首次编译可能耗时数小时。模拟的 ISA 始终为 ARM。
- 可用 `VMT_OUTPUT_DIR` 指定结果父目录，`VMT_WORKERS` 设置并行仿真数，默认 2。`VMT_TIMEOUT` 是每次仿真的宿主超时秒数，默认 3600。`VMT_MAX_TICKS` 是每次仿真的模拟 tick 上限，默认 50000000000。
- 可用 `VMT_IMAGE` 指定本地 Linux ARM64 Python 3.12 运行镜像。`VMT_NATIVE_IMAGE` 指定带 `/usr/local/bin/gem5.opt` 的本机构建镜像。Linux 上也可用 `VMT_GEM5` 指向已打补丁的兼容二进制直接运行，需 Python 3.9+。原生模式无 Docker 隔离，绝对路径长度可能影响初始栈布局，精确比对建议沿用默认容器和挂载点。

```bash
VMT_WORKERS=1 VMT_OUTPUT_DIR="$HOME/vmt-results" ./run.sh workloads 8
```

用 Python 3.9+ 标准库复核结果。将 `RUN` 换成运行首部打印的新目录。内置负载可加 `--reference`，同时核对 [37 条历史记录](reference/spreadL2.csv) 和 [新增的 3 条 SMT2 参考](reference/smt2-extra.csv) 中对应档位的周期、tick、指令数和主动换出次数。自定义负载请省略该选项。

```bash
RUN=results/your-run-directory
python3 -B scripts/check_run.py "$RUN" --reference
python3 -B -m unittest discover -s tests
./tests/integration.sh
python3 -B tests/roi_integration.py
python3 -B tests/ksim_integration.py
```

### 修改微架构与复跑旧对照

[微架构说明](core/ARCHITECTURE.md) 描述了取指准入、长延迟读检测、冲刷、唤醒、寄存器搬运和跨地址空间切换。单核 ROB 192、IQ 64、LQ/SQ 各 32，L1I/L1D 各 32 KiB。每次主动切换计入 2 周期 ASID 成本和真实缓存访问的寄存器搬运，切换期间占用原槽。完整配置见 [experiment.py](experiment.py)。

```bash
./build.sh vmt
VMT_NATIVE_IMAGE=arm-o3-vmt:25.1.0.1 ./run.sh workloads 4 8
```

[构建脚本](scripts/prepare-source.sh) 校验 [gem5 v25.1.0.1](https://github.com/gem5/gem5/tree/v25.1.0.1) 归档、应用 [VMT 补丁](core/gem5-v25.1.0.1-vmt.patch) 并核对源文件和优化选项。`GEM5_ARCHIVE` 可指定同一上游归档，`JOBS` 指定构建并发，默认为 2。`core/src` 是便于阅读的对应文件。修改模型时可以先执行 `./scripts/prepare-source.sh gem5.tar.gz ./build vmt`，再在展开的源码树中修改并编译。只改镜像外的源文件不会改变已有二进制。

历史数据保存在 [data](data)。主脚本按整核周期计算收益，旧版对照按退出 tick 计算，边界的一个周期可能带来末位差别。以下命令分别核查历史表、复跑一组历史对照和重建额外的双线程原版对照。日常运行 `run.sh` 不需要构建 `base`。

```bash
python3 -B scripts/compare.py --audit
./reproduce.command full '^mem4-(noTLB-vmt|cache-(fifo|vmt))$'
./build.sh base
./reproduce.command checks '-stock$'
```

`./reproduce.command all` 需要原版对照镜像或 `GEM5_BASE` 指向对应的 Linux 可执行文件。全套包含 392 次仿真，用 `python3 -B scripts/verify_raw.py 结果目录` 逐项核对归档数据。这里的结果目录是运行 `all` 后打印的目录。上游软件声明见 [licenses](licenses)。
