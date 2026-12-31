# ARM64 全系统沙箱工作负载

`agent.c` 是静态 Linux ARM64 程序，可作为 initramfs 的 `/init`。它使用真实进程与 Linux 系统调用，受控地重放代码搜索、工具间通信和等待。输入为固定 Go 源码片段，网络为回环 TCP，文件为 tmpfs。tool 另使用真实 BusyBox 命令检索源码。没有运行线上 Agent、真实 LLM、完整编译器、独立容器或物理磁盘。切换发生在不同进程地址空间之间。控制父进程不属于注册工作者。

## 构建和本机自测

在本目录运行下面的命令。

```bash
./build.sh
python3 -B test_native.py
```

Mac 使用 Clang、ld.lld、AArch64 compiler-rt builtins，自动查找 Homebrew Android NDK 工具，也可设置 `CC`、`LLD` 和 `BUILTINS`。脚本下载并核验固定的约 584 KiB Debian arm64 musl 开发包，仅解压到 `build/`。Linux 使用本机 ARM64 C 编译器或 `aarch64-linux-gnu-gcc` 与静态 libc，可用 `CC` 指定。不同构建工具链会改变指令和访存，请在所有对照组使用同一个 `build/agent-lab`。

自测默认使用仓库中已有的锁定 ARM64 Python 镜像，支持 `--image LOCAL_IMAGE`。Linux ARM64 可选 `--local`。脚本检查 50 个场景与 11 项输入、标记及数据异常。手动自测可在 Linux ARM64 执行 `./build/agent-lab --native all 16 1`。本机模式绑定一个允许的逻辑 CPU，跳过挂载与 gem5 指令。标准 Linux 缺少自定义 prctl 时记录注册数为 0。宿主的运行时间、全系统 ctxt 和 getrusage 计数不可用作 gem5 收益。

## 全系统运行

将输出 ELF 安装为 initramfs 中可执行的 `/init`，将静态 AArch64 BusyBox 安装为 `/bin/busybox`，并把同次编译的 `agent.c` 原样放在 `/repo/agent.c`，提供 `/dev/console`（5,1）和 `/dev/null`（1,3）。内核需要 procfs、sysfs、tmpfs、futex 和 TCP/IP 回环支持。PID 1 自行挂载和配置回环。内核命令行示例为 `agent_mode=all agent_workers=16 agent_scale=1 agent_require_vmt=1`。注册开关为 1 时，任何工作者注册失败即终止。所有工作者使用相同的 `prctl(0x564d5401,1,0,0,0)`，结束后取消注册。并发 P 为 2 至 32 的偶数，工作倍率 S 为 1 至 128 的整数。两者均独立于硬件容量。

| 模式 | 每批工作量 | 含义 |
|---|---:|---|
| rpc | 3 × S × P / 2 | 每对客户端与服务端用真实回环 TCP 收发 4096 字节代码请求和 8 字节结果。服务端扫描 ApplyPatch，延迟回复 100 微秒 |
| pipe | 3 × S × P / 2 | 相同请求和搜索，改用双向管道，去掉人为回复等待 |
| file | 4 × S × P | 每个工作者对独立临时文件执行 pwrite、fdatasync、pread、字节校验和代码搜索，每轮 4096 字节 |
| futex | 4 × S × P | 跨进程共享令牌环，轮到本进程后交给下一进程，并唤醒等待者 |
| cpu | 262144 × S × P | 每个工作者执行持续的源文本逐字节散列，检查调度器是否发生抢占 |
| chase | 2048 × S × P | 每个进程沿 1024 条 64 字节缓存行的确定性链执行依赖读取，每进程工作集 64 KiB |
| mixed | 3 × S × P / 2 | 先做临时文件读写与校验，再通过回环 TCP 调用代码搜索服务，服务端延迟 100 微秒 |
| tool | P | 每个已注册进程调用 fork 和 execve 执行一次真实的 BusyBox grep，父工作者通过管道读取结果并调用 waitpid。工作量不随 S 改变 |
| smoke | S × P | 极小令牌环，仅用于启动检查，不计入 all |

全系统 `all` 按表中前八行顺序运行。原生 `--native all` 只运行前七项，避免依赖宿主根目录。可单独用 `--native tool 16 1` 或在 Mac 上执行 `python3 -B test_native.py --busybox /path/to/busybox` 验证真实工具。后者还会测试查无匹配和返回错误非零行数两种失败情况。

tool 执行 `/bin/busybox grep -c '^#include ' /repo/agent.c`。使用 C locale，要求子进程正常退出、退出码为 0 且输出精确为 `25\n`。无匹配、错误行数、缺文件、异常退出都不能计为成功。校验器独立扫描同目录下的 `agent.c`，复算工作者和全局校验和。每个工作者注册一次，临时 grep 子进程不再显式注册。单个工作者的 getrusage 不含 grep 子进程，客体全局 ctxt 仍含其所有调度。

每个场景独立 fork 与注册，直到所有进程就绪才开始计时。每一批的执行顺序由 Linux 决定。文件缓存写回和阻塞网络不是同一种等待。单看非自愿切换不能判定时间片用尽，需结合内核调度 tick 触发的换人计数。若未发生抢占，应明确报告并另增 S，不能用其他指标替代。

## ROI 与结果

PID 1 输出 `AGENT_BOOT` 后发出一次 `m5_exit(0)`，供 Atomic 切换 O3，随后执行预热。每场景先输出 `AGENT_BEGIN name`，记录 /proc/stat ctxt，再发出开始标记。父进程放行工作者，等全部工作完成，发出结束标记，再记录 ctxt、解除停泊、退出子进程并输出 `AGENT_RESULT`。最后 `AGENT_DONE` 再发一次标记。共 2 × 场景数 + 2 次退出。失败日志含 `AGENT_ERROR` 或 `AGENT_CHILD_ERROR`，不可作为结果。

```bash
python3 -B validate.py /path/to/serial.log --mode all --workers 16 --scale 1 --guest --require-registration
```

验证器按输入重算所有任务的结果与工作量，也可直接调用 `parse_log(text, mode='all', workers=16, scale=1, guest=True, require_registration=True)`。全系统时序取 gem5 两个 ROI 标记之间的模拟周期。`elapsed_ns` 是客户机单调时钟辅助观测。`ctxt` 是 ROI 两侧 procfs 采样差值，含父进程、内核与 idle，边界不一定与 gem5 精确重合。`voluntary`、`involuntary` 是工作者在各自工作体内的 getrusage 增量之和，其逐进程数组以 `worker_` 开头。三者不可相加。`units` 依表中各自单位计数，`checksum` 以工作者编号顺序聚合 `worker_checksums`，`registered` 为成功注册的子进程数。

扩展到真实应用时，可将真实项目、依赖和工具打入同一只读镜像，在 `work()` 中加入独立模式，使用每个工作者私有的临时目录。若工作需要派生或替换进程，需核查每个新任务是否独立注册，在验证器中加入预期产物与退出码校验，并同步更新 FS 启动器的场景列表。应单独报告此类应用结果，不混入上述受控场景。
