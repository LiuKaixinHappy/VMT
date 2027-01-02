# ARM O3 下的 SWE-bench 沙箱负载

[跨进程 VMT 调度器优化与消融实验](../docs/vmt-policy.md) · [B 组报告](../docs/vmt-policy-b/report.html)

[两批对照总览](../docs/sandbox.html) · [A 组详情](../docs/sandbox-local/report.html) · [B 组详情](../docs/sandbox-balanced/report.html) · [采样分布](profiles.json)

## 使用范围

评估单核 Linux 中计算、进程启动、内存文件系统、工具调用与真实进程间阻塞同时存在时的周期和调度变化。A 侧重测试调用附近的交互。B 侧重接近 SWE-bench Verified 的整段通信分布。两批都保留同一批计算窗口、相同工具二进制和通信实现。比较配置时总是使用同一批次的 EEVDF 作分母。

- **计算**来自 [16 个基线测试文件](../swe16/selection.json) 的真实 ARM64 CPython 快照。每 16 KiB 源码分配 25 万条指令，向上取整，最多 400 万。全批 1,550 万条。这个文件大小规则用于覆盖不同长度的 CPU 突发，未根据实机运行时间拟合。Unicorn 独立计算每个窗口的 PC 路径摘要。
- **真实工具**在每个工作进程完成计算后由配套工具进程启动。复制对应测试源码到 tmpfs 并追加注释，真实执行 8 次 BusyBox sed 查看前 40 行、4 次 grep 搜索函数定义、2 次 Git diff 比较原件和修改后的文件、2 次 TinyCC 编译项目里的独立 C 文件 swe16/path.c。后者使用预处理源码作为额外编译样例。工具返回实际文本或目标文件，工作进程比较收到的字节摘要，重放器逐条核对原生 ARM64 输出长度、摘要和源文件长度。工具组合固定，不能把该比例当作 SWE 的实测频率。
- **通信**有 6 对管道、5 对 TCP 回环、5 对共享内存与 futex 信箱。三种通道均由来宾 Linux 实际运行。每对先进一次真实工具调用，再依序交换历史请求和观察文本。会话内一问一答，跨会话允许并发。IPC 内容只当作数据。绝不把记录的 shell 文本传给解释器。B 的通信与计算来自独立抽样，计算文件和通信轨迹可属不同项目。
- **计时**从全部就绪后的统一放行至工作进程全部完成。包含真实工具子进程的 fork、exec、等待、工具通信与校验，排除镜像装载、建组、连接建立和最后回收。EEVDF 决定 Linux 调度，VMT 仅在可信无系统调用的计算窗口内自主换人。工具进程和子进程由 Linux 调度。KCC 可对全程的内核恢复生效。

## 怎样选 B

