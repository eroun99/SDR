
/***************************************************************************//**
 *   @file   ad9361_conv.c
 *   @brief  Implementation of AD9361 Conv Driver.
********************************************************************************
 * Copyright 2014-2015(c) Analog Devices, Inc.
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

/******************************************************************************/
/***************************** Include Files **********************************/
/******************************************************************************/
#include <inttypes.h>
#include <string.h>
#include "ad9361.h"
#include "no_os_delay.h"
#include "ad9361_util.h"
#include "axi_adc_core.h"
#include "app_config.h"

#ifndef AXI_ADC_NOT_PRESENT

/******************************************************************************/
/********************** Macros and Constants Definitions **********************/
/******************************************************************************/
#define ADI_REG_ID	0x0004

#define PCORE_VERSION(major, minor, letter) ((major << 16) | (minor << 8) | letter)
#define PCORE_VERSION_MAJOR(version)	(version >> 16)
#define PCORE_VERSION_MINOR(version)	((version >> 8) & 0xff)
#define PCORE_VERSION_LETTER(version)	(version & 0xff)

/**
 * Get the number of PHY channels.
 * @return The number of PHY channels.
 */
static uint32_t ad9361_num_phy_chan(struct axiadc_converter *conv)
{
	if (conv->chip_info->num_channels > 4)
		return 4;
	return conv->chip_info->num_channels;
}

#if PLUTOSKY_TUNE_DIAGNOSTICS
static struct {
	uint32_t common_bad;
	uint32_t common_or;
	uint32_t channel_bad[4];
	uint32_t channel_or[4];
} tune_diagnostics;
#endif

/**
 * Check PN checker status.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_check_pn(struct ad9361_rf_phy *phy, bool tx,
			       unsigned int delay)
{
	struct axiadc_converter *conv = phy->adc_conv;
	struct axi_adc *axi_adc = phy->rx_adc;
	uint32_t num_chan = ad9361_num_phy_chan(conv);
	uint32_t adi_reg_chan_status;
	uint32_t adi_reg_status;
	uint32_t chan;
	int32_t failed = 0;

	for (chan = 0; chan < num_chan; chan++)
		axi_adc_write(axi_adc, AXI_ADC_REG_CHAN_STATUS(chan),
			      AXI_ADC_PN_ERR | AXI_ADC_PN_OOS);
	no_os_mdelay(delay);

	axi_adc_read(axi_adc, AXI_ADC_REG_STATUS, &adi_reg_status);
	if (!tx && !(adi_reg_status & AXI_ADC_STATUS))
		failed = 1;
#if PLUTOSKY_TUNE_DIAGNOSTICS
	tune_diagnostics.common_or |= adi_reg_status;
	if (!tx && !(adi_reg_status & AXI_ADC_STATUS))
		tune_diagnostics.common_bad++;
#endif

	for (chan = 0; chan < num_chan; chan++) {
		axi_adc_read(axi_adc, AXI_ADC_REG_CHAN_STATUS(chan),
			     &adi_reg_chan_status);
		if (adi_reg_chan_status)
			failed = 1;
#if PLUTOSKY_TUNE_DIAGNOSTICS
		tune_diagnostics.channel_or[chan] |= adi_reg_chan_status;
		if (adi_reg_chan_status)
			tune_diagnostics.channel_bad[chan]++;
#endif
	}

	return failed;
}

/**
 * HDL loopback enable/disable.
 * @param phy The AD9361 state structure.
 * @param enable Enable/disable option.
 * @return 0 in case of success, negative error code otherwise.
 */
int32_t ad9361_hdl_loopback(struct ad9361_rf_phy *phy, bool enable)
{
	struct axiadc_converter *conv = phy->adc_conv;
	struct axi_adc *rx_adc = phy->rx_adc;
	uint32_t reg, addr;
	uint32_t version;
	int32_t chan;

	axi_adc_read(rx_adc, 0x4000, &version);

	/* Still there but implemented a bit different */
	if (PCORE_VERSION_MAJOR(version) > 7)
		addr = 0x4418;
	else
		addr = 0x4414;

	for (chan = 0; chan < conv->chip_info->num_channels; chan++) {
		axi_adc_read(rx_adc, addr + (chan) * 0x40, &reg);

		if (PCORE_VERSION_MAJOR(version) > 7) {
			if (enable && reg != 0x8) {
				conv->scratch_reg[chan] = reg;
				reg = 0x8;
			} else if (reg == 0x8) {
				reg = conv->scratch_reg[chan];
			}
		} else {
			/* DAC_LB_ENB If set enables loopback of receive data */
			if (enable)
				reg |= NO_OS_BIT(1);
			else
				reg &= ~NO_OS_BIT(1);
		}
		axi_adc_write(rx_adc, addr + (chan) * 0x40, reg);
	}

	return 0;
}

