CC = gcc
CFLAGS = -std=c11 -O2 -g -Wall -Wextra -pthread -D_POSIX_C_SOURCE=200809L

all: pc

pc: main.c harness.c
	$(CC) $(CFLAGS) -o pc main.c harness.c

clean:
	rm -f pc
