# 在另一台机器上运行 ARM64 切片的九组 FS 实验

> **新版跨进程硬件调度**　[物理 RMS、非队首切换、回滚和 EEVDF 记账](fs-rms.md) · [SWE-bench 16 条切片](../swe16/README.md)。运行 `./run-fs.sh tests/ksim --roi --rms --only chase --only mixed --workers 16 --jobs 9`。

> **组内硬件调度原型**　[复测与适用限制](fs-group.md)。使用 `--hw-group` 启用。下文未带此参数的 VMT 实验保留旧版内核重选路径。

## 给执行实验的 Agent

使用分支 `experiment/arm64-fs-eevdf-vmt-kcc`。入口为根目录的 **`run-fs.sh`**。`run.sh` 是历史 SE 双槽实验，不会运行 Linux EEVDF 或 KCC。不要混用两种报告。

准备 Git、Bash、Python 3.10+ 和 Docker。优先使用 ARM64 Linux 或 Apple Silicon。x86-64 宿主需要 Docker 已能运行 linux/arm64 容器，模拟执行会慢得多。宿主不需要编译 gem5。容器用本地 Docker daemon，需允许挂载仓库和输出目录。首次拉取固定摘要的 Python 3.12 镜像需要网络，模拟时容器禁网。已有兼容镜像可传 `--image IMAGE`。仅运行来源可信的切片。

```bash
git clone --single-branch --branch experiment/arm64-fs-eevdf-vmt-kcc https://github.com/LiuKaixinHappy/VMT.git
cd VMT
git rev-parse HEAD
docker info
python3 --version
# 先做一次混合验证，含指令数、PC 第 K 次命中、高地址真实 END 三种终点
./run-fs.sh tests/ksim --roi --only mixed --workers 16 --jobs 3
```

脚本第一行打印本次结果目录，每个批次会分别启动九次 Linux。结束应看到 `PASS 9 FS windows, 144 processes` 和 report.html。再按下面的规则选择实际负载。**不要直接执行切片文件，不要改写 ELF 来伪造结束标记。**

## 选择起止方式

```bash
DIR=/absolute/path/to/slices
python3 -B scripts/inspect_ksim.py "$DIR"

# A. 程序确实会先执行 START，再执行 END。也适用于目录中已有逐文件 ksim.json。
./run-fs.sh "$DIR" --roi --workers 16 --jobs 3

# B. 只有 START，已知每个进程在 START 后要提交的指令数。
# 下面的 1000000 是示例，按采集端提供的 N 替换。
./run-fs.sh "$DIR" --roi --workers 16 --jobs 3 --insts 1000000

# C. 以普通指令 PC 第 K 次提交为终点，包含该指令。
./run-fs.sh "$DIR" --roi --workers 16 --end-pc 0x401280 --end-hits 97

# D. 仅当采集端确认没有 START、首条普通指令就是工作区间时使用。
./run-fs.sh "$DIR" --roi --workers 16 --start-at-entry --insts 1000000
```

- 默认执行 ELF 入口及启动段，包括入口为 `0xd2a00817` 的情形。只在真正执行到 `0xff410110` 时到达起点。提前取指、分支跳过的标记均不生效。默认 END 是 `0xff400110`。两个标记不计入工作指令。
- 仅在文件中找到 END 字节无法证明它会执行。若高地址快照没有 PT_LOAD 映射，请从采集端取得映射和寄存器配置。参考 [ksim.json](../tests/ksim/ksim.json) 中的 saved.elf。已有逐文件终点时不要再用命令行指定第二个终点。仅切换终点不会恢复缺失的代码、数据或寄存器。
- 没有可信终点时可先做短前缀探测，报告必须标明前缀长度。不要把探测结果用作完整 ROI 收益。可先加 `--only 相对文件名` 限定一个负载。`--max-ticks 50000000000` 示例将启动后的每阶段限制为一亿个模拟周期，超限失败，不以截断结果计算收益。
- 目录内每个 ELF 默认各成一批，复制为 16 个独立进程。若要并发不同切片，在目录根创建下面的 batches.json。长度 1～8 的模式循环重复到 workers 个位置，超过 workers 的尾项不参与。每个命名批次仍跑九组。`--only` 此时指定批次名，可重复传入。

```json
{"workloads":{"go-ts":["go.elf","ts.elf"]}}
```

若两个切片有不同边界，配套的 ksim.json 可以写成下面这样。示例数字只说明格式。

```json
{"slices":{"go.elf":{"instructions":1000000},"ts.elf":{"end_marker":true}}}
```

## 实验口径

