"""WSL/Linux GCC: the real ICD v1.0 server C code with lwIP/DMA register models.

Checks CONFIG/START/STOP/ACK/DATA framing, seq, first_sample, CI16 payload
continuity across DDR-ring wraps (no-copy payload is read only when "TCP
transmits", so an early buffer reuse is detected), n_blocks, STOP ordering,
faults, ownership and connection handling. The bytes of one session are then
parsed again with the PC client's own structures (sw/host/sdr_client.py).
"""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

app = Path(__file__).resolve().parents[1]
host = Path(__file__).resolve().parents[5] / 'sw' / 'host'

stub = r'''
#ifndef TEST_STUB_H
#define TEST_STUB_H
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uintptr_t INTPTR;
typedef uint64_t XTime;
typedef uint16_t u16_t;
typedef int err_t;
#define COUNTS_PER_SECOND 1000000U
#define ERR_OK 0
#define ERR_MEM -1
#define ERR_ABRT -13
#define ERR_RST -14
#define TCP_WRITE_FLAG_COPY 1
#define TCP_WRITE_FLAG_MORE 2
#define IP_ADDR_ANY NULL
#define XPAR_PS7_GPIO_0_DEVICE_ID 0
#define XPAR_PS7_SPI_0_DEVICE_ID 0
#define XPAR_AXI_AD9361_BASEADDR 0x79020000U
#define XPAR_AXI_AD9361_ADC_DMA_BASEADDR 0x7c400000U
#define AXI_DMAC_REG_CTRL 0x400
#define AXI_DMAC_REG_TRANSFER_ID 0x404
#define AXI_DMAC_REG_TRANSFER_SUBMIT 0x408
#define AXI_DMAC_REG_FLAGS 0x40c
#define AXI_DMAC_REG_DEST_ADDRESS 0x410
#define AXI_DMAC_REG_X_LENGTH 0x418
#define AXI_DMAC_REG_Y_LENGTH 0x41c
#define AXI_DMAC_REG_DEST_STRIDE 0x420
#define AXI_DMAC_REG_TRANSFER_DONE 0x428
#define AXI_DMAC_REG_IRQ_MASK 0x80
#define AXI_DMAC_REG_IRQ_PENDING 0x84
#define AXI_DMAC_QUEUE_FULL 1
#define AXI_DMAC_TRANSFER_SUBMIT 1
#define AXI_DMAC_CTRL_ENABLE 1
struct axi_dmac { unsigned direction, max_length; };
struct axi_adc { int unused; };
struct ad9361_rf_phy { struct axi_adc *rx_adc; };
struct pbuf { u16_t tot_len; const uint8_t *payload; };
struct tcp_pcb { int id; };
static XTime ticks;
static void XTime_GetTime(XTime *t) { *t=ticks; }
static unsigned invalidations, barriers;
static void Xil_DCacheInvalidateRange(INTPTR a,unsigned n) { (void)a;(void)n;invalidations++; }
static void dmb(void) { barriers++; }
/* ADC sticky overflow register model. */
static uint32_t adc_status;
static int axi_adc_read(struct axi_adc *p,unsigned r,uint32_t *v) { (void)p;assert(r==0x88);*v=adc_status;return 0; }
static int axi_adc_write(struct axi_adc *p,unsigned r,uint32_t v) { (void)p;assert(r==0x88);adc_status&=~v;return 0; }
/* ADI DMAC queue model: four IDs, SUBMIT accepted at once unless deferred. */
static uint32_t regs[0x500/4];
static unsigned hw_ids[4], hw_addresses[4], hw_count, hw_fills, defer_accept;
static int axi_dmac_read(struct axi_dmac *p,unsigned r,uint32_t *v) { (void)p;*v=regs[r/4];return 0; }
static void accept_pending(void) {
  unsigned id=regs[0x404/4];assert(hw_count<4);
  hw_ids[hw_count]=id;hw_addresses[hw_count]=regs[0x410/4];hw_count++;
  regs[0x428/4]&=~(1U<<id);regs[0x404/4]=(id+1)&3;regs[0x408/4]=0;
}
static int axi_dmac_write(struct axi_dmac *p,unsigned r,uint32_t v) {
  (void)p;regs[r/4]=v;
  if(r==0x400 && v==0) { hw_count=0;hw_fills=0;regs[0x404/4]=regs[0x408/4]=regs[0x428/4]=0; }
  if(r==0x400 && v==1) assert(regs[0x418/4]==256U*1024U-1U);
  if(r==0x408 && v==1 && !defer_accept) accept_pending();
  return 0;
}
static void axi_dmac_transfer_stop(struct axi_dmac *p) { axi_dmac_write(p,0x400,0); }
/* Radio readback used by START's settings check. */
static uint32_t cur_fs=25600000, cur_bw=20000000;
static uint64_t cur_lo=2400000000ULL;
static int ad9361_get_rx_sampling_freq(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=cur_fs;return 0; }
static int ad9361_get_rx_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=cur_bw;return 0; }
static int ad9361_get_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t *v) { (void)p;*v=cur_lo;return 0; }
/* lwIP raw API model. Written segments are kept until "transmitted"; no-copy
 * payload is dereferenced only then, like the GEM DMA reading DDR later. */
static struct tcp_pcb listener, pcb1={1}, pcb2={2}, pcb3={3};
static struct tcp_pcb *active_pcb;
static unsigned bound_port, aborts, closes, outputs, recved;
static err_t (*accept_cb)(void*,struct tcp_pcb*,err_t);
static err_t (*recv_cb)(void*,struct tcp_pcb*,struct pbuf*,err_t);
static err_t (*sent_cb)(void*,struct tcp_pcb*,u16_t);
static void (*err_cb)(void*,err_t);
struct segment { int copy; uint8_t bytes[32]; const uint8_t *ptr; unsigned len, off; };
#define SEGMENTS 16384
static struct segment segs[SEGMENTS];
static unsigned seg_head, seg_count, pending_bytes, write_blocked, sndbuf_cap=65535;
static struct tcp_pcb *tcp_new(void) { return &listener; }
static err_t tcp_bind(struct tcp_pcb *p,const void *a,unsigned n) { (void)p;(void)a;bound_port=n;return ERR_OK; }
static struct tcp_pcb *tcp_listen(struct tcp_pcb *p) { return p; }
static void tcp_accept(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,err_t)) { (void)p;accept_cb=f; }
static void tcp_arg(struct tcp_pcb *p,void *v) { (void)p;(void)v; }
static void tcp_recv(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,struct pbuf*,err_t)) { if(p==active_pcb || !active_pcb) recv_cb=f; }
static void tcp_sent(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,u16_t)) { if(p==active_pcb || !active_pcb) sent_cb=f; }
static void tcp_err(struct tcp_pcb *p,void (*f)(void*,err_t)) { if(p==active_pcb || !active_pcb) err_cb=f; }
static void tcp_nagle_disable(struct tcp_pcb *p) { (void)p; }
static void drop_segments(void) { seg_head=seg_count=0;pending_bytes=0; }
static void tcp_abort(struct tcp_pcb *p) { aborts++;if(p==active_pcb) { drop_segments();active_pcb=NULL; } }
static err_t tcp_close(struct tcp_pcb *p) { closes++;if(p==active_pcb) active_pcb=NULL;return ERR_OK; }
static void tcp_recved(struct tcp_pcb *p,u16_t n) { (void)p;recved+=n; }
static void pbuf_free(struct pbuf *p) { (void)p; }
static u16_t pbuf_copy_partial(const struct pbuf *p,void *d,u16_t n,u16_t o) { memcpy(d,p->payload+o,n);return n; }
static unsigned tcp_sndbuf(struct tcp_pcb *p) { (void)p;return pending_bytes>sndbuf_cap ? 0 : sndbuf_cap-pending_bytes; }
static err_t tcp_write(struct tcp_pcb *p,const void *data,u16_t n,int flags) {
  struct segment *s;
  assert(p==active_pcb && n);
  if(write_blocked || n>tcp_sndbuf(p) || seg_count==SEGMENTS) return ERR_MEM;
  s=&segs[(seg_head+seg_count)%SEGMENTS];seg_count++;
  s->copy=(flags&TCP_WRITE_FLAG_COPY)!=0;s->len=n;s->off=0;s->ptr=data;
  if(s->copy) { assert(n<=32);memcpy(s->bytes,data,n); }
  pending_bytes+=n;return ERR_OK;
}
static err_t tcp_output(struct tcp_pcb *p) { (void)p;outputs++;return ERR_OK; }
#endif
'''

