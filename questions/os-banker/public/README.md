# 银行家算法模拟器（os-banker）

实现一个银行家算法模拟器 `./banker`，支持安全性检查和资源请求判定。进程编号为 `0..n-1`，资源类型数为 `m`，所有向量长度均为 `m`。

## 输入

```text
n m
available[0] ... available[m-1]
allocation[0][0] ... allocation[0][m-1]
...
allocation[n-1][0] ... allocation[n-1][m-1]
max[0][0] ... max[0][m-1]
...
max[n-1][0] ... max[n-1][m-1]
```

- `1 <= n <= 100`，`1 <= m <= 16`；
- 所有资源数、Allocation、Max 为非负整数，且 `Max[i][j] >= Allocation[i][j]`；
- `Need[i][j] = Max[i][j] - Allocation[i][j]` 必须由程序独立计算，不能信任外部输入。

## 安全性模式

```text
./banker < state.txt
```

- 输出第一行 `SAFE` 或 `UNSAFE`；
- 若 `SAFE`，输出第二行一个安全序列：`n` 个进程号，每个恰好一次，空格分隔；
- 若 `UNSAFE`，不需要序列；
- 安全序列允许多解，任何满足银行家安全性定义的有效序列都应被接受；
- 可在必需输出之后追加调试行，但不参与评分。

## 请求模式

```text
./banker request <pid> <r0> <r1> ... <r(m-1)> < state.txt
```

- 第一行输出 `GRANTED` 或 `DENIED <REASON>`；
- 判定顺序固定：
  1. `pid` 不是 `0..n-1` 的整数：`INVALID_PID`；
  2. 请求向量维数不是 `m`，或含负数/非整数：`INVALID_VECTOR`；
  3. 某分量 `Request > Need`：`NEED_EXCEEDED`；
  4. 某分量 `Request > Available`：`AVAILABLE_EXCEEDED`；
  5. 试分配后不存在安全序列：`UNSAFE`；
  6. 其他情况：`GRANTED`。
- `GRANTED` 时必须只输出 `GRANTED`，`DENIED` 时必须输出 `DENIED` 和原因码；
- 被拒绝后内部状态必须保持不变（在单次进程运行中尤其不能被后续输出误导）；
- 可在必需输出之后追加调试行，但不参与评分。

## 示例

`public/samples/safe.in` 是一个安全状态。参考输出：

```text
SAFE
1 3 0 2 4
```

样例只是输出协议示例；安全序列可能有多种，隐藏判分器会独立求解并验证任意合法序列。
