#ifndef SDR_ICD_SERVER_H
#define SDR_ICD_SERVER_H
#include <stdint.h>
struct axi_dmac;
struct ad9361_rf_phy;
/* SDR ICD v1.0 server on TCP ICD_PORT: CONFIG/START/STOP/ACK/DATA on one
 * connection. Call after rx_stream_init(), which owns the shared DDR ring. */
int icd_server_init(struct axi_dmac *dmac, struct ad9361_rf_phy *phy);
/* Main loop only, next to rx_stream_poll(). */
void icd_server_poll(void);
/* A START..final-STOP-ACK session owns the RX DMA. */
int icd_server_streaming(void);
#endif
