# SWE-bench Verified · 16 条 pytest 收集阶段切片

[新版沙箱负载与分层抽样](../sandbox/README.md) · [两批共 18 组对照报告](../docs/sandbox.html)

[统一负载对照实验 · SWE-bench 计算与工具进程通信](../docs/fs-agent.md)

每个进程从一个独立任务的目标测试文件开始，执行 20,000,000 条 AArch64 用户指令。整批为 320,000,000 条。每条来自真实 agent 的一条 pytest 命令。发布的轨迹只有对话、命令和观察结果，机器指令由本实验在 Linux ARM64 环境重新采集。

**适用范围**　采集的是 pytest 读取目标文件后进行 AST 解析和断言改写的连续计算窗口。只恢复该文件的基线版本，工作目录没有完整仓库、agent 中途的编辑、项目依赖或历史缓存。未尝试执行整个测试套件。窗口截止前不经过系统调用，不能代表网络、I/O、阻塞比例或一次完整 SWE 任务。大部分指令来自 CPython 和 pytest，各切片的行为可能高度相关。

## 排名和出处

使用 [SWE-bench Verified 提交记录](https://github.com/SWE-bench/experiments/tree/main/evaluation/verified/20250802_mini-v1.0.0_qwen3-coder-480b-a35b-instruct) 的 [mini-SWE-agent 原始轨迹](https://github.com/SWE-bench-submissions/verified_20250802_mini-v1.0.0_qwen3-coder-480b-a35b-instruct/tree/d92db6145a0ced5303bb4fe4478fe8466cd1d0d0)，固定 Git 提交 d92db6145a0ced5303bb4fe4478fe8466cd1d0d0。仓库名和 base_commit 取自 [SWE-bench Verified 的测试集](https://huggingface.co/datasets/princeton-nlp/SWE-bench_Verified/tree/main/data)。[选择清单](selection.json) 逐项记录轨迹、消息下标、原命令、项目版本、测试文件 URL 和 SHA-256。

本实验把 Top 定义为可采集实例中 assistant 消息轮数最多的前 16 个不同任务。它度量交互轮数，不代表公开热度排名。500 个实例中，132 个实例有满足筛选规则的独立单文件 pytest 命令，按目标去重共 163 个候选。筛选仅允许直接调用 pytest 或 python -m pytest、少量常用选项、相对路径和可选的测试节点。排除管道、复合命令、外部脚本和仅给出目录的调用。按轮数降序，同轮按实例名排序，同一实例按消息顺序取首个能完成窗口的文件。django__django-14034 的窗口提前进入系统调用，已跳过。sphinx-doc__sphinx-9461 的首个文件同样提前进入系统调用，改用同一轨迹中下一个合格文件。

## 采集与校验

1. 在禁用网络、没有宿主卷的容器里，使用显式白名单环境变量运行命令。只传递经校验的目标文件和参数，未运行任意 agent Shell 脚本。QEMU user 10.0.13 选择 Cortex-A72 指令集，解释器为 CPython 3.12.13，pytest 8.3.5，禁用插件自动加载和字节码缓存。为避免 ROI 内堆扩展系统调用，将 Python 分配器设为 malloc，并将 glibc 的 top pad 和 mmap threshold 设为 64 MiB。
2. sitecustomize 只在目标文件触发 ast.parse 时进入捕获点。QEMU 在局部调试接口上暂停。入口是捕获函数返回的 RET 指令，采集边界包含少量 ctypes 返回路径。保存通用寄存器、SP、PC、NZCV、TLS、FP/SIMD 和浮点控制状态。Unicorn 2.1.4 在相同 A72 模型上按需读出实际访问的 4 KiB 页，运行到指令上限。遇到系统调用、异常或无法读取的页就拒绝该窗口。
3. 使用初始 SIMD 和浮点控制状态清零的第二次执行，比对结束地址、所有标量寄存器和已采集页的末态 SHA-256。ELF 使用稀疏 PT_LOAD，ksim.json 从入口开始计数。第三次从生成文件独立加载，通过原生指令钩子逐条计数，记录最后一条指令地址和与 gem5 相同的 PC 路径摘要，再次核对末态。校验未比较最终向量寄存器。
4. 原始 ELF 和寄存器快照仅保存在本地，含第三方运行时代码。未将二进制提交到 Git。目录中的 evidence.json 绑定本次捕获的预期路径、哈希和元数据。系统分配的地址及临时目录可能改变，重新采集应使用本次生成的证据。切换机器复跑同一批时，需要一并复制整个 top16 目录。

## 使用

已采集目录直接作为 run-fs.sh 的输入。在仓库根目录运行，示例路径为这台 Mac 的本地副本。必须设置 16 个进程，以免短模式截断任务列表。

```bash
D=/Volumes/ORICO/VMT-Lab/SWE16-20M
python3 -B swe16/verify.py "$D"
./run-fs.sh "$D" --roi --rms --workers 16 --jobs 3
# 用结果目录里真实的 run.log 路径复核全部 16 条路径
python3 -B swe16/verify.py "$D" results/fs-xxxx/S001/B0/run.log
```

上面是完整规模的实验命令。切片在 Unicorn 完成验证和在 gem5 完成九组实验是两个独立步骤。该目录的 initrd 约 96 MiB，模拟器启动和建图需要时间，完整 3.2 亿条用户指令的仿真成本更高。

另一台配备 Docker、Python 3.9+、pip 和 curl 的 ARM64 主机可以从固定输入重新制作。构建网络仅用于下载依赖和公开工件。参数是新的输出工作区，建议至少预留 3 GiB，另需 Docker 镜像空间。已有本项目编译镜像时可设置 SWE16_IMAGE=vmt-arm:25。

```bash
bash swe16/build.sh /path/to/fresh-workspace
python3 -B swe16/verify.py /path/to/fresh-workspace/top16
```

要独立核对前 16 的来源和轮数，将上述记录版本的轨迹归档解压到同一工作区，放入官方数据集的 test-00000-of-00001.parquet 并改名为 verified.parquet。安装 duckdb 1.2.2 后运行 `python3 -B swe16/select_cases.py /path/to/fresh-workspace`。数据文件 SHA-256 为 a45b1fe4e2f0c8390b2b2938ac83e92ed5979000856808f3679c07812e9e6dcd，工具校验此摘要及锁定的 16 项命令和基线提交。

### 生成独立短前缀做联调

已安装 unicorn 2.1.4 的主机可直接读取完整目录，重新计算每个前缀实际访问过的页，并记录按指令顺序计算的参考路径。每次使用新的输出目录。下例每个进程执行 50,000 条，结果不可当作完整的 20,000,000 条。

```bash
python3 -B swe16/prefix.py "$D" /path/to/prefix --insts 50000
./run-fs.sh /path/to/prefix --roi --rms --workers 16 --jobs 9
```

新版本的重放器会读取前缀目录中的 paths.json 或完整目录中的 evidence.json，逐一核验提交路径。不同次重新采集的地址可能改变，请始终把 ELF、寄存器清单和对应证据保存在一起。
