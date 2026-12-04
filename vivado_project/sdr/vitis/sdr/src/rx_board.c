/***************************************************************************//**
 *   @file   rx_board.c
 *   @brief  PlutoSky AD9361 and snapshot DMA setup.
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

/******************************************************************************/
/***************************** Include Files **********************************/
/******************************************************************************/
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "app_config.h"
#include "parameters.h"
#include "ad9361_api.h"
#include "axi_adc_core.h"
#include "axi_dac_core.h"
#include "axi_dmac.h"
#include "no_os_error.h"
#include "no_os_axi_io.h"
#include "no_os_delay.h"
#include "xilinx_spi.h"
#include "xilinx_gpio.h"
#include "xil_cache.h"
#include "rx_board.h"
#include "rx_config.h"

static struct xil_spi_init_param xil_spi_param = { .type = SPI_PS };
static struct xil_gpio_init_param xil_gpio_param = {
    .type = GPIO_PS, .device_id = GPIO_DEVICE_ID
};
#define GPIO_OPS (&xil_gpio_ops)
#define SPI_OPS (&xil_spi_ops)
#define GPIO_PARAM (&xil_gpio_param)
#define SPI_PARAM (&xil_spi_param)

static struct axi_adc_init rx_adc_init = {
    .name = "plutosky_rx1", .base = RX_CORE_BASEADDR,
    .num_channels = 2, .num_slave_channels = 2
};
static struct axi_dac_init tx_dac_init = {
    .name = "plutosky_tx", .base = TX_CORE_BASEADDR,
    .num_channels = 2, .rate = 1
};

