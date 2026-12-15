#include "alloc.h"

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HEAP_SIZE (64u * 1024u)
#define MAX_HANDLES 1024
#define MAX_FILL 8192
#define NAME_SIZE 64

typedef struct {
    char name[NAME_SIZE];
    void *ptr;
    size_t size;
    unsigned char pattern;
    int live;
} handle_t;

static _Alignas(16) unsigned char heap[HEAP_SIZE];
static handle_t handles[MAX_HANDLES];
static int handle_count;
static int failed;
static unsigned int pattern_counter;

static void fail(const char *message) {
    if (!failed) {
        fprintf(stderr, "alloc harness: %s\n", message);
    }
    failed = 1;
}

static uintptr_t heap_start(void) {
    return (uintptr_t)heap;
}

static uintptr_t heap_end(void) {
    return (uintptr_t)heap + HEAP_SIZE;
}

static void fill_pattern(void *ptr, size_t size, unsigned char pattern) {
    memset(ptr, pattern, size);
}

static void verify_patterns(void) {
    for (int i = 0; i < handle_count && !failed; i++) {
        if (!handles[i].live) {
            continue;
        }
        const unsigned char *bytes = handles[i].ptr;
        for (size_t j = 0; j < handles[i].size; j++) {
            if (bytes[j] != handles[i].pattern) {
                fail("allocation pattern corrupted");
                return;
            }
        }
    }
}

static int overlaps(const void *ptr, size_t size, int ignore) {
    uintptr_t start = (uintptr_t)ptr;
    uintptr_t end = start + size;
    for (int i = 0; i < handle_count; i++) {
        if (i == ignore || !handles[i].live) {
            continue;
        }
        uintptr_t other_start = (uintptr_t)handles[i].ptr;
        uintptr_t other_end = other_start + handles[i].size;
        if (start < other_end && other_start < end) {
            return 1;
        }
    }
    return 0;
}

static void check_region(const void *ptr, size_t size, int ignore) {
    if (!ptr) {
        fail("unexpected NULL pointer");
        return;
    }
    uintptr_t start = (uintptr_t)ptr;
    uintptr_t end_limit = heap_end();
    if (start % 16 != 0) {
        fail("allocation is not 16-byte aligned");
        return;
    }
    if (start < heap_start() || start > end_limit || size > end_limit - start) {
        fail("allocation outside heap");
        return;
    }
    if (overlaps(ptr, size, ignore)) {
        fail("overlapping allocations");
    }
}

static int find_handle(const char *name) {
    for (int i = 0; i < handle_count; i++) {
        if (handles[i].name[0] && strcmp(handles[i].name, name) == 0) {
            return i;
        }
    }
    return -1;
}

static int new_handle(const char *name, void *ptr, size_t size) {
    int index = find_handle(name);
    if (index >= 0) {
        if (handles[index].live) {
            fail("duplicate live handle");
            return -1;
        }
    } else {
        if (handle_count >= MAX_HANDLES) {
            fail("too many handles");
            return -1;
        }
        index = handle_count++;
        snprintf(handles[index].name, sizeof(handles[index].name), "%s", name);
    }
    handles[index].ptr = ptr;
    handles[index].size = size;
    handles[index].pattern = (unsigned char)(0xA0u + (pattern_counter++ % 0x40u));
    handles[index].live = 1;
    fill_pattern(ptr, size, handles[index].pattern);
    return index;
}

static void free_handle(const char *name) {
    int index = find_handle(name);
    if (index < 0 || !handles[index].live) {
        fail("free of unknown or already-freed handle");
        return;
    }
    verify_patterns();
    my_free(handles[index].ptr);
    handles[index].live = 0;
}

