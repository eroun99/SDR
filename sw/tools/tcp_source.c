/* One-shot memory-to-TCP source. No IIO, RF, conversion, or pacing. */
#define _POSIX_C_SOURCE 200809L
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/tcp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static double seconds(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec + now.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
    unsigned long port = 5001;
    if (argc != 1) {
        if (argc != 3 || strcmp(argv[1], "-p"))
            goto usage;
        char *end;
        errno = 0;
        port = strtoul(argv[2], &end, 10);
        if (errno || !argv[2][0] || *end || port > 65535)
            goto usage;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    size_t block_size = 512 * 1024;
    unsigned char *block = malloc(block_size);
    if (!block)
        return 1;
    for (size_t i = 0; i < block_size; i++)
        block[i] = (unsigned char)(i * 37 + 11);
    int server = socket(AF_INET, SOCK_STREAM, 0);
    if (server < 0) {
        perror("socket");
        free(block);
        return 1;
    }
    int enabled = 1;
    struct sockaddr_in address = {
        .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_ANY),
        .sin_port = htons((uint16_t)port)
    };
    socklen_t address_size = sizeof(address);
    if (setsockopt(server, SOL_SOCKET, SO_REUSEADDR, &enabled, sizeof(enabled)) ||
        bind(server, (struct sockaddr *)&address, sizeof(address)) ||
        listen(server, 1) || getsockname(server, (struct sockaddr *)&address, &address_size)) {
        perror("listen setup");
        close(server);
        free(block);
        return 1;
    }
    printf("TCP source listening on port %u\n", ntohs(address.sin_port));
    int client = accept(server, NULL, NULL);
    close(server);
    if (client < 0 || setsockopt(client, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled))) {
        perror("accept setup");
        if (client >= 0)
            close(client);
        free(block);
        return 1;
    }
    puts("MEMORY-TO-TCP ONLY: precomputed bytes; no ADC/IIO or rate limit");
    unsigned long long total = 0;
    size_t offset = 0;
    int result = 0;
    double start = seconds();
    for (;;) {
        ssize_t count = send(client, block + offset, block_size - offset, MSG_NOSIGNAL);
        if (count < 0 && errno == EINTR)
            continue;
        if (count <= 0) {
            if (count < 0 && errno != EPIPE && errno != ECONNRESET) {
                perror("send");
                result = 1;
            }
            break;
        }
        total += (size_t)count;
        offset += (size_t)count;
        if (offset == block_size)
            offset = 0;
    }
    printf("TCP source finished: accepted_by_send=%llu elapsed_s=%.3f\n", total, seconds() - start);
    close(client);
    free(block);
    return result;
usage:
    fprintf(stderr, "Usage: %s [-p port] (default 5001; 0 selects a free port)\n", argv[0]);
    return 1;
}
