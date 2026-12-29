# 在 ARM O3 双槽上测试 ksim 切片

`--ksim` 从静态 Linux AArch64 ELF 的 `e_entry` 启动，允许入口是普通指令。默认会完整执行启动代码，等待每个进程第一次实际提交 `0xff410110`。支持三种终点，分别为每进程提交的架构指令数、普通指令 PC 的第 K 次提交、实际提交的 `0xff400110`。也可以用 `--roi` 测带预热、能自然执行到两个标记的普通程序。

### 入口为 `0xd2a00817` 时

这条指令把 `0x400000` 写入 `x23`。程序可能用它定位数据或恢复执行现场。请保留原指令，无需修改 ELF。

| 已知执行方式 | 选项 | 第一条计入测量的指令 |
|---|---|---|
| 入口即 dump，或有启动代码随后提交 dump | `--ksim --insts N` | 实际 START 之后的第一条工作指令，默认 PC 为 START 地址加 4 |
| 确认没有 START，且从 ELF 入口就应计入工作量 | `--ksim --start-at-entry --insts N` | ELF 入口首条普通指令本身 |
| 同一批含上述两种文件 | `--ksim` 配合 [逐文件设置](../tests/ksim-start/ksim.json) | 仅给需要从入口计数的文件设置 `"start_at_entry": true` |

没有提交 START 时，默认模式会报告错误，不会自动把启动代码纳入结果。文件里未找到可执行的 dump 时，先核对是否还要恢复高地址页。确认控制流和测量定义后再选起点。

用 `./run.sh tests/ksim-start 4 8 --ksim` 复现。内置 [launcher.elf 的汇编](../tests/ksim-start/start.S) 在 `0x401270` 执行 `mov`，分支跳过 `0x401278` 的 dump，随后清零计数器并写栈。实际 START 为 `0x401288`，共 4 条启动指令。测量从 `0x40128c` 开始，程序读取栈内容并校验 `x23`，每进程提交 389 条工作指令。无标记对照从入口计数，共 392 条。

## 1. 先确认执行流

```bash
python3 -B scripts/inspect_ksim.py tests/ksim/saved.elf
python3 -B scripts/inspect_ksim.py tests/ksim-start/launcher.elf
python3 -B scripts/inspect_ksim.py "/path/to/slices" --json
python3 -B scripts/inspect_ksim.py --logs "/path/to/previous/results"
```

前两条只读 ELF。最后一条接受一次运行的结果目录、某个原始运行目录或其 `gem5.log`。加 `--json` 可提取诊断信息。已有日志也能检查，包括未跑完的任务。静态匹配只表示字节存在，不能证明 CPU 执行过相应指令。

| 看到的现象 | 如何判断和处理 |
|---|---|
| 例子里的入口为 `0x401270`，文件偏移为 `0x1270` | 文件偏移由 `p_offset + e_entry - p_vaddr` 计算。入口必须落在带执行标志的 `PT_LOAD` 文件范围内。 |
| reset 显示 `outside PT_LOAD`，但有高地址节名 | 节表给出的地址只是线索。检查采集器是否通过额外映射、引导程序或快照恢复这段内容。不要把文件偏移直接当成 PC。 |
| 看到原生 `M5OP_DUMP_STATS` | 核对真正运行的二进制和配置。仅凭反汇编名称无法判断。新模式在 O3 取指译码后替换编码，提交后记录 `VMT_ROI START`。 |
| 配置缺少 `vmtKsim` 或起点值不对 | 先执行 `unset VMT_GEM5 VMT_NATIVE_IMAGE` 再用仓库自带运行时。使用宿主原生镜像时执行 `./build.sh vmt`。新模式要求 `config.ini` 里有 `vmtKsim=true` 和 `vmtRoiStart=4282450192`。 |
| 所有进程都有 `START` 和 `ROI_BARRIER`，却缺 `END` | 已成功捕获起点。优先确认有效终点、恢复 PC 和初始状态。继续增大 tick 上限无法让不可达代码自动执行。 |
| `Page table fault`、非法指令或第一条工作指令不符 | 确认入口后是否是 ksim 的启动代码。需要原始映射、寄存器和启动协议时，单改停止条件不能恢复现场。 |