harness = r'''
#include "icd_server.c"

/* rx_config and rx_stream models (the real modules have their own tests). */
static unsigned cfg_mask=1, last_gain_mode=9;
static int16_t last_gain;
static int config_ready_flag=1, apply_ret, lo_ret, gain_ret, apply_calls;
int rx_config_rates_valid(unsigned m,uint32_t fs,uint32_t bw) {
  return m>=1 && m<=3 && fs>=2560000 && fs<=(m==1 ? 25600000U : 12800000U) && bw>=200000 && bw<=fs;
}
int rx_config_apply_rates(unsigned m,uint32_t fs,uint32_t bw) {
  apply_calls++;if(apply_ret) return apply_ret;
  cfg_mask=m;cur_fs=fs;cur_bw=bw;return 0;
}
int rx_config_set_lo(uint64_t r,uint64_t *a) { if(lo_ret) return lo_ret;cur_lo=r;*a=r;return 0; }
int rx_config_set_gain(unsigned m,int16_t g) { if(gain_ret) return gain_ret;last_gain_mode=m;last_gain=g;return 0; }
int rx_config_ready(void) { return config_ready_flag; }
unsigned rx_config_rx_mask(void) { return cfg_mask; }
static uint8_t test_ring[RING_COUNT][BLOCK_BYTES] __attribute__((aligned(4096)));
static int legacy_connected, owner, releases, uncached_mode=PLUTOSKY_STREAM_UNCACHED;
int rx_stream_claim_ring(void) { if(legacy_connected || owner) return -EBUSY;owner=1;return 0; }
void rx_stream_release_ring(void) { axi_dmac_write(NULL,0x400,0);owner=0;releases++; }
uint8_t *rx_stream_ring(void) { return &test_ring[0][0]; }
uint32_t rx_stream_ring_blocks(void) { return RING_COUNT; }
int rx_stream_payload_uncached(void) { return uncached_mode; }
int rx_stream_connected(void) { return legacy_connected; }

static struct axi_adc adc;
static struct ad9361_rf_phy phy={&adc};
static struct axi_dmac dmac={1,0xffffff};

/* DMA completion: fill the block with a per-session 32-bit word counter. */
static void complete_one(void) {
  unsigned id,address,block,i;
  uint32_t *words;
  assert(hw_count);id=hw_ids[0];address=hw_addresses[0];
  memmove(hw_ids,hw_ids+1,(hw_count-1)*sizeof(*hw_ids));
  memmove(hw_addresses,hw_addresses+1,(hw_count-1)*sizeof(*hw_addresses));hw_count--;
  regs[0x428/4]|=1U<<id;
  block=(address-(uint32_t)(uintptr_t)test_ring)/BLOCK_BYTES;
  assert(block<RING_COUNT && address==(uint32_t)(uintptr_t)test_ring[block]);
  assert(slots[block].state==DMA);
  words=(uint32_t *)test_ring[block];
  for(i=0;i<BLOCK_BYTES/4;i++) words[i]=hw_fills*(BLOCK_BYTES/4)+i;
  hw_fills++;
}

/* PC side: send commands, parse every board message from the wire. */
static FILE *dump;
static uint32_t client_seq, board_seq;
static uint8_t wire[1U<<20];
static size_t wire_len;
static unsigned ack_count_seen, ack_read, data_seen, session_data;
static uint8_t ack_cmd[256];
static int32_t ack_status[256];
static int in_stream;
static unsigned expect_channels, expect_pkt;
static uint64_t next_first;
static uint32_t next_word;
static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24; }
static void parse_wire(void) {
  size_t used=0;
  while(wire_len-used>=16) {
    const uint8_t *h=wire+used;
    uint32_t len=rd32(h+12);
    assert(rd32(h)==0x50524453U && h[4]==1 && h[6]==0 && h[7]==0);
    assert(h[0]==0x53 && h[1]==0x44 && h[2]==0x52 && h[3]==0x50);
    if(rd32(h+8)!=board_seq) { fprintf(stderr,"seq %u expected %u\n",rd32(h+8),board_seq);assert(0); }
    if(wire_len-used<16+len) break;
    board_seq++;
    if(h[5]==0x20) {
      assert(len==8 && !h[17] && !h[18] && !h[19] && ack_count_seen<256);
      ack_cmd[ack_count_seen]=h[16];ack_status[ack_count_seen]=(int32_t)rd32(h+20);
      if(h[16]==0x11 && ack_status[ack_count_seen]==0) { in_stream=1;next_first=0;next_word=2U*BLOCK_BYTES/4U;session_data=0; }
      if(h[16]==0x12) in_stream=0;
      ack_count_seen++;
    } else {
      const uint8_t *d=h+16;
      uint32_t n=rd32(d+12),i;
      uint64_t first=(uint64_t)rd32(d)|(uint64_t)rd32(d+4)<<32;
      assert(h[5]==0x30 && in_stream);
      assert(n==expect_pkt && (unsigned)(d[8]|d[9]<<8)==expect_channels && (d[10]|d[11]<<8)==1);
      assert(len==16+n*expect_channels*4 && first==next_first);
      for(i=0;i<n*expect_channels;i++) {
        if(rd32(d+16+4*i)!=next_word+i) {
          fprintf(stderr,"payload word %u: got %u expected %u\n",i,rd32(d+16+4*i),next_word+i);assert(0);
        }
      }
      next_first+=n;next_word+=n*expect_channels;data_seen++;session_data++;
    }
    used+=16+len;
  }
  memmove(wire,wire+used,wire_len-used);wire_len-=used;
}
static void transmit(unsigned limit) {
  unsigned moved=0;
  while(seg_count && moved<limit) {
    struct segment *s=&segs[seg_head];
    unsigned n=s->len-s->off;
    if(n>limit-moved) n=limit-moved;
    assert(wire_len+n<=sizeof(wire));
    memcpy(wire+wire_len,(s->copy ? s->bytes : s->ptr)+s->off,n);
    if(dump) fwrite((s->copy ? s->bytes : s->ptr)+s->off,1,n,dump);
    wire_len+=n;s->off+=n;moved+=n;
    if(s->off==s->len) { seg_head=(seg_head+1)%SEGMENTS;seg_count--; }
  }
  pending_bytes-=moved;
  if(moved) assert(sent_cb(NULL,active_pcb,(u16_t)moved)==ERR_OK);
  parse_wire();
}
static void deliver(const uint8_t *bytes,unsigned n) {
  struct pbuf p={(u16_t)n,bytes};
  assert(recv_cb(NULL,active_pcb,&p,ERR_OK)==ERR_OK);
}
static void client_send(uint8_t type,const void *payload,uint32_t len) {
  uint8_t m[16+80];
  uint32_t v[4]={0x50524453U,0,client_seq++,len};
  memcpy(m,v,4);m[4]=1;m[5]=type;m[6]=m[7]=0;memcpy(m+8,&v[2],4);memcpy(m+12,&v[3],4);
  if(len) memcpy(m+16,payload,len);
  deliver(m,16+len);
}
static void send_config(uint64_t fc,uint32_t fs,uint32_t bw,uint8_t mask,uint8_t gm,int16_t gain,uint32_t pkt) {
  uint8_t p[24];
  memcpy(p,&fc,8);memcpy(p+8,&fs,4);memcpy(p+12,&bw,4);p[16]=mask;p[17]=gm;memcpy(p+18,&gain,2);memcpy(p+20,&pkt,4);
  client_send(0x10,p,24);
}
static void send_start(uint32_t n) { client_send(0x11,&n,4); }
static void send_stop(void) { client_send(0x12,NULL,0); }
/* One DMA block at most, then TCP/poll rounds: TCP outruns 256 KiB per step. */
static void step(int complete,unsigned tx) {
  unsigned round;
  if(complete && hw_count) complete_one();
  icd_server_poll();
  for(round=0;tx && round<8;round++) { transmit(tx);icd_server_poll(); }
}
static void expect_ack(uint8_t cmd,int32_t status) {
  unsigned guard;
  for(guard=0;guard<100000 && ack_read==ack_count_seen;guard++) step(icd.state==RUNNING,65535);
  assert(ack_read<ack_count_seen);
  if(ack_cmd[ack_read]!=cmd || ack_status[ack_read]!=status) {
    fprintf(stderr,"ACK %u: got cmd=0x%02x status=%d, expected cmd=0x%02x status=%d\n",
            ack_read,ack_cmd[ack_read],ack_status[ack_read],cmd,status);
    assert(0);
  }
  ack_read++;
}
static void drain(void) {
  unsigned guard;
  for(guard=0;guard<1000 && (seg_count || icd.state!=IDLE);guard++) step(0,65535);
  assert(!seg_count && icd.state==IDLE && !owner);
}
static void connect(struct tcp_pcb *p) {
  active_pcb=p;
  assert(accept_cb(NULL,p,ERR_OK)==ERR_OK && icd.pcb==p);
  client_seq=board_seq=0;wire_len=0;ack_count_seen=ack_read=0;in_stream=0;
}
static void good_config(uint8_t mask,uint32_t fs,uint32_t bw,uint32_t pkt) {
  send_config(100000000ULL,fs,bw,mask,0,30,pkt);step(0,65535);expect_ack(0x10,0);
  expect_channels=mask==3 ? 2 : 1;expect_pkt=pkt;
}

int main(int argc,char **argv) {
  unsigned i,before;
  assert(icd_server_init(&dmac,&phy)==0 && bound_port==5000 && accept_cb);
  connect(&pcb1);
  /* Idle STOP and START before CONFIG. */
  send_stop();expect_ack(0x12,0);
  send_start(0);expect_ack(0x11,-22);
  { uint8_t pad[4]={0};client_send(0x12,pad,4);expect_ack(0x12,-22); }
  /* CONFIG validation never reaches the radio. */
  send_config(69999999ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-22);
  send_config(6000000001ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,2000000,0,0,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,2000000,4,0,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,2000000,1,3,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,2000000,1,0,0,0);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,2000000,1,0,0,65537);expect_ack(0x10,-22);
  send_config(100000000ULL,30000000,2000000,1,0,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,13000000,2000000,3,0,0,1024);expect_ack(0x10,-22);
  send_config(100000000ULL,3000000,3000001,1,0,0,1024);expect_ack(0x10,-22);
  { uint8_t shortcfg[23]={0};client_send(0x10,shortcfg,23);expect_ack(0x10,-22); }
  assert(apply_calls==0);
  /* Driver errors map to the ICD's -22/-5. */
  apply_ret=-ERANGE;send_config(100000000ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-22);
  apply_ret=-ETIMEDOUT;send_config(100000000ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-5);
  apply_ret=0;lo_ret=-EIO;send_config(100000000ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-5);
  lo_ret=0;gain_ret=-EINVAL;send_config(100000000ULL,3000000,2000000,1,0,99,1024);expect_ack(0x10,-22);
  gain_ret=0;send_start(0);expect_ack(0x11,-22);
  legacy_connected=1;send_config(100000000ULL,3000000,2000000,1,0,0,1024);expect_ack(0x10,-5);
  legacy_connected=0;
  /* Unknown and board-only types. */
  client_send(0x55,NULL,0);expect_ack(0x55,-38);
  client_send(0x30,NULL,0);expect_ack(0x30,-38);
  /* A 5001 retune after CONFIG invalidates it. */
  good_config(3,10000000,8000000,3000);
  assert(cfg_mask==3 && cur_fs==10000000 && cur_bw==8000000 && cur_lo==100000000ULL);
  assert(last_gain_mode==0 && last_gain==30);
  cur_lo+=1000;send_start(0);expect_ack(0x11,-5);cur_lo-=1000;
  send_start(0);expect_ack(0x11,-22);
  /* Continuous 2RX, 24000 B messages spanning 256 KiB blocks and ring wraps. */
  dump=argc>1 ? fopen(argv[1],"wb") : NULL;
  { /* The dumped stream begins at this connection's next board seq. */
    if(dump) { uint32_t s=board_seq;fwrite(&s,4,1,dump); }
  }
  good_config(3,10000000,8000000,3000);
  assert(cfg_mask==3 && last_gain==30);
  send_start(0);step(0,0);
  assert(owner && icd.state==RUNNING && hw_count==3);
  expect_ack(0x11,0);
  before=releases;
  for(i=0;i<RING_COUNT*3U+40U;i++) {
    /* Hold TCP for a few blocks at a time: payload is read late, after more DMA. */
    step(1,(i%7)<4 ? 0 : 65535);
    step(1,(i%5)==0 ? 1460 : 65535);
    assert(icd.state==RUNNING);
  }
  /* Commands while streaming: ACKs arrive between DATA messages. */
  send_config(100000000ULL,10000000,8000000,3,0,30,3000);
  send_start(5);
  client_send(0x55,NULL,0);
  for(i=0;i<20;i++) step(1,65535);
  expect_ack(0x10,-22);expect_ack(0x11,-22);expect_ack(0x55,-38);
  assert(icd.state==RUNNING && apply_calls>0);
  before=data_seen;
  send_stop();
  expect_ack(0x12,0);
  assert(!in_stream);
  drain();
  assert(releases==1 && hw_count==0);
  i=data_seen;step(0,65535);assert(data_seen==i);
  if(dump) { fclose(dump);dump=NULL; }
  assert(data_seen>RING_COUNT*3U*BLOCK_BYTES/24000U);
  printf("continuous: %u DATA messages, %u bytes payload each\n",data_seen,3000U*8U);
  /* n_blocks: exactly N DATA, then an automatic ACK(STOP, 0). */
  send_config(2400000000ULL,25600000,20000000,1,1,0,65536);step(0,65535);expect_ack(0x10,0);
  expect_channels=1;expect_pkt=65536;
  assert(last_gain_mode==1);
  send_start(5);expect_ack(0x11,0);
  for(i=0;i<40 && in_stream;i++) step(1,65535);
  expect_ack(0x12,0);
  assert(session_data==5);
  drain();
  /* STOP + START back to back: START waits until the old DATA is acknowledged. */
  good_config(1,25600000,20000000,4096);
  send_start(0);expect_ack(0x11,0);
  for(i=0;i<12;i++) step(1,0);
  send_stop();send_start(3);
  for(i=0;i<5;i++) step(1,0);
  assert((icd.state==STOPPING || icd.state==DRAINING) && ack_count_seen==ack_read && !hw_count);
  for(i=0;i<200 && ack_count_seen<ack_read+2;i++) step(0,65535);
  expect_ack(0x12,0);expect_ack(0x11,0);
  for(i=0;i<40 && in_stream;i++) step(1,65535);
  expect_ack(0x12,0);
  assert(session_data==3);
  drain();
  /* TCP stall: the full ring faults instead of overwriting unacknowledged data. */
  send_start(0);expect_ack(0x11,0);
  for(i=0;i<RING_COUNT+8U && icd.state==RUNNING;i++) step(1,0);
  assert(icd.fault==FAULT_RING && hw_count==0);
  expect_ack(0x12,-5);
  drain();
  /* ADC overflow, DMA timeout and starvation all end with ACK(STOP, -5). */
  send_start(0);expect_ack(0x11,0);
  for(i=0;i<4;i++) step(1,65535);
  adc_status=4;step(0,65535);
  assert(icd.fault==FAULT_ADC);
  expect_ack(0x12,-5);drain();adc_status=0;
  send_start(0);expect_ack(0x11,0);
  ticks+=COUNTS_PER_SECOND;step(0,65535);assert(icd.fault==FAULT_TIMEOUT);
  expect_ack(0x12,-5);drain();
  send_start(0);expect_ack(0x11,0);
  complete_one();complete_one();complete_one();step(0,0);
  assert(icd.fault==FAULT_STARVED);expect_ack(0x12,-5);drain();
  /* RX2 alone: one channel in DATA. */
  good_config(2,12800000,10000000,1024);
  assert(cfg_mask==2);
  send_start(2);expect_ack(0x11,0);
  for(i=0;i<20 && in_stream;i++) step(1,65535);
  expect_ack(0x12,0);assert(session_data==2);drain();
  /* Legacy 5002 capture owns the DMA. */
  legacy_connected=1;send_start(1);expect_ack(0x11,-5);legacy_connected=0;
  /* Input backpressure: refused pbufs stay with lwIP. */
  {
    uint8_t big[300]={0};
    struct pbuf p={sizeof(big),big};
    assert(recv_cb(NULL,active_pcb,&p,ERR_OK)==ERR_MEM && icd.input_used==0);
  }
  /* An idle client is replaced; a streaming client is not. */
  before=aborts;connect(&pcb2);
  assert(aborts==before+1);
  send_start(0);expect_ack(0x11,-22); /* CONFIG belongs to the old connection. */
  good_config(1,25600000,20000000,8192);
  send_start(0);expect_ack(0x11,0);
  step(1,65535);
  before=aborts;
  {
    assert(accept_cb(NULL,&pcb3,ERR_OK)==ERR_ABRT && aborts==before+1);
  }
  assert(icd.pcb==&pcb2 && icd.state==RUNNING);
  /* FIN while streaming: abort (ICD: no ACK guarantee) and release the DMA. */
  before=aborts;
  assert(recv_cb(NULL,active_pcb,NULL,ERR_OK)==ERR_OK);
  icd_server_poll();
  assert(aborts==before+1 && !icd.pcb && !owner && hw_count==0);
  /* Idle FIN: graceful close. */
  connect(&pcb1);send_stop();expect_ack(0x12,0);
  before=closes;assert(recv_cb(NULL,active_pcb,NULL,ERR_OK)==ERR_OK);icd_server_poll();
  assert(closes==before+1 && !icd.pcb);
  /* Header errors abort: bad seq, bad magic, oversized payload. */
  connect(&pcb1);client_seq=7;before=aborts;send_stop();icd_server_poll();
  assert(aborts==before+1 && !icd.pcb);
  connect(&pcb1);
  { uint8_t bad[16]={0x53,0x44,0x52,0x00,1,0x12};before=aborts;deliver(bad,16);icd_server_poll(); }
  assert(aborts==before+1 && !icd.pcb);
  connect(&pcb1);before=aborts;
  { uint8_t pad[65]={0};client_send(0x10,pad,65);icd_server_poll(); }
  assert(aborts==before+1 && !icd.pcb);
  /* lwIP error callback while streaming frees everything. */
  connect(&pcb1);good_config(1,25600000,20000000,8192);send_start(0);expect_ack(0x11,0);
  err_cb(NULL,ERR_RST);active_pcb=NULL;
  assert(!icd.pcb && !owner && hw_count==0 && icd.state==IDLE);
#if PLUTOSKY_STREAM_UNCACHED
  assert(barriers>0 && invalidations==0);
#else
  assert(invalidations>0 && barriers==0);
#endif
  puts("ICD_SERVER_TEST_PASS config_validation/status_map/settings_check/continuous_2RX/ring_wrap/late_payload_read/"
       "commands_while_streaming/STOP_order/n_blocks/deferred_START/ring_full/ADC_overflow/timeout/starvation/"
       "RX2_only/legacy_owner/backpressure/client_replace/FIN/protocol_errors/lwIP_error");
  return 0;
}
'''


