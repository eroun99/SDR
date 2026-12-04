#ifndef SDR_RX_BOARD_H
#define SDR_RX_BOARD_H

#include <stdint.h>

struct ad9361_rf_phy;
struct axi_dmac;

/* Initialize the radio and DMA, then hand their handles to the app. */
int rx_board_init(struct ad9361_rf_phy **phy, struct axi_dmac **dma);
int rx_board_restore_io(void);

/* The caller must own the RX DMA before requesting a snapshot. */
int rx_board_capture_snapshot(void);
int rx_board_provide_snapshot(const int16_t **iq, uint32_t *samples, uint32_t *sequence);

#endif
