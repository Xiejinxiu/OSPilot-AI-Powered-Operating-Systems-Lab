/*
 * fake_kernel.c — 最小"假内核"实验（3 个 phase）
 *
 * 教学意图
 *   学生拿到的是一个**普通 Linux 可执行文件**，里面有几处"秘密"
 *   （期望字符串、期望数组、期望返回值）。程序**不会**告诉你答案，
 *   只会说 "defused" 或 "BOOM"。想看答案，只能用 gdb 进去读。
 *
 *   这就是 Bomb Lab 的本质：真二进制 + 真寄存器 + 真内存，
 *   没有任何模拟，也没有任何内核。
 *
 * 编译（必须 -O0 -g，否则 gdb 看不到变量）
 *   gcc -O0 -g -fno-inline -Wall -Wextra -o fake_kernel fake_kernel.c
 *
 * 运行
 *   ./fake_kernel answers.txt
 *
 * 答案文件格式（每行一个 phase）
 *   1:oslab_kernel
 *   2:4,50,3,67,8,69
 *   3:0xC0FFEE
 *
 * 学生怎么破
 *   gdb ./fake_kernel
 *   (gdb) break phase_1        # 或 build_secret / phase_2 / phase_3
 *   (gdb) run answers.txt
 *   (gdb) p g_secret           # 或 p g_expect / p g_target3
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOINLINE __attribute__((noinline))

/* ---------------- 秘密 1：phase 1 的目标字符串 ---------------- */
static const int SECRET_CODES[] = {
    111, 115, 108, 97, 98, 95, 107, 101, 114, 110, 101, 108, 0
}; /* "oslab_kernel" */
static char g_secret[32];

/* ---------------- 秘密 2：phase 2 的 6 个数 ---------------- */
static const int BASE[6] = { 2, 7, 1, 8, 2, 8 };
static int g_expect[6];

/* ---------------- 秘密 3：phase 3 的返回值 ---------------- */
static unsigned int g_target3;

/* ---------------- 初始化秘密 ---------------- */

NOINLINE void build_secret(void)
{
    int i;
    for (i = 0; SECRET_CODES[i] != 0; i++) {
        g_secret[i] = (char)SECRET_CODES[i];
    }
    g_secret[i] = '\0';
}

NOINLINE void build_expect(void)
{
    int i;
    for (i = 0; i < 6; i++) {
        g_expect[i] = BASE[i] * BASE[i] + i;
    }
}

NOINLINE void build_target3(void)
{
    g_target3 = 0xC0FFEEu;
}

/* ---------------- 三个 phase 的判定 ---------------- */

NOINLINE int phase_1(const char *s)
{
    return strcmp(s, g_secret) == 0;
}

NOINLINE int phase_2(const int *v)
{
    int i;
    for (i = 0; i < 6; i++) {
        if (v[i] != g_expect[i]) {
            return 0;
        }
    }
    return 1;
}

NOINLINE int phase_3(unsigned int v)
{
    return v == g_target3;
}

/* ---------------- 主流程 ---------------- */

static void trim(char *s)
{
    size_t n = strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r' || s[n - 1] == ' ')) {
        s[--n] = '\0';
    }
}

int main(int argc, char **argv)
{
    FILE *f;
    char line[512];
    int passed = 0;
    const int total = 3;

    if (argc < 2) {
        fprintf(stderr, "usage: %s <answers.txt>\n", argv[0]);
        return 2;
    }

    f = fopen(argv[1], "r");
    if (f == NULL) {
        perror("fopen");
        return 2;
    }

    build_secret();
    build_expect();
    build_target3();

    while (fgets(line, sizeof(line), f) != NULL) {
        char *colon;
        int ph;
        int ok = 0;

        trim(line);
        if (line[0] == '\0' || line[0] == '#') {
            continue;
        }

        colon = strchr(line, ':');
        if (colon == NULL) {
            continue;
        }
        *colon = '\0';
        ph = atoi(line);

        if (ph == 1) {
            ok = phase_1(colon + 1);
        } else if (ph == 2) {
            int v[6];
            int n = sscanf(colon + 1, "%d,%d,%d,%d,%d,%d",
                           &v[0], &v[1], &v[2], &v[3], &v[4], &v[5]);
            ok = (n == 6) && phase_2(v);
        } else if (ph == 3) {
            char *end = NULL;
            unsigned long val = strtoul(colon + 1, &end, 0);
            ok = (end != colon + 1) && phase_3((unsigned int)val);
        }

        if (ok) {
            printf("Phase %d defused\n", ph);
            passed++;
        } else {
            printf("Phase %d BOOM\n", ph);
        }
        fflush(stdout);
    }

    fclose(f);
    printf("Score: %d/%d\n", passed, total);
    return (passed == total) ? 0 : 1;
}