/**
 * Set IO delay.
 * @param st The AXI ADC state structure.
 * @param lane Lane number.
 * @param val Value.
 * @param tx The Synthesizer TX = 1, RX = 0.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_iodelay_set(struct axiadc_state *st, unsigned lane,
				  unsigned val, bool tx)
{
	struct axi_adc *rx_adc = st->phy->rx_adc;

	if (tx) {
		if (PCORE_VERSION_MAJOR(st->pcore_version) > 8)
			axi_adc_write(rx_adc, 0x4000 + AXI_ADC_REG_DELAY(lane), val);
		else
			return -ENODEV;
	} else {
		axi_adc_idelay_set(rx_adc, lane, val);
	}

	return 0;
}

/**
 * Set midscale IO delay.
 * @param phy The AD9361 state structure.
 * @param tx The Synthesizer TX = 1, RX = 0.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_midscale_iodelay(struct ad9361_rf_phy *phy, bool tx)
{
	struct axiadc_state *st = phy->adc_state;
	int32_t ret = 0, i;

	for (i = 0; i < 7; i++)
		ret |= ad9361_iodelay_set(st, i, 15, tx);

	return 0;
}

/**
 * Digital tune IO delay.
 * @param phy The AD9361 state structure.
 * @param tx The Synthesizer TX = 1, RX = 0.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_dig_tune_iodelay(struct ad9361_rf_phy *phy, bool tx)
{
	struct axiadc_state *st = phy->adc_state;
	int32_t i, j;
	uint32_t s0, c0;
	uint8_t field[32];

	for (i = 0; i < 7; i++) {
		for (j = 0; j < 32; j++) {
			ad9361_iodelay_set(st, i, j, tx);
			no_os_mdelay(1);
			field[j] = ad9361_check_pn(phy, tx, 10);
		}

		c0 = ad9361_find_opt(&field[0], 32, &s0);
		ad9361_iodelay_set(st, i, s0 + c0 / 2, tx);

		dev_dbg(&phy->spi->dev,
			"%s Lane %"PRId32", window cnt %"PRIu32" , start %"PRIu32", IODELAY set to %"PRIu32"\n",
			tx ? "TX" :"RX",  i, c0, s0, s0 + c0 / 2);
	}

	return 0;
}

/**
 * Digital tune verbose print.
 * @param phy The AD9361 state structure.
 * @param field Field.
 * @param tx The Synthesizer TX = 1, RX = 0.
 * @return 0 in case of success, negative error code otherwise.
 */
static void ad9361_dig_tune_verbose_print(struct ad9361_rf_phy *phy,
		uint8_t field[][16], bool tx,
		int32_t sel_clk, int32_t sel_data)
{
	int32_t i, j;
	char c;

	printk("SAMPL CLK: %"PRIu32" tuning: %s\n",
	       clk_get_rate(phy, phy->ref_clk_scale[RX_SAMPL_CLK]), tx ? "TX" : "RX");
	printk("  ");
	for (i = 0; i < 16; i++)
		printk("%"PRIx32":", i);
	printk("\n");

	for (i = 0; i < 2; i++) {
		printk("%"PRIx32":", i);
		for (j = 0; j < 16; j++) {
			if (field[i][j])
				c = '#';
			else if ((i == 0 && j == sel_data) ||
				 (i == 1 && j == sel_clk))
				c = 'O';
			else
				c = 'o';
			printk("%c ", c);
		}
		printk("\n");
	}
}

/**
 * Set intf delay.
 * @param phy The AD9361 state structure.
 * @return None.
 */
static void ad9361_set_intf_delay(struct ad9361_rf_phy *phy, bool tx,
				  unsigned int clock_delay,
				  unsigned int data_delay, bool clock_changed)
{
	if (clock_changed)
		ad9361_ensm_force_state(phy, ENSM_STATE_ALERT);
	ad9361_spi_write(phy->spi,
			 REG_RX_CLOCK_DATA_DELAY + (tx ? 1 : 0),
			 RX_DATA_DELAY(data_delay) |
			 DATA_CLK_DELAY(clock_delay));
	if (clock_changed)
		ad9361_ensm_force_state(phy, ENSM_STATE_FDD);
}

/**
 * Digital interface timing analysis.
 * @param phy The AD9361 state structure.
 * @param buf The buffer.
 * @param buflen The buffer length.
 * @return The size in case of success, negative error code otherwise.
 */
