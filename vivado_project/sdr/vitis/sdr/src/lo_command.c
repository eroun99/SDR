#include "lo_command.h"
#include <errno.h>
#include <string.h>

int lo_command_parse(const char *line, size_t length, uint64_t *frequency)
{
    const uint64_t maximum = UINT64_C(6000000000);
    uint64_t value = 0;
    size_t pos;
    if (!line || !frequency) return -EINVAL;
    while (length && (line[length - 1] == '\r' || line[length - 1] == ' '))
        length--;
    if (length == 6 && memcmp(line, "STATUS", 6) == 0) return CONTROL_STATUS;
    if (length == 2 && memcmp(line, "IQ", 2) == 0) return CONTROL_IQ;
    if (length <= 7 || memcmp(line, "SET_LO ", 7) != 0) return -EINVAL;
    for (pos = 7; pos < length; pos++) {
        unsigned digit;
        if (line[pos] < '0' || line[pos] > '9') return -EINVAL;
        digit = (unsigned)(line[pos] - '0');
        if (value > (maximum - digit) / 10) return -ERANGE;
        value = value * 10 + digit;
    }
    if (value < UINT64_C(70000000)) return -ERANGE;
    *frequency = value;
    return CONTROL_SET_LO;
}

int control_command_parse(const char *line, size_t length, struct control_request *request)
{
    struct control_request parsed = {0};
    uint32_t values[2] = {0, 0};
    unsigned field;
    size_t pos = 7;
    int action;
    if (!line || !request) return -EINVAL;
    if (length < 7 || (memcmp(line, "SET_RX ", 7) && memcmp(line, "SET_RF ", 7))) {
        action = lo_command_parse(line, length, &parsed.frequency);
        if (action >= 0) *request = parsed;
        return action;
    }
    while (length && (line[length - 1] == '\r' || line[length - 1] == ' ')) length--;
    for (field = 0; field < 2; field++) {
        size_t beginning = pos;
        while (pos < length && line[pos] >= '0' && line[pos] <= '9') {
            unsigned digit = (unsigned)(line[pos++] - '0');
            if (values[field] > (UINT32_MAX - digit) / 10) return -ERANGE;
            values[field] = values[field] * 10 + digit;
        }
        if (pos == beginning) return -EINVAL;
        if (field == 0 && (pos >= length || line[pos++] != ' ')) return -EINVAL;
    }
    if (pos != length) return -EINVAL;
    action = memcmp(line, "SET_RF ", 7) == 0 ? CONTROL_SET_RF : CONTROL_SET_RX;
    parsed.fs = values[0]; parsed.bw = values[1];
    if (action == CONTROL_SET_RF) parsed.channels = values[0];
    *request = parsed;
    return action;
}
