#ifndef OSPILOT_ALLOC_H
#define OSPILOT_ALLOC_H

#include <stddef.h>

void heap_init(void *base, size_t size);
void *my_malloc(size_t size);
void my_free(void *ptr);
void *my_realloc(void *ptr, size_t size);

#endif
