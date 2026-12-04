#ifndef SDR_TCP_CONTROL_H
#define SDR_TCP_CONTROL_H
#include <stdint.h>
struct ad9361_rf_phy;
typedef int (*tcp_snapshot_source)(const int16_t **iq, uint32_t *samples, uint32_t *sequence);
int tcp_control_init(struct ad9361_rf_phy *phy);
void tcp_control_set_snapshot_source(tcp_snapshot_source source);
int tcp_control_iq_busy(void);
void tcp_control_poll(void);
#endif
