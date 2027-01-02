# FS 下的 EEVDF 协同 VMT

> **新版跨进程硬件调度**　[物理 RMS、非队首切换、回滚和 EEVDF 记账](../../docs/fs-rms.md) · [SWE-bench 16 条切片](../../swe16/README.md)。运行 `./run-fs.sh tests/ksim --roi --rms --only chase --only mixed --workers 16 --jobs 9`。

> **组内硬件调度原型**　[复测与适用限制](../../docs/fs-group.md)。使用 `--hw-group` 启用。下文未带此参数的 VMT 实验保留旧版内核重选路径。

本目录实现一个**由长延迟访存触发、Linux 决定是否切换的单物理槽 VMT 变体**。目标是度量硬件发出一次提前调度请求后，跨进程工作是否能抵消异常、清流水线、调度、地址空间切换和重放等开销。该实验不等价于原论文的多物理槽 SMT，也不能给出单周期硬件线程替换的收益。结果可能为负。

## 一个例子

V2 表示两个驻留描述符，含当前任务 A，最多还有一个候选 B。如果 B 在等网络包，A 即使访存很慢也不触发请求。B 被唤醒后，A 的下一次合格长停顿可触发异常。Linux 会核实 B 目前仍可运行，再让 EEVDF 重选。可能继续 A、切到 B，或者切到更应该先运行的 C。若 C 也已注册且未驻留，它将替换最久没运行的表项。没有任何任务可以凭驻留资格跳过 Linux 的选择。

## 硬件与内核的分工

1. 每个工作进程通过 `prctl(0x564d5401, 1UL, 0UL, 0UL, 0UL)` 注册。仅限单在线核、拥有用户地址空间的普通 fair 任务，且使用初始 PID 命名空间内的 TID。传 0 可撤销，退出和 exec 自动撤销，fork 不继承。所有组都执行相同代码。实验面向可信的单核测试环境，未提供多租户隔离或 CPU 热插拔协议。
2. Linux 在注册、撤销、唤醒、真实换人和调度确认点用 `ORR XZR,XZR,X0,LSL #47` 发送事件。gem5 只在高地址 AArch64 EL1 指令提交时处理，检查 x0 高 16 位魔数 0xf50c。EL0 不能用同一指令改写表。原子启动阶段无此模型，所有注册应发生在切到 O3 后。
3. 每核保留 0/2/4/8/16 个描述符，记录 TID、最近一次成为当前任务的顺序、可运行提示、等待的请求序号和进展位。0 关闭请求路径，保留对照组统计。注册或 Linux 换入才分配，唤醒只更新已有记录。休眠任务保留表项直到被替换。容量限制发出请求所需的候选集合，不限制 Linux 的运行队列。表项不保存完整寄存器或页表。
4. O3 在 LSQ 成功发出普通、非拆分、可缓存的 EL0 读请求后计时。跳过微操作、原子、独占、预取和强序等类型。若同一请求已等至少 32 核周期，指令处于 ROB 头、仍未执行完成，且无待写回的旧 store、在途异常和冲突中断等，才检查表。当前任务须自分配或上次请求以来至少提交一条用户 load。选最久未运行、就绪且无待返回触发请求的另一驻留任务。整核两次请求间至少间隔 4096 周期。
5. 通过 AArch64 同步异常进入 Linux，复用 SVC64 向量，ISS 为 `0x1c00000 | TID`，超出普通 16 位 SVC 立即数范围。这是模拟器与补丁内核约定的扩展。ELR 指向未完成的 load。清空未提交指令，原访存照常返回，可填充缓存。返回只核销匹配 TID 和动态序号的等待状态，不能唤醒阻塞的进程。旧请求返回不会复活被驱逐的条目。
6. 内核关闭中断，在 RCU 和运行队列锁下复核候选任务、当前任务、地址空间不同、调度类、可运行性、延迟出队状态及当前信号与重调度状态等。若检查失败，直接返回。通过后，按 Linux v6.12 fair.c 的短任务抢占处理方式解除本次 RUN_TO_PARITY 保护，并用 `resched_curr` 请求重选。保持既有 deadline 和 vruntime，不伪造已消耗的时间片，不保证候选满足 EEVDF 虚拟时间资格。最终仲裁仍走内核正常调度路径。
7. 发生换人时由 Linux 保存异常帧，管理 current、MM、ASID、TLB、内核栈、信号和中断等状态。返回原任务时用 ERET 重放原 load。即使没有换人，也要支付异常与重放开销。进展位保证不能因同一条未退休的指令无限次申请。

## 读数

读取各 ROI 对应的 `stats.txt` 段，前缀为 `system.o3.fsVmt.`。统计清零不会清空表和在途请求。

| 字段 | 含义 |
|---|---|
| registrations、evictions | 注册事件和满表替换次数。若注册早于 ROI，区间内注册数可为 0 |
| osSwitches | 全系统 Linux 选择 prev != next 的次数，含 idle、内核及其他进程 |
| osBlocked、osPreempted | 真实阻塞换出次数及带调度器 preempt 标志的换人次数，不能靠相减得到时间片次数 |
| osTickSwitches | fair 类 task_tick 新置 need_resched 后发生的非阻塞换人。只能归因到 tick 请求，不能断言每次都是时间片耗尽 |
| noPeer | 已到达检测条件却没有可提名驻留同伴的动态 load 数 |
| requests、accepted、rejected | 触发精确异常、内核受理和拒绝的次数 |
| switches、retained | 受理后的首次调度中换人与留任次数。switches 已包含在 osSwitches 内，并发唤醒也可能影响这次仲裁 |
| residentSwitches、nominatedSwitches | 上述换人中分别换到驻留者、换到所提名任务的次数 |
| ageCycles、responseCycles、responses | 触发时累计等待周期、触发访存原请求累计响应周期及响应数。分别用 requests 和 responses 做分母 |

完整无跨界的运行应满足 `requests = accepted + rejected`、`accepted = switches + retained` 和 `nominatedSwitches <= residentSwitches <= switches <= osSwitches`。请求与响应跨 ROI 边界时，各段计数可能不同。若无请求，先查注册、同伴可运行性、读请求是否确实长时间卡在 ROB 头。若有请求而多数留任，说明提前调度很难获益。单物理槽无法消除内核往返成本，也无法靠这些计数推导多槽并发收益。

## 复测控制通路

以下在本目录执行。向新解包的源码注入一次，可先增加 `--dry-run` 检查定位。与上层联合构建脚本二选一，重复注入会报错。gem5 需使用 ARM 专用构建，Linux 须用 arm64 v6.12。

```sh
python3 apply.py --gem5 "$GEM5_SRC" --linux "$LINUX_SRC"
c++ -std=c++17 -Wall -Wextra -Werror test_vmt.cc -o /tmp/fs-vmt-test
/tmp/fs-vmt-test
```

使用已编译的联合模型，在 ARM64 Linux 构建环境里运行下列命令。跨编译可设 `CC=aarch64-linux-gnu-gcc`。

```sh
./probe.sh "$GEM5_BIN" "$BOOT_ARM64" /tmp/fs-vmt-probe
```

单测覆盖容量、淘汰、阻塞、唤醒、TID 重用和进度保护。裸机探针在 ARM FS 上设置 EL1/EL0 映射，提交两个合成注册事件，执行冷指针追逐，核对异常综合征、ELR 和重放结果。B0 预期无请求，V2/V4/V8/V16 预期各一次请求、一次受理、一次留任和一次响应。该探针没有 Linux 与真实进程切换，跨地址空间正确性及收益需用上层 Linux 工作负载单独验证。
