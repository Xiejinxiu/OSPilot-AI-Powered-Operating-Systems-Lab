# 简化动态分配器（os-alloc）

实现 `alloc.h` 中的四个函数。分配器使用 **first-fit**，不调用系统
`malloc/calloc/realloc/free` 代理正式分配。

## 命令

```text
./alloc < trace.txt
```

harness 用一块 64 KiB 的静态堆调用 `heap_init(base, size)`，然后执行 stdin
中的 trace。学生不解析 trace；harness 维护 handle 到实际指针的映射。

## API

```c
void  heap_init(void *base, size_t size);
void *my_malloc(size_t size);
void  my_free(void *ptr);
void *my_realloc(void *ptr, size_t size);
```

- `heap_init` 初始化/重置堆；可以重复调用。
- 返回地址 16 字节对齐，分配区只位于 `[base, base+size)` 内。
- 不相邻的分配不得重叠；相邻空闲块必须合并。
- 失败返回 `NULL`；`my_free(NULL)` 无操作。
- `my_malloc(0)` 返回 `NULL`。
- `my_realloc(NULL, size)` 等价于 `my_malloc(size)`。
- `my_realloc(ptr, 0)` 释放 `ptr` 并返回 `NULL`。
- `my_realloc` 保留 `min(old_size, new_size)` 字节；扩大失败时原块保持有效。
- 第一次分配从堆起始地址向上扫描，使用地址最低的可用空闲块（first-fit）；空闲块足够大时可以切分。

## trace 格式

```text
a h1 64
a h2 128
f h1
r h2 256
f h2
```

- `a handle size`：分配。
- `f handle`：释放；`f -` 表示 `my_free(NULL)`。
- `r handle size`：重分配。
- `handle` 是 harness 侧的逻辑名；不得重复分配仍在使用的同名 handle。
- 请求大小超过堆大小时应返回 `NULL`；`f` 不存在的句柄视为失败。

## harness 检查

harness 会在每一步检查 16 字节对齐、堆边界、分配区不重叠、pattern 完整性；
并检查相邻空闲块合并、OOM、`realloc` 扩大/缩小/失败保留旧块。
trace 结束后还会运行一组固定自检。

## 样例

```text
./alloc < samples/basic.in
```

成功时输出 `PASS`。`harness.c` 是本地测试用 harness；判分时会使用判分侧
提供的 harness。
