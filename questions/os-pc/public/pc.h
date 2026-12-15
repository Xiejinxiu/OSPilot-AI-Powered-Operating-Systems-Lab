#ifndef OSPILOT_PC_H
#define OSPILOT_PC_H

typedef struct {
    int producer_id;
    int sequence;
    unsigned long checksum;
} pc_item;

/* Implemented by the harness. */
int pc_buffer_capacity(void);
void pc_storage_write(int index, const pc_item *item);
void pc_storage_read(int index, pc_item *item);

/* Implemented by the student. Both return 0 on success, non-zero on error. */
int pc_put(const pc_item *item);
int pc_get(pc_item *item);

#endif
