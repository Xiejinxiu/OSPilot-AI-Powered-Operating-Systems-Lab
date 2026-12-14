# 注意：-O0 -g 是硬性要求
#   -O2 下 gdb 会显示 <optimized out>，学生什么都看不到，实验就废了
#   -fno-inline 防止函数被内联，否则断点打不上
CC      ?= gcc
CFLAGS  ?= -O0 -g -fno-inline -Wall -Wextra -fno-omit-frame-pointer
TARGET   = fake_kernel

all: $(TARGET)

$(TARGET): fake_kernel.c
	$(CC) $(CFLAGS) -o $@ $<

# 用参考解答自测（应该输出 3 个 defused）
test: $(TARGET)
	./$(TARGET) answers.example.txt

clean:
	rm -f $(TARGET)

.PHONY: all test clean