static AD9361_InitParam default_init_param = {
	/* Device selection */
	ID_AD9361,	// dev_sel
	/* Reference Clock */
	40000000UL,	//reference_clk_rate
	/* Base Configuration */
	1,		//two_rx_two_tx_mode_enable *** adi,2rx-2tx-mode-enable
	1,		//one_rx_one_tx_mode_use_rx_num *** adi,1rx-1tx-mode-use-rx-num
	1,		//one_rx_one_tx_mode_use_tx_num *** adi,1rx-1tx-mode-use-tx-num
	1,		//frequency_division_duplex_mode_enable *** adi,frequency-division-duplex-mode-enable
	0,		//frequency_division_duplex_independent_mode_enable *** adi,frequency-division-duplex-independent-mode-enable
	0,		//tdd_use_dual_synth_mode_enable *** adi,tdd-use-dual-synth-mode-enable
	0,		//tdd_skip_vco_cal_enable *** adi,tdd-skip-vco-cal-enable
	0,		//tx_fastlock_delay_ns *** adi,tx-fastlock-delay-ns
	0,		//rx_fastlock_delay_ns *** adi,rx-fastlock-delay-ns
	0,		//rx_fastlock_pincontrol_enable *** adi,rx-fastlock-pincontrol-enable
	0,		//tx_fastlock_pincontrol_enable *** adi,tx-fastlock-pincontrol-enable
	0,		//external_rx_lo_enable *** adi,external-rx-lo-enable
	0,		//external_tx_lo_enable *** adi,external-tx-lo-enable
	5,		//dc_offset_tracking_update_event_mask *** adi,dc-offset-tracking-update-event-mask
	6,		//dc_offset_attenuation_high_range *** adi,dc-offset-attenuation-high-range
	5,		//dc_offset_attenuation_low_range *** adi,dc-offset-attenuation-low-range
	0x28,	//dc_offset_count_high_range *** adi,dc-offset-count-high-range
	0x32,	//dc_offset_count_low_range *** adi,dc-offset-count-low-range
	0,		//split_gain_table_mode_enable *** adi,split-gain-table-mode-enable
	MAX_SYNTH_FREF,	//trx_synthesizer_target_fref_overwrite_hz *** adi,trx-synthesizer-target-fref-overwrite-hz
	0,		// qec_tracking_slow_mode_enable *** adi,qec-tracking-slow-mode-enable
	/* ENSM Control */
	0,		//ensm_enable_pin_pulse_mode_enable *** adi,ensm-enable-pin-pulse-mode-enable
	0,		//ensm_enable_txnrx_control_enable *** adi,ensm-enable-txnrx-control-enable
	/* LO Control */
	2400000000UL,	//rx_synthesizer_frequency_hz *** adi,rx-synthesizer-frequency-hz
	2400000000UL,	//tx_synthesizer_frequency_hz *** adi,tx-synthesizer-frequency-hz
	1,				//tx_lo_powerdown_managed_enable *** adi,tx-lo-powerdown-managed-enable
	/* Rate & BW Control */
	{983040000, 245760000, 122880000, 61440000, 30720000, 30720000},// rx_path_clock_frequencies[6] *** adi,rx-path-clock-frequencies
	{983040000, 122880000, 122880000, 61440000, 30720000, 30720000},// tx_path_clock_frequencies[6] *** adi,tx-path-clock-frequencies
	18000000,//rf_rx_bandwidth_hz *** adi,rf-rx-bandwidth-hz
	18000000,//rf_tx_bandwidth_hz *** adi,rf-tx-bandwidth-hz
	/* RF Port Control */
	0,		//rx_rf_port_input_select *** adi,rx-rf-port-input-select
	0,		//tx_rf_port_input_select *** adi,tx-rf-port-input-select
	/* TX Attenuation Control */
	10000,	//tx_attenuation_mdB *** adi,tx-attenuation-mdB
	0,		//update_tx_gain_in_alert_enable *** adi,update-tx-gain-in-alert-enable
	/* Reference Clock Control */
	0,		//xo_disable_use_ext_refclk_enable *** adi,xo-disable-use-ext-refclk-enable
	{8, 5920},	//dcxo_coarse_and_fine_tune[2] *** adi,dcxo-coarse-and-fine-tune
	CLKOUT_DISABLE,	//clk_output_mode_select *** adi,clk-output-mode-select
	/* Gain Control */
	2,		//gc_rx1_mode *** adi,gc-rx1-mode
	2,		//gc_rx2_mode *** adi,gc-rx2-mode
	58,		//gc_adc_large_overload_thresh *** adi,gc-adc-large-overload-thresh
	4,		//gc_adc_ovr_sample_size *** adi,gc-adc-ovr-sample-size
	47,		//gc_adc_small_overload_thresh *** adi,gc-adc-small-overload-thresh
	8192,	//gc_dec_pow_measurement_duration *** adi,gc-dec-pow-measurement-duration
	0,		//gc_dig_gain_enable *** adi,gc-dig-gain-enable
	800,	//gc_lmt_overload_high_thresh *** adi,gc-lmt-overload-high-thresh
	704,	//gc_lmt_overload_low_thresh *** adi,gc-lmt-overload-low-thresh
	24,		//gc_low_power_thresh *** adi,gc-low-power-thresh
	15,		//gc_max_dig_gain *** adi,gc-max-dig-gain
	0,		//gc_use_rx_fir_out_for_dec_pwr_meas_enable *** adi,gc-use-rx-fir-out-for-dec-pwr-meas-enable
	/* Gain MGC Control */
	2,		//mgc_dec_gain_step *** adi,mgc-dec-gain-step
	2,		//mgc_inc_gain_step *** adi,mgc-inc-gain-step
	0,		//mgc_rx1_ctrl_inp_enable *** adi,mgc-rx1-ctrl-inp-enable
	0,		//mgc_rx2_ctrl_inp_enable *** adi,mgc-rx2-ctrl-inp-enable
	0,		//mgc_split_table_ctrl_inp_gain_mode *** adi,mgc-split-table-ctrl-inp-gain-mode
	/* Gain AGC Control */
	10,		//agc_adc_large_overload_exceed_counter *** adi,agc-adc-large-overload-exceed-counter
	2,		//agc_adc_large_overload_inc_steps *** adi,agc-adc-large-overload-inc-steps
	0,		//agc_adc_lmt_small_overload_prevent_gain_inc_enable *** adi,agc-adc-lmt-small-overload-prevent-gain-inc-enable
	10,		//agc_adc_small_overload_exceed_counter *** adi,agc-adc-small-overload-exceed-counter
	4,		//agc_dig_gain_step_size *** adi,agc-dig-gain-step-size
	3,		//agc_dig_saturation_exceed_counter *** adi,agc-dig-saturation-exceed-counter
	1000,	// agc_gain_update_interval_us *** adi,agc-gain-update-interval-us
	0,		//agc_immed_gain_change_if_large_adc_overload_enable *** adi,agc-immed-gain-change-if-large-adc-overload-enable
	0,		//agc_immed_gain_change_if_large_lmt_overload_enable *** adi,agc-immed-gain-change-if-large-lmt-overload-enable
	10,		//agc_inner_thresh_high *** adi,agc-inner-thresh-high
	1,		//agc_inner_thresh_high_dec_steps *** adi,agc-inner-thresh-high-dec-steps
	12,		//agc_inner_thresh_low *** adi,agc-inner-thresh-low
	1,		//agc_inner_thresh_low_inc_steps *** adi,agc-inner-thresh-low-inc-steps
	10,		//agc_lmt_overload_large_exceed_counter *** adi,agc-lmt-overload-large-exceed-counter
	2,		//agc_lmt_overload_large_inc_steps *** adi,agc-lmt-overload-large-inc-steps
	10,		//agc_lmt_overload_small_exceed_counter *** adi,agc-lmt-overload-small-exceed-counter
	5,		//agc_outer_thresh_high *** adi,agc-outer-thresh-high
	2,		//agc_outer_thresh_high_dec_steps *** adi,agc-outer-thresh-high-dec-steps
	18,		//agc_outer_thresh_low *** adi,agc-outer-thresh-low
	2,		//agc_outer_thresh_low_inc_steps *** adi,agc-outer-thresh-low-inc-steps
	1,		//agc_attack_delay_extra_margin_us; *** adi,agc-attack-delay-extra-margin-us
	0,		//agc_sync_for_gain_counter_enable *** adi,agc-sync-for-gain-counter-enable
	/* Fast AGC */
	64,		//fagc_dec_pow_measuremnt_duration ***  adi,fagc-dec-pow-measurement-duration
	260,	//fagc_state_wait_time_ns ***  adi,fagc-state-wait-time-ns
	/* Fast AGC - Low Power */
	0,		//fagc_allow_agc_gain_increase ***  adi,fagc-allow-agc-gain-increase-enable
	5,		//fagc_lp_thresh_increment_time ***  adi,fagc-lp-thresh-increment-time
	1,		//fagc_lp_thresh_increment_steps ***  adi,fagc-lp-thresh-increment-steps
	/* Fast AGC - Lock Level (Lock Level is set via slow AGC inner high threshold) */
	1,		//fagc_lock_level_lmt_gain_increase_en ***  adi,fagc-lock-level-lmt-gain-increase-enable
	5,		//fagc_lock_level_gain_increase_upper_limit ***  adi,fagc-lock-level-gain-increase-upper-limit
	/* Fast AGC - Peak Detectors and Final Settling */
	1,		//fagc_lpf_final_settling_steps ***  adi,fagc-lpf-final-settling-steps
	1,		//fagc_lmt_final_settling_steps ***  adi,fagc-lmt-final-settling-steps
	3,		//fagc_final_overrange_count ***  adi,fagc-final-overrange-count
	/* Fast AGC - Final Power Test */
	0,		//fagc_gain_increase_after_gain_lock_en ***  adi,fagc-gain-increase-after-gain-lock-enable
	/* Fast AGC - Unlocking the Gain */
	0,		//fagc_gain_index_type_after_exit_rx_mode ***  adi,fagc-gain-index-type-after-exit-rx-mode
	1,		//fagc_use_last_lock_level_for_set_gain_en ***  adi,fagc-use-last-lock-level-for-set-gain-enable
	1,		//fagc_rst_gla_stronger_sig_thresh_exceeded_en ***  adi,fagc-rst-gla-stronger-sig-thresh-exceeded-enable
	5,		//fagc_optimized_gain_offset ***  adi,fagc-optimized-gain-offset
	10,		//fagc_rst_gla_stronger_sig_thresh_above_ll ***  adi,fagc-rst-gla-stronger-sig-thresh-above-ll
	1,		//fagc_rst_gla_engergy_lost_sig_thresh_exceeded_en ***  adi,fagc-rst-gla-engergy-lost-sig-thresh-exceeded-enable
	1,		//fagc_rst_gla_engergy_lost_goto_optim_gain_en ***  adi,fagc-rst-gla-engergy-lost-goto-optim-gain-enable
	10,		//fagc_rst_gla_engergy_lost_sig_thresh_below_ll ***  adi,fagc-rst-gla-engergy-lost-sig-thresh-below-ll
	8,		//fagc_energy_lost_stronger_sig_gain_lock_exit_cnt ***  adi,fagc-energy-lost-stronger-sig-gain-lock-exit-cnt
	1,		//fagc_rst_gla_large_adc_overload_en ***  adi,fagc-rst-gla-large-adc-overload-enable
	1,		//fagc_rst_gla_large_lmt_overload_en ***  adi,fagc-rst-gla-large-lmt-overload-enable
	0,		//fagc_rst_gla_en_agc_pulled_high_en ***  adi,fagc-rst-gla-en-agc-pulled-high-enable
	0,		//fagc_rst_gla_if_en_agc_pulled_high_mode ***  adi,fagc-rst-gla-if-en-agc-pulled-high-mode
	64,		//fagc_power_measurement_duration_in_state5 ***  adi,fagc-power-measurement-duration-in-state5
	2,		//fagc_large_overload_inc_steps *** adi,fagc-adc-large-overload-inc-steps
	/* RSSI Control */
	1,		//rssi_delay *** adi,rssi-delay
	1000,	//rssi_duration *** adi,rssi-duration
	3,		//rssi_restart_mode *** adi,rssi-restart-mode
	0,		//rssi_unit_is_rx_samples_enable *** adi,rssi-unit-is-rx-samples-enable
	1,		//rssi_wait *** adi,rssi-wait
	/* Aux ADC Control */
	256,	//aux_adc_decimation *** adi,aux-adc-decimation
	40000000UL,	//aux_adc_rate *** adi,aux-adc-rate
	/* AuxDAC Control */
	1,		//aux_dac_manual_mode_enable ***  adi,aux-dac-manual-mode-enable
	0,		//aux_dac1_default_value_mV ***  adi,aux-dac1-default-value-mV
	0,		//aux_dac1_active_in_rx_enable ***  adi,aux-dac1-active-in-rx-enable
	0,		//aux_dac1_active_in_tx_enable ***  adi,aux-dac1-active-in-tx-enable
	0,		//aux_dac1_active_in_alert_enable ***  adi,aux-dac1-active-in-alert-enable
	0,		//aux_dac1_rx_delay_us ***  adi,aux-dac1-rx-delay-us
	0,		//aux_dac1_tx_delay_us ***  adi,aux-dac1-tx-delay-us
	0,		//aux_dac2_default_value_mV ***  adi,aux-dac2-default-value-mV
	0,		//aux_dac2_active_in_rx_enable ***  adi,aux-dac2-active-in-rx-enable
	0,		//aux_dac2_active_in_tx_enable ***  adi,aux-dac2-active-in-tx-enable
	0,		//aux_dac2_active_in_alert_enable ***  adi,aux-dac2-active-in-alert-enable
	0,		//aux_dac2_rx_delay_us ***  adi,aux-dac2-rx-delay-us
	0,		//aux_dac2_tx_delay_us ***  adi,aux-dac2-tx-delay-us
	/* Temperature Sensor Control */
	256,	//temp_sense_decimation *** adi,temp-sense-decimation
	1000,	//temp_sense_measurement_interval_ms *** adi,temp-sense-measurement-interval-ms
	0xCE,	//temp_sense_offset_signed *** adi,temp-sense-offset-signed
	1,		//temp_sense_periodic_measurement_enable *** adi,temp-sense-periodic-measurement-enable
	/* Control Out Setup */
	0xFF,	//ctrl_outs_enable_mask *** adi,ctrl-outs-enable-mask
	0,		//ctrl_outs_index *** adi,ctrl-outs-index
	/* External LNA Control */
	0,		//elna_settling_delay_ns *** adi,elna-settling-delay-ns
	0,		//elna_gain_mdB *** adi,elna-gain-mdB
	0,		//elna_bypass_loss_mdB *** adi,elna-bypass-loss-mdB
	0,		//elna_rx1_gpo0_control_enable *** adi,elna-rx1-gpo0-control-enable
	0,		//elna_rx2_gpo1_control_enable *** adi,elna-rx2-gpo1-control-enable
	0,		//elna_gaintable_all_index_enable *** adi,elna-gaintable-all-index-enable
	/* Digital Interface Control */
	0,		//digital_interface_tune_skip_mode *** adi,digital-interface-tune-skip-mode
	0,		//digital_interface_tune_fir_disable *** adi,digital-interface-tune-fir-disable
	1,		//pp_tx_swap_enable *** adi,pp-tx-swap-enable
	1,		//pp_rx_swap_enable *** adi,pp-rx-swap-enable
	0,		//tx_channel_swap_enable *** adi,tx-channel-swap-enable
	0,		//rx_channel_swap_enable *** adi,rx-channel-swap-enable
	1,		//rx_frame_pulse_mode_enable *** adi,rx-frame-pulse-mode-enable
	0,		//two_t_two_r_timing_enable *** adi,2t2r-timing-enable
	0,		//invert_data_bus_enable *** adi,invert-data-bus-enable
	0,		//invert_data_clk_enable *** adi,invert-data-clk-enable
	0,		//fdd_alt_word_order_enable *** adi,fdd-alt-word-order-enable
	0,		//invert_rx_frame_enable *** adi,invert-rx-frame-enable
	0,		//fdd_rx_rate_2tx_enable *** adi,fdd-rx-rate-2tx-enable
	0,		//swap_ports_enable *** adi,swap-ports-enable
	0,		//single_data_rate_enable *** adi,single-data-rate-enable
	1,		//lvds_mode_enable *** adi,lvds-mode-enable
	0,		//half_duplex_mode_enable *** adi,half-duplex-mode-enable
	0,		//single_port_mode_enable *** adi,single-port-mode-enable
	0,		//full_port_enable *** adi,full-port-enable
	0,		//full_duplex_swap_bits_enable *** adi,full-duplex-swap-bits-enable
	0,		//delay_rx_data *** adi,delay-rx-data
	0,		//rx_data_clock_delay *** adi,rx-data-clock-delay
	4,		//rx_data_delay *** adi,rx-data-delay
	7,		//tx_fb_clock_delay *** adi,tx-fb-clock-delay
	0,		//tx_data_delay *** adi,tx-data-delay
#ifdef ALTERA_PLATFORM
	300,	//lvds_bias_mV *** adi,lvds-bias-mV
#else
	150,	//lvds_bias_mV *** adi,lvds-bias-mV
#endif
	1,		//lvds_rx_onchip_termination_enable *** adi,lvds-rx-onchip-termination-enable
	0,		//rx1rx2_phase_inversion_en *** adi,rx1-rx2-phase-inversion-enable
	0xFF,	//lvds_invert1_control *** adi,lvds-invert1-control
	0x0F,	//lvds_invert2_control *** adi,lvds-invert2-control
	/* GPO Control */
	0,		//gpo_manual_mode_enable *** adi,gpo-manual-mode-enable
	0,		//gpo_manual_mode_enable_mask *** adi,gpo-manual-mode-enable-mask
	0,		//gpo0_inactive_state_high_enable *** adi,gpo0-inactive-state-high-enable
	0,		//gpo1_inactive_state_high_enable *** adi,gpo1-inactive-state-high-enable
	0,		//gpo2_inactive_state_high_enable *** adi,gpo2-inactive-state-high-enable
	0,		//gpo3_inactive_state_high_enable *** adi,gpo3-inactive-state-high-enable
	0,		//gpo0_slave_rx_enable *** adi,gpo0-slave-rx-enable
	0,		//gpo0_slave_tx_enable *** adi,gpo0-slave-tx-enable
	0,		//gpo1_slave_rx_enable *** adi,gpo1-slave-rx-enable
	0,		//gpo1_slave_tx_enable *** adi,gpo1-slave-tx-enable
	0,		//gpo2_slave_rx_enable *** adi,gpo2-slave-rx-enable
	0,		//gpo2_slave_tx_enable *** adi,gpo2-slave-tx-enable
	0,		//gpo3_slave_rx_enable *** adi,gpo3-slave-rx-enable
	0,		//gpo3_slave_tx_enable *** adi,gpo3-slave-tx-enable
	0,		//gpo0_rx_delay_us *** adi,gpo0-rx-delay-us
	0,		//gpo0_tx_delay_us *** adi,gpo0-tx-delay-us
	0,		//gpo1_rx_delay_us *** adi,gpo1-rx-delay-us
	0,		//gpo1_tx_delay_us *** adi,gpo1-tx-delay-us
	0,		//gpo2_rx_delay_us *** adi,gpo2-rx-delay-us
	0,		//gpo2_tx_delay_us *** adi,gpo2-tx-delay-us
	0,		//gpo3_rx_delay_us *** adi,gpo3-rx-delay-us
	0,		//gpo3_tx_delay_us *** adi,gpo3-tx-delay-us
	/* Tx Monitor Control */
	37000,	//low_high_gain_threshold_mdB *** adi,txmon-low-high-thresh
	0,		//low_gain_dB *** adi,txmon-low-gain
	24,		//high_gain_dB *** adi,txmon-high-gain
	0,		//tx_mon_track_en *** adi,txmon-dc-tracking-enable
	0,		//one_shot_mode_en *** adi,txmon-one-shot-mode-enable
	511,	//tx_mon_delay *** adi,txmon-delay
	8192,	//tx_mon_duration *** adi,txmon-duration
	2,		//tx1_mon_front_end_gain *** adi,txmon-1-front-end-gain
	2,		//tx2_mon_front_end_gain *** adi,txmon-2-front-end-gain
	48,		//tx1_mon_lo_cm *** adi,txmon-1-lo-cm
	48,		//tx2_mon_lo_cm *** adi,txmon-2-lo-cm
	/* GPIO definitions */
	{
		.number = -1,
		.platform_ops = GPIO_OPS,
		.extra = GPIO_PARAM
	},		//gpio_resetb *** reset-gpios
	/* MCS Sync */
	{
		.number = -1,
		.platform_ops = GPIO_OPS,
		.extra = GPIO_PARAM
	},		//gpio_sync *** sync-gpios

	{
		.number = -1,
		.platform_ops = GPIO_OPS,
		.extra = GPIO_PARAM
	},		//gpio_cal_sw1 *** cal-sw1-gpios

	{
		.number = -1,
		.platform_ops = GPIO_OPS,
		.extra = GPIO_PARAM
	},		//gpio_cal_sw2 *** cal-sw2-gpios

	{
		.device_id = SPI_DEVICE_ID,
		.mode = NO_OS_SPI_MODE_1,
		.chip_select = SPI_CS,
		.platform_ops = SPI_OPS,
		.extra = SPI_PARAM
	},

	/* External LO clocks */
	NULL,	//(*ad9361_rfpll_ext_recalc_rate)()
	NULL,	//(*ad9361_rfpll_ext_round_rate)()
	NULL,	//(*ad9361_rfpll_ext_set_rate)()
#ifndef AXI_ADC_NOT_PRESENT
	&rx_adc_init,	// *rx_adc_init
	&tx_dac_init,   // *tx_dac_init
#endif
};