## 2. 选一个有依据的终点

**采集器给出相同的每进程指令数**时，使用 `--ksim --insts N`。**已知最后一条普通指令的地址**时使用 `--ksim --end-pc PC`，循环内还要给出命中次数，默认第 1 次。两种方式都计入最后一条工作指令。START 和真实 END 不计工作量。计数单位是每进程提交的架构指令，不是取指次数、微操作数或整批共享计数。

下面的命令只使用仓库内置的合成切片。将同一个 ELF 分别按两种终点运行，不需要修改文件。

```bash
sample="$(mktemp -d)"
cp tests/ksim/count.elf "$sample/"
./run.sh "$sample" 4 8 --ksim --insts 385
./run.sh "$sample" 4 8 --ksim --end-pc 0x401280 --end-hits 97
```

如果没有采集器记录的终点，也可用短指令预算确认某个前缀能否运行。此时只能报告前缀测量结果。确认程序是否还处在引导逻辑、是否在轮询、是否已进入目标代码后，再确定正式测量区间。工具会拒绝提前遇到的直接自跳转 `b .`，无法自动识别任意多指令空转循环。

## 3. 每个切片使用不同的窗口或恢复状态

在负载根目录放入 `ksim.json`，键为相对 ELF 路径，与 `batches.json` 中的 `elf` 一致。只用命令行统一指定终点时无需此文件。同一文件的终点不能在两处重复指定。下面的数值仅适用于 [内置合成样本](../tests/ksim/ksim.json)。

```json
{
  "slices": {
    "count.elf": {"instructions": 385},
    "pc.elf": {"end_pc": "0x401280", "end_hits": 97},
    "saved.elf": {
      "end_marker": true,
      "maps": [{"offset": "0x5000", "vaddr": "0x7f12345000", "size": 80}],
      "registers": {
        "x0": 85, "x1": 86, "x16": "0x7f12345000", "x30": "0xabc",
        "sp": "0x600", "nzcv": "0x40000000", "tpidr_el0": "0x321"
      }
    }
  }
}
```

| 字段 | 含义和约束 |
|---|---|
| `instructions` / `end_pc` / `end_marker` | 三选一。最后一种必须填 `true`，O3 必须实际提交 reset。提前 reset 或重复 START 都算错误。 |
| `end_hits` | 只用于 `end_pc`。按进程、按提交次序计数，错误路径不计入。 |
| `maps` | 从同一个 ELF 的 `offset` 复制 `size` 字节到该进程的 `vaddr`。可指定多个未压缩原始范围。不覆盖已有页或其他范围，按 4 KiB 页检查冲突。未列出的段不会自动映射。 |
| `registers` | 可选的 `x0` 至 `x30`、`sp`、`nzcv`、`tpidr_el0`。NZCV 使用第 31 至 28 位。十六进制值请写成 JSON 字符串。 |
| `start_at_entry` | 布尔值。每文件的值优先于命令行默认值。为真时首条普通指令计入预算，不允许另设 `resume_pc`。入口本身就是 dump 的文件保留真实标记语义。若从普通入口开始计数后又提交 START，本次测量会失败。 |
| `resume_pc` | 默认从实际提交的 START 后 4 字节自然继续。只有采集器明确给出恢复地址，且页和寄存器已就绪，才应填此字段。不能直接指向猜测的 reset 来制造完成。 |

[示例程序](../tests/ksim/slice.S) 的 `saved.elf` 在入口后执行 `br x16`。额外页和寄存器均由清单给出。程序跳入 `0x7f12345000`，检查寄存器，执行循环，在 `0x7f12345044` 提交真实 END。测试中移除映射会报缺页。另有回归用例用显式 `resume_pc` 恢复，略过该分支，因此工作量少一条。