int32_t ad9361_dig_interface_timing_analysis(struct ad9361_rf_phy *phy,
		char *buf, int32_t buflen)
{
	uint32_t loopback, bist, ensm_state;
	enum ad9361_bist_mode bist_prbs;
	int32_t i, j, len = 0;
	uint8_t field[16][16];
	uint8_t rx;

	dev_dbg(&phy->spi->dev, "%s:\n", __func__);

	loopback = phy->bist_loopback_mode;
	bist = phy->bist_config;
	bist_prbs = phy->bist_prbs_mode;
	ensm_state = ad9361_ensm_get_state(phy);
	rx = ad9361_spi_read(phy->spi, REG_RX_CLOCK_DATA_DELAY);

	/* Mute TX, we don't want to transmit the PRBS */
	ad9361_tx_mute(phy, 1);

	if (!phy->pdata->fdd)
		ad9361_set_ensm_mode(phy, true, false);

	ad9361_bist_loopback(phy, 0);
	ad9361_bist_prbs(phy, BIST_INJ_RX);

	for (i = 0; i < 16; i++) {
		for (j = 0; j < 16; j++) {
			ad9361_set_intf_delay(phy, false, i, j, j == 0);
			field[j][i] = ad9361_check_pn(phy, false, 1);
		}
	}

	ad9361_ensm_force_state(phy, ENSM_STATE_ALERT);
	ad9361_spi_write(phy->spi, REG_RX_CLOCK_DATA_DELAY, rx);
	ad9361_bist_loopback(phy, loopback);
	ad9361_spi_write(phy->spi, REG_BIST_CONFIG, bist);
	phy->bist_config = bist;
	phy->bist_prbs_mode = bist_prbs;

	if (!phy->pdata->fdd)
		ad9361_set_ensm_mode(phy, phy->pdata->fdd, phy->pdata->ensm_pin_ctrl);
	ad9361_ensm_restore_state(phy, ensm_state);

	ad9361_tx_mute(phy, 0);

	len += snprintf(buf + len, buflen, "CLK: %"PRIu32" Hz 'o' = PASS\n",
			clk_get_rate(phy, phy->ref_clk_scale[RX_SAMPL_CLK]));
	len += snprintf(buf + len, buflen, "DC");
	for (i = 0; i < 16; i++)
		len += snprintf(buf + len, buflen, "%"PRIx32":", i);
	len += snprintf(buf + len, buflen, "\n");

	for (i = 0; i < 16; i++) {
		len += snprintf(buf + len, buflen, "%"PRIx32":", i);
		for (j = 0; j < 16; j++) {
			len += snprintf(buf + len, buflen, "%c ",
					(field[i][j] ? '.' : 'o'));
		}
		len += snprintf(buf + len, buflen, "\n");
	}
	len += snprintf(buf + len, buflen, "\n");

	return len;
}

/**
 * Digital tune delay.
 * @param phy The AD9361 state structure.
 * @param max_freq Maximum frequency.
 * @param flags Flags: BE_VERBOSE, BE_MOREVERBOSE, DO_IDELAY, DO_ODELAY.
 * @param tx Set if TX.
 * @return 0 in case of success, negative error code otherwise.
 */
#ifdef PLUTOSKY_RX_SAMPLE_RATE_HZ
/* The fast sweep visits 32 edge points. Search the complete clock/data
 * matrix if neither edge contains a valid window, as in ADI AN-1441. */
static int32_t ad9361_dig_tune_full(struct ad9361_rf_phy *phy, bool tx)
{
	uint8_t squares[17] = {0};
	uint32_t clock, data, diagonal, above, side, best = 0, end_clock = 0, end_data = 0;
	uint32_t passes = 0, selected_clock = 0, selected_data = 0, verify;
	int32_t ret = -EIO;
	for (clock = 0; clock < 16; clock++) {
		diagonal = 0;
		for (data = 0; data < 16; data++) {
			ad9361_set_intf_delay(phy, tx, clock, data, data == 0);
			above = squares[data + 1];
			if (!ad9361_check_pn(phy, tx, 4)) {
				passes++;
				side = squares[data] < above ? squares[data] : above;
				if (diagonal < side) side = diagonal;
				squares[data + 1] = side + 1;
				if (side + 1 > best) {
					best = side + 1;
					end_clock = clock;
					end_data = data;
				}
			} else {
				squares[data + 1] = 0;
			}
			diagonal = above;
		}
	}
	if (best) {
		selected_clock = end_clock - best / 2;
		selected_data = end_data - best / 2;
		ad9361_set_intf_delay(phy, tx, selected_clock, selected_data, true);
		ret = 0;
		for (verify = 0; verify < 3; verify++)
			if (ad9361_check_pn(phy, tx, 4)) ret = -EIO;
	}
	printf("TUNE_FULL phase=%s fs_hz=%"PRIu32" pass=%"PRIu32"/256"
	       " square=%"PRIu32" clock_delay=%"PRIu32" data_delay=%"PRIu32
	       " verified=%u\r\n", tx ? "TX" : "RX",
	       clk_get_rate(phy, phy->ref_clk_scale[RX_SAMPL_CLK]), passes,
	       best, selected_clock, selected_data, ret == 0);
	return ret;
}
#endif

