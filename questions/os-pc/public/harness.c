#define _POSIX_C_SOURCE 200809L
#include "pc.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAX_BUFFER 4096
#define MAX_WORKERS 64
#define MAX_ITEMS 200000
#define WATCHDOG_SECONDS 8

static int g_capacity;
static int g_producers;
static int g_consumers;
static int g_items;
static pc_item g_storage[MAX_BUFFER];
static unsigned char g_occupied[MAX_BUFFER];
static pthread_mutex_t g_store_lock = PTHREAD_MUTEX_INITIALIZER;
static int g_store_error;
static int g_occupancy;
static int g_max_occupancy;
static long long g_writes;
static long long g_reads;

static pthread_mutex_t g_result_lock = PTHREAD_MUTEX_INITIALIZER;
static int g_error;
static long long g_produced;
static long long g_consumed;
static unsigned char *g_seen;

static pthread_mutex_t g_control_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_control_cond = PTHREAD_COND_INITIALIZER;
static int g_cancel_requested;
static int g_finished;
static int g_timeout;
static pthread_t g_workers[MAX_WORKERS * 2];
static int g_worker_count;

typedef struct {
    int id;
} worker_arg;

static void set_error(const char *message);

int pc_buffer_capacity(void) {
    return g_capacity;
}

static void store_error(void) {
    pthread_mutex_lock(&g_store_lock);
    g_store_error = 1;
    pthread_mutex_unlock(&g_store_lock);
    set_error("invalid storage operation");
}

void pc_storage_write(int index, const pc_item *item) {
    if (!item || index < 0 || index >= g_capacity) {
        store_error();
        return;
    }
    int conflict = 0;
    pthread_mutex_lock(&g_store_lock);
    if (g_occupied[index]) {
        g_store_error = 1;
        conflict = 1;
    } else {
        g_storage[index] = *item;
        g_occupied[index] = 1;
        g_occupancy++;
        if (g_occupancy > g_max_occupancy) {
            g_max_occupancy = g_occupancy;
        }
        g_writes++;
    }
    pthread_mutex_unlock(&g_store_lock);
    if (conflict) {
        set_error("storage slot overwrite");
    }
}

void pc_storage_read(int index, pc_item *item) {
    if (!item || index < 0 || index >= g_capacity) {
        store_error();
        return;
    }
    int conflict = 0;
    pthread_mutex_lock(&g_store_lock);
    if (!g_occupied[index]) {
        g_store_error = 1;
        conflict = 1;
    } else {
        *item = g_storage[index];
        g_occupied[index] = 0;
        g_occupancy--;
        g_reads++;
    }
    pthread_mutex_unlock(&g_store_lock);
    if (conflict) {
        set_error("storage slot underflow");
    }
}

static void set_error(const char *message) {
    pthread_mutex_lock(&g_result_lock);
    if (!g_error) {
        g_error = 1;
        fprintf(stderr, "pc harness: %s\n", message);
    }
    pthread_mutex_unlock(&g_result_lock);
    pthread_mutex_lock(&g_control_lock);
    g_cancel_requested = 1;
    pthread_cond_broadcast(&g_control_cond);
    pthread_mutex_unlock(&g_control_lock);
}

static unsigned long item_checksum(int producer_id, int sequence) {
    return (unsigned long)producer_id * 1000003UL + (unsigned long)sequence * 7919UL;
}

static void *producer_thread(void *argument) {
    int producer_id = ((worker_arg *)argument)->id;
    for (int sequence = 1; sequence <= g_items; sequence++) {
        pc_item item;
        item.producer_id = producer_id;
        item.sequence = sequence;
        item.checksum = item_checksum(producer_id, sequence);
        if (pc_put(&item) != 0) {
            set_error("pc_put returned non-zero");
            return NULL;
        }
        pthread_mutex_lock(&g_result_lock);
        g_produced++;
        pthread_mutex_unlock(&g_result_lock);
    }
    return NULL;
}

static long long consumer_quota(int consumer_id) {
    long long total = (long long)g_producers * g_items;
    long long base = total / g_consumers;
    long long remainder = total % g_consumers;
    return base + (consumer_id < remainder ? 1 : 0);
}

static void *consumer_thread(void *argument) {
    int consumer_id = ((worker_arg *)argument)->id;
    long long quota = consumer_quota(consumer_id);
    for (long long i = 0; i < quota; i++) {
        pc_item item;
        if (pc_get(&item) != 0) {
            set_error("pc_get returned non-zero");
            return NULL;
        }
        if (item.producer_id < 1 || item.producer_id > g_producers ||
            item.sequence < 1 || item.sequence > g_items ||
            item.checksum != item_checksum(item.producer_id, item.sequence)) {
            set_error("invalid item received");
            return NULL;
        }
        size_t index = (size_t)(item.producer_id - 1) * (size_t)g_items + (size_t)(item.sequence - 1);
        pthread_mutex_lock(&g_result_lock);
        if (g_seen[index]) {
            pthread_mutex_unlock(&g_result_lock);
            set_error("duplicate item received");
            return NULL;
        }
        g_seen[index] = 1;
        g_consumed++;
        pthread_mutex_unlock(&g_result_lock);
    }
    return NULL;
}

