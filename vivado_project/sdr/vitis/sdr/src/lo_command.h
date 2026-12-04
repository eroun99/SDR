#ifndef SDR_LO_COMMAND_H
#define SDR_LO_COMMAND_H
#include <stddef.h>
#include <stdint.h>
enum control_command { CONTROL_STATUS = 0, CONTROL_SET_LO = 1, CONTROL_IQ = 2, CONTROL_SET_RX = 3, CONTROL_SET_RF = 4 };
struct control_request { uint64_t frequency; uint32_t fs, bw, channels; };
int control_command_parse(const char *line, size_t length, struct control_request *request);
/* Returns a control_command, or a negative errno. */
int lo_command_parse(const char *line, size_t length, uint64_t *frequency);
#endif