static int32_t ad9361_dig_tune_delay(struct ad9361_rf_phy *phy,
				     uint32_t max_freq, enum dig_tune_flags flags, bool tx)
{
#ifdef PLUTOSKY_RX_SAMPLE_RATE_HZ
#if PLUTOSKY_RX_SAMPLE_RATE_HZ == 0
#error "Fixed-rate tuning requires a nonzero sample rate"
#endif
	/* Boot uses PLUTOSKY_RX_SAMPLE_RATE_HZ; runtime SET_RX supplies its exact
	 * new rate. Never substitute the boot rate when qualifying another rate. */
	const uint32_t rates[] = {max_freq ? max_freq : PLUTOSKY_RX_SAMPLE_RATE_HZ};
#else
	static const uint32_t rates[] = {25000000U, 40000000U, 61440000U};
#endif
	uint32_t s0, s1, c0, c1;
	uint32_t i, j, r;
	int32_t clock_status;
	bool half_data_rate;
	uint8_t field[2][16];
#if PLUTOSKY_TUNE_DIAGNOSTICS
	uint32_t pass_count, sample_clock, control;
	int32_t candidate;
#endif

	if (((phy->pdata->port_ctrl.pp_conf[2] & LVDS_MODE) ||
	     !phy->pdata->rx2tx2))
		half_data_rate = false;
	else
		half_data_rate = true;

	memset(field, 0, 32);
	for (r = 0; r < (max_freq ? NO_OS_ARRAY_SIZE(rates) : 1); r++) {
#if PLUTOSKY_TUNE_DIAGNOSTICS
		memset(&tune_diagnostics, 0, sizeof(tune_diagnostics));
		pass_count = 0;
#endif
		if (max_freq) {
			clock_status = ad9361_set_trx_clock_chain_freq(phy,
							half_data_rate ? rates[r] / 2 : rates[r]);
			if (clock_status < 0) {
				printf("TUNE_CLOCK_FAIL rate_hz=%"PRIu32" status=%"PRId32"\r\n",
				       rates[r], clock_status);
				return clock_status;
			}
		}

#if PLUTOSKY_TUNE_DIAGNOSTICS
		/* Read before the delay sweep so a rate-specific failure includes
		 * the active clock chain and interface state, not only boot defaults. */
		printf("TUNE_CLOCK phase=%s requested_fs_hz=%"PRIu32
		       " bbpll_hz=%"PRIu32" adc_hz=%"PRIu32" r2_hz=%"PRIu32
		       " r1_hz=%"PRIu32" clkrf_hz=%"PRIu32" fs_hz=%"PRIu32"\r\n",
		       tx ? "TX" : "RX", rates[r],
		       clk_get_rate(phy, phy->ref_clk_scale[BBPLL_CLK]),
		       clk_get_rate(phy, phy->ref_clk_scale[ADC_CLK]),
		       clk_get_rate(phy, phy->ref_clk_scale[R2_CLK]),
		       clk_get_rate(phy, phy->ref_clk_scale[R1_CLK]),
		       clk_get_rate(phy, phy->ref_clk_scale[CLKRF_CLK]),
		       clk_get_rate(phy, phy->ref_clk_scale[RX_SAMPL_CLK]));
		printf("TUNE_PORT phase=%s rx2tx2=%u channels=%"PRIu32
		       " rx_filter=0x%02"PRIx32" tx_filter=0x%02"PRIx32
		       " port1=0x%02"PRIx32" port2=0x%02"PRIx32" port3=0x%02"PRIx32
		       " bist=0x%02"PRIx32" bist_shadow=0x%02"PRIx32
		       " observe=0x%02"PRIx32" ensm=%u\r\n",
		       tx ? "TX" : "RX", (unsigned)phy->pdata->rx2tx2,
		       ad9361_num_phy_chan(phy->adc_conv),
		       ad9361_spi_read(phy->spi, REG_RX_ENABLE_FILTER_CTRL),
		       ad9361_spi_read(phy->spi, REG_TX_ENABLE_FILTER_CTRL),
		       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_1),
		       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_2),
		       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_3),
		       ad9361_spi_read(phy->spi, REG_BIST_CONFIG), (uint32_t)phy->bist_config,
		       ad9361_spi_read(phy->spi, REG_OBSERVE_CONFIG),
		       (unsigned)ad9361_ensm_get_state(phy));
