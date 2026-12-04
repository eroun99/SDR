/* AD9361 internal clock/HB/analog-filter control. No FPGA DDC or FIR upload. */
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "rx_config.h"
#include "ad9361_api.h"
#include "ad9361.h"

static struct ad9361_rf_phy *radio;
static rx_config_restore_io restore_io;
static int ready, rollback_status;
static unsigned rx_mask = RX_CONFIG_MASK_RX1;
static const char *apply_stage = "IDLE", *failure_stage = "NONE";
static uint32_t failure_adc_hz, failure_fs_hz;

struct rx_profile_snapshot {
    unsigned channels, rx_mask;
    uint32_t fs_hz, rx_bw_hz, tx_bw_hz;
    uint32_t rx_clocks[6], tx_clocks[6];
    uint64_t rx_lo_hz, tx_lo_hz;
    uint8_t rx_delay, tx_delay, port_config;
};

static int fs_matches(uint32_t actual, uint32_t requested)
{
    return (actual > requested ? actual - requested : requested - actual) <=
           RX_CONFIG_FS_READBACK_TOLERANCE_HZ;
}

unsigned rx_config_channels(void)
{
    return radio && radio->pdata->rx2tx2 ? 2U : 1U;
}

unsigned rx_config_rx_mask(void)
{
    return rx_mask;
}

unsigned rx_config_active_channels(void)
{
    return rx_mask == RX_CONFIG_MASK_BOTH ? 2U : 1U;
}

static unsigned mask_chip_channels(unsigned mask)
{
    /* RX2 alone uses 2R2T mode with only the I2/Q2 lanes packed into DMA. */
    return mask == RX_CONFIG_MASK_RX1 ? 1U : 2U;
}

int rx_config_rates_valid(unsigned mask, uint32_t fs, uint32_t bw)
{
    uint32_t fs_max;
    if (mask < RX_CONFIG_MASK_RX1 || mask > RX_CONFIG_MASK_BOTH) return 0;
    fs_max = mask_chip_channels(mask) == 2 ? RX_CONFIG_2RX_FS_MAX_HZ : RX_CONFIG_FS_MAX_HZ;
    return fs >= RX_CONFIG_FS_MIN_HZ && fs <= fs_max &&
           bw >= RX_CONFIG_RF_BW_MIN_HZ && bw <= fs;
}

int rx_config_profile_valid(unsigned channels, uint32_t bw)
{
    return (channels == 1 || channels == 2) && bw >= RX_CONFIG_BW_MIN_HZ &&
           bw <= (channels == 2 ? RX_CONFIG_2RX_BW_MAX_HZ : RX_CONFIG_1RX_BW_MAX_HZ);
}

int rx_config_values_valid(uint32_t fs, uint32_t bw)
{
    /* Legacy IQC1/IQC2 streams cannot label an RX2-only payload. */
    return rx_mask != RX_CONFIG_MASK_RX2 &&
           rx_config_profile_valid(rx_config_channels(), bw) && fs_matches(fs, RX_CONFIG_FS_FOR_BW(bw));
}

int rx_config_init(struct ad9361_rf_phy *phy, rx_config_restore_io restore)
{
    uint32_t fs, bw;
    int ret;
    radio = phy;
    restore_io = restore;
    ready = 0;
    rollback_status = 0;
    rx_mask = phy && phy->pdata->rx2tx2 ? RX_CONFIG_MASK_BOTH : RX_CONFIG_MASK_RX1;
    ret = ad9361_get_rx_sampling_freq(radio, &fs);
    if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &bw);
    if (!ret && !rx_config_values_valid(fs, bw)) ret = -ERANGE;
    if (!ret) ready = 1; /* The main initializer already performed strict PN tuning. */
    return ret;
}