def check_with_pc_client(path):
    """Parse the dumped session with sw/host/sdr_client.py's own structures."""
    sys.path.insert(0, str(host))
    from sdr_client import ACK, CMD_START, CMD_STOP, DATA, DATA_HDR, HDR, MAGIC, RSP_ACK, VERSION, CMD_CONFIG
    from iq_recording import parse_data
    raw = path.read_bytes()
    expected_seq = struct.unpack_from('<I', raw)[0]
    pos = 4
    kinds = []
    expected_sample = 0
    while pos < len(raw):
        magic, version, kind, reserved, seq, length = HDR.unpack_from(raw, pos)
        assert (magic, version, reserved, seq) == (MAGIC, VERSION, 0, expected_seq), (magic, version, seq, expected_seq)
        expected_seq += 1
        payload = raw[pos + HDR.size:pos + HDR.size + length]
        assert len(payload) == length
        pos += HDR.size + length
        if kind == RSP_ACK:
            assert len(payload) == ACK.size and payload[1:4] == b'\0\0\0'
            kinds.append(ACK.unpack(payload))
        else:
            assert kind == DATA
            first = parse_data(payload, 2, 3000)
            assert first == expected_sample
            expected_sample += 3000
            kinds.append('DATA')
    assert kinds[0] == (CMD_CONFIG, 0) and kinds[1] == (CMD_START, 0) and kinds[-1] == (CMD_STOP, 0)
    assert kinds.count('DATA') > 100
    print(f'PC_CLIENT_PARSE_PASS messages={len(kinds)} data={kinds.count("DATA")} samples_per_channel={expected_sample}')


with tempfile.TemporaryDirectory(prefix='sdr-icd-') as directory:
    temp = Path(directory)
    (temp / 'stub.h').write_text(stub)
    for header in ('xparameters.h', 'axi_dmac.h', 'ad9361_api.h', 'axi_adc_core.h',
                   'xil_cache.h', 'xpseudo_asm.h', 'xtime_l.h', 'lwip/tcp.h'):
        target = temp / header
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('#include "stub.h"\n')
    (temp / 'test.c').write_text(harness)
    executable = temp / 'test'
    for uncached, blocks in ((1, 32), (0, 256)):
        subprocess.run(['gcc', '-std=gnu11', '-O2', '-no-pie', '-Wall', '-Wextra', '-Werror',
                        '-DPLUTOSKY_STREAM_UNCACHED=' + str(uncached),
                        '-DPLUTOSKY_STREAM_RING_BLOCKS=' + str(blocks),
                        '-I' + str(temp), '-I' + str(app / 'src'), str(temp / 'test.c'),
                        '-o', str(executable)], check=True)
        stream = temp / f'session-{blocks}.bin'
        subprocess.run([str(executable), str(stream)], check=True, stdout=subprocess.DEVNULL if blocks == 256 else None)
        check_with_pc_client(stream)