#endif

		for (i = 0; i < 2; i++) {
			for (j = 0; j < 16; j++) {
				/*
				 * i == 0: clock delay = 0, data delay from 0 to 15
				 * i == 1: clock delay = 15, data delay from 15 to 0
				 */
				ad9361_set_intf_delay(phy, tx, i ? 15 : 0,
						      i ? 15 - j : j, j == 0);
#if PLUTOSKY_TUNE_DIAGNOSTICS
				candidate = ad9361_check_pn(phy, tx, 4);
				field[i][j] |= candidate;
				if (!candidate)
					pass_count++;
#else
				field[i][j] |= ad9361_check_pn(phy, tx, 4);
#endif
			}
		}

#if PLUTOSKY_TUNE_DIAGNOSTICS
		sample_clock = clk_get_rate(phy, phy->ref_clk_scale[RX_SAMPL_CLK]);
		axi_adc_read(phy->rx_adc, AXI_ADC_REG_CNTRL, &control);
		printf("TUNE_RATE phase=%s fs_hz=%"PRIu32" pass=%"PRIu32"/32 "
		       "common_bad=%"PRIu32" common_or=0x%08"PRIx32" "
		       "ch0_bad=%"PRIu32" ch0_or=0x%08"PRIx32" "
		       "ch1_bad=%"PRIu32" ch1_or=0x%08"PRIx32" "
		       "ch2_bad=%"PRIu32" ch2_or=0x%08"PRIx32" "
		       "ch3_bad=%"PRIu32" ch3_or=0x%08"PRIx32" r1_ctrl=0x%08"PRIx32"\r\n",
		       tx ? "TX" : "RX", sample_clock, pass_count,
		       tune_diagnostics.common_bad, tune_diagnostics.common_or,
		       tune_diagnostics.channel_bad[0], tune_diagnostics.channel_or[0],
		       tune_diagnostics.channel_bad[1], tune_diagnostics.channel_or[1],
		       tune_diagnostics.channel_bad[2], tune_diagnostics.channel_or[2],
		       tune_diagnostics.channel_bad[3], tune_diagnostics.channel_or[3], control);
#endif

		if ((flags & BE_MOREVERBOSE) && max_freq) {
			ad9361_dig_tune_verbose_print(phy, field, tx, -1, -1);
		}
	}

	c0 = ad9361_find_opt(&field[0][0], 16, &s0);
	c1 = ad9361_find_opt(&field[1][0], 16, &s1);

	if (!c0 && !c1) {
		ad9361_dig_tune_verbose_print(phy, field, tx, -1, -1);
#ifdef PLUTOSKY_RX_SAMPLE_RATE_HZ
		if (!ad9361_dig_tune_full(phy, tx)) return 0;
		if (!tx && (phy->pdata->port_ctrl.pp_conf[2] & LVDS_MODE)) {
			int32_t port = ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_1);
			if (port >= 0 && !ad9361_spi_write(phy->spi, REG_PARALLEL_PORT_CONF_1, port ^ INVERT_DATA_CLK)) {
				no_os_mdelay(1);
				if (!ad9361_dig_tune_full(phy, tx)) {
					phy->pdata->port_ctrl.pp_conf[0] = port ^ INVERT_DATA_CLK;
					printf("TUNE_CLOCK_POLARITY fs_hz=%"PRIu32" port1=0x%02"PRIx32"\r\n",
					       max_freq, port ^ INVERT_DATA_CLK);
					return 0;
				}
			}
			if (port >= 0) ad9361_spi_write(phy->spi, REG_PARALLEL_PORT_CONF_1, port);
		}
#endif
		dev_err(&phy->spi->dev, "%s: Tuning %s FAILED!", __func__,
			tx ? "TX" : "RX");
		return -EIO;
	} else if (flags & BE_VERBOSE) {
		if (c1 > c0)
			ad9361_dig_tune_verbose_print(phy, field, tx, (s1 + c1 / 2), -1);
		else
			ad9361_dig_tune_verbose_print(phy, field, tx, -1, (s0 + c0 / 2));
	}

	if (c1 > c0)
		ad9361_set_intf_delay(phy, tx, s1 + c1 / 2, 0, true);
	else
		ad9361_set_intf_delay(phy, tx, 0, s0 + c0 / 2, true);

	return 0;
}

/**
 * Digital tune RX.
 * @param phy The AD9361 state structure.
 * @param max_freq Maximum frequency.
 * @param flags Flags: BE_VERBOSE, BE_MOREVERBOSE, DO_IDELAY, DO_ODELAY.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_dig_tune_rx(struct ad9361_rf_phy *phy, uint32_t max_freq,
				  enum dig_tune_flags flags)
{
	struct axi_adc *rx_adc = phy->rx_adc;
	int32_t ret;

	ad9361_bist_loopback(phy, 0);
	ad9361_bist_prbs(phy, BIST_INJ_RX);

	ret = ad9361_dig_tune_delay(phy, max_freq, flags, false);
	if (flags & DO_IDELAY)
		ad9361_dig_tune_iodelay(phy, false);

	axi_adc_write(rx_adc, AXI_ADC_REG_RSTN, AXI_ADC_MMCM_RSTN);
	axi_adc_write(rx_adc, AXI_ADC_REG_RSTN, AXI_ADC_RSTN | AXI_ADC_MMCM_RSTN);

	return ret;
}

/**
 * Digital tune TX.
 * @param phy The AD9361 state structure.
 * @param max_freq Maximum frequency.
 * @param flags Flags: BE_VERBOSE, BE_MOREVERBOSE, DO_IDELAY, DO_ODELAY.
 * @return 0 in case of success, negative error code otherwise.
 */
