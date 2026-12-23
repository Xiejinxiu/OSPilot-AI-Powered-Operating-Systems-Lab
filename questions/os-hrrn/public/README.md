# 高响应比优先调度模拟器（os-hrrn）

实现一个 CPU 调度模拟器 `./hrrn`，只使用**高响应比优先（Highest Response Ratio Next，HRRN）**策略。

HRRN 是非抢占调度：进程一旦开始运行，就一直运行到完成。

## 构建

```bash
make
```

构建产物为 `./hrrn`。请不要修改 `Makefile`。

## 运行

```bash
./hrrn < input.txt
```

数据从标准输入读取，结果输出到标准输出。

## 输入

```text
n
pid arrival burst
pid arrival burst
...
```

- `n` 为进程数，`1 <= n <= 100`；
- `pid` 由字母（`A-Z`、`a-z`）、数字和下划线组成，长度 1–31，不能重复，且不能是 `IDLE`；
- `arrival` 为到达时间，`0 <= arrival <= 1000000`；
- `burst` 为运行时间，`1 <= burst <= 1000000`；
- 所有时间都是整数 tick。

输入格式非法时，向标准错误输出以 `ERROR` 开头的信息，并以返回码 2 退出。

## 调度规则

1. 时间从 0 开始，按整数 tick 模拟。
2. 在某个调度时刻 `t`，所有满足 `arrival <= t` 且尚未运行的进程都是就绪进程。
3. 对每个就绪进程计算响应比：

   ```text
   R = (waiting + burst) / burst
   waiting = t - arrival
   ```

4. 选择响应比**最高**的进程运行。比较响应比时必须按精确有理数比较，不能先四舍五入成小数。
5. 如果响应比相同，则选择**到达时间更早**的进程；如果到达时间仍相同，则选择 `pid` 按 ASCII 字典序更小的进程。
6. 如果当前没有任何就绪进程，CPU 空闲到下一个进程到达；空闲区间在 Gantt 图中记为 `IDLE`。
7. 被选中的进程从当前时刻一直运行到完成，期间不会被新到达的进程抢占。
8. 当前进程完成后，重新在就绪进程中选择，直到所有进程完成。

> 注意：当进程的等待时间为 0 时，响应比恒为 1。因此同时到达的进程在调度点上仍要使用“到达时间、`pid`”规则打破平局。

## 输出

每个进程输出一行，字段如下：

```text
PID ARRIVAL BURST START FINISH WAITING TURNAROUND RESPONSE
<pid> <arrival> <burst> <start> <finish> <waiting> <turnaround> <response>
...
AVG_WAITING <x.xx>
AVG_TURNAROUND <x.xx>
AVG_RESPONSE <x.xx>
GANTT <pid>:<start>-<end> ...
```

- 进程行按 `pid` 的 ASCII 字典序升序输出；
- `START`：进程第一次获得 CPU 的时刻；
- `FINISH`：进程完成的时刻；
- `WAITING = FINISH - ARRIVAL - BURST`；
- `TURNAROUND = FINISH - ARRIVAL`；
- `RESPONSE = START - ARRIVAL`；
- 三项平均值分别是所有进程 `WAITING`、`TURNAROUND`、`RESPONSE` 的算术平均值，保留两位小数；
- `GANTT` 从时间 0 开始，按时间顺序列出连续运行段，段与段之间用一个空格分隔；
- 每段格式为 `<label>:<start>-<end>`，其中 `label` 是进程 `pid` 或 `IDLE`；
- 相邻且标签相同的段需要合并；最后一个进程完成后不再输出空闲段；
- 不要输出任何额外文字或空行。

## 样例

输入文件 `samples/basic.in`：

```text
4
p1 0 3
p2 1 2
p3 2 1
p4 7 2
```

调度过程：

```text
0-3   p1 运行
3-5   p2 运行（在 t=3，p2 与 p3 响应比同为 2，p2 到达更早）
5-6   p3 运行
6-7   CPU 空闲
7-9   p4 运行
```

运行：

```bash
make
./hrrn < samples/basic.in
```

参考输出见 `samples/basic.out`。

## 提示

- 时间、等待时间、完成时间建议使用 `long long`；
- 响应比比较可以用交叉相乘：比较 `(w1+b1)/b1` 与 `(w2+b2)/b2` 时等价于比较 `(w1+b1)*b2` 与 `(w2+b2)*b1`；
- 输出前不要忘记按 `pid` 排序；
- 代码必须能在没有网络、没有额外库的标准 C11 环境中编译运行。
