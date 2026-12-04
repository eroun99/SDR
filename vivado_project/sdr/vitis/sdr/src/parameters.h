/***************************************************************************//**
 *   @file   ad9361/src/parameters.h
 *   @brief  Parameters Definitions.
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
#ifndef __PARAMETERS_H__
#define __PARAMETERS_H__

#include "xparameters.h"
#include "app_config.h"
#include "rx_config.h"

/* PlutoSky: system_top.v maps EMIO[46] to RESETB; PS pin = 54 + 46. */
#define GPIO_DEVICE_ID XPAR_PS7_GPIO_0_DEVICE_ID
#define GPIO_RESET_PIN 100
#define SPI_DEVICE_ID XPAR_PS7_SPI_0_DEVICE_ID
#define SPI_CS 0
#define BOARD_REFERENCE_HZ 40000000U
#define BOARD_SPI_MAX_HZ 1000000U

#define RX_CORE_BASEADDR XPAR_AXI_AD9361_BASEADDR
#define TX_CORE_BASEADDR (XPAR_AXI_AD9361_BASEADDR + 0x4000U)
#define CF_AD9361_RX_DMA_BASEADDR XPAR_AXI_AD9361_ADC_DMA_BASEADDR
#define RX_SAMPLE_RATE_HZ PLUTOSKY_RX_SAMPLE_RATE_HZ
#define RX_RF_BANDWIDTH_HZ 20000000U
#define RX_DEFAULT_LO_HZ UINT64_C(2400000000)
#define RX_CAPTURE_SAMPLES 16384U
/* A stopped FIFO still holds old samples (rx_stream.c drops 2 x 256 KiB for
 * the same reason). Each snapshot DMA starts with this many discarded bytes, in
 * the same transfer, so the kept 64 KiB is contiguous and fresh. */
#define RX_SNAPSHOT_DISCARD_BYTES (256U * 1024U)
/* 320 KiB at the slowest rate (2.56 MS/s x 1 channel x 4 B) takes about 32 ms. */
#define RX_DMA_TIMEOUT_MS 100U

#define ICD_PORT 5000U /* SDR ICD v1.0: CONFIG/START/STOP/ACK/DATA */
#define LO_CONTROL_PORT 5001U
#define IQ_STREAM_PORT 5002U
/* Static IPv4: 192.168.10.2/24, gateway 192.168.10.1 (tcp_control.c). */

#endif
