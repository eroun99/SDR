"""Run with Linux/WSL Python and GCC. Tests the actual RAW callbacks with mocks."""
from pathlib import Path
import subprocess
import tempfile

app = Path(__file__).resolve().parents[1]
stub = r'''
#ifndef TEST_STUB_H
#define TEST_STUB_H
#include <stddef.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>
typedef int err_t;
typedef uint16_t u16_t;
typedef uint64_t XTime;
static int stream_active;
static int config_valid=1, config_error, config_calls;
static unsigned config_channels=1;
unsigned rx_config_channels(void) { return config_channels; }
unsigned rx_config_active_channels(void) { return config_channels; }
unsigned rx_config_rx_mask(void) { return config_channels == 2 ? 3U : 1U; }
static uint32_t current_fs=25600000, current_bw=20000000;
int rx_config_ready(void) { return config_valid; }
int rx_config_rollback_status(void) { return 0; }
const char *rx_config_failure_stage(void) { return "PN_TUNE"; }
uint32_t rx_config_failure_adc_hz(void) { return 40959999; }
uint32_t rx_config_failure_fs_hz(void) { return 5119999; }
int rx_config_apply(uint32_t fs,uint32_t bw) {
  config_calls++;
  if(config_error) return config_error;
  if(bw<2000000 || bw>(config_channels==2?10000000U:20000000U) || fs!=((uint64_t)bw*32+24)/25) return -ERANGE;
  current_fs=fs;current_bw=bw;return 0;
}
int rx_config_apply_profile(unsigned channels,uint32_t bw) {
  if((channels!=1 && channels!=2) || bw<2000000 || bw>(channels==2?10000000U:20000000U)) return -ERANGE;
  if(config_error) return config_error;
  config_channels=channels;return rx_config_apply((uint32_t)(((uint64_t)bw*32+24)/25),bw);
}
int rx_stream_active(void) { return stream_active; }
uint32_t rx_stream_fault(void) { return 0; }
#define ERR_OK 0
#define ERR_MEM -1
#define ERR_ABRT -2
#define TCP_WRITE_FLAG_COPY 1
#define XPAR_PS7_GPIO_0_DEVICE_ID 0
#define XPAR_PS7_SPI_0_DEVICE_ID 0
#define XPAR_AXI_AD9361_BASEADDR 0x79020000U
#define XPAR_AXI_AD9361_ADC_DMA_BASEADDR 0x7c400000U
#define XPAR_XEMACPS_0_BASEADDR 0xe000b000U
#define XPAR_SCUGIC_SINGLE_DEVICE_ID 0
#define XIL_EXCEPTION_ID_IRQ_INT 0
#define XIL_EXCEPTION_IRQ 1
#define COUNTS_PER_SECOND 1000U
#define IP_ADDR_ANY NULL
#define IP4_ADDR(p,a,b,c,d) ((void)(p))
typedef struct { int unused; } ip_addr_t;
struct netif { int unused; };
struct ad9361_rf_phy { int unused; };
struct pbuf { u16_t tot_len; const char *payload; };
struct tcp_pcb {
  void (*error)(void *, err_t);
  err_t (*receive)(void *, struct tcp_pcb *, struct pbuf *, err_t);
};
static struct tcp_pcb test_pcb, listen_pcb;
static err_t write_error;
static char transmitted[16384];
static size_t transmitted_size;
static unsigned aborts, frees, changes;
static uint64_t current_lo = 2400000000ULL;
static void tcp_err(struct tcp_pcb *p, void (*fn)(void *,err_t)) { p->error=fn; }
static void tcp_recv(struct tcp_pcb *p, err_t (*fn)(void *,struct tcp_pcb *,struct pbuf *,err_t)) { p->receive=fn; }
static void tcp_abort(struct tcp_pcb *p) { (void)p; aborts++; }
static unsigned tcp_sndbuf(struct tcp_pcb *p) { (void)p; return 512; }
static err_t tcp_write(struct tcp_pcb *p,const void *data,u16_t n,int flags) {
  (void)p; (void)flags;
  if (write_error) return write_error;
  memcpy(transmitted+transmitted_size,data,n); transmitted_size+=n;
  transmitted[transmitted_size]=0; return ERR_OK;
}
static err_t tcp_output(struct tcp_pcb *p) { (void)p; return ERR_OK; }
static void tcp_recved(struct tcp_pcb *p,u16_t n) { (void)p; (void)n; }
static void pbuf_free(struct pbuf *p) { (void)p; frees++; }
static u16_t pbuf_copy_partial(struct pbuf *p,void *out,u16_t n,u16_t offset) {
  memcpy(out,p->payload+offset,n); return n;
}
static void tcp_nagle_disable(struct tcp_pcb *p) { (void)p; }
static err_t tcp_close(struct tcp_pcb *p) { (void)p; return ERR_OK; }
static int ad9361_get_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t *v) { (void)p; *v=current_lo; return 0; }
static int ad9361_set_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t v) { (void)p; current_lo=v; changes++; return 0; }
static int readback_delta;
static int ad9361_get_rx_sampling_freq(struct ad9361_rf_phy *p,uint32_t *v) { (void)p; *v=current_fs+readback_delta; return 0; }
static int ad9361_get_rx_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t *v) { (void)p; *v=current_bw; return 0; }
typedef void (*Xil_ExceptionHandler)(void *);
static void Xil_ExceptionInit(void) {}
static void XScuGic_DeviceInitialize(int id) { (void)id; }
static void XScuGic_DeviceInterruptHandler(void *p) { (void)p; }
static void Xil_ExceptionRegisterHandler(int id,Xil_ExceptionHandler fn,void *p) { (void)id;(void)fn;(void)p; }
static void Xil_ExceptionEnableMask(int mask) { (void)mask; }
static void lwip_init(void) {}
static int xemac_add(struct netif *n,ip_addr_t *a,ip_addr_t *m,ip_addr_t *g,unsigned char *mac,uint32_t b) {
  (void)n;(void)a;(void)m;(void)g;(void)mac;(void)b;return 1;
}
static void netif_set_default(struct netif *n) { (void)n; }
static void netif_set_up(struct netif *n) { (void)n; }
static struct tcp_pcb *tcp_new(void) { return &listen_pcb; }
static err_t tcp_bind(struct tcp_pcb *p,const void *a,unsigned port) { (void)p;(void)a;(void)port;return 0; }
static struct tcp_pcb *tcp_listen(struct tcp_pcb *p) { return p; }
static void tcp_accept(struct tcp_pcb *p,err_t (*fn)(void *,struct tcp_pcb *,err_t)) { (void)p;(void)fn; }
static XTime fake_time;
static void XTime_GetTime(XTime *t) { *t=fake_time; }
static void xemacif_input(struct netif *n) { (void)n; }
static void tcp_fasttmr(void) {}
static void tcp_slowtmr(void) {}
#define ARP_TMR_INTERVAL 1000
static unsigned arp_ticks;
static void etharp_tmr(void) { arp_ticks++; }
static void eth_link_detect(struct netif *n) { (void)n; }
static void xemacpsif_resetrx_on_no_rxdata(struct netif *n) { (void)n; }
#endif
'''
harness = r'''
#include <assert.h>
#include "tcp_control.c"
static int16_t test_iq[2048];
static unsigned snapshots;
static int snapshot_failure;
static int test_snapshot(const int16_t **iq,uint32_t *n,uint32_t *seq) {
  if (snapshot_failure) return -EIO;
  snapshots++;
  *iq=test_iq; *n=1024; *seq=77;
  return 0;
}
static void send_piece(const char *s) {
  struct pbuf p={(u16_t)strlen(s),s};
  assert(received(NULL,&test_pcb,&p,ERR_OK)==ERR_OK);
}
int main(void) {
  struct ad9361_rf_phy phy;
  char huge[513];
  struct pbuf overflow={sizeof(huge),huge};
  size_t beginning, header_size, queued, payload_end;
  unsigned free_before;
  radio=&phy;
  assert(accepted(NULL,&test_pcb,ERR_OK)==ERR_OK);
  send_piece("SET_LO 1000");
  process_commands();
  assert(changes==0 && transmitted_size==0);
  send_piece("000000\nSTATUS\n");
  process_commands();
  assert(changes==1 && current_lo==1000000000ULL);
  assert(strstr(transmitted,"OK lo_hz=1000000000\n"));
  assert(strstr(transmitted,"fs_hz=25600000 bw_hz=20000000 stream_active=0 stream_fault=0x00000000 config_ready=1 rx_channels=1\n"));
  send_piece("SET_LO 6000000001\n");
  process_commands();
  assert(changes==1 && strstr(transmitted,"ERR status="));
  write_error=ERR_MEM;
  send_piece("STATUS\n");
  process_commands();
  assert(client.output_used>0);
  write_error=ERR_OK;
  process_commands();
  assert(client.output_used==0);
  beginning=transmitted_size;
  send_piece("IQ\n");
  process_commands();
  assert(strstr(transmitted+beginning,"ERR status="));
  assert(!tcp_control_iq_busy());
  tcp_control_set_snapshot_source(test_snapshot);
  for (unsigned i=0;i<2048;i++) test_iq[i]=(int16_t)(i ^ 0x100a);
  beginning=transmitted_size;
  send_piece("IQ\nSET_LO 1100000000\n");
  process_commands();
  assert(tcp_control_iq_busy() && snapshots==1 && changes==1);
  header_size=(size_t)(strchr(transmitted+beginning,'\n')-(transmitted+beginning))+1;
  assert(memcmp(transmitted+beginning,"IQ1 seq=77 ",11)==0);
  assert(memcmp(transmitted+beginning+header_size,test_iq,client.iq_queued)==0);
  queued=client.iq_queued;
  write_error=ERR_MEM;
  process_commands();
  assert(tcp_control_iq_busy() && client.iq_queued==queued && changes==1);
  write_error=ERR_OK;
  while (tcp_control_iq_busy()) process_commands();
  payload_end=beginning+header_size+sizeof(test_iq);
  assert(transmitted_size==payload_end);
  assert(memcmp(transmitted+beginning+header_size,test_iq,sizeof(test_iq))==0);
  memset(test_iq,0,sizeof(test_iq));
  assert(transmitted[beginning+header_size]==0x0a);
  process_commands();
  assert(changes==2 && current_lo==1100000000ULL);
  assert(memcmp(transmitted+payload_end,"OK lo_hz=1100000000\n",20)==0);
  snapshot_failure=1;
  beginning=transmitted_size;
  send_piece("IQ\n");
  process_commands();
  assert(!tcp_control_iq_busy() && strstr(transmitted+beginning,"operation=IQ"));
  assert(received(NULL,&test_pcb,NULL,ERR_OK)==ERR_OK);
  process_commands();
  assert(client.pcb==NULL && test_pcb.error==NULL && test_pcb.receive==NULL);
  assert(accepted(NULL,&test_pcb,ERR_OK)==ERR_OK);
  /* A line longer than the buffer is still malformed: abort, free held input. */
  memset(huge,'A',sizeof(huge));free_before=frees;
  assert(received(NULL,&test_pcb,&overflow,ERR_OK)==ERR_OK);
  process_commands();
  assert(client.pcb==NULL && aborts==1 && frees==free_before+1);
  assert(!tcp_control_iq_busy());
  assert(accepted(NULL,&test_pcb,ERR_OK)==ERR_OK);
  stream_active=1;free_before=changes;beginning=transmitted_size;
  send_piece("SET_LO 1200000000\nIQ\nSTATUS\n");process_commands();
  assert(changes==free_before && strstr(transmitted+beginning,"ERR status=-16 operation=SET_LO"));
  assert(strstr(transmitted+beginning,"ERR status=-16 operation=IQ"));
  assert(strstr(transmitted+beginning,"stream_active=1"));
  stream_active=0;
  beginning=transmitted_size;
  send_piece("SET_RX 12800");process_commands();assert(config_calls==0);
  send_piece("000 10000000\nSTATUS\n");process_commands();
  assert(config_calls==1 && current_fs==12800000 && current_bw==10000000);
  assert(strstr(transmitted+beginning,"OK fs_hz=12800000 bw_hz=10000000 rx_channels=1 config_ready=1\n"));
  assert(strstr(transmitted+beginning,"lo_hz=1100000000 fs_hz=12800000 bw_hz=10000000"));
  stream_active=1;beginning=transmitted_size;
  send_piece("SET_RX 6400000 5000000\n");process_commands();
  assert(config_calls==1 && strstr(transmitted+beginning,"ERR status=-16 operation=SET_RX"));
  stream_active=0;beginning=transmitted_size;
  send_piece("SET_RX 6400000 9000000\n");process_commands();
  assert(config_calls==2 && current_fs==12800000 && strstr(transmitted+beginning,"ERR status=-34 operation=SET_RX"));
  config_error=-EIO;config_valid=0;beginning=transmitted_size;
  send_piece("SET_RX 6400000 5000000\nIQ\nSET_LO 1200000000\nSTATUS\n");process_commands();
  assert(strstr(transmitted+beginning,"operation=SET_RX rollback=0 config_ready=0"));
  assert(strstr(transmitted+beginning,"ERR status=-5 operation=IQ"));
  assert(strstr(transmitted+beginning,"ERR status=-5 operation=SET_LO"));
  assert(current_lo==1100000000ULL && strstr(transmitted+beginning,"config_ready=0"));
  config_valid=1;config_error=0;
  beginning=transmitted_size;send_piece("SET_RF 2 10000000\nSTATUS\n");process_commands();
  assert(config_channels==2 && current_fs==12800000 && current_bw==10000000);
  assert(strstr(transmitted+beginning,"rx=RX1+RX2") && strstr(transmitted+beginning,"rx_channels=2"));
  beginning=transmitted_size;send_piece("SET_RF 2 10000001\n");process_commands();
  assert(strstr(transmitted+beginning,"ERR status=-34 operation=SET_RF") && current_bw==10000000);
  readback_delta=-1;beginning=transmitted_size;
  send_piece("SET_RF 2 4000000\n");process_commands();
  assert(strstr(transmitted+beginning,"OK fs_hz=5119999 bw_hz=4000000 rx_channels=2"));
  /* Pipelined commands while replies cannot drain: TCP backpressure, no abort. */
  readback_delta=0;transmitted_size=0;
  {
    static char many[80*7+1];
    size_t used=0;
    unsigned i,replies=0;
    char *q;
    struct pbuf burst;
    for(i=0;i<80;i++) used+=(size_t)sprintf(many+used,"STATUS\n");
    burst.tot_len=(u16_t)used;burst.payload=many;
    write_error=ERR_MEM;free_before=frees;
    assert(received(NULL,&test_pcb,&burst,ERR_OK)==ERR_OK);
    assert(client.held && client.input_used==sizeof(client.input));
    assert(received(NULL,&test_pcb,&burst,ERR_OK)==ERR_MEM); /* lwIP keeps refused data */
    process_commands();
    assert(client.pcb==&test_pcb && client.held && client.output_used);
    write_error=ERR_OK;
    for(i=0;i<500 && (client.held || client.input_used || client.output_used);i++) process_commands();
    assert(client.pcb==&test_pcb && !client.held && !client.input_used && !client.output_used);
    assert(frees==free_before+1 && aborts==1);
    for(q=transmitted;(q=strstr(q,"OK rx="))!=NULL;q++) replies++;
    assert(replies==80);
  }
  /* A new connection replaces an idle (possibly half-open) client, not a busy one. */
  {
    static struct tcp_pcb other_pcb;
    unsigned before=aborts;
    send_piece("STAT"); /* An unfinished line does not count as work. */
    assert(accepted(NULL,&other_pcb,ERR_OK)==ERR_OK && client.pcb==&other_pcb);
    assert(aborts==before+1 && test_pcb.receive==NULL && test_pcb.error==NULL && !client.input_used);
    write_error=ERR_MEM;send_piece("STATUS\n");process_commands();
    assert(client.output_used);
    before=aborts;
    assert(accepted(NULL,&test_pcb,ERR_OK)==ERR_ABRT && aborts==before+1 && client.pcb==&other_pcb);
    write_error=ERR_OK;process_commands();
    assert(!client.output_used && strstr(transmitted,"OK rx="));
    send_piece("SET_LO 1300000000\n");process_commands();
    before=aborts;
    assert(accepted(NULL,&test_pcb,ERR_OK)==ERR_OK && client.pcb==&test_pcb && aborts==before+1);
  }
  /* lwIP counts ARP ages and retries in ARP_TMR_INTERVAL (1 s) ticks. */
  fake_time=COUNTS_PER_SECOND;tcp_control_poll();assert(arp_ticks==1);
  fake_time+=COUNTS_PER_SECOND/2;tcp_control_poll();assert(arp_ticks==1);
  fake_time+=COUNTS_PER_SECOND/2;tcp_control_poll();assert(arp_ticks==2);
  puts("TCP_CONTROL_TEST_PASS actual_Fs_readback/control/IQ_binary/backpressure/buffer_lifetime/serialization/FIN/overflow/stream_ownership/"
       "pipelined_backpressure/idle_client_replace/busy_client_kept/ARP_1s");
  return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='sdr-tcp-control-') as directory:
    temp = Path(directory)
    (temp / 'test_stub.h').write_text(stub)
    headers = ('ad9361_api.h', 'xparameters.h', 'xil_exception.h', 'xscugic.h',
               'xtime_l.h', 'lwip/init.h', 'lwip/tcp.h', 'lwip/priv/tcp_priv.h',
               'lwip/etharp.h', 'netif/xadapter.h')
    for header in headers:
        path = temp / header
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#include "test_stub.h"\n')
    (temp / 'test.c').write_text(harness)
    executable = temp / 'test'
    subprocess.run(['gcc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-I'+str(temp), '-I'+str(app / 'src'), str(temp / 'test.c'),
                    str(app / 'src/lo_command.c'), '-o', str(executable)], check=True)
    subprocess.run([str(executable)], check=True)
