/***************************************************************************//**
 *   @file   main.c
 *   @brief  Start the receiver and service TCP and DMA.
 *   @author DBogdan (dragos.bogdan@analog.com)
********************************************************************************
 * Copyright 2013(c) Analog Devices, Inc.
 *
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *  - Redistributions of source code must retain the above copyright
 *    notice, this list of conditions and the following disclaimer.
 *  - Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in
 *    the documentation and/or other materials provided with the
 *    distribution.
 *  - Neither the name of Analog Devices, Inc. nor the names of its
 *    contributors may be used to endorse or promote products derived
 *    from this software without specific prior written permission.
 *  - The use of this software may or may not infringe the patent rights
 *    of one or more patent holders.  This license does not release you
 *    from the requirement that you obtain separate licenses from these
 *    patent holders to use this software.
 *  - Use of the software either in source or binary form, must be run
 *    on or directly connected to an Analog Devices Inc. component.
 *
 * THIS SOFTWARE IS PROVIDED BY ANALOG DEVICES "AS IS" AND ANY EXPRESS OR
 * IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, NON-INFRINGEMENT,
 * MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED.
 * IN NO EVENT SHALL ANALOG DEVICES BE LIABLE FOR ANY DIRECT, INDIRECT,
 * INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, INTELLECTUAL PROPERTY RIGHTS, PROCUREMENT OF SUBSTITUTE GOODS OR
 * SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 * CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 * OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
*******************************************************************************/

#include <inttypes.h>
#include <stdio.h>

#include "xil_cache.h"
#include "xtime_l.h"
#include "parameters.h"
#include "rx_board.h"
#include "rx_config.h"
#include "rx_stream.h"
#include "icd_server.h"
#include "tcp_control.h"

static int fail(const char *stage, int status)
{
    printf("FAIL stage=%s status=%d\r\n", stage, status);
    return status;
}

/* The idle snapshot is diagnostic only: never let it take the network down. */
static void capture_idle_snapshot(void)
{
    static uint32_t failures;
    int ret = rx_board_capture_snapshot();
    if (ret) {
        failures++;
        printf("SNAPSHOT_FAIL status=%d failures=%" PRIu32 " network=running\r\n", ret, failures);
    }
}

int main(void)
{
    struct ad9361_rf_phy *phy;
    struct axi_dmac *dma;
    XTime now, last_capture;
    int ret;

    Xil_ICacheEnable();
    Xil_DCacheEnable();
    printf("\r\nPlutoSky bare-metal RX1: Fs=%" PRIu32 " RF_BW=%" PRIu32 "\r\n",
           (uint32_t)RX_SAMPLE_RATE_HZ, (uint32_t)RX_RF_BANDWIDTH_HZ);
    printf("RX_BW_POLICY fs=ceil(bw*32/25) rx1_max_bw=%u rx2_max_bw=%u\r\n",
           RX_CONFIG_1RX_BW_MAX_HZ, RX_CONFIG_2RX_BW_MAX_HZ);
    printf("TCP ICD=%u control=%u continuous_IQ=%u format=CI16LE target_MBps=102.4\r\n",
           ICD_PORT, LO_CONTROL_PORT, IQ_STREAM_PORT);

    ret = rx_board_init(&phy, &dma);
    if (ret) return ret;
    ret = rx_config_init(phy, rx_board_restore_io);
    if (ret) return fail("RX_CONFIG_INIT", ret);
    ret = tcp_control_init(phy);
    if (ret) return fail("TCP_INIT", ret);
    tcp_control_set_snapshot_source(rx_board_provide_snapshot);
    ret = rx_stream_init(dma, phy);
    if (ret) return fail("IQ_STREAM_INIT", ret);
    ret = icd_server_init(dma, phy);
    if (ret) return fail("ICD_INIT", ret);

    XTime_GetTime(&last_capture);
    /* Keep the original idle diagnostic; a data-port connection owns the DMA
     * exclusively and replaces this with queued continuous acquisition. */
    capture_idle_snapshot();
    printf("READY rx=RX1 fs_hz=%" PRIu32 " bw_hz=%" PRIu32 " icd_port=%u tcp_port=%u iq_port=%u\r\n",
           (uint32_t)RX_SAMPLE_RATE_HZ, (uint32_t)RX_RF_BANDWIDTH_HZ, ICD_PORT, LO_CONTROL_PORT, IQ_STREAM_PORT);

    for (;;) {
        rx_stream_poll();
        icd_server_poll();
        tcp_control_poll();
        rx_stream_poll(); /* Ethernet input can free TCP send buffers. */
        icd_server_poll();
        XTime_GetTime(&now);
        if (rx_config_ready() && !rx_stream_active() && !tcp_control_iq_busy() &&
            now - last_capture >= COUNTS_PER_SECOND) {
            last_capture = now;
            capture_idle_snapshot();
        }
    }
}