使用 [mini-SWE-agent 原始提交](https://github.com/SWE-bench-submissions/verified_20250802_mini-v1.0.0_qwen3-coder-480b-a35b-instruct/tree/d92db6145a0ced5303bb4fe4478fe8466cd1d0d0)，固定归档摘要。保留带有 bash 代码块且下条消息有返回码的交互，每方向最多 65,536 字节。500 个任务中有 31,529 轮满足条件。按每轮第一段代码开头分类，跳过前导注释和常见 cd。复合命令只算一类。sed、cat 等也可能写入文件，标签存在误差。

按任务 ID 的 SHA-256 排序后，预留前 100 个任务作验证，其余 400 个做抽样。根据这 400 个任务的仓库分布，按最大余数法分配 16 个名额。固定种子 761，抽取 1,600 组候选，以类别总变差距离、总轮数相对差和轮数及消息长度分位数的对数偏差为目标，选择得分最低的一组。所有规则见 [calibrate.py](calibrate.py)。不使用 gem5 收益挑选任务。每个入选任务保留全部合格交互及原顺序。验证集未参与 B 的挑选。A 为已有样本，与验证集可能存在交集。

| 通信指标 | A | B | 留出 100 个任务 |
|---|---:|---:|---:|
| 交互总轮数 | 183 | 1,038 | 6,102 |
| 每任务有效轮数 P10 / P50 / P90 | 5 / 14 / 16 | 18 / 45 / 130 | 21 / 48 / 120 |
| 请求字节 P50 | 63 | 56 | 55 |
| 返回字节 P50 | 411 | 281 | 332 |
| 类别分布到验证集的总变差距离 | 0.391 | 0.050 | 0 |

总变差距离为各类别比例绝对差之和的一半，越小越接近。该验证仅针对协议内容与长度。原始记录没有完整微架构计数和调度时间线。当前无法证明原生 Agent 的 MPKI、上下文复用距离、就绪队列长度、网络等待或调度原因分布已经匹配。CPU 计算仍偏 Python，未覆盖真实 Go 和 TypeScript 编译、完整仓库、外部模型等待和物理磁盘。只测了一次的微小加速不宜作为设计决策依据。

## 已有输入包时复测

在仓库根目录执行，环境同 [FS 切片](../docs/fs-slices.md)。包内有可执行的 ARM64 初始化程序和工具，只使用已知可信的输入。包和原始快照仅存本地，未上传第三方二进制。

```bash
D=/Volumes/ORICO/VMT-Lab
(cd "$D" && shasum -a 256 -c sandbox-pair.tar.gz.sha256)
mkdir -p results/repeat
tar -C results/repeat -xzf "$D/sandbox-pair.tar.gz"
for suite in workbench balanced; do
    ./run-fs.sh "results/repeat/$suite" --roi --sandbox --workers 16 --jobs 9
done
```

--sandbox 同时启用 --rms 和 --dialogue。jobs 只控制宿主并行度，内存较小可以调成 3。每次独立生成报告，逐配置保存启动镜像摘要。脚本输出的通信轮次 toolCalls 和字节 toolBytes 只算历史流量。liveCalls 和 liveBytes 只算真实工具请求、长度头和输出。units 仅统计固定的计算指令。committed 包含 Linux、工具及测量代码。实际 Linux 换人、VMT 交接和 KCC 提前返回读包各自独立，不相加。

## 从公开输入构建

需要 Docker Linux ARM64、Python 3.9+、pip、curl、shasum。主机 Python 环境安装 unicorn==2.1.4。脚本从 Debian 下载固定 SHA-256 的工具包，镜像提供 glibc、zlib 和 PCRE2。若相同 Debian 版本已从镜像下架，可以将校验匹配的归档放入 results/pkg。重采集会改变快照地址，跨机逐字节复跑应复制同一输入包。

```bash
export SWE16_IMAGE=vmt-arm:25
bash swe16/build.sh "$PWD/results/src"
python3 -B swe16/verify.py results/src/top16
python3 -B sandbox/prepare.py results/src/top16 results/src results/workbench
bash sandbox/build.sh results/workbench results/pkg
python3 -B sandbox/calibrate.py results/src results/workbench results/balanced
python3 -B sandbox/check.py results/src results/workbench results/balanced
bash sandbox/native.sh results/workbench
bash sandbox/native.sh results/balanced
```

native.sh 是单核 ARM64 功能测试，单独运行相同的真实工具和进程通信，跳过 gem5 计算快照和计时。check.py 按归档重建消息、核对分层抽样和两个镜像的公共计算输入。复核存档时无需 Docker。

```bash
for suite in local balanced; do
    d=$(mktemp -d)
    tar -C "$d" -xzf "docs/sandbox-$suite/raw.tar.gz"
    ./run-fs.sh --verify "$d"
    cmp "$d/results.csv" "docs/sandbox-$suite/results.csv"
    cmp "$d/processes.csv" "docs/sandbox-$suite/processes.csv"
done
python3 -B sandbox/report.py
```