static void parse_allocate(char *name, unsigned long long value) {
    if (strlen(name) >= NAME_SIZE) {
        fail("handle name too long");
        return;
    }
    if (value > (unsigned long long)SIZE_MAX) {
        fail("size overflow");
        return;
    }
    size_t size = (size_t)value;
    if (size == 0 || size > HEAP_SIZE) {
        void *ptr = my_malloc(size);
        if (ptr) {
            fail("malloc should fail for zero or oversized request");
        }
        return;
    }
    void *ptr = my_malloc(size);
    if (!ptr) {
        fail("unexpected malloc failure");
        return;
    }
    check_region(ptr, size, -1);
    if (failed) {
        return;
    }
    new_handle(name, ptr, size);
}

static void parse_free(char *name) {
    if (strcmp(name, "-") == 0) {
        my_free(NULL);
        return;
    }
    free_handle(name);
}

static void parse_realloc(char *name, unsigned long long value) {
    int index = find_handle(name);
    if (index < 0 || !handles[index].live) {
        fail("realloc of unknown or freed handle");
        return;
    }
    if (value > (unsigned long long)SIZE_MAX) {
        fail("size overflow");
        return;
    }
    size_t size = (size_t)value;
    verify_patterns();
    if (size == 0) {
        void *ptr = my_realloc(handles[index].ptr, 0);
        if (ptr) {
            fail("realloc(ptr, 0) must return NULL");
        }
        handles[index].live = 0;
        return;
    }
    if (size > HEAP_SIZE) {
        void *ptr = my_realloc(handles[index].ptr, size);
        if (ptr) {
            fail("oversized realloc must fail");
        }
        verify_patterns();
        return;
    }
    size_t old_size = handles[index].size;
    unsigned char old_pattern = handles[index].pattern;
    void *ptr = my_realloc(handles[index].ptr, size);
    if (!ptr) {
        fail("unexpected realloc failure");
        return;
    }
    check_region(ptr, size, index);
    if (failed) {
        return;
    }
    size_t preserved = old_size < size ? old_size : size;
    const unsigned char *bytes = ptr;
    for (size_t i = 0; i < preserved; i++) {
        if (bytes[i] != old_pattern) {
            fail("realloc did not preserve content");
            return;
        }
    }
    unsigned char pattern = (unsigned char)(0xA0u + (pattern_counter++ % 0x40u));
    fill_pattern(ptr, size, pattern);
    handles[index].ptr = ptr;
    handles[index].size = size;
    handles[index].pattern = pattern;
}

static void parse_line(char *line) {
    if (line[0] == '#' || line[0] == '\0') {
        return;
    }
    char *op = strtok(line, " \t");
    if (!op) {
        return;
    }
    char *name = strtok(NULL, " \t");
    if (!name) {
        fail("invalid trace line");
        return;
    }
    if (strlen(name) >= NAME_SIZE) {
        fail("handle name too long");
        return;
    }
    char *size_text = strtok(NULL, " \t");
    if (strcmp(op, "a") == 0 || strcmp(op, "r") == 0) {
        if (!size_text) {
            fail("missing trace size");
            return;
        }
        errno = 0;
        char *end = NULL;
        unsigned long long value = strtoull(size_text, &end, 10);
        if (!end || *end != '\0' || errno == ERANGE) {
            fail("invalid trace size");
            return;
        }
        if (strcmp(op, "a") == 0) {
            parse_allocate(name, value);
        } else {
            parse_realloc(name, value);
        }
    } else if (strcmp(op, "f") == 0) {
        parse_free(name);
    } else {
        fail("unknown trace operation");
    }
}

