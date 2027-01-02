# 用同一份 SWE-bench 输入比较 EEVDF、VMT 和 KCC

[新版沙箱负载与分层抽样](../sandbox/README.md) · [两批共 18 组对照报告](../docs/sandbox.html)

## 负载是什么

从 [16 条 SWE-bench Verified 轨迹](../swe16/README.md)各取一个任务。启动 16 个工作进程，每个进程有一个独立的工具进程。每对进程使用两条单向 Linux 管道。工具进程只由 Linux 调度，不加入 VMT 的候选队列。

1. **真实计算。** 每个工作进程从对应基线文件的 pytest 收集阶段快照开始，运行 AArch64 的 CPython 解析和断言改写代码。首轮每个任务 500,000 条用户指令，共 8,000,000 条，是上轮 50K 的十倍。每个任务都有独立的 Unicorn 路径摘要。
2. **实际阻塞。** 每个任务算完后退出硬件借用窗口，用自己在 Linux 中的地址空间和 PID 发送请求，阻塞读取工具的返回，再发送下一条。其他任务可能仍在计算。工具进程在收完整条请求并逐字节确认后才能发送对应的返回。工作进程也核对收到的全部字节。
3. **流量来源。** 从选中 pytest 那轮开始，按消息顺序，每条轨迹最多取 16 对 bash 代码块和下一条含返回码的观察记录，保留失败响应。全批共 183 轮、双向 236,585 字节，不含本地长度头。该上限是本实验选择。没有按进程数补齐轮次，也没有人为指定调度次数。
4. **计时范围。** 从父进程放行到所有工作进程完成计算和通信。包括切换、管道、等待、校验和同步，排除建组、装载、退出回收。B0、V2/4/8/16、K2/4/8/16 使用同一只读 initrd，只有微架构配置不同。加速比为 B0 总周期除以该组总周期。

这是一种有真实计算和真实 Linux IPC 的轨迹驱动负载。管道和一对一工具进程是本实验选定的本地沙箱模型。通信阶段不执行轨迹中的命令，不会模拟后续命令的计算、网络往返、模型推理时延或原机器的调度时间。收发内容取自原记录，并非当前计算切片生成的测试结果。报告衡量该组合负载的端到端耗时，不能据此直接推算完整 SWE 任务提速。

## 复测

已有本地输入包时，在仓库根目录执行。宿主环境与[切片模式](fs-slices.md)一致，使用 Linux ARM64 Docker。可按宿主容量调整 jobs，只影响仿真并发度。

```bash
mkdir -p results/input
tar -xzf /Volumes/ORICO/VMT-Lab/SWE16-agent-ipc.tar.gz -C results/input
./run-fs.sh results/input/agent500 --roi --rms --dialogue --workers 16 --jobs 9
```

将 agent500 换成 agent20M 可使用每任务 2,000 万条的完整计算窗口，共 3.2 亿条，保持同一组通信数据。两个规模应独立报告。

如果只有 Git 仓库，先按[采集说明](../swe16/README.md)准备原始快照和轨迹。以下示例使用新的工作目录，主机 Python 环境需要 unicorn 2.1.4。

```bash
bash swe16/build.sh "$PWD/results/source"
python3 -B swe16/prefix.py results/source/top16 results/agent500 --insts 500000
python3 -B swe16/dialogue.py results/source results/agent500
./run-fs.sh results/agent500 --roi --rms --dialogue --workers 16 --jobs 3
```

要重建完整规模，在新的输入目录复制 top16 的全部文件，直接运行 dialogue.py 添加通信数据。原始快照、轨迹和管道内容只保留于本地。重新采集时地址可能改变。若需逐字节相同的镜像，应复制现成输入包并固定运行时版本。

## 如何确认对照公平

- 每个配置记录 input.sha256，必须与 experiment.json 的 initrd 摘要相同。任务和程序字节在生成镜像前固定。
- processes.csv 逐项给出指令数、路径摘要、通信轮次、字节量和输入哈希。每次读写均完整传输并比较，任何数据错误或进程失败均拒绝出报告。
- results.csv 中 units 只统计计算切片，toolCalls 和 toolBytes 统计工作进程及工具进程之间的双向通信，每轮只记一次。committed 包括框架和 Linux 代码，会随调度改变。
- Linux 切换为全系统实际换人，包含工具进程和控制进程。工作进程的自愿、非自愿计数不包含工具进程。硬件交接和 KCC 提前返回各自单独列出，不能相加。切换次数是测量结果，不要求各组相同。
- 离线复核用 `./run-fs.sh --verify 结果目录`。使用自带 tool-init 即可。在本项目已有 vmt-arm:25 编译镜像时可用 `bash fs-lab/slices/build-dialogue.sh` 重编。

## 50 万条版本的结果

[九组 HTML 报告](rms-agent/report.html) · [配置计数](rms-agent/results.csv) · [逐进程校验](rms-agent/processes.csv) · [原始计数与日志](rms-agent/raw.tar.gz)

| 配置 | 总周期 | 加速比 | Linux 换人 | 其中阻塞换出 | VMT 交接 | KCC 提前返回读包 |
|---|---:|---:|---:|---:|---:|---:|
| B0 | 12,132,105 | 1.0000 | 386 | 214 | 0 | 0 |
| V2 | 12,174,526 | 0.9965 | 386 | 214 | 1,690 | 0 |
| V4 | 13,034,846 | 0.9307 | 386 | 245 | 3,497 | 0 |
| V8 | 15,769,369 | 0.7693 | 386 | 274 | 9,770 | 0 |
| V16 | 18,362,216 | 0.6607 | 386 | 270 | 18,670 | 0 |
| K2 | 12,132,104 | 1.0000 | 386 | 214 | 0 | 1,754 |
| K4、K8、K16 各自 | 12,132,104 | 1.0000 | 386 | 214 | 0 | 1,834 |

各组调度器标记的时钟触发换人均为 0。这个实验覆盖管道通信和进程唤醒，未验证时间片耗尽的效果。相比旧的 5 万条窗口，计算长度和通信同时改变，不能从两轮差值推出单一因素的影响。KCC 各组都完整保存 351 份现场。提前返回发生在恢复读包上，多条读取可以重叠，不能将包级节省简单相加当成总周期收益。各组仅一次运行，1 周期之差按持平理解。

下面的命令用存档重新生成报告并对比计数。发布包去掉了初始寄存器数组，保留完整配置、校验摘要和模拟器计数。该命令不重新执行 ELF。

```bash
D=$(mktemp -d)
tar -xzf docs/rms-agent/raw.tar.gz -C "$D"
./run-fs.sh --verify "$D"
cmp "$D/results.csv" docs/rms-agent/results.csv
cmp "$D/processes.csv" docs/rms-agent/processes.csv
```