- gem5 v25.1.0.1，Linux 6.12，单核 ArmO3CPU，2 GHz，SMT1。B0 为带统一观测标记的 EEVDF。V2/V4/V8/V16 是 [跨进程 VMT](../fs-lab/vmt/README.md)，K2/K4/K8/K16 是 [KCC](../fs-lab/kcc/README.md)。数字表示硬件容量。`--workers` 指 Guest 进程数，支持 2～32 的偶数。`--jobs` 只控制宿主并发仿真数。
- Atomic 完成启动，切为 O3 后由 PID 1 fork 工作进程。每个进程映射自己的快照并在起点注册。模拟器把 START 译为用户断点，信号处理程序保留用户寄存器并等待放行。END 在 O3 提交时识别。指定 N 或 PC 时按内核报告的当前任务分别计数，排除内核 PC、错误路径和未完成的微操作。终点将该进程重定向到完成处理程序。无需普通 exit，也不用输入 sched_switch。
- 与上轮合成实验一样，父进程在全部就绪后发出计时标记，统一放行，最后一个工作进程通知完成时停止。计时包括放行、信号返回、处理终点、阻塞和调度。短切片可能主要反映这些固定开销。周期 = tick 差 / 500。Speedup = 同批 B0 周期 / 当前周期。合计先相加再相除。
- 支持静态小端 AArch64 ET_EXEC、独立的固定地址内存段、显式原始页和标量寄存器恢复。快照载入器与工作代码共用地址空间，载入器位于 0x5000000000 附近，冲突会失败。默认提供空栈，无法重建原始 argv、动态链接、外部文件、套接字、线程状态、SIMD 寄存器快照等。会执行快照本身发出的系统调用，不会自动重造原始外部等待。Guest RAM 512 MiB，initrd 文件预算小于 128 MiB。内存不足时请降低 workers 或拆批。
- 报告检查逐进程起止地址、指令数和动态 PC 序列摘要。执行路径不同会拒绝汇总。路径一致不等于完整数据结果一致。时间、随机输入、跨进程同步导致路径不同的程序需要额外的语义验证。

## 交付和排查

交付本次 `report.html`、`results.csv`、`processes.csv`、`experiment.json` 和 Git 提交号。结果在 `results/fs-随机串/` 下，可用 `--output DIR` 改父目录。HTML 自带数据，CSV 和原始日志按相对路径保留。分享前检查文件路径、命令行和快照元数据是否含敏感信息。

```bash
# 仅复核已有原始数据，重新生成 HTML 与 CSV
./run-fs.sh --verify /path/to/results/fs-xxxx
```

失败时保留 `S001/B0/run.log`、`system.terminal` 及对应失败配置。没有 SLICE_READY 时检查映射、起点和注册。READY 后缺 KSIM_RETIRE 时检查该进程终点。没有 FS_COMPLETE、超时、崩溃、未通过配对检查的结果不能作为有效收益。修正后重新运行会创建新目录。

## 二进制与源码

[预编译文件和 SHA-256](../fs-lab/runtime) 随分支分发。完整构建流程见 [prepare.sh](../fs-lab/prepare.sh)，包含 [Linux v6.12 上游源码](https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.12.tar.xz)、[内核构建脚本](../fs-lab/linux-build.sh)、[内核及 gem5 源码改动](../fs-lab/vmt/apply.py)、[KCC 改动](../fs-lab/kcc/apply.py)、[实测内核配置](../fs-lab/runtime/linux.config)。内核适用 [GPL-2.0](../licenses/Linux-GPL-2.0) 和 [Linux-syscall-note](../licenses/Linux-syscall-note)。gem5 见 [许可证](../licenses/gem5-LICENSE)。切片启动器源代码位于 [init.c](../fs-lab/slices/init.c)，使用 ARM64 Linux GCC 14 静态编译。需要重建时在仓库根执行以下命令，会更新本地预编译文件及校验表。

```bash
LAB=/path/to/new-case-sensitive-directory
bash fs-lab/prepare.sh "$LAB"
docker run --rm --network none -v "$PWD/fs-lab:/cfg" -w /cfg arm64-fs-lab:6.12 \
  gcc -static -no-pie -O2 -fno-stack-protector -Wl,-Ttext-segment=0x5000000000 -o runtime/slice-init -s slices/init.c
gzip -cn "$LAB/gem5.opt" > fs-lab/runtime/gem5.opt.gz
gzip -cn "$LAB/linux-6.12/vmlinux" > fs-lab/runtime/vmlinux.gz
cp "$LAB/boot.arm64" fs-lab/runtime/
(cd fs-lab/runtime && shasum -a 256 boot.arm64 gem5.opt.gz vmlinux.gz slice-init > SHA256SUMS)
```