static int32_t ad9361_dig_tune_tx(struct ad9361_rf_phy *phy, uint32_t max_freq,
				  enum dig_tune_flags flags)
{
	struct axiadc_converter *conv = phy->adc_conv;
	struct axi_adc *rx_adc = phy->rx_adc;
	uint32_t saved_dsel[4], saved_chan_ctrl6[4], saved_chan_ctrl0[4];
	uint32_t chan, num_chan;
	uint32_t hdl_dac_version;
	uint32_t tmp, saved = 0;
	int32_t ret;

	num_chan = ad9361_num_phy_chan(conv);
	axi_adc_read(rx_adc, 0x4000, &hdl_dac_version);

	ad9361_bist_prbs(phy, BIST_DISABLE);
	ad9361_bist_loopback(phy, 1);
	axi_adc_write(rx_adc, 0x4000 + AXI_ADC_REG_RSTN,
		      AXI_ADC_RSTN | AXI_ADC_MMCM_RSTN);

	for (chan = 0; chan < num_chan; chan++) {
		axi_adc_read(rx_adc, AXI_ADC_REG_CHAN_CNTRL(chan), &saved_chan_ctrl0[chan]);
		axi_adc_write(rx_adc, AXI_ADC_REG_CHAN_CNTRL(chan),
			      AXI_ADC_FORMAT_SIGNEXT | AXI_ADC_FORMAT_ENABLE |
			      AXI_ADC_ENABLE | AXI_ADC_IQCOR_ENB);
		axi_adc_set_pnsel(phy->rx_adc, chan, AXI_ADC_PN_CUSTOM);
		axi_adc_read(rx_adc, 0x4414 + (chan) * 0x40, &saved_chan_ctrl6[chan]);
		if (PCORE_VERSION_MAJOR(hdl_dac_version) > 7) {
			axi_adc_read(rx_adc, 0x4418 + (chan) * 0x40, &saved_dsel[chan]);
			axi_adc_write(rx_adc, 0x4418 + (chan) * 0x40, 9);
			axi_adc_write(rx_adc, 0x4414 + (chan) * 0x40, 0); /* !IQCOR_ENB */
			axi_adc_write(rx_adc, 0x4044, 1);
		} else {
			axi_adc_write(rx_adc, 0x4414 + (chan) * 0x40, 1); /* DAC_PN_ENB */
		}
	}
	if (PCORE_VERSION_MAJOR(hdl_dac_version) < 8) {
		axi_adc_read(rx_adc, 0x4048, &tmp);
		saved = tmp;
		tmp &= ~0xF;
		tmp |= 1;
		axi_adc_write(rx_adc, 0x4048, tmp);
	}

	ret = ad9361_dig_tune_delay(phy, max_freq, flags, true);
	if (flags & DO_ODELAY)
		ad9361_dig_tune_iodelay(phy, true);

	if (PCORE_VERSION_MAJOR(hdl_dac_version) < 8)
		axi_adc_write(rx_adc, 0x4048, saved);

	for (chan = 0; chan < num_chan; chan++) {
		axi_adc_write(rx_adc, AXI_ADC_REG_CHAN_CNTRL(chan),
			      saved_chan_ctrl0[chan]);
		axi_adc_set_pnsel(phy->rx_adc, chan, AXI_ADC_PN9);
		if (PCORE_VERSION_MAJOR(hdl_dac_version) > 7) {
			axi_adc_write(rx_adc, 0x4418 + chan * 0x40,
				      saved_dsel[chan]);
			axi_adc_write(rx_adc, 0x4044, 1);
		}

		axi_adc_write(rx_adc, 0x4414 + chan * 0x40, saved_chan_ctrl6[chan]);
	}

	return ret;
}

/**
 * Digital tune.
 * @param phy The AD9361 state structure.
 * @param max_freq Maximum frequency.
 * @param flags Flags: BE_VERBOSE, BE_MOREVERBOSE, DO_IDELAY, DO_ODELAY.
 * @return 0 in case of success, negative error code otherwise.
 */