static int apply_settings(uint32_t fs, uint32_t rx_bw, uint32_t tx_bw,
                          const struct rx_profile_snapshot *previous, int tune,
                          unsigned channels, int reinitialize)
{
    uint32_t rx[6], tx[6], actual_fs, actual_bw;
    int ret = 0, io_ret;
    if (tune) {
        if (previous) {
            memcpy(rx, previous->rx_clocks, sizeof(rx));
            memcpy(tx, previous->tx_clocks, sizeof(tx));
        } else {
            apply_stage = "CLOCK_CALC";
            ret = ad9361_calculate_rf_clock_chain(radio, fs, radio->rate_governor, rx, tx);
            if (ret) goto done;
        }
        /* Check the result explicitly: the upstream sampling-frequency API
         * does not propagate this clock-chain setter's return value. */
        if (reinitialize || rx_config_channels() != channels) {
            memcpy(radio->pdata->rx_path_clks, rx, sizeof(rx));
            memcpy(radio->pdata->tx_path_clks, tx, sizeof(tx));
            radio->pdata->rf_rx_bandwidth_Hz = rx_bw;
            radio->pdata->rf_tx_bandwidth_Hz = tx_bw;
            apply_stage = "MODE_INIT";
            ret = ad9361_set_no_ch_mode(radio, (uint8_t)channels);
            if (ret) goto done;
        }
        apply_stage = "PORT_SET";
        ret = ad9361_spi_write(radio->spi, REG_PARALLEL_PORT_CONF_1, radio->pdata->port_ctrl.pp_conf[0]);
        if (ret) goto done;
        apply_stage = "CLOCK_SET";
        ret = ad9361_set_trx_clock_chain(radio, rx, tx);
        if (ret) goto done;
    }
    apply_stage = "RF_BW";
    ret = ad9361_update_rf_bandwidth(radio, rx_bw, tx_bw);
    if (ret) goto done;
    if (tune) {
        /* Nonzero exact rate is essential: upstream max_freq=0 hides errors. */
        apply_stage = "PN_TUNE";
        ret = ad9361_dig_tune(radio, fs, BE_VERBOSE);
        if (ret) goto done;
        apply_stage = "CLOCK_REAPPLY";
        ret = ad9361_set_trx_clock_chain(radio, rx, tx);
        if (ret) goto done;
        apply_stage = "BW_REAPPLY";
        ret = ad9361_update_rf_bandwidth(radio, rx_bw, tx_bw);
        if (ret) goto done;
    }
    apply_stage = "READBACK";
    ret = ad9361_get_rx_sampling_freq(radio, &actual_fs);
    if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &actual_bw);
    if (!ret && (!fs_matches(actual_fs, fs) || actual_bw != rx_bw)) ret = -EIO;
done:
    /* Tuning temporarily modifies AXI channels/TX selection. Restore RX lanes
     * and zero TX data on both success and failure before permitting captures. */
    io_ret = restore_io ? restore_io() : -EINVAL;
    if (!ret && io_ret) { apply_stage = "IO_RESTORE"; ret = io_ret; }
    return ret;
}

static int read_profile(struct rx_profile_snapshot *profile)
{
    int ret;

    profile->channels = rx_config_channels();
    profile->rx_mask = rx_mask;
    ret = ad9361_get_rx_sampling_freq(radio, &profile->fs_hz);
    if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &profile->rx_bw_hz);
    if (!ret) ret = ad9361_get_tx_rf_bandwidth(radio, &profile->tx_bw_hz);
    if (!ret) ret = ad9361_get_trx_path_clks(radio, profile->rx_clocks, profile->tx_clocks);
    if (!ret) ret = ad9361_get_rx_lo_freq(radio, &profile->rx_lo_hz);
    if (!ret) ret = ad9361_get_tx_lo_freq(radio, &profile->tx_lo_hz);
    if (ret) return ret;

    profile->rx_delay = radio->pdata->port_ctrl.rx_clk_data_delay;
    profile->tx_delay = radio->pdata->port_ctrl.tx_clk_data_delay;
    profile->port_config = radio->pdata->port_ctrl.pp_conf[0];
    return 0;
}

static int verify_rx_lo(uint64_t expected)
{
    uint64_t actual, difference;
    int ret = ad9361_get_rx_lo_freq(radio, &actual);
    if (ret) return ret;

    difference = actual > expected ? actual - expected : expected - actual;
    return difference <= 10U ? 0 : -EIO;
}

static int restore_profile(const struct rx_profile_snapshot *previous, int reinitialize)
{
    int ret;

    radio->pdata->port_ctrl.rx_clk_data_delay = previous->rx_delay;
    radio->pdata->port_ctrl.tx_clk_data_delay = previous->tx_delay;
    radio->pdata->port_ctrl.pp_conf[0] = previous->port_config;
    rx_mask = previous->rx_mask;
    /* ICD settings need not follow BW x 1.28: restore the measured old rate. */
    ret = apply_settings(previous->fs_hz,
                         previous->rx_bw_hz, previous->tx_bw_hz, previous, 1,
                         previous->channels, reinitialize);
    if (!ret) ret = verify_rx_lo(previous->rx_lo_hz);
    return ret;
}

