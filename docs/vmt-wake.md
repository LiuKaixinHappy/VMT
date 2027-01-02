# VMT 唤醒实验与独立取指对照

[两批汇总](vmt-wake.html) · [B 组主实验](vmt-wake-cost-b/report.html) · [A 组主实验](vmt-wake-cost-a/report.html) · [B 组唤醒消融](vmt-wake-b/report.html)

## 怎么判断是否达到 10%

事先约定以 EEVDF 周期除以本行周期，1.10× 为最低目标。B 组 V8 驻留唤醒与访存预测达到 1.10392×，总周期从 98,760,138 降至 89,463,254，节省 9.41%。对比开启软件提示的 EEVDF，仅加速 0.76%。A 组同策略为 1.01663×，比软件提示慢 0.56%。两批输入都只发生 4 次硬件交接。没有证据表明硬件切换本身带来了 10% 的加速。

| 方案 | B 周期 | B 比 EEVDF | A 周期 | A 比 EEVDF |
|---|---:|---:|---:|---:|
| EEVDF | 98,760,138 | 1.00000× | 68,289,866 | 1.00000× |
| 软件唤醒提示 | 90,143,451 | 1.09559× | 66,798,317 | 1.02233× |
| V8 仅驻留提示 | 90,024,519 | 1.09704× | 67,629,376 | 1.00977× |
| V8 驻留提示和预测 | 89,463,254 | 1.10392× | 67,172,896 | 1.01663× |
| V16 驻留提示和预测 | 90,215,934 | 1.09471× | 67,210,479 | 1.01606× |

B 组纯软件路径已经节省 8,616,687 周期。切换至 V8 组合又少用 680,197 周期。软件提示使 L2 需求未命中从 722,288 降至 599,255，DTLB 未命中从 210,497 降至 167,318。Linux 换人从 2,302 次变为 2,294 次。数据与通信对端更快重用工作集的假设一致，但不足以单独证明因果。V8 组合在 2,129 次驻留查询中命中 2,100 次，实际选择与本次提名一致的次数未单独采集。

B 组是主实验。A、B 共享 16 个计算窗口和 16 次真实工具调用，通信分别为 183 和 1,038 轮。每项单次确定性仿真，部分对照在两个矩阵中重复，不能当成独立样本。此前无唤醒扩展的内核，B 组基线为 98,663,681 周期。本轮唤醒实验的所有方案使用相同的新内核和模拟器。未改工作量、路径、缓存容量或 DRAM 延迟。保持常规运行默认策略不变。

## 实现

1. 单核 ARM O3、SMT1、2 GHz、Linux v6.12。新内核支持三档 vmt_wake。0 沿用原调度。1 在非 fork 的跨地址空间普通任务唤醒中，若任一方已注册，使用 Linux 的 next buddy 提示。2 再要求任一方命中 VMT 上下文表。模式 1 和 2 都启用已有 buddy 候选选择，可能同时影响内核其他来源的提示。任务仍须符合 EEVDF 资格，正常消耗运行时间。驻留只表示表项存在，不代表寄存器或缓存命中。
2. EL1 用两条 ISB 包夹模拟寄存器读。gem5 在提交时检查源和目标的来宾任务号，返回一个布尔值。表项比较没有额外建模布线和端口开销。该机制限可信单核环境。普通工具及 IPC 仍经过 Linux。
3. inactive 禁用访存换出。predict 使用之前的 64 项预测器和普通寄存器操作。pair 采用 Hybrid 和相邻整数寄存器成对搬运。各 VMT 组在 ARM 页表遍历忙时暂缓访存提名，未针对具体负载修改阈值。8 和 16 标记容量，固定 16 个计算进程。
4. [B 组取指实验](vmt-fetch-b/report.html)和[A 组取指实验](vmt-fetch-a/report.html)单独运行，使用历史内核。4096 个物理行索引项各保存标签与四个后继，按 512 MiB 内存范围和 64 字节行压缩估算约 58 KiB 数据和标签，另有窗口和控制开销。仅对已观察的物理指令行做历史预测，冷启动按同页顺序预取。未验证多租户隔离。B 组 V8 保留 8 个窗口时，相对无预取 EEVDF 为 1.20128×，相对同硬件 EEVDF 为 1.00042×。A 组分别为 1.19474×、0.98833×。这部分收益以通用取指优化为主，不计入唤醒实验。

## 复测与复核

先按[输入包说明](../sandbox/README.md)准备本地输入。以下运行分别产生独立结果目录。jobs 只控制宿主并行度。内存不足时建议降低到 4。

```bash
./run-fs.sh results/balanced --roi --sandbox --workers 16 --jobs 8 --wake-cost
./run-fs.sh results/workbench --roi --sandbox --workers 16 --jobs 8 --wake-cost
./run-fs.sh results/balanced --roi --sandbox --workers 16 --jobs 8 --wake-study
./run-fs.sh results/balanced --roi --sandbox --workers 16 --jobs 11 --fetch-study
./run-fs.sh results/workbench --roi --sandbox --workers 16 --jobs 11 --fetch-study
```

随仓库提供两个内核。手动重建唤醒版时，在标准 VMT Linux 补丁之后、运行 fs-lab/linux-build.sh 之前对同一源码树执行 `python3 fs-lab/vmt/wake.py /path/to/linux-6.12`。生成的内核单独压缩为 fs-lab/runtime/vmlinux-wake.gz，并更新 SHA256SUMS。B 组取指实验运行时模拟器尚未包含唤醒查询扩展，后续构建补入了该扩展。取指实验使用原内核，不发出该查询。各档构建摘要保存在 experiment.json。A 组取指首轮 B0-16 在窗口结束后未完成退出，整轮重跑时 B0-off 又提前中止。该点单独重跑，确认同版运行时、镜像、输入和完整退出记录后再纳入，原中止记录不计为有效样本。

不具备快照输入也可以复核全部 46 个窗口。归档未包含原始切片或初始寄存器。

```bash
set -e
for x in wake-cost-b wake-cost-a wake-b fetch-a fetch-b; do
    d=$(mktemp -d)
    tar -C "$d" -xzf "docs/vmt-$x/raw.tar.gz"
    ./run-fs.sh --verify "$d"
    cmp "$d/results.csv" "docs/vmt-$x/results.csv"
    cmp "$d/processes.csv" "docs/vmt-$x/processes.csv"
done
python3 -B fs-lab/slices/wake_summary.py
```
