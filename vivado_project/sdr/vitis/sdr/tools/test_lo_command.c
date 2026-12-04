#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "lo_command.h"

int main(void)
{
    const struct {
        const char *line;
        int expected;
        uint64_t value;
    } cases[] = {
        {"STATUS", 0, 0},
        {"STATUS\r", 0, 0},
        {"IQ", 2, 0},
        {"IQ\r", 2, 0},
        {"IQ trailing", -EINVAL, 0},
        {"SET_LO 70000000", 1, UINT64_C(70000000)},
        {"SET_LO 2400000000", 1, UINT64_C(2400000000)},
        {"SET_LO 6000000000\r", 1, UINT64_C(6000000000)},
        {"SET_LO 1000000000  ", 1, UINT64_C(1000000000)},
        {"SET_LO 69999999", -ERANGE, 0},
        {"SET_LO 6000000001", -ERANGE, 0},
        {"SET_LO 18446744073709551616", -ERANGE, 0},
        {"SET_LO -1", -EINVAL, 0},
        {"SET_LO 1e9", -EINVAL, 0},
        {"SET_LO ", -EINVAL, 0},
        {"SET_LO 1000000000 trailing", -EINVAL, 0},
        {"SET_LO 1000000000\nSTATUS", -EINVAL, 0},
        {"", -EINVAL, 0},
        {"UNKNOWN", -EINVAL, 0}
    };
    uint64_t frequency;
    size_t i;
    for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        frequency = 123;
        assert(lo_command_parse(cases[i].line, strlen(cases[i].line), &frequency) == cases[i].expected);
        if (cases[i].expected == 1) assert(frequency == cases[i].value);
        else assert(frequency == 123);
    }
    assert(lo_command_parse(NULL, 0, &frequency) == -EINVAL);
    assert(lo_command_parse("STATUS", 6, NULL) == -EINVAL);
    {
        struct control_request request;
        const char *valid="SET_RX 12800000 10000000\r ";
        const char *invalid[]={"SET_RX", "SET_RX 1", "SET_RX -1 1", "SET_RX 1  2",
            "SET_RX 1 2 3", "SET_RX 4294967296 1", "SET_RX 1 4294967296", "SET_RX 1 2x"};
        assert(control_command_parse(valid,strlen(valid),&request)==CONTROL_SET_RX);
        assert(request.fs==12800000 && request.bw==10000000);
        for(i=0;i<sizeof(invalid)/sizeof(invalid[0]);i++) {
            request.fs=123;
            assert(control_command_parse(invalid[i],strlen(invalid[i]),&request)<0);
            assert(request.fs==123);
        }
        assert(control_command_parse("STATUS",6,&request)==CONTROL_STATUS);
        assert(control_command_parse("SET_LO 1000000000",17,&request)==CONTROL_SET_LO);
        assert(request.frequency==1000000000ULL);
        assert(control_command_parse("SET_RF 2 10000000",17,&request)==CONTROL_SET_RF);
        assert(request.channels==2 && request.bw==10000000);
    }
    puts("LO_COMMAND_TEST_PASS cases=21");
    return 0;
}