/* Each complex RX1 sample is {int16 I, int16 Q}. Visible in the debugger. */
int16_t g_rx_iq[RX_CAPTURE_SAMPLES * 2] __attribute__((aligned(1024)));
volatile uint32_t g_capture_count;
/* DMA target: discarded FIFO drain, then the samples copied to g_rx_iq. */
static uint8_t snapshot_dma[RX_SNAPSHOT_DISCARD_BYTES + sizeof(g_rx_iq)] __attribute__((aligned(1024)));
static struct ad9361_rf_phy *rx_phy;
static struct axi_dmac *rx_dmac;

static int fail(const char *stage, int status)
{
    printf("FAIL stage=%s status=%d\r\n", stage, status);
    return status ? status : -EIO;
}

static void mute_tx(void)
{
    /* Register-only descriptor: no DDS initialization and no TX DMA. */
    struct axi_dac tx = { .base = TX_CORE_BASEADDR, .num_channels = 4 };
    axi_dac_set_datasel(&tx, -1, AXI_DAC_DATA_SEL_ZERO);
}

static int check_spi(void)
{
    struct no_os_gpio_desc *reset = NULL;
    struct no_os_spi_desc *spi = NULL;
    int ret, product, i;

    ret = no_os_gpio_get(&reset, &default_init_param.gpio_resetb);
    if (ret) return ret;
    ret = no_os_gpio_direction_output(reset, 0);
    if (ret) goto done;
    no_os_mdelay(10);
    ret = no_os_gpio_set_value(reset, 1);
    if (ret) goto done;
    no_os_mdelay(10);
    ret = no_os_spi_init(&spi, &default_init_param.spi_param);
    if (ret) goto done;
    for (i = 0; i < 3; i++) {
        product = ad9361_spi_read(spi, REG_PRODUCT_ID);
        printf("SPI_PRODUCT_ID[%d]=0x%02x\r\n", i, product);
        if (product < 0 || (product & PRODUCT_ID_MASK) != PRODUCT_ID_9361) {
            ret = -ENODEV;
            break;
        }
    }
done:
    if (spi) no_os_spi_remove(spi);
    no_os_gpio_remove(reset);
    return ret;
}

