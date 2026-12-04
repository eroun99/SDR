/* Runs on Linux or the ARM board without IIO hardware or network access. */
#define sendmsg test_sendmsg
#include "../../../vivado_project/sdr/vitis/my_sdr/src/ps_server.c"
#undef sendmsg
#include <assert.h>

volatile sig_atomic_t ps_running = 1;
static uint8_t captured[8192];
static size_t captured_size, send_limit;
static int inject_interrupt, inject_error, inject_zero;

ssize_t test_sendmsg(int fd, const struct msghdr *message, int flags)
{
    assert(fd == 42 && flags == MSG_NOSIGNAL);
    if (inject_interrupt) {
        inject_interrupt = 0;
        errno = EINTR;
        return -1;
    }
    if (inject_error) {
        errno = EPIPE;
        return -1;
    }
    if (inject_zero)
        return 0;
    size_t total = 0;
    for (size_t i = 0; i < message->msg_iovlen && total < send_limit; i++) {
        size_t length = message->msg_iov[i].iov_len;
        if (length > send_limit - total)
            length = send_limit - total;
        assert(captured_size + length <= sizeof(captured));
        memcpy(captured + captured_size, message->msg_iov[i].iov_base, length);
        captured_size += length;
        total += length;
    }
    return (ssize_t)total;
}

static void test_partial_send(void)
{
    uint8_t payload[4137];
    for (size_t i = 0; i < sizeof(payload); i++)
        payload[i] = (uint8_t)(i * 37);
    const size_t limits[] = {1, 15, 16, 17, 31, 512, 8192};
    for (unsigned j = 0; j < sizeof(limits) / sizeof(limits[0]); j++) {
        struct session session = { .fd = 42, .tx_seq = 23 };
        struct sdr_hdr expected = {
            .magic = SDR_MAGIC, .version = SDR_VERSION, .type = SDR_DATA,
            .seq = 23, .payload_len = sizeof(payload)
        };
        captured_size = 0;
        send_limit = limits[j];
        inject_interrupt = 1;
        assert(send_message(&session, SDR_DATA, payload, sizeof(payload)) == 0);
        assert(session.tx_seq == 24);
        assert(captured_size == sizeof(expected) + sizeof(payload));
        assert(!memcmp(captured, &expected, sizeof(expected)));
        assert(!memcmp(captured + sizeof(expected), payload, sizeof(payload)));
    }
    struct session session = { .fd = 42 };
    captured_size = 0;
    send_limit = 8192;
    assert(send_message(&session, SDR_DATA, NULL, 0) == 0);
    assert(captured_size == sizeof(struct sdr_hdr));
    inject_error = 1;
    assert(send_message(&session, SDR_DATA, payload, 1) == -1);
    inject_error = 0;
    inject_zero = 1;
    assert(send_message(&session, SDR_DATA, payload, 1) == -1);
    inject_zero = 0;
    ps_running = 0;
    assert(send_message(&session, SDR_DATA, payload, 1) == -1);
    ps_running = 1;
}

static int16_t expected_sample(uint16_t raw, unsigned bits, unsigned shift)
{
    int value = (raw >> shift) & ((1u << bits) - 1);
    return (int16_t)(value >= (1 << (bits - 1)) ? value - (1 << bits) : value);
}

static void test_conversion(void)
{
    /* Exhaust all 16-bit input patterns, all supported widths/shifts, and
     * a tail beyond the eight-lane vector boundary. Include unrelated upper
     * bits so sign extension cannot rely on already-clean input storage. */
    const size_t count = 65539;
    int16_t *storage = malloc((count + 2) * sizeof(*storage));
    assert(storage);
    int16_t *samples = storage + 1;
    struct iio_rx radio = { .components = 4 };
    for (unsigned bits = 1; bits <= 16; bits++) {
        for (unsigned shift = 0; shift <= 16 - bits; shift++) {
            for (unsigned c = 0; c < radio.components; c++) {
                radio.bits[c] = bits;
                radio.shift[c] = shift;
            }
            for (size_t i = 0; i < count; i++)
                samples[i] = (int16_t)(uint16_t)i;
            storage[0] = 12345;
            storage[count + 1] = -12345;
            iio_rx_convert(&radio, samples, count);
            for (size_t i = 0; i < count; i++)
                assert(samples[i] == expected_sample((uint16_t)i, bits, shift));
            assert(storage[0] == 12345 && storage[count + 1] == -12345);
        }
    }
    const unsigned widths[] = {12, 16, 10, 8}, shifts[] = {0, 0, 6, 4};
    for (unsigned c = 0; c < 4; c++) {
        radio.bits[c] = widths[c];
        radio.shift[c] = shifts[c];
    }
    for (size_t i = 0; i < count; i++)
        samples[i] = (int16_t)(uint16_t)i;
    iio_rx_convert(&radio, samples, count);
    for (size_t i = 0; i < count; i++)
        assert(samples[i] == expected_sample((uint16_t)i, widths[i % 4], shifts[i % 4]));
    free(storage);
}

int main(void)
{
    test_partial_send();
    test_conversion();
#if defined(__ARM_NEON)
    puts("PASS: NEON conversion exhaustive formats/tails; partial sendmsg/EINTR/errors");
#else
    puts("PASS: scalar conversion exhaustive formats/tails; partial sendmsg/EINTR/errors");
#endif
    return 0;
}
