#ifndef SDR_RX_CONFIG_H
#define SDR_RX_CONFIG_H
#include <stdint.h>
struct ad9361_rf_phy;
#define RX_CONFIG_FS_MIN_HZ 2560000U
#define RX_CONFIG_FS_MAX_HZ 25600000U
/* Two-channel chip mode (ICD ch_mask 2 or 3): 102.4 MB/s at 2 x 12.8 MSPS. */
#define RX_CONFIG_2RX_FS_MAX_HZ 12800000U
/* Legacy 5001 SET_RX/SET_RF policy: FIR bypass, Fs = ceil(BW * 1.28). */
#define RX_CONFIG_BW_MIN_HZ 2000000U
#define RX_CONFIG_1RX_BW_MAX_HZ 20000000U
#define RX_CONFIG_2RX_BW_MAX_HZ 10000000U
/* ICD CONFIG policy: Fs and RF BW are independent, 200 kHz <= BW <= Fs. */
#define RX_CONFIG_RF_BW_MIN_HZ 200000U
#define RX_CONFIG_LO_MIN_HZ UINT64_C(70000000)
#define RX_CONFIG_LO_MAX_HZ UINT64_C(6000000000)
#define RX_CONFIG_FS_READBACK_TOLERANCE_HZ 1U
#define RX_CONFIG_FS_FOR_BW(bw) ((uint32_t)(((uint64_t)(bw) * 32U + 24U) / 25U))
/* RX selection bits, identical to ICD ch_mask: 1=RX1, 2=RX2, 3=RX1+RX2. */
#define RX_CONFIG_MASK_RX1 1U
#define RX_CONFIG_MASK_RX2 2U
#define RX_CONFIG_MASK_BOTH 3U
/* ICD gain_mode values (not the AD9361 driver enum, whose 1/2 are swapped). */
#define RX_CONFIG_GAIN_MANUAL 0U
#define RX_CONFIG_GAIN_SLOW_ATTACK 1U
#define RX_CONFIG_GAIN_FAST_ATTACK 2U
int rx_config_profile_valid(unsigned channels, uint32_t bw);
/* AD9361 chip channel mode: 1 (1R1T) or 2 (2R2T). */
unsigned rx_config_channels(void);
/* Selected RX inputs and the number of channels present in DMA data. */
unsigned rx_config_rx_mask(void);
unsigned rx_config_active_channels(void);
int rx_config_apply_profile(unsigned channels, uint32_t bw);
typedef int (*rx_config_restore_io)(void);
/* Legacy policy check of the active settings; false while RX2-only is selected. */
int rx_config_values_valid(uint32_t fs, uint32_t bw);
/* ICD policy check for a requested ch_mask/Fs/BW. */
int rx_config_rates_valid(unsigned rx_mask, uint32_t fs, uint32_t bw);
int rx_config_init(struct ad9361_rf_phy *phy, rx_config_restore_io restore);
/* Main-loop only. Caller must close the data session and stop the RX DMA. */
int rx_config_apply(uint32_t fs, uint32_t bw);
int rx_config_apply_rates(unsigned rx_mask, uint32_t fs, uint32_t bw);
int rx_config_set_lo(uint64_t requested, uint64_t *applied);
int rx_config_set_gain(unsigned gain_mode, int16_t gain_db);
int rx_config_ready(void);
int rx_config_rollback_status(void);
const char *rx_config_failure_stage(void);
uint32_t rx_config_failure_adc_hz(void);
uint32_t rx_config_failure_fs_hz(void);
#endif
