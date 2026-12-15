# 页面置换模拟器（os-page）

实现一个页面置换模拟器，支持 `FIFO`、`LRU`、`OPT`、`CLOCK`。

## 命令

```text
./pager <FIFO|LRU|OPT|CLOCK> < input.txt
```

输入：

```text
frames
n
p1 p2 ... pn
```

- `frames` 为物理帧数，必须大于 0。
- `n` 为访问次数，必须大于等于 0。
- 每个页号必须是非负整数。
- `frames > n` 合法，保留空帧。
- 非法输入应输出可读错误并以非零状态退出。

## 输出

每次访问输出一行：

```text
REF page FAULT|HIT evict=<page|-> frames=[...]
```

- `evict=-` 表示没有淘汰；`evict=<page>` 表示淘汰了该页。
- `frames` 从 0 编号，空位写 `-`，槽位之间用逗号分隔，例如 `frames=[1,2,-]`。
- 最后输出两行：

```text
FAULTS <count>
HITS <count>
```

## 规则

- `FIFO`：替换当前帧中装入最早者；同装入时刻时页号小者优先。命中不改变装入顺序。
- `LRU`：替换最近使用时刻最早者；时刻相同时页号小者优先。每次命中更新最近使用时刻。
- `OPT`：替换下一次使用最远者；之后不再使用视为无穷大；并列时页号小者优先。
- `CLOCK`：初始 `hand=0`，所有 `ref=0`。命中只置 `ref=1`，`hand` 不动。
  - 缺页且有空帧：选择编号最低的空帧，置 `ref=1`，然后 `hand=(装入帧+1) mod frames`。
  - 缺页且无空帧：从 `hand` 开始扫描，遇到 `ref=1` 时清 0 并前进，遇到 `ref=0` 时替换；
    替换后 `ref=1`，然后 `hand=(装入帧+1) mod frames`。
- 页表帧顺序固定为槽位 0..frames-1；输出严格按上述格式即可。

## 样例

```text
3
6
1 2 3 1 4 2
```

运行 `./pager FIFO < samples/fifo.in` 应得到 `samples/fifo.out`。
