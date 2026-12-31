# KCC · ARM O3 全系统单物理槽模型

KCC（Kernel Context Cache，内核上下文缓存）让硬件留存 Linux 写出的内核寄存器现场。在 Linux 决定切回某个任务后，读取这些值时可能提前返回。Linux 仍然负责所有调度、换地址空间和扩展状态的工作。即使没有命中，进程仍按原机制正常切换。KCC 不能让正在睡眠的进程提前获得网络回复。

此处是 gem5 25.1.0.1 的 C++ 时序模型。它参考[双线程独立 RTL](../../hardware/arm64-context/README.md)，改为每核一个活跃硬件线程。每份 104 B 的内核状态包含 x19 至 x29、经 x9 转存的内核栈指针和 LR。Linux 保留原有保存和恢复指令。用户态完整寄存器、页表、ASID、TLS、PAC、向量等不在副本中。

## 容量和成本

| 配置 | 每个物理槽可留的现场数 | 现场数据 | 数据、标签、有效进度与替换指针的逻辑位数 |
|---|---:|---:|---:|
| B0、V 系列 | 0 | 0 B | 0 |
| K2 | 2 | 208 B | 1,763 |
| K4 | 4 | 416 B | 3,526 |
| K8 | 8 | 832 B | 7,051 |
| K16 | 16 | 1,664 B | 14,100 |

设 N 为容量。按现有 RTL 的字段宽度推算，上表为 N × (832 + 45 + 4) + log₂(N) 位。这里的 45 位是物理地址标签，4 位记录已收集的字数，替换指针在一个硬件线程内共用。成本未含比较器、选择器、连线、写入突发缓冲、流水线与端口。K8 和 K16 是 C++ 模型扩展，未做 RTL 综合或静态时序分析。仿真中的时延参数是待验证假设。

## 接入方法

在工程根目录中执行。注入操作只需一次，放在标准 SCons 构建之前，使用未安装过本补丁的源码树。

```bash
python3 -B fs-lab/kcc/test.py --gem5 /path/to/gem5-25.1.0.1
python3 -B fs-lab/kcc/apply.py /path/to/gem5-25.1.0.1
python3 -B fs-lab/kcc/kernel_pc.py /path/to/vmlinux
```

第一条命令使用 C++17 测试真实的控制器和缓存回调代码，对缓存端口做最小模拟。它覆盖 20 组容量与轮转组合、跨行拆分、内核高地址、失效、写入突发、读冲突、未就绪块、错误数据、观察模式和无时延优势的控制。可加 `--sanitize` 启用 AddressSanitizer 与 UndefinedBehaviorSanitizer。省去 `--gem5` 时仍测试数据路径和 ELF 定位，跳过源码接入检查。该测试不启动 Linux。

第二条命令向 classic cache 的 `Cache.py`、`base.hh`、`base.cc` 和 `cache.cc` 注入参数、数据与失效回调，复制 [kcc.hh](kcc.hh) 和 [kcc.inc](kcc.inc)。只对单个私有 L1D 启用。默认容量为零，全关闭时不改变响应路径。