int32_t ad9361_dig_tune(struct ad9361_rf_phy *phy, uint32_t max_freq,
			enum dig_tune_flags flags)
{
	struct axiadc_converter *conv = phy->adc_conv;
	struct axi_adc *rx_adc = phy->rx_adc;
	uint32_t loopback, bist, ensm_state;
	enum ad9361_bist_mode bist_prbs;
	bool restore = false;
	uint8_t saved_port1 = phy->pdata->port_ctrl.pp_conf[0];
	int32_t ret = 0;

	if (!conv)
		return -ENODEV;

	dev_dbg(&phy->spi->dev, "%s: freq %"PRIu32" flags 0x%X\n", __func__,
		max_freq, flags);

	ensm_state = ad9361_ensm_get_state(phy);

	if (phy->pdata->dig_interface_tune_skipmode == 2 ||
	    (flags & RESTORE_DEFAULT)) {
		/* skip completely and use defaults */
		restore = true;
	} else {
		loopback = phy->bist_loopback_mode;
		bist = phy->bist_config;
		bist_prbs = phy->bist_prbs_mode;

		/* Mute TX, we don't want to transmit the PRBS */
		ad9361_tx_mute(phy, 1);

		if (!phy->pdata->fdd)
			ad9361_set_ensm_mode(phy, true, false);

		if (flags & DO_IDELAY)
			ad9361_midscale_iodelay(phy, false);

		if (flags & DO_ODELAY)
			ad9361_midscale_iodelay(phy, true);

		ret = ad9361_dig_tune_rx(phy, max_freq, flags);
		if (ret == 0 && !phy->pdata->dig_interface_tune_skipmode)
			ret = ad9361_dig_tune_tx(phy, max_freq, flags);

		ad9361_bist_loopback(phy, loopback);
		ad9361_spi_write(phy->spi, REG_BIST_CONFIG, bist);
		/* RX failure skips the TX stage that normally disables PRBS.
		 * Restore the software shadow too: the next tune/rollback saves it
		 * and would otherwise re-enable the RX test pattern on exit. */
		phy->bist_config = bist;
		phy->bist_prbs_mode = bist_prbs;
		if (ret < 0) {
			ad9361_spi_write(phy->spi, REG_PARALLEL_PORT_CONF_1, saved_port1);
			phy->pdata->port_ctrl.pp_conf[0] = saved_port1;
		}

		if (ret == -EIO)
			restore = true;
		if (!max_freq)
			ret = 0;
	}

	if (restore) {
		ad9361_ensm_force_state(phy, ENSM_STATE_ALERT);
		ad9361_spi_write(phy->spi, REG_RX_CLOCK_DATA_DELAY,
				 phy->pdata->port_ctrl.rx_clk_data_delay);
		ad9361_spi_write(phy->spi, REG_TX_CLOCK_DATA_DELAY,
				 phy->pdata->port_ctrl.tx_clk_data_delay);
	} else if (!(flags & SKIP_STORE_RESULT)) {
		phy->pdata->port_ctrl.rx_clk_data_delay =
			ad9361_spi_read(phy->spi, REG_RX_CLOCK_DATA_DELAY);
		phy->pdata->port_ctrl.tx_clk_data_delay =
			ad9361_spi_read(phy->spi, REG_TX_CLOCK_DATA_DELAY);
	}

	if (!phy->pdata->fdd)
		ad9361_set_ensm_mode(phy, phy->pdata->fdd, phy->pdata->ensm_pin_ctrl);
	ad9361_ensm_restore_state(phy, ensm_state);

	axi_adc_write(rx_adc, AXI_ADC_REG_RSTN, AXI_ADC_MMCM_RSTN);
	axi_adc_write(rx_adc, AXI_ADC_REG_RSTN, AXI_ADC_RSTN | AXI_ADC_MMCM_RSTN);

	ad9361_tx_mute(phy, 0);

	return ret;
}

