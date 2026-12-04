"""WSL/Linux GCC: actual RX transaction and ADI clock calculation; mock RF I/O."""
from pathlib import Path
import subprocess
import tempfile

app = Path(__file__).resolve().parents[1]
drivers = app / 'src/no-OS'
source = (drivers / 'ad9361.c').read_text()
start = source.index('int32_t ad9361_calculate_rf_clock_chain(')
brace = source.index('{', start)
depth, end = 1, brace + 1
while depth:
    depth += (source[end] == '{') - (source[end] == '}')
    end += 1
clock_model = source[start:end].replace('ad9361_calculate_rf_clock_chain', 'model_calculate')

harness = r'''
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "ad9361.h"
#include "ad9361_api.h"
#include "rx_config.h"
/* ACTUAL_ADI_CLOCK_MODEL */
static struct ad9361_phy_platform_data pdata;
static struct ad9361_rf_phy phy;
static uint32_t rx[6],tx[6],bw,txbw;
static int sets,tunes,filters,restores,calculates,fault,mode_calls;
static int readback_delta;
static uint64_t lo=1000000000ULL;
static const uint32_t target=12800000;
int32_t ad9361_spi_write(struct no_os_spi_desc *s,uint32_t reg,uint32_t value) {
  (void)s;assert(reg==REG_PARALLEL_PORT_CONF_1);assert(value==pdata.port_ctrl.pp_conf[0]);return 0;
}
int32_t ad9361_calculate_rf_clock_chain(struct ad9361_rf_phy *p,uint32_t fs,uint32_t g,uint32_t *r,uint32_t *t) {
  calculates++;
  if(fault==1 && fs==target) return -EINVAL;
  return model_calculate(p,fs,g,r,t);
}
int32_t ad9361_set_trx_clock_chain(struct ad9361_rf_phy *p,uint32_t *r,uint32_t *t) {
  (void)p;sets++;
  if((fault==2 && sets==1) || (fault==8 && sets==2)) return -ETIMEDOUT;
  memcpy(rx,r,sizeof(rx));memcpy(tx,t,sizeof(tx));return 0;
}
int32_t ad9361_update_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t r,uint32_t t) {
  (void)p;filters++;
  if(fault==3 && filters==1) return -EIO;
  bw=r;txbw=t;return 0;
}
int32_t ad9361_dig_tune(struct ad9361_rf_phy *p,uint32_t fs,enum dig_tune_flags flags) {
  (void)flags;tunes++;assert(fs && (fs>rx[5] ? fs-rx[5] : rx[5]-fs)<=1);
  p->pdata->port_ctrl.rx_clk_data_delay=8;
  p->pdata->port_ctrl.tx_clk_data_delay=9;
  if((fault==5 || fault==7) && fs==target) p->pdata->port_ctrl.pp_conf[0]^=INVERT_DATA_CLK;
  if((fault==4 && fs==target) || fault==6) return -EIO;
  return 0;
}
int32_t ad9361_get_rx_sampling_freq(struct ad9361_rf_phy *p,uint32_t *v) {
  (void)p;*v=rx[5]+readback_delta+2*(fault==5 && rx[5]==target);return 0;
}
int32_t ad9361_get_rx_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=bw;return 0; }
int32_t ad9361_get_tx_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=txbw;return 0; }
int32_t ad9361_get_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t *v) { (void)p;*v=lo;return 0; }
int32_t ad9361_get_tx_lo_freq(struct ad9361_rf_phy *p,uint64_t *v) { (void)p;*v=2400000000ULL;return 0; }
int32_t ad9361_set_no_ch_mode(struct ad9361_rf_phy *p,uint8_t channels) {
  mode_calls++;p->pdata->rx2tx2=channels==2;
  memcpy(rx,p->pdata->rx_path_clks,sizeof(rx));memcpy(tx,p->pdata->tx_path_clks,sizeof(tx));
  bw=p->pdata->rf_rx_bandwidth_Hz;txbw=p->pdata->rf_tx_bandwidth_Hz;
  lo=p->pdata->rx_synth_freq;
  if((fault==10 && channels==2) || fault==11) return -EIO;
  return 0;
}
int32_t ad9361_get_trx_path_clks(struct ad9361_rf_phy *p,uint32_t *r,uint32_t *t) {
  (void)p;
  if(fault==9 && rx[5]==target) return -EIO;
  memcpy(r,rx,sizeof(rx));r[5]+=readback_delta;memcpy(t,tx,sizeof(tx));return 0;
}
static int restore(void) { restores++;return fault==7 && restores==1 ? -EIO : 0; }
static uint8_t gain_modes[2]={RF_GAIN_SLOWATTACK_AGC,RF_GAIN_SLOWATTACK_AGC};
static int32_t gains[2];
static unsigned gain_mode_calls[2];
int32_t ad9361_set_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t v) {
  (void)p;lo=(fault==12 && v==3000000000ULL) ? v+100 : v;return 0;
}
int32_t ad9361_set_rx_gain_control_mode(struct ad9361_rf_phy *p,uint8_t ch,uint8_t m) {
  (void)p;assert(ch<(pdata.rx2tx2 ? 2 : 1));gain_mode_calls[ch]++;gain_modes[ch]=m;return 0;
}
int32_t ad9361_get_rx_gain_control_mode(struct ad9361_rf_phy *p,uint8_t ch,uint8_t *m) {
  (void)p;*m=gain_modes[ch];return 0;
}
int32_t ad9361_set_rx_rf_gain(struct ad9361_rf_phy *p,uint8_t ch,int32_t g) {
  (void)p;if(gain_modes[ch]!=RF_GAIN_MGC) return -EOPNOTSUPP;
  if(g<-3 || g>71) return -EINVAL;
  gains[ch]=g;return 0;
}
int32_t ad9361_get_rx_rf_gain(struct ad9361_rf_phy *p,uint8_t ch,int32_t *g) { (void)p;*g=gains[ch];return 0; }
static void reset(void) {
  memset(&phy,0,sizeof(phy));memset(&pdata,0,sizeof(pdata));phy.pdata=&pdata;
  phy.bypass_rx_fir=phy.bypass_tx_fir=true;phy.rate_governor=1;
  assert(model_calculate(&phy,25600000,1,rx,tx)==0);
  bw=20000000;txbw=24000000;fault=sets=tunes=filters=restores=calculates=mode_calls=0;readback_delta=0;lo=1000000000ULL;
  assert(rx_config_init(&phy,restore)==0 && rx_config_ready());
}
int main(void) {
  const uint32_t rates[]={2560000,3124999,3200000,6400000,12800000,25600000};
  unsigned i;int result;
  reset();assert(rx_config_apply(25600000,20000000)==0);
  assert(!sets && !tunes && !filters && !restores);
  assert(rx_config_apply(12800000,14000000)==-ERANGE && rx_config_ready());
  assert(rx_config_apply(2559999,200000)==-ERANGE && !sets);
  assert(rx_config_apply(25600001,200000)==-ERANGE && !sets);
  assert(rx_config_apply(25600000,1999999)==-ERANGE && !sets);
  assert(!filters && !restores && !sets && !tunes);
  {
    const uint32_t widths[]={10000000,5000000,2000000,20000000};
    for(i=0;i<sizeof(widths)/sizeof(widths[0]);i++) {
      assert(rx_config_apply_profile(1,widths[i])==0 && rx_config_ready());
      assert(bw==widths[i] && rx[5]==RX_CONFIG_FS_FOR_BW(widths[i]));
    }
  }
  reset();assert(rx_config_apply(25600000,25600000)==-ERANGE && bw==20000000);
  assert(!sets && !tunes);
  for(i=0;i<sizeof(rates)/sizeof(rates[0]);i++) {
    reset();assert(rx_config_apply(rates[i],rates[i]*25U/32U)==0 && rx_config_ready());
    assert(rx[5]==rates[i] && bw==rates[i]*25U/32U);
    assert(rx[1]>=MIN_ADC_CLK && rx[1]<=MAX_ADC_CLK && tx[1]<=MAX_DAC_CLK);
    assert(phy.bypass_rx_fir && phy.bypass_tx_fir);
    assert(tunes==(rates[i]==25600000 ? 0 : 1));
  }
  reset();fault=3;assert(rx_config_apply(12800000,10000000)==-EIO);
  assert(rx_config_ready() && rx_config_rollback_status()==0 && bw==20000000);
  assert(rx[5]==25600000 && rx[1]==204800000);
  for(int delta=-1;delta<=1;delta+=2) {
    reset();readback_delta=delta;
    assert(rx_config_apply_profile(2,4000000)==0 && rx_config_ready());
    assert(rx_config_values_valid(5120000+delta,4000000));
    assert(!rx_config_values_valid(5119998,4000000));
    assert(!rx_config_values_valid(5120002,4000000));
    int old_tunes=tunes;
    assert(rx_config_apply_profile(2,4000000)==0 && tunes==old_tunes);
    /* A STATUS readback (+-1 Hz) is accepted back; the nominal rate is kept. */
    assert(rx_config_apply(5120000+delta,4000000)==0 && tunes==old_tunes);
    assert(rx_config_apply(5120002,4000000)==-ERANGE && rx_config_apply(5119998,4000000)==-ERANGE);
    assert(rx_config_apply_profile(2,2000000)==0 && rx_config_ready());
    assert(rx_config_values_valid(2560000+delta,2000000));
  }
  for(i=1;i<=9;i++) {
    reset();fault=(int)i;result=rx_config_apply(target,10000000);
    assert(result<0 && restores>=2);
    if(i==4) {
      assert(strcmp(rx_config_failure_stage(),"PN_TUNE")==0);
      assert(rx_config_failure_fs_hz()==target && rx_config_failure_adc_hz()==102400000);
    }
    if(i==7) assert(strcmp(rx_config_failure_stage(),"IO_RESTORE")==0);
    if(i==6) {
      assert(!rx_config_ready() && rx_config_rollback_status()<0);
      fault=0;assert(rx_config_apply(6400000,5000000)==0 && rx_config_ready());
      assert(rx[5]==6400000 && bw==5000000);
    } else {
      assert(rx_config_ready() && rx_config_rollback_status()==0);
      assert(rx[5]==25600000 && bw==20000000 && txbw==24000000);
      assert(pdata.port_ctrl.pp_conf[0]==0);
    }
  }
  reset();assert(rx_config_apply_profile(2,10000001)==-ERANGE && mode_calls==0);
  assert(rx_config_apply_profile(3,5000000)==-ERANGE && mode_calls==0);
  assert(rx_config_apply_profile(2,10000000)==0 && rx_config_channels()==2 && rx[5]==12800000);
  assert(bw==10000000 && lo==1000000000ULL && mode_calls==1);
  assert(rx_config_apply_profile(1,20000000)==0 && rx_config_channels()==1 && rx[5]==25600000);
  assert(lo==1000000000ULL && mode_calls==2);
  reset();fault=10;assert(rx_config_apply_profile(2,10000000)==-EIO);
  assert(rx_config_ready() && rx_config_channels()==1 && bw==20000000 && lo==1000000000ULL);
  reset();fault=11;assert(rx_config_apply_profile(2,10000000)==-EIO && !rx_config_ready());
  fault=0;assert(rx_config_apply_profile(2,5000000)==0 && rx_config_ready() && rx_config_channels()==2);
  /* ICD CONFIG policy: independent Fs/BW, ch_mask 1/2/3, 2R2T rate cap. */
  assert(rx_config_rates_valid(1,25600000,20000000) && !rx_config_rates_valid(1,25600001,20000000));
  assert(rx_config_rates_valid(3,12800000,12800000) && !rx_config_rates_valid(3,12800001,10000000));
  assert(rx_config_rates_valid(2,12800000,10000000) && !rx_config_rates_valid(2,13000000,10000000));
  assert(rx_config_rates_valid(1,2560000,200000) && !rx_config_rates_valid(1,2559999,200000));
  assert(!rx_config_rates_valid(1,3000000,199999) && !rx_config_rates_valid(1,3000000,3000001));
  assert(!rx_config_rates_valid(0,3000000,2000000) && !rx_config_rates_valid(4,3000000,2000000));
  reset();assert(rx_config_apply_rates(1,3000000,2000000)==0 && rx_config_ready());
  assert(rx[5]==3000000 && bw==2000000 && rx_config_rx_mask()==1 && rx_config_active_channels()==1);
  assert(rx_config_apply_rates(1,26000000,2000000)==-ERANGE && rx[5]==3000000);
  /* Rollback restores a rate that does not follow BW x 1.28. */
  fault=4;assert(rx_config_apply_rates(1,target,10000000)==-EIO);
  assert(rx_config_ready() && rx_config_rollback_status()==0 && rx[5]==3000000 && bw==2000000);
  fault=0;mode_calls=0;
  assert(rx_config_apply_rates(3,10000000,8000000)==0 && rx_config_channels()==2);
  assert(rx_config_rx_mask()==3 && rx_config_active_channels()==2 && mode_calls==1);
  assert(rx[5]==10000000 && bw==8000000 && lo==1000000000ULL);
  /* RX2 alone keeps 2R2T and changes only the packed DMA lanes. */
  i=(unsigned)restores;
  assert(rx_config_apply_rates(2,10000000,8000000)==0 && mode_calls==1 && restores==(int)i+1);
  assert(rx_config_rx_mask()==2 && rx_config_active_channels()==1 && rx_config_channels()==2);
  assert(!rx_config_values_valid(10000000,8000000));
  assert(rx_config_apply_rates(2,10000000,8000000)==0 && restores==(int)i+1);
  /* A failed change from RX2-only rolls the lane selection back too. */
  fault=4;assert(rx_config_apply_rates(1,target,10000000)==-EIO);
  assert(rx_config_ready() && rx_config_rx_mask()==2 && rx_config_channels()==2 && rx[5]==10000000);
  fault=0;assert(rx_config_apply_profile(2,10000000)==0 && rx_config_rx_mask()==3);
  assert(rx_config_apply(RX_CONFIG_FS_FOR_BW(5000000),5000000)==0 && rx_config_rx_mask()==3);
  /* LO: range, exact readback and rollback. */
  {
    uint64_t applied=0;
    assert(rx_config_set_lo(2400000000ULL,&applied)==0 && applied==2400000000ULL && lo==2400000000ULL);
    assert(rx_config_set_lo(69999999ULL,&applied)==-ERANGE && lo==2400000000ULL);
    assert(rx_config_set_lo(6000000001ULL,&applied)==-ERANGE);
    fault=12;assert(rx_config_set_lo(3000000000ULL,&applied)==-EIO && lo==2400000000ULL);fault=0;
  }
  /* Gain: ICD numbering maps to the swapped driver enum, both chip channels. */
  memset(gain_mode_calls,0,sizeof(gain_mode_calls));
  assert(rx_config_set_gain(0,30)==0 && gain_modes[0]==RF_GAIN_MGC && gain_modes[1]==RF_GAIN_MGC);
  assert(gains[0]==30 && gains[1]==30 && gain_mode_calls[1]==1);
  assert(rx_config_set_gain(1,0)==0 && gain_modes[0]==RF_GAIN_SLOWATTACK_AGC && gains[0]==30);
  assert(rx_config_set_gain(2,0)==0 && gain_modes[1]==RF_GAIN_FASTATTACK_AGC);
  assert(rx_config_set_gain(0,100)==-EINVAL && rx_config_set_gain(3,0)==-EINVAL);
  assert(rx_config_apply_rates(1,25600000,20000000)==0 && rx_config_channels()==1);
  memset(gain_mode_calls,0,sizeof(gain_mode_calls));
  assert(rx_config_set_gain(0,-3)==0 && gains[0]==-3 && gain_mode_calls[0]==1 && gain_mode_calls[1]==0);
  puts("RX_CONFIG_TEST_PASS actual_ADI_clock_model/BW_ratio/mode_limits/LO_preserve/mode_rollback/noop/clock_fail/PN_fail/readback_fail/recovery/ICD_rates/RX2_lanes/LO/gain");
  return 0;
}
'''.replace('/* ACTUAL_ADI_CLOCK_MODEL */', clock_model)
with tempfile.TemporaryDirectory(prefix='sdr-rx-config-') as directory:
    temp = Path(directory)
    (temp / 'test.c').write_text(harness)
    executable = temp / 'test'
    subprocess.run(['gcc', '-std=gnu11', '-O1', '-Wall', '-Wextra',
                    '-I'+str(drivers), '-I'+str(app/'src'), str(temp/'test.c'),
                    str(app/'src/rx_config.c'), '-o', str(executable)], check=True)
    subprocess.run([str(executable)], check=True)