第三条命令读取带符号的 AArch64 小端 ELF，检查 [Linux v6.12 的 cpu_switch_to 保存与恢复序列](https://github.com/torvalds/linux/blob/v6.12/arch/arm64/kernel/entry.S#L825-L850)，输出 `kccSwitchPc` 和 `kccFirstSaveOffset` 两个整数。内核需用 `nokaslr` 启动。若入口有 BTI 等前导指令，请沿用工具返回的实际偏移。格式不同会拒绝，避免静默测成零命中。CPU 上的真实需求是辨认保存提示和合法访问，这里用经过反汇编验证的静态 PC 表示识别结果。

在 FS 的 gem5 配置脚本里把参数传给 L1D。以 K4 为例。

```python
s.dcache.kccEntries = 4
s.dcache.kccSwitchPc = cfg["kccSwitchPc"]
s.dcache.kccFirstSaveOffset = cfg["kccFirstSaveOffset"]
s.dcache.kccLatency = 1
s.dcache.kccObserveOnly = False
```

## 时序、权限与一致性

1. **资格**。使用单个 O3 硬件线程、Linux 非安全内核、48 位范围以内的物理地址和 64 B 行，实际执行仍接受普通 O3 的翻译、LSQ、权限、转发与重放检查。只对有效线程、已翻译、正常可缓存的高半区内核数据及精确 PC 开放。排除预取、页表遍历、取指、严格排序、原子访问、掩码写与缓存间请求。高地址和 PC 是固定内核镜像中的模拟资格条件，不能独立构成生产硬件的安全边界。
2. **保存**。数据在 `BaseCache::updateBlockData` 真正写进缓存块后采集，不从发射或错误路径预先填入。Gem5 会把 ARM64 成对存储拆成两笔带相同 PC 的 8 B 微操作。模型接收同一对中低地址字在先的两笔写入，也能处理单个 16 B 数据包。仅接受按地址连续、对应正确指令的 104 B，整份不能跨 4 KiB 边界。先复用空闲、未完成或发生写冲突的位置，否则轮转替换。每次更新用普通内存的最新值。
3. **写端口**。适配器按一拍一笔 8/16 B 写入，最多允许 13 拍在途。分配会立即阻止旧项使用，整份最后一拍完成前禁止读取。突发超载就丢弃副本采集，不阻塞正常写。模型以完成时间模拟序列化，未实现适配器的门级电路。Atomic 快速启动不填入。
4. **读取**。只在 `BaseCache::recvTimingReq` 中处理已通过常规 L1D 可读性、数据就绪、无总线传输延迟的读命中。缺失、延迟到达、未获端口或涉及不可读块时使用原响应。每周期最多一个 128 位读请求，核内直接访问时一次恢复通常有六对加一个单字。拆分与重放可能增加数据包数，存储转发可能减少到达 L1D 的数据包数。
5. **响应时间**。L1D 与 KCC 并行探测。模型保留 L1D 访问和原响应队列，在仿真时用已取得的标准响应逐字节校验 KCC 值，任何不符都终止。只有副本命中且独立端口可更早返回时，才用副本字节和新的响应时刻。后续队列反压、O3 写回、真实数据依赖与退休照常建模。例子中 L1D 并行 tag/data 延迟各 2 拍，KCC 为 1 拍，单笔普通热读最多只提前 1 拍。未从总周期中直接扣除固定切换成本。
6. **失效**。重叠行的普通写、数据填入、原子交换、失去读权限、替换、侦听失效等可导致整份副本作废。功能性写保守清空。一次访问改动任一重叠行都可能使尚未完成的记录丢失。缓存事件按 gem5 到达顺序处理，接口不等价于 RTL 的逐拍并发输入。非一致 DMA、多核迁移、安全域切换和热检查点保存恢复尚未验证。启动与结束之间不要恢复热检查点。

## 统计解释

`m5.stats.reset()` 重置计数器，同时保留已预热副本。为比较不同容量，请固定启动、工作阶段与任务顺序，并按阶段内真实时间比较。同一个负载可额外以 `kccObserveOnly=True` 观察覆盖率，此时数据一致性仍检查，但全程使用标准响应时刻。

| L1D 统计项，通常带 `system.dcache.` 前缀 | 口径 |
|---|---|
| `kccSaveStarts` | 识别到保存首包的次数，可能含拆分重启和失败分配 |
| `kccSaveComplete` | 104 B 收齐的次数，可能仍在等待写端口 |
| `kccRestoreReads` | 到达 L1D 的合格恢复读包数，含 L1 缺失 |
| `kccLookups` | 满足可读、就绪和端口条件，实际查询的读包数 |
| `kccHits` | 命中且与原始加载数据完全一致的读包数 |
| `kccForwarded` | 实际通过副本提前调度响应的读包数 |
| `kccReadConflicts` | 读端口忙而走常规路径的请求数 |
| `kccWriteDrops` | 未能按几何、顺序或写入队列限制采集的写包数 |
| `kccInvalidations` | 普通和部分副本被撤销的次数，含同地址重新保存 |
| `kccReplacements` | 容量不足而替换完整副本的次数 |
| `kccServiceCycles` | 提前调度的各次读服务差值之和，单位为缓存周期，不能视作节省的 CPU 周期 |

恢复包覆盖率为 `kccHits / kccRestoreReads`，端口命中率为 `kccHits / kccLookups`，实际提前返回比例为 `kccForwarded / kccRestoreReads`。分母为零时报告无样本。三者均不能换算为完整现场命中次数，也不能作 Linux 切换次数。速度比按同一工作量下 B0 总周期除以当前总周期。

## 单独验证实际 gem5 回数路径

[probe.S](probe.S) 是一个裸机 AArch64 EL1 测试。它开启 MMU，用高半区虚拟地址访问两个各 104 字节的现场。Atomic 启动后切至 ArmO3CPU，预热两份内存，执行 40 次保存与恢复。每次执行与 Linux 相同的 15 条核心访存及寻址指令，并经恢复的 LR 返回。最终检查 x19 的累积值。测试期间没有运行 Linux、EEVDF 或实际应用。

以下示例在具有 AArch64 GNU 工具链和可执行 gem5 的 Linux 环境中运行。输出目录必须尚未存在。使用 Linux ARM64 原生工具链时，命令中的交叉编译前缀可省略。

```bash
aarch64-linux-gnu-as fs-lab/kcc/probe.S -o /tmp/kcc-probe.o
aarch64-linux-gnu-ld -Ttext=0x80080000 -e _start /tmp/kcc-probe.o -o /tmp/kcc-probe
python3 -B fs-lab/kcc/verify_probe.py --sim /lab/gem5.opt \
  --bootloader /lab/boot.arm64 --probe /tmp/kcc-probe --out /lab/kcc-test
```

[八组真实探针结果](probe-reference.json) 取自本项目 gem5 25.1.0.1 ARM FS 开发构建。每组均使用单核单物理槽。下表只用于 KCC 接入检查，不能作为 Linux 调度或 Agent 负载的加速数据。

| 测试 | L1D 数据延迟 | KCC 延迟 | 命中包 | 提前调度包 | 区间 CPU 周期 |
|---|---:|---:|---:|---:|---:|
| B0 | 2 | 关闭 | — | 0 | 3,566 |
| K2 / K4 / K8 / K16 的每一组 | 2 | 1 | 273/280 | 273 | 3,566 |
| K2 等时延对照 | 2 | 2 | 273/280 | 0 | 3,566 |
| B0 人为慢缓存对照 | 12 | 关闭 | — | 0 | 3,956 |
| K2 人为慢缓存对照 | 12 | 1 | 273/280 | 273 | 3,566 |

首次恢复时目标尚无副本，此后的 39 次恢复各命中 7 笔，39 × 7 = 273。正常 2 拍 L1D 配置下，提前调度这些数据包没有缩短整个片段。把 L1D 数据延迟人为延长到 12 拍后出现周期差，说明数据确实参与 timing 路径。该人工对照单独标识，不能用于预测正常配置的收益。