static int enable_rx_channels(void)
{
    uint32_t ch, value;
    int ret;
    /* HDL lanes are I1,Q1,I2,Q2. 1R1T carries RX1 on lanes 0/1. In 2R2T,
     * rx_mask selects RX1 (0/1) and/or RX2 (2/3); cpack packs only enabled lanes. */
    unsigned mask = rx_phy->pdata->rx2tx2 ? rx_config_rx_mask() : RX_CONFIG_MASK_RX1;
    if (!rx_phy->pdata->rx2tx2 && rx_config_rx_mask() != RX_CONFIG_MASK_RX1) return -EINVAL;
    for (ch = 0; ch < 4; ch++) {
        ret = axi_adc_read(rx_phy->rx_adc, AXI_ADC_REG_CHAN_CNTRL(ch), &value);
        if (ret) return ret;
        value &= ~AXI_ADC_ENABLE;
        if (mask & (1U << (ch / 2U))) value |= AXI_ADC_ENABLE;
        ret = axi_adc_write(rx_phy->rx_adc, AXI_ADC_REG_CHAN_CNTRL(ch), value);
        if (ret) return ret;
    }
    return 0;
}

int rx_board_init(struct ad9361_rf_phy **phy, struct axi_dmac **dma)
{
    const uint32_t rx_clks[6] = {
        819200000, 204800000, 102400000, 51200000, 25600000, 25600000
    };
    const uint32_t tx_clks[6] = {
        819200000, 102400000, 102400000, 51200000, 25600000, 25600000
    };
    struct axi_dmac_init dma_init = {
        .name = "rx_dma", .base = CF_AD9361_RX_DMA_BASEADDR,
        .irq_option = IRQ_DISABLED
    };
    uint32_t version, fs, bw, control;
    uint64_t lo;
    int ret;

    default_init_param.reference_clk_rate = BOARD_REFERENCE_HZ;
    default_init_param.two_rx_two_tx_mode_enable = 0;
    default_init_param.one_rx_one_tx_mode_use_rx_num = 1;
    default_init_param.one_rx_one_tx_mode_use_tx_num = 1;
    default_init_param.rx_synthesizer_frequency_hz = RX_DEFAULT_LO_HZ;
    default_init_param.tx_synthesizer_frequency_hz = RX_DEFAULT_LO_HZ;
    memcpy(default_init_param.rx_path_clock_frequencies, rx_clks, sizeof(rx_clks));
    memcpy(default_init_param.tx_path_clock_frequencies, tx_clks, sizeof(tx_clks));
    default_init_param.rf_rx_bandwidth_hz = RX_RF_BANDWIDTH_HZ;
    default_init_param.rf_tx_bandwidth_hz = RX_RF_BANDWIDTH_HZ;
    default_init_param.tx_attenuation_mdB = 89750;
    default_init_param.gpio_resetb.number = GPIO_RESET_PIN;
    default_init_param.spi_param.max_speed_hz = BOARD_SPI_MAX_HZ;

    ret = check_spi();
    if (ret) return fail("SPI_PREFLIGHT", ret);
    ret = no_os_axi_io_read(RX_CORE_BASEADDR, 0, &version);
    if (ret || version == 0 || version == UINT32_MAX)
        return fail("AXI_CORE_VERSION", -ENODEV);
    printf("AXI_AD9361_VERSION=0x%08" PRIx32 "\r\n", version);
    mute_tx();
    printf("AD9361_INIT_BEGIN reference_hz=%u mode=1R1T rx=RX1 LVDS=1\r\n",
           BOARD_REFERENCE_HZ);
    ret = ad9361_init(&rx_phy, &default_init_param);
    if (ret || !rx_phy) return fail("AD9361_INIT", ret);
    mute_tx();
    /* Do not load the example band-pass FIR. Use the configured HB stages
     * with FIR bypass for the initial wideband receive checkpoint. */
    ret = ad9361_set_rx_fir_en_dis(rx_phy, 0);
    if (ret) return fail("FIR_BYPASS", ret);
    ret = ad9361_set_rx_sampling_freq(rx_phy, RX_SAMPLE_RATE_HZ);
    if (ret) return fail("SET_FS", ret);
    ret = ad9361_set_rx_rf_bandwidth(rx_phy, RX_RF_BANDWIDTH_HZ);
    if (ret) return fail("SET_BW", ret);
    ret = ad9361_set_en_state_machine_mode(rx_phy, ENSM_MODE_FDD);
    if (ret) return fail("ENSM_FDD", ret);
    ret = enable_rx_channels();
    if (ret) return fail("RX1_CHANNELS", ret);
    ret = ad9361_get_rx_sampling_freq(rx_phy, &fs);
    if (ret) return fail("GET_FS", ret);
    ret = ad9361_get_rx_rf_bandwidth(rx_phy, &bw);
    if (ret) return fail("GET_BW", ret);
    ret = ad9361_get_rx_lo_freq(rx_phy, &lo);
    if (ret) return fail("GET_LO", ret);
    ret = axi_adc_read(rx_phy->rx_adc, AXI_ADC_REG_CNTRL, &control);
    if (ret) return fail("GET_R1_MODE", ret);
    printf("APPLIED source=driver_readback rx=RX1 fs_hz=%" PRIu32
           " bw_hz=%" PRIu32 " lo_hz=%" PRIu64 " r1_mode=%u fir=off\r\n",
           fs, bw, lo, !!(control & AXI_ADC_R1_MODE));
    if ((fs > RX_SAMPLE_RATE_HZ ? fs - RX_SAMPLE_RATE_HZ : RX_SAMPLE_RATE_HZ - fs) >
            RX_CONFIG_FS_READBACK_TOLERANCE_HZ ||
        bw != RX_RF_BANDWIDTH_HZ || !(control & AXI_ADC_R1_MODE))
        return fail("SETTING_READBACK", -EIO);
    ret = axi_dmac_init(&rx_dmac, &dma_init);
    if (ret) return fail("RX_DMA_INIT", ret);
    if (rx_dmac->direction != DMA_DEV_TO_MEM ||
        sizeof(snapshot_dma) - 1 > rx_dmac->max_length)
        return fail("RX_DMA_CAPS", -EINVAL);

    *phy = rx_phy;
    *dma = rx_dmac;
    return 0;
}