static void *watchdog_thread(void *argument) {
    (void)argument;
    struct timespec deadline;
    clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += WATCHDOG_SECONDS;
    pthread_mutex_lock(&g_control_lock);
    while (!g_cancel_requested && !g_finished) {
        int result = pthread_cond_timedwait(&g_control_cond, &g_control_lock, &deadline);
        if (result == ETIMEDOUT) {
            g_timeout = 1;
            g_cancel_requested = 1;
            break;
        }
    }
    int should_cancel = g_cancel_requested && !g_finished;
    pthread_mutex_unlock(&g_control_lock);
    if (should_cancel) {
        for (int i = 0; i < g_worker_count; i++) {
            pthread_cancel(g_workers[i]);
        }
    }
    return NULL;
}

static int parse_int(const char *text, int minimum, int maximum, int *value) {
    char *end = NULL;
    long parsed = strtol(text, &end, 10);
    if (!end || *end != '\0' || parsed < minimum || parsed > maximum) {
        return 0;
    }
    *value = (int)parsed;
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 5) {
        fprintf(stderr, "usage: pc <buf_size> <producers> <consumers> <items_per_producer>\n");
        return 2;
    }
    if (!parse_int(argv[1], 1, MAX_BUFFER, &g_capacity) ||
        !parse_int(argv[2], 1, MAX_WORKERS, &g_producers) ||
        !parse_int(argv[3], 1, MAX_WORKERS, &g_consumers) ||
        !parse_int(argv[4], 0, MAX_ITEMS, &g_items)) {
        fprintf(stderr, "ERROR invalid_argument\n");
        return 2;
    }
    long long total = (long long)g_producers * g_items;
    g_seen = calloc((size_t)(total > 0 ? total : 1), 1);
    if (!g_seen) {
        fprintf(stderr, "pc harness: out_of_memory\n");
        return 2;
    }
    pthread_t producers[MAX_WORKERS];
    pthread_t consumers[MAX_WORKERS];
    worker_arg producer_args[MAX_WORKERS];
    worker_arg consumer_args[MAX_WORKERS];
    int created_producers = 0;
    int created_consumers = 0;
    for (int i = 0; i < g_producers; i++) {
        producer_args[i].id = i + 1;
        if (pthread_create(&producers[i], NULL, producer_thread, &producer_args[i]) != 0) {
            set_error("producer thread creation failed");
            break;
        }
        g_workers[g_worker_count++] = producers[i];
        created_producers++;
    }
    for (int i = 0; i < g_consumers; i++) {
        consumer_args[i].id = i;
        if (pthread_create(&consumers[i], NULL, consumer_thread, &consumer_args[i]) != 0) {
            set_error("consumer thread creation failed");
            break;
        }
        g_workers[g_worker_count++] = consumers[i];
        created_consumers++;
    }
    pthread_t watchdog;
    int watchdog_created = 0;
    if (pthread_create(&watchdog, NULL, watchdog_thread, NULL) == 0) {
        watchdog_created = 1;
    } else {
        set_error("watchdog thread creation failed");
        for (int i = 0; i < g_worker_count; i++) {
            pthread_cancel(g_workers[i]);
        }
    }
    for (int i = 0; i < created_producers; i++) {
        pthread_join(producers[i], NULL);
    }
    for (int i = 0; i < created_consumers; i++) {
        pthread_join(consumers[i], NULL);
    }
    if (watchdog_created) {
        pthread_mutex_lock(&g_control_lock);
        g_finished = 1;
        pthread_cond_broadcast(&g_control_cond);
        pthread_mutex_unlock(&g_control_lock);
        pthread_join(watchdog, NULL);
    }

    int failed = g_error || g_store_error || g_timeout;
    if (g_produced != total || g_consumed != total) {
        failed = 1;
    }
    if (g_writes != total || g_reads != total || g_occupancy != 0 || g_max_occupancy > g_capacity) {
        failed = 1;
    }
    for (long long i = 0; i < total; i++) {
        if (!g_seen[i]) {
            failed = 1;
            break;
        }
    }
    if (failed) {
        printf("FAIL\n");
    } else {
        printf("PASS\n");
    }
    fflush(stdout);
    free(g_seen);
    return failed ? 1 : 0;
}
