CC = gcc
CFLAGS = -std=c11 -O2 -g -Wall -Wextra

all: alloc

alloc: main.c harness.c
	$(CC) $(CFLAGS) -o alloc main.c harness.c

clean:
	rm -f alloc