/**
* Setup the AD9361 device.
* @param phy The AD9361 state structure.
* @return 0 in case of success, negative error code otherwise.
*/
int32_t ad9361_post_setup(struct ad9361_rf_phy *phy)
{
	struct axiadc_converter *conv = phy->adc_conv;
	struct axi_adc *rx_adc = phy->rx_adc;
	int32_t rx2tx2 = phy->pdata->rx2tx2;
	uint32_t tmp, num_chan, flags, id, i;
	uint32_t tune_frequency = 61440000U;
	int32_t ret;

	num_chan = ad9361_num_phy_chan(conv);

	axi_adc_write(rx_adc, AXI_ADC_REG_CNTRL, rx2tx2 ? 0 : AXI_ADC_R1_MODE);
	axi_adc_read(rx_adc, 0x4048, &tmp);

	if (!rx2tx2) {
		axi_adc_write(rx_adc, 0x4048, tmp | NO_OS_BIT(5)); /* R1_MODE */
		axi_adc_write(rx_adc, 0x404c,
			      (phy->pdata->port_ctrl.pp_conf[2] & LVDS_MODE) ? 1 : 0); /* RATE */
	} else {
		tmp &= ~NO_OS_BIT(5);
		axi_adc_write(rx_adc, 0x4048, tmp);
		axi_adc_write(rx_adc, 0x404c,
			      (phy->pdata->port_ctrl.pp_conf[2] & LVDS_MODE) ? 3 : 1); /* RATE */
	}

#ifdef ALTERA_PLATFORM
	axiadc_write(st, 0x404c, 1);
#endif

	for (i = 0; i < num_chan; i++) {
		axi_adc_write(rx_adc, AXI_ADC_REG_CHAN_CNTRL_1(i),
			      AXI_ADC_DCFILT_OFFSET(0));
		axi_adc_write(rx_adc, AXI_ADC_REG_CHAN_CNTRL_2(i),
			      (i & 1) ? 0x00004000 : 0x40000000);
		axi_adc_write(rx_adc, AXI_ADC_REG_CHAN_CNTRL(i),
			      AXI_ADC_FORMAT_SIGNEXT | AXI_ADC_FORMAT_ENABLE |
			      AXI_ADC_ENABLE | AXI_ADC_IQCOR_ENB);
	}

	flags = 0x0;

#ifdef PLUTOSKY_RX_SAMPLE_RATE_HZ
	/* Keep max_freq nonzero: the upstream max_freq=0 path clears a tuning
	 * error before returning. Both RX and TX PN checks remain mandatory. */
	tune_frequency = phy->pdata->rx_path_clks[5];
	if (!tune_frequency) return -EINVAL;
	flags |= BE_VERBOSE;
	printf("TUNE_POLICY fixed_rate_hz=%"PRIu32" strict=1\r\n", tune_frequency);
#endif

#if PLUTOSKY_TUNE_DIAGNOSTICS
	printf("TUNE_CONFIG rx2tx2=%d channels=%"PRIu32" rx_filter=0x%02"PRIx32
	       " port1=0x%02"PRIx32" port2=0x%02"PRIx32" port3=0x%02"PRIx32"\r\n",
	       (int)rx2tx2, num_chan,
	       ad9361_spi_read(phy->spi, REG_RX_ENABLE_FILTER_CTRL),
	       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_1),
	       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_2),
	       ad9361_spi_read(phy->spi, REG_PARALLEL_PORT_CONF_3));
#endif

	axi_adc_read(rx_adc, ADI_REG_ID, &id);
#ifdef PLUTOSKY_RX_SAMPLE_RATE_HZ
	if (id != 0 || phy->pdata->dig_interface_tune_skipmode != 0) {
		printf("TUNE_POLICY_FAIL primary_id=%"PRIu32" skip_mode=%u\r\n",
		       id, (unsigned)phy->pdata->dig_interface_tune_skipmode);
		return -EINVAL;
	}
#endif
	ret = ad9361_dig_tune(phy, tune_frequency, (id) ? flags | RESTORE_DEFAULT : flags);
	if (ret < 0)
		return ret;

	if (flags & (DO_IDELAY | DO_ODELAY)) {
		ret = ad9361_dig_tune(phy, tune_frequency,
				      (id) ? flags | RESTORE_DEFAULT | BE_VERBOSE : flags | BE_VERBOSE);
		if (ret < 0)
			return ret;
	}

	ret = ad9361_set_trx_clock_chain(phy,
					 phy->pdata->rx_path_clks,
					 phy->pdata->tx_path_clks);

	ad9361_ensm_force_state(phy, ENSM_STATE_ALERT);
	ad9361_ensm_restore_prev_state(phy);

	return ret;
}
#else
/**
 * HDL loopback enable/disable.
 * @param phy The AD9361 state structure.
 * @param enable Enable/disable option.
 * @return 0 in case of success, negative error code otherwise.
 */
int32_t ad9361_hdl_loopback(struct ad9361_rf_phy *phy, bool enable)
{
	return -ENODEV;
}

/**
 * Digital tune.
 * @param phy The AD9361 state structure.
 * @param max_freq Maximum frequency.
 * @param flags Flags: BE_VERBOSE, BE_MOREVERBOSE, DO_IDELAY, DO_ODELAY.
 * @return 0 in case of success, negative error code otherwise.
 */
int32_t ad9361_dig_tune(struct ad9361_rf_phy *phy, uint32_t max_freq,
			enum dig_tune_flags flags)
{
	return 0;
}

/**
* Setup the AD9361 device.
* @param phy The AD9361 state structure.
* @return 0 in case of success, negative error code otherwise.
*/
int32_t ad9361_post_setup(struct ad9361_rf_phy *phy)
{
	return 0;
}
#endif
