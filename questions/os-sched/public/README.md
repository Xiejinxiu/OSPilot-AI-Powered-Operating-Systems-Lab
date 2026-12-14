# CPU 调度模拟器（os-sched）

实现一个整数时间的 CPU 调度模拟器 `./sched`。

## 命令

```text
./sched <FCFS|SJF|SRTF|RR|PRIO> [quantum] < input.txt
```

`RR` 必须提供正整数 `quantum`；其他策略不使用 quantum。

## 输入

```text
n
pid arrival burst priority
...
```

- `n` 为正整数，`1 <= n <= 100`；
- `pid` 由字母、数字、下划线组成，不能是 `IDLE`，不能重复；
- `arrival >= 0`，`burst > 0`，`priority` 为整数；
- 输入格式非法时，向 stderr 输出 `ERROR ...`，返回码 2。

## 调度规则

- 时间从 0 开始，按整数 tick 模拟；空闲段输出 `IDLE`。
- **FCFS**：arrival 小优先，同 arrival 按 pid 字典序；不抢占。
- **SJF**：原始 burst 小优先，再 arrival、pid；不抢占。
- **SRTF**：每个时间事件比较剩余时间；只有就绪进程剩余时间严格小于当前进程剩余时间时才抢占；剩余时间相同则当前进程继续；就绪平局按 arrival、pid。
- **PRIO**：priority 数值小优先，再 arrival、pid；不抢占。
- **RR**：就绪队列 FIFO；每个时间片结束时，先处理完成，再按 arrival、pid 将本时刻及本时间片内新到进程入队，最后将未完成当前进程重新入队；即同刻新到先于重新入队；IDLE 期间有进程到达立即选择。
- 进程运行总时长等于 burst；waiting = finish - arrival - burst；turnaround = finish - arrival；response = first_start - arrival。

## 输出

```text
PID ARRIVAL BURST PRIORITY START FINISH WAITING TURNAROUND RESPONSE
<pid> <arrival> <burst> <priority> <start> <finish> <waiting> <turnaround> <response>
...
AVG_WAITING <x.xx>
AVG_TURNAROUND <x.xx>
AVG_RESPONSE <x.xx>
GANTT <pid>:<start>-<end> ... IDLE:<start>-<end> ...
```

- 进程行按 pid 字典序排序；
- 平均值保留两位小数；
- GANTT 按时间顺序列出合并后的连续段；同标签相邻段合并；从时间 0 开始，包含所有空闲段，直到最后一个进程完成，不输出完成后的空闲；
- 不得输出额外文字。样例见 `samples/`。

## 示例

输入：

```text
3
p1 0 4 2
p2 1 3 1
p3 2 5 3
```

命令：

```bash
make
./sched FCFS < samples/fcfs.in
```

参考输出见 `samples/fcfs.out`。