int rx_board_restore_io(void)
{
    uint32_t control;
    int ret;
    mute_tx();
    rx_phy->rx_adc->num_channels = rx_phy->pdata->rx2tx2 ? 4U : 2U;
    ret = enable_rx_channels();
    if (!ret) ret = axi_adc_read(rx_phy->rx_adc, AXI_ADC_REG_CNTRL, &control);
    if (!ret && !!(control & AXI_ADC_R1_MODE) != !rx_phy->pdata->rx2tx2) ret = -EIO;
    return ret;
}

int rx_board_capture_snapshot(void)
{
    struct axi_dma_transfer transfer = {
        .size = sizeof(snapshot_dma), .cyclic = NO,
        .dest_addr = (uint32_t)(uintptr_t)snapshot_dma
    };
    int ret;
    axi_dmac_transfer_stop(rx_dmac);
    axi_dmac_write(rx_dmac, AXI_DMAC_REG_IRQ_PENDING,
                   AXI_DMAC_IRQ_SOT | AXI_DMAC_IRQ_EOT);
    Xil_DCacheFlushRange((INTPTR)snapshot_dma, sizeof(snapshot_dma));
    ret = axi_dmac_transfer_start(rx_dmac, &transfer);
    if (ret) return ret;
    ret = axi_dmac_transfer_wait_completion(rx_dmac, RX_DMA_TIMEOUT_MS);
    axi_dmac_transfer_stop(rx_dmac);
    if (ret) return ret;
    Xil_DCacheInvalidateRange((INTPTR)snapshot_dma, sizeof(snapshot_dma));
    /* One continuous transfer: the kept samples have no internal gap. */
    memcpy(g_rx_iq, snapshot_dma + RX_SNAPSHOT_DISCARD_BYTES, sizeof(g_rx_iq));
    g_capture_count++;
    printf("CAPTURE snapshot=%" PRIu32 " samples=%u bytes=%u rx_mask=%u rx_channels=%u I0=%d Q0=%d\r\n",
           g_capture_count, RX_CAPTURE_SAMPLES / rx_config_active_channels(), (unsigned)sizeof(g_rx_iq),
           rx_config_rx_mask(), rx_config_active_channels(),
           g_rx_iq[0], g_rx_iq[1]);
    return 0;
}

int rx_board_provide_snapshot(const int16_t **iq, uint32_t *samples, uint32_t *sequence)
{
    int ret = rx_board_capture_snapshot();
    if (ret) return ret;
    *iq = g_rx_iq;
    *samples = RX_CAPTURE_SAMPLES / rx_config_active_channels();
    *sequence = g_capture_count;
    return 0;
}
