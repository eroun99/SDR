"""Run with Linux/WSL Python + GCC; executes the actual tuner using mock I/O."""
from pathlib import Path
import subprocess
import tempfile

app = Path(__file__).resolve().parents[1]
drivers = app / 'src/no-OS'
rf_source = (drivers / 'ad9361.c').read_text()
start = rf_source.index('int32_t ad9361_find_opt(')
brace = rf_source.index('{', start)
depth, end = 1, brace + 1
while depth:
    depth += (rf_source[end] == '{') - (rf_source[end] == '}')
    end += 1
actual_find_opt = rf_source[start:end]
start = rf_source.index('int32_t ad9361_bist_prbs(')
brace = rf_source.index('{', start)
depth, end = 1, brace + 1
while depth:
    depth += (rf_source[end] == '{') - (rf_source[end] == '}')
    end += 1
actual_bist_prbs = rf_source[start:end]

harness = r'''
#include <assert.h>
#include "ad9361_conv.c"
static uint8_t registers[0x400];
static uint32_t current_rate, rate_calls, expected_rate;
static int failure, phase_tx;
static uint32_t seen[2][256];
static int final_verify_failed;

uint32_t clk_get_rate(struct ad9361_rf_phy *phy, struct refclk_scale *scale)
{ (void)phy; (void)scale; return current_rate; }
int32_t ad9361_set_trx_clock_chain_freq(struct ad9361_rf_phy *phy, uint32_t rate)
{
    (void)phy;
    assert(rate == expected_rate);
    rate_calls++;
    if (failure == 4) return -ETIMEDOUT;
    current_rate = rate;
    return 0;
}
int32_t ad9361_spi_read(struct no_os_spi_desc *spi, uint32_t reg)
{ (void)spi; return registers[reg]; }
int32_t ad9361_spi_write(struct no_os_spi_desc *spi, uint32_t reg, uint32_t val)
{ (void)spi; registers[reg] = val; return 0; }
void no_os_mdelay(uint32_t ms) { (void)ms; }
void ad9361_ensm_force_state(struct ad9361_rf_phy *phy, uint8_t state)
{ (void)phy; (void)state; }
void ad9361_ensm_restore_state(struct ad9361_rf_phy *phy, uint8_t state)
{ (void)phy; (void)state; }
uint8_t ad9361_ensm_get_state(struct ad9361_rf_phy *phy)
{ (void)phy; return ENSM_STATE_FDD; }
int32_t ad9361_set_ensm_mode(struct ad9361_rf_phy *phy, bool fdd, bool pins)
{ (void)phy; (void)fdd; (void)pins; return 0; }
int32_t ad9361_tx_mute(struct ad9361_rf_phy *phy, uint32_t state)
{ (void)phy; (void)state; return 0; }
/* BIST_PRBS_FROM_ACTUAL_DRIVER */
int32_t ad9361_bist_loopback(struct ad9361_rf_phy *phy, int32_t mode)
{ phy->bist_loopback_mode = mode; phase_tx = mode == 1; return 0; }
int32_t axi_adc_write(struct axi_adc *adc, uint32_t reg, uint32_t value)
{ (void)adc; (void)reg; (void)value; return 0; }
int32_t axi_adc_read(struct axi_adc *adc, uint32_t reg, uint32_t *value)
{
    uint8_t delay = registers[phase_tx ? REG_TX_CLOCK_DATA_DELAY : REG_RX_CLOCK_DATA_DELAY];
    int pass = (delay >> 4) == 0 && (delay & 15) >= 4 && (delay & 15) <= 11;
    (void)adc;
    if (reg == AXI_ADC_REG_STATUS) seen[phase_tx][delay]++;
    if ((failure==6 && !phase_tx) || (failure==7 && phase_tx) || (failure==8 && !phase_tx)) {
        pass=(delay>>4)>=6 && (delay>>4)<=10 && (delay&15)>=3 && (delay&15)<=7;
        if(failure==8 && delay==0x85 && seen[phase_tx][delay]>=2) final_verify_failed=1;
        if(failure==8 && final_verify_failed) pass=0;
    }
    if ((failure==9 || failure==10) && !phase_tx)
        pass=(registers[REG_PARALLEL_PORT_CONF_1]&INVERT_DATA_CLK) &&
             (delay>>4)>=6 && (delay>>4)<=10 && (delay&15)>=3 && (delay&15)<=7;
    if(failure==10 && phase_tx) pass=0;
    if(failure==11 && !phase_tx)
        pass=!(registers[REG_PARALLEL_PORT_CONF_1]&INVERT_DATA_CLK) &&
             (delay>>4)==0 && (delay&15)>=4 && (delay&15)<=11;
    if ((failure == 1 && !phase_tx) || (failure == 2 && phase_tx)) pass = 0;
    if (reg == AXI_ADC_REG_STATUS) *value = failure == 3 ? 0 : AXI_ADC_STATUS;
    else if (reg >= AXI_ADC_REG_CHAN_STATUS(0) && reg <= AXI_ADC_REG_CHAN_STATUS(3) &&
             (reg-AXI_ADC_REG_CHAN_STATUS(0))%0x40==0)
        *value = pass && !(failure==5 && reg>=AXI_ADC_REG_CHAN_STATUS(2)) ? 0 : AXI_ADC_PN_OOS;
    else if (reg == 0x4000) *value = PCORE_VERSION(10,3,0);
    else *value = 0;
    return 0;
}
int32_t axi_adc_set_pnsel(struct axi_adc *adc, uint32_t ch, enum axi_adc_pn_sel sel)
{ (void)adc; (void)ch; (void)sel; return 0; }
void axi_adc_idelay_set(struct axi_adc *adc, uint32_t lane, uint32_t val)
{ (void)adc; (void)lane; (void)val; }

/* FIND_OPT_FROM_ACTUAL_DRIVER */

int main(void)
{
    int scenario, ret, rate, channels;
    const uint32_t rates[]={2560000,3200000,5120000,6400000,12800000,25600000};
    struct ad9361_phy_platform_data pdata = {0};
    struct axiadc_chip_info chip = { .num_channels = 2 };
    struct axiadc_converter converter = { .chip_info = &chip };
    struct axi_adc adc = {0};
    struct ad9361_rf_phy phy = { .pdata = &pdata, .adc_conv = &converter, .rx_adc = &adc };
    pdata.fdd = true;
    pdata.port_ctrl.pp_conf[2] = LVDS_MODE;
    for(channels=2;channels<=4;channels+=2) for(rate=0;rate<6;rate++) for (scenario = 0; scenario < 12; scenario++) {
        if(scenario==5 && channels==2) continue;
        chip.num_channels=channels;pdata.rx2tx2=channels==4;
        failure = scenario;
        phase_tx = 0;
        current_rate = expected_rate = rates[rate];
        rate_calls = 0;
        memset(registers,0,sizeof(registers));
        memset(seen,0,sizeof(seen));
        final_verify_failed=0;
        phy.bist_config=0;
        phy.bist_prbs_mode=BIST_DISABLE;
        phy.bist_loopback_mode=0;
        pdata.port_ctrl.pp_conf[0]=scenario==11 ? INVERT_DATA_CLK : 0;
        registers[REG_PARALLEL_PORT_CONF_1]=pdata.port_ctrl.pp_conf[0];
        pdata.port_ctrl.rx_clk_data_delay = 0x04;
        pdata.port_ctrl.tx_clk_data_delay = 0x70;
        ret = ad9361_dig_tune(&phy, expected_rate, 0);
        assert(registers[REG_BIST_CONFIG] == 0);
        assert(phy.bist_config == 0 && phy.bist_prbs_mode == BIST_DISABLE);
        assert(phy.bist_loopback_mode == 0);
        if (scenario == 0 || scenario == 6 || scenario == 7 || scenario == 9 || scenario == 11) {
            assert(ret == 0 && rate_calls == 2);
            assert(pdata.port_ctrl.rx_clk_data_delay == (scenario==6 || scenario==9 ? 0x85 : scenario==11 ? 4 : 8));
            assert(pdata.port_ctrl.tx_clk_data_delay == (scenario==7 ? 0x85 : 8));
            assert(pdata.port_ctrl.pp_conf[0] == (scenario==9 ? INVERT_DATA_CLK : 0));
            assert(registers[REG_PARALLEL_PORT_CONF_1]==pdata.port_ctrl.pp_conf[0]);
        } else {
            assert(ret == (scenario == 4 ? -ETIMEDOUT : -EIO));
            assert(rate_calls == (scenario == 2 || scenario==10 ? 2U : 1U));
            assert(pdata.port_ctrl.pp_conf[0]==0 && registers[REG_PARALLEL_PORT_CONF_1]==0);
            if (scenario != 4) {
                assert(registers[REG_RX_CLOCK_DATA_DELAY] == 0x04);
                assert(registers[REG_TX_CLOCK_DATA_DELAY] == 0x70);
            }
        }
        /* A successful rollback/retry after RX failure must not restore PRBS. */
        failure=0;
        assert(ad9361_dig_tune(&phy, expected_rate, 0)==0);
        assert(registers[REG_BIST_CONFIG] == 0);
        assert(phy.bist_config == 0 && phy.bist_prbs_mode == BIST_DISABLE);
    }
    /* Explicit BIST users keep their original mode/config, including analysis. */
    failure=0;expected_rate=current_rate=12800000;
    for(scenario=BIST_DISABLE;scenario<=BIST_INJ_RX;scenario++) {
        uint32_t saved_bist;
        char analysis[2048];
        ad9361_bist_prbs(&phy,(enum ad9361_bist_mode)scenario);
        saved_bist=phy.bist_config;
        assert(ad9361_dig_tune(&phy,expected_rate,0)==0);
        assert(registers[REG_BIST_CONFIG]==saved_bist && phy.bist_config==(int32_t)saved_bist);
        assert(phy.bist_prbs_mode==(enum ad9361_bist_mode)scenario);
        assert(ad9361_dig_interface_timing_analysis(&phy,analysis,sizeof(analysis))>0);
        assert(registers[REG_BIST_CONFIG]==saved_bist && phy.bist_config==(int32_t)saved_bist);
        assert(phy.bist_prbs_mode==(enum ad9361_bist_mode)scenario);
    }
    puts("FIXED_RATE_TUNING_TEST_PASS scenarios=138 retries=138 clock_polarity_both_directions/TX_fail_restores_polarity/full_RX/full_TX/final_verify_fail/BIST_restore/RX2_fail/clock_fail");
    return 0;
}
'''.replace('/* FIND_OPT_FROM_ACTUAL_DRIVER */', actual_find_opt).replace('/* BIST_PRBS_FROM_ACTUAL_DRIVER */', actual_bist_prbs)
with tempfile.TemporaryDirectory(prefix='sdr-fixed-tune-') as directory:
    temp = Path(directory)
    source = temp / 'test.c'
    executable = temp / 'test'
    source.write_text(harness)
    subprocess.run(['gcc', '-std=gnu11', '-O1', '-ffunction-sections', '-fdata-sections',
                    '-I'+str(drivers), '-I'+str(app/'src'), str(source),
                    '-Wl,--gc-sections', '-o', str(executable)], check=True)
    subprocess.run([str(executable)], check=True)
