/*
 * os-alloc starter file.
 * Implement the allocator API described in README.md.
 */
#include "alloc.h"

void heap_init(void *base, size_t size) {
    (void)base;
    (void)size;
}

void *my_malloc(size_t size) {
    (void)size;
    return NULL;
}

void my_free(void *ptr) {
    (void)ptr;
}

void *my_realloc(void *ptr, size_t size) {
    (void)ptr;
    (void)size;
    return NULL;
}