/* Caller validates the request against its protocol policy. */
static int apply_profile(unsigned mask, uint32_t fs, uint32_t bw)
{
    struct rx_profile_snapshot previous = {0};
    uint32_t clocks_rx[6], clocks_tx[6];
    unsigned channels = mask_chip_channels(mask);
    int had_previous = ready;
    int ret, reinitialize;

    if (!radio) return -ENODEV;
    if (had_previous) {
        ret = read_profile(&previous);
        if (ret) {
            ready = 0;
            return ret;
        }
        if (channels == previous.channels && fs_matches(previous.fs_hz, fs) &&
            bw == previous.rx_bw_hz) {
            failure_stage = "NONE";
            if (mask == previous.rx_mask) return 0;
            /* RX1+RX2 <-> RX2 shares the 2R2T chip mode: change DMA lanes only. */
            rx_mask = mask;
            ret = restore_io ? restore_io() : -EINVAL;
            if (!ret) {
                printf("APPLIED source=lane_select rx_mask=%u rx_channels=%u\r\n",
                       rx_mask, rx_config_active_channels());
                return 0;
            }
            failure_stage = "IO_RESTORE";
            rx_mask = previous.rx_mask;
            rollback_status = restore_io ? restore_io() : -EINVAL;
            ready = rollback_status == 0;
            return ret;
        }
        /* Mode changes reset the transceiver and reload platform defaults.
         * Keep the active LOs instead of reverting to the boot frequencies. */
        radio->pdata->rx_synth_freq = previous.rx_lo_hz;
        radio->pdata->tx_synth_freq = previous.tx_lo_hz;
    }
    ready = 0;
    rx_mask = mask; /* restore_io() inside apply_settings enables these lanes. */
    reinitialize = !had_previous || channels != previous.channels;
    ret = apply_settings(fs, bw, bw, NULL,
                         reinitialize || !fs_matches(previous.fs_hz, fs),
                         channels, reinitialize);
    if (!ret) {
        apply_stage = "CLOCK_READ";
        ret = ad9361_get_trx_path_clks(radio, clocks_rx, clocks_tx);
    }
    if (!ret && had_previous) {
        apply_stage = "LO_VERIFY";
        ret = verify_rx_lo(previous.rx_lo_hz);
    }
    if (!ret) {
        failure_stage = "NONE";
        ready = 1;
        printf("APPLIED source=driver_readback fs_hz=%" PRIu32 " bw_hz=%" PRIu32
               " requested_fs_hz=%" PRIu32
               " adc_hz=%" PRIu32 " fir=off rx_mask=%u rx_channels=%u config_ready=1\r\n",
               clocks_rx[5], bw, fs, clocks_rx[1], rx_mask, rx_config_active_channels());
        return 0;
    }
    failure_stage = apply_stage;
    if (!ad9361_get_trx_path_clks(radio, clocks_rx, clocks_tx)) {
        failure_adc_hz = clocks_rx[1];
        failure_fs_hz = clocks_rx[5];
    }
    if (had_previous) {
        rollback_status = restore_profile(&previous, reinitialize);
        ready = rollback_status == 0;
    } else {
        rollback_status = -ENODATA;
    }
    printf("RX_CONFIG_FAIL fs_hz=%" PRIu32 " bw_hz=%" PRIu32
           " status=%d rollback=%d config_ready=%d\r\n", fs, bw, ret, rollback_status, ready);
    return ret;
}

static int begin_request(void)
{
    if (!radio) return -ENODEV;
    rollback_status = 0;
    failure_stage = "VALIDATE";
    failure_adc_hz = failure_fs_hz = 0;
    return 0;
}

static int apply_legacy(unsigned channels, uint32_t fs, uint32_t bw)
{
    int ret = begin_request();
    if (ret) return ret;
    /* Accept the same +-1 Hz as readback, so a STATUS fs_hz can be sent back;
     * the nominal BW-derived rate is what gets programmed. */
    if (!rx_config_profile_valid(channels, bw) || !fs_matches(fs, RX_CONFIG_FS_FOR_BW(bw))) return -ERANGE;
    return apply_profile(channels == 2 ? RX_CONFIG_MASK_BOTH : RX_CONFIG_MASK_RX1,
                         RX_CONFIG_FS_FOR_BW(bw), bw);
}