**兼容范围**　这个 JSON 是本仓库定义的输入格式。尚未验证用户实际的 ksim 导出格式。压缩快照、特殊重定位、外部页文件、内核状态及完整 SIMD/FP 现场都需要按采集器协议另做处理。当前模型采用 SE、512 MiB 模拟物理内存和标量 RMS。文件和进程状态须适合这些限制。结果目录中的 `batch.json` 和 `config.json` 会保留传入的标量值，分享诊断时可只提供检查脚本的摘要。

## 4. 运行与复核

```bash
./run.sh tests/ksim 4 8 --ksim
# 将 RUN 换成运行首部打印的实际目录
RUN=results/your-run-directory
python3 -B scripts/inspect_ksim.py --logs "$RUN"
python3 -B scripts/check_run.py "$RUN"
python3 -B tests/ksim_integration.py
```

带标记进程先执行到 START。显式从入口计数的进程在首次取指前等待。全部到齐后清零一次统计。整批周期为 `(final_tick - barrier_tick) / 500`。最后一个进程达到自己的终点时停止计时，早到者会让出执行槽。等量配对只比较相同 N 的 FIFO 和 VMT，SMT2 仅作双进程参考。路径指纹用于发现提交地址或编码序列的差异，无法单独证明完整数据状态正确。可在 `batches.json` 里另设 `expected_stdout` 和 `expected_insts`。

| 输出 | 如何查看 |
|---|---|
| `report.html` | 点负载名查看各程序窗口、入口、恢复地址、终点和指纹。点总周期链接到该次仿真的原始统计。 |
| `processes.csv` 起点 | `elf_entry_pc` 和 `entry_word` 为 ELF 入口地址和编码。`start_kind=marker` 时，`roi_start_pc` 为实际 START，`pre_insts` 为其前提交的指令数。`start_kind=entry` 时，`roi_start_pc` 为入口，`roi_start_tick=0` 表示首次取指前已就绪。`resume_pc` 是第一条实际提交的工作指令地址。 |
| `processes.csv` 终点 | `roi_end_pc` 是终点。按 `stop_kind` 区分 `insts`、`pc`、`marker`。`stop_hits` 仅在 PC 模式表示命中次数，`path` 为提交序列指纹。 |
| `runs.csv` | 仅当整批都提交了真实 START 或 END 时才为对应的 `roi_start` 或 `roi_end` 填入编码。 |
| `raw/*/*/gem5.log` | `VMT_KSIM PRE` 为首条启动指令，`VMT_ROI START` 为真实标记，`VMT_KSIM ENTRY` 为显式入口就绪。共同屏障 `ROI_BARRIER` 后核对 `VMT_KSIM FIRST`、`VMT_KSIM STOP` 或 `VMT_ROI END`。 |
| `errors.csv` | 缺页、超时、未配对、指令数或路径不一致的对照不计算加速比。 |

### 合成验证结果

以下为默认 ARM O3 单核双槽的示例，均未使用真实 agent 切片。

| 合成负载 | 每进程工作量 | FIFO4 → VMT4 周期 | FIFO8 → VMT8 周期 |
|---|---|---:|---:|
| count | 固定 385 条 | 2,454 → 2,454 | 4,802 → 4,802 |
| pc | 分支第 97 次提交，共 292 条 | 1,939 → 1,939 | 3,773 → 3,773 |
| chase | 256 条依赖读取，共 771 条 | 64,702 → 39,185 | 129,406 → 60,633 |
| saved | 显式恢复后执行到 END，共 207 条 | 1,746 → 1,746 | 3,398 → 3,398 |
| mixed | 每 4 个进程合计 1,655 条 | 32,460 → 33,571 | 34,104 → 35,084 |

依赖读取有足够的长等待，VMT 分别发生 1,021 和 2,040 次主动换出。混合组分别仅换出 1 和 4 次，整体耗时增加。报告保留了这些回退。