static void self_tests(void) {
    my_free(NULL);
    void *zero = my_malloc(0);
    if (zero) {
        fail("malloc(0) must return NULL");
        return;
    }
    void *from_null = my_realloc(NULL, 32);
    if (!from_null) {
        fail("realloc(NULL, 32) failed");
        return;
    }
    check_region(from_null, 32, -1);
    if (failed) {
        return;
    }
    my_free(from_null);
    void *oversized = my_malloc(HEAP_SIZE + 1u);
    if (oversized) {
        fail("oversized malloc must fail");
        return;
    }

    heap_init(heap, HEAP_SIZE);
    void *a = my_malloc(64);
    if (!a) {
        fail("realloc preservation setup failed");
        return;
    }
    check_region(a, 64, -1);
    if (failed) {
        return;
    }
    fill_pattern(a, 64, 0x5Au);
    void *failed_resize = my_realloc(a, HEAP_SIZE + 1u);
    if (failed_resize) {
        fail("oversized realloc must fail");
        return;
    }
    void *b = my_malloc(16);
    if (!b) {
        fail("allocation after failed realloc failed");
        return;
    }
    check_region(b, 16, -1);
    if (failed) {
        return;
    }
    fill_pattern(b, 16, 0xCCu);
    const unsigned char *a_bytes = a;
    for (size_t i = 0; i < 64; i++) {
        if (a_bytes[i] != 0x5Au) {
            fail("failed realloc corrupted original block");
            return;
        }
    }
    my_free(b);
    my_free(a);

    heap_init(heap, HEAP_SIZE);
    void *fill[MAX_FILL];
    int fill_count = 0;
    while (fill_count < MAX_FILL) {
        void *ptr = my_malloc(64);
        if (!ptr) {
            break;
        }
        check_region(ptr, 64, -1);
        if (failed) {
            return;
        }
        fill_pattern(ptr, 64, 0xA5u);
        fill[fill_count++] = ptr;
    }
    if (fill_count < 2 || fill_count == MAX_FILL) {
        fail("coalescing setup failed");
        return;
    }
    for (int i = 0; i < fill_count; i++) {
        const unsigned char *bytes = fill[i];
        for (size_t j = 0; j < 64; j++) {
            if (bytes[j] != 0xA5u) {
                fail("fill pattern corrupted");
                return;
            }
        }
    }
    void *left = fill[fill_count - 2];
    void *right = fill[fill_count - 1];
    my_free(left);
    my_free(right);
    void *merged = my_malloc(128);
    if (!merged) {
        fail("adjacent free blocks were not coalesced");
        return;
    }
    check_region(merged, 128, -1);
    if (failed) {
        return;
    }
    fill_pattern(merged, 128, 0x3Cu);
    my_free(merged);
    for (int i = 0; i < fill_count - 2; i++) {
        my_free(fill[i]);
    }

    heap_init(heap, HEAP_SIZE);
    void *a1 = my_malloc(64);
    void *b1 = my_malloc(128);
    void *c1 = my_malloc(64);
    void *d1 = my_malloc(64);
    void *e1 = my_malloc(64);
    if (!a1 || !b1 || !c1 || !d1 || !e1) {
        fail("first-fit setup failed");
        return;
    }
    check_region(a1, 64, -1);
    check_region(b1, 128, -1);
    check_region(c1, 64, -1);
    check_region(d1, 64, -1);
    check_region(e1, 64, -1);
    if (failed) {
        return;
    }
    if ((uintptr_t)b1 >= (uintptr_t)d1) {
        fail("heap allocation order is not low-to-high");
        return;
    }
    my_free(b1);
    my_free(d1);
    void *f1 = my_malloc(64);
    if (!f1) {
        fail("first-fit allocation failed");
        return;
    }
    check_region(f1, 64, -1);
    if (failed) {
        return;
    }
    if (f1 != b1) {
        fail("first-fit did not choose the lowest-address free block");
        return;
    }
    my_free(f1);
    my_free(e1);
    my_free(c1);
    my_free(a1);
}

int main(void) {
    heap_init(heap, HEAP_SIZE);
    char line[256];
    while (fgets(line, sizeof(line), stdin)) {
        line[strcspn(line, "\r\n")] = '\0';
        parse_line(line);
        if (failed) {
            break;
        }
    }
    if (!failed) {
        verify_patterns();
    }
    if (!failed) {
        self_tests();
    }
    if (failed) {
        printf("FAIL\n");
    } else {
        printf("PASS\n");
    }
    fflush(stdout);
    return failed ? 1 : 0;
}
