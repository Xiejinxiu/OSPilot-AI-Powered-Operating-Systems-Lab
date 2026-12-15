# 生产者-消费者（os-pc）

在 `pc.h` 定义的接口下实现有界缓冲的同步。

## 命令

```text
./pc <buf_size> <producers> <consumers> <items_per_producer>
```

harness 会创建生产者和消费者线程，并传入下面的接口。学生代码不应定义 `main`，
也不应定义 `pc_storage_write`/`pc_storage_read`/`pc_buffer_capacity`。

## 接口

- 学生实现：
  - `int pc_put(const pc_item *item);`
  - `int pc_get(pc_item *item);`
  - 成功返回 0，失败返回非 0。
- harness 提供：
  - `int pc_buffer_capacity(void);`
  - `void pc_storage_write(int index, const pc_item *item);`
  - `void pc_storage_read(int index, pc_item *item);`
- `pc_storage_*` 只做固定数组存取和占用检查，不提供互斥/条件同步；同步必须由学生实现。

## 语义

- 缓冲区容量为 `pc_buffer_capacity()`，环形索引由学生维护。
- 满时 `pc_put` 必须阻塞，空时 `pc_get` 必须阻塞；不得忙等。
- 每个 `(producer_id, sequence)` 生成一项，`producer_id` 从 1 开始，`sequence` 从 1 开始。
- `pc_put` 必须把传入的 `pc_item` 完整保存；`pc_get` 必须取回同一项。
- 结束时所有线程正常退出；学生不得向 stdout 输出额外内容；诊断信息可写 stderr。

## 样例

```text
./pc 4 1 1 20
```

启动 1 个生产者、1 个消费者、20 项、缓冲容量 4；成功时输出 `PASS`。
`harness.c` 是本地测试用 harness；判分时会使用判分侧提供的 harness。