int rx_config_apply(uint32_t fs, uint32_t bw)
{
    return apply_legacy(rx_config_channels(), fs, bw);
}

int rx_config_apply_profile(unsigned channels, uint32_t bw)
{
    return apply_legacy(channels, RX_CONFIG_FS_FOR_BW(bw), bw);
}

int rx_config_apply_rates(unsigned mask, uint32_t fs, uint32_t bw)
{
    int ret = begin_request();
    if (ret) return ret;
    if (!rx_config_rates_valid(mask, fs, bw)) return -ERANGE;
    return apply_profile(mask, fs, bw);
}

int rx_config_set_lo(uint64_t requested, uint64_t *applied)
{
    uint64_t previous, actual = 0, difference;
    int ret, rollback;
    if (!radio) return -ENODEV;
    if (!ready) return -EIO;
    if (requested < RX_CONFIG_LO_MIN_HZ || requested > RX_CONFIG_LO_MAX_HZ) return -ERANGE;
    ret = ad9361_get_rx_lo_freq(radio, &previous);
    if (ret) return ret;
    ret = ad9361_set_rx_lo_freq(radio, requested);
    if (!ret) ret = ad9361_get_rx_lo_freq(radio, &actual);
    difference = actual > requested ? actual - requested : requested - actual;
    if (!ret && difference > 10U) ret = -EIO;
    if (!ret) {
        if (applied) *applied = actual;
        printf("APPLIED source=driver_readback lo_hz=%" PRIu64 "\r\n", actual);
        return 0;
    }
    rollback = ad9361_set_rx_lo_freq(radio, previous);
    printf("LO_CHANGE_FAIL status=%d rollback_status=%d previous_hz=%" PRIu64 "\r\n",
           ret, rollback, previous);
    return ret;
}

int rx_config_set_gain(unsigned gain_mode, int16_t gain_db)
{
    /* ICD: 0 manual, 1 slow attack, 2 fast attack. Driver: 0 MGC, 1 fast, 2 slow. */
    static const uint8_t driver_mode[] = {
        RF_GAIN_MGC, RF_GAIN_SLOWATTACK_AGC, RF_GAIN_FASTATTACK_AGC
    };
    unsigned ch, count;
    int ret = 0;
    if (!radio) return -ENODEV;
    if (!ready) return -EIO;
    if (gain_mode > RX_CONFIG_GAIN_FAST_ATTACK) return -EINVAL;
    count = rx_config_channels();
    for (ch = 0; ch < count && !ret; ch++) {
        uint8_t mode = 0xff;
        int32_t gain = 0;
        ret = ad9361_set_rx_gain_control_mode(radio, (uint8_t)ch, driver_mode[gain_mode]);
        if (!ret) ret = ad9361_get_rx_gain_control_mode(radio, (uint8_t)ch, &mode);
        if (!ret && mode != driver_mode[gain_mode]) ret = -EIO;
        if (!ret && gain_mode == RX_CONFIG_GAIN_MANUAL) {
            /* The driver rejects gains outside the LO-dependent table with -EINVAL. */
            ret = ad9361_set_rx_rf_gain(radio, (uint8_t)ch, gain_db);
            if (!ret) ret = ad9361_get_rx_rf_gain(radio, (uint8_t)ch, &gain);
            if (!ret && gain != gain_db) ret = -EIO;
        }
    }
    if (ret) {
        printf("GAIN_FAIL mode=%u gain_db=%d status=%d\r\n", gain_mode, gain_db, ret);
        return ret;
    }
    printf("APPLIED source=driver_readback gain_mode=%u gain_db=%d chip_channels=%u\r\n",
           gain_mode, gain_mode == RX_CONFIG_GAIN_MANUAL ? gain_db : 0, count);
    return 0;
}

int rx_config_ready(void) { return ready; }
int rx_config_rollback_status(void) { return rollback_status; }
const char *rx_config_failure_stage(void) { return failure_stage; }
uint32_t rx_config_failure_adc_hz(void) { return failure_adc_hz; }
uint32_t rx_config_failure_fs_hz(void) { return failure_fs_hz; }
