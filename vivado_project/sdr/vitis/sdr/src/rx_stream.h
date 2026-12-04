#ifndef SDR_RX_STREAM_H
#define SDR_RX_STREAM_H
#include <stdint.h>
struct axi_dmac;
struct ad9361_rf_phy;
/* Dedicated TCP data listener. Connection starts a new capture session. */
int rx_stream_init(struct axi_dmac *dmac, struct ad9361_rf_phy *phy);
void rx_stream_poll(void);
int rx_stream_active(void);
/* Legacy 5002 IQC1/IQC2 session only. */
int rx_stream_connected(void);
/* Exclusive DMA/DDR-ring ownership for the ICD server; release stops the DMA. */
#define RX_STREAM_BLOCK_BYTES (256U * 1024U)
int rx_stream_claim_ring(void);
void rx_stream_release_ring(void);
uint8_t *rx_stream_ring(void);
uint32_t rx_stream_ring_blocks(void);
int rx_stream_payload_uncached(void);
uint32_t rx_stream_fault(void);
#endif
