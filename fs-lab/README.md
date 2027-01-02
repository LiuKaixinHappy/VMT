# 单核 ARM O3 的 EEVDF、跨进程 VMT 与 KCC

> **新版跨进程硬件调度**　[物理 RMS、非队首切换、回滚和 EEVDF 记账](../docs/fs-rms.md) · [SWE-bench 16 条切片](../swe16/README.md)。运行 `./run-fs.sh tests/ksim --roi --rms --only chase --only mixed --workers 16 --jobs 9`。

> **当前分支 · Linux FS 切片九组实验**　[另一台机器的执行说明](../docs/fs-slices.md)　从仓库根运行 `./run-fs.sh tests/ksim --roi --only mixed --workers 16`。使用自己的目录请看说明里的 ROI 选项。根目录 `run.sh` 是另一套 SE 双槽对照。

分支 `experiment/arm64-fs-eevdf-vmt-kcc` 从 9085905 分出。FS 实验与仓库根目录原有 SE 实验独立运行。把一个硬件线程上的 16 个独立进程交给 Linux v6.12，B0 只运行带标记的 EEVDF，V2 至 V16 添加 2、4、8、16 项硬件调度提示表，K2 至 K16 添加相同数量的内核寄存器副本。三者共享系统镜像。实验不测 SMT2 并行执行。

## 直接使用带二进制的复测包

在 ARM64 Mac 或 Linux 上准备 Docker、Bash 和 Python 3.10+。解压后从包根执行以下命令。首次运行可能需拉取固定摘要的 ARM64 Python 容器。仿真容器断网，客户机使用本地 TCP。

```bash
python3 -B fs-lab/suite.py lab --verify-only
python3 -B fs-lab/suite.py lab --verify-only --out longcpu --mode cpu --scale 3
python3 -B fs-lab/report.py lab/results verified.html --extra lab/longcpu
JOBS=4 bash replay.sh
```

前三步只读原始仿真日志并重建表格与报告，无需模拟器运行环境。最后一步执行九组主实验和九组独立的三倍计算补测，输出到 lab/rerun_时间戳，结束后逐行比较总周期与内核切换。若容器内存较小可降低 JOBS。镜像可用 LAB_IMAGE 指定。本机已测 vmt-arm:25 及轻量 ARM64 Python 运行环境。

## 从 Git 仓库源代码构建

在仓库根执行。LAB 指向区分大小写且有足够空间的空目录，建议预留 35 GiB。准备脚本需要联网，可将校验和匹配的 gem5.tar.gz、linux-6.12.tar.xz 和 busybox.deb 放在 LAB。脚本校验上游包，应用仓库的 base 补丁、VMT 与 KCC 扩展，再构建模拟器、引导程序、内核和静态 initramfs。

```bash
LAB=/Volumes/VMTBuild/fs-new
JOBS=4 bash fs-lab/prepare.sh "$LAB"
python3 -B fs-lab/suite.py "$LAB" --image arm64-fs-lab:6.12 --out smoke --mode smoke --workers 2 --variants B0 V2 K2
python3 -B fs-lab/suite.py "$LAB" --image arm64-fs-lab:6.12 --out results --workers 16 --scale 1 --jobs 4
python3 -B fs-lab/suite.py "$LAB" --image arm64-fs-lab:6.12 --out longcpu --mode cpu --scale 3 --jobs 4
python3 -B fs-lab/report.py "$LAB/results" "$LAB/results/report.html" --extra "$LAB/longcpu"
```

实测使用 ORICO 上的 ARM64 Docker 工具链、Clang 19 的 gem5.opt、GCC 14 的 vmlinux，以及 Mac 上用 workloads/build.sh 编译的静态 AArch64 musl 程序。源码重建默认用容器的 musl-gcc，编译器、动态时序、任务调度顺序变化均可能改变周期。若要复用实测负载，可在构建前将复测包的 lab/init.cpio 复制到 LAB。要逐周期对比，请优先使用包内全部四个原始二进制及同一份 boot.py 与 one.sh。

## 读结果

- 每种配置一次启动，依次执行 rpc、pipe、file、futex、cpu、chase、mixed、tool。烟测不计入。单独启动某一项时，由于缓存和定时器状态不同，不应拿其周期替代整套测试的同名行。
- suite.py 的 --out 指向 LAB 下的子目录名。有 run.log 时复用并校验该配置。失败重试请用新名称。--verify-only 跳过 Docker 并从原始结果重建 JSON 和 CSV。
- report.py 用于 16 个工作进程、scale=1 的完整矩阵。每条 speedup 等于同负载 B0 周期除以该配置周期。合计先加周期再求比值。一个组的 8 个 ROI 各有 16 份进程级结果核验。
- 每个目录内的 system.terminal 是客体输出，times.jsonl 记录开始和结束 tick，stats.txt 是各区间的 gem5 计数，run.log 是标记退出轨迹。单次运行可能在最后额外输出一次 stats dump，不能当成第九个负载。
- [工作负载](workloads/README.md)、[VMT 协议](vmt/README.md) 和 [KCC 时序模型](kcc/README.md) 分别说明实现与限制。代码依赖 Linux v6.12 的调度内部结构和 cpu_switch_to 序列，不应直接用于生产内核。
