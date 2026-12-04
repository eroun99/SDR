"""WSL/Linux: exercise the actual DMA/TCP C engine with asynchronous register/ACK models."""
from pathlib import Path
import subprocess
import tempfile

app = Path(__file__).resolve().parents[1]
stub = r'''
#ifndef TEST_STUB_H
#define TEST_STUB_H
#include <stdint.h>
#include <stddef.h>
#include <errno.h>
#include <string.h>
#include <assert.h>
typedef uintptr_t INTPTR;
typedef uint64_t XTime;
typedef uint16_t u16_t;
typedef int err_t;
#define COUNTS_PER_SECOND 1000000U
#define ERR_OK 0
#define ERR_MEM -1
#define ERR_ABRT -2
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
#define DMA_DEV_TO_MEM 1
struct axi_dmac { unsigned direction, max_length; };
struct axi_adc { int unused; };
struct ad9361_rf_phy { struct axi_adc *rx_adc; };
struct pbuf { int unused; };
struct tcp_pcb { uint32_t snd_wnd,cwnd; unsigned nrtx,dupacks; };
static struct tcp_pcb listener, pcb={65535,65535,0,0};
static XTime ticks;
static int config_valid=1;
static unsigned config_channels=1;
unsigned rx_config_channels(void) { return config_channels; }
static uint32_t current_fs=25600000, current_bw=20000000;
int rx_config_ready(void) { return config_valid; }
int rx_config_values_valid(uint32_t fs,uint32_t bw) {
  return bw>=2000000 && bw<=(config_channels==2?10000000U:20000000U) && fs==((uint64_t)bw*32+24)/25;
}
static uint32_t regs[0x500/4], adc_status;
static int defer_accept, write_blocked, output_calls, invalidated;
int flushed;
static unsigned mmu_sections, barriers;
static uintptr_t first_section;
static unsigned aborts;
static unsigned hw_ids[4], hw_addresses[4], hw_count;
static unsigned pending_bytes, copied_headers, referenced_payloads;
static const void *last_payload;
static uint8_t last_header[64];
static void XTime_GetTime(XTime *t) { *t=ticks; }
void Xil_DCacheFlushRange(INTPTR a,unsigned n);
static void Xil_DCacheInvalidateRange(INTPTR a,unsigned n) { (void)a;(void)n;invalidated++; }
#define NORM_NONCACHE 0x11de2U
static void check_cache_transition(void);
void Xil_SetTlbAttributes(INTPTR address,unsigned attribute) {
  if(attribute!=NORM_NONCACHE || (address & 0xfffffU)!=0)
    fprintf(stderr,"MMU_TEST address=%" PRIxPTR " attribute=%x expected=%x\n",address,attribute,NORM_NONCACHE);
  assert(attribute==NORM_NONCACHE && (address & 0xfffffU)==0);
  check_cache_transition();
  if(!mmu_sections) first_section=address;
  assert(address==first_section+(uintptr_t)mmu_sections*0x100000U);
  mmu_sections++;
}
static void dmb(void) { barriers++; }
static int axi_adc_read(struct axi_adc *p,unsigned r,uint32_t *v) { (void)p;assert(r==0x88);*v=adc_status;return 0; }
static int axi_adc_write(struct axi_adc *p,unsigned r,uint32_t v) { (void)p;assert(r==0x88);adc_status &= ~v;return 0; }
static int axi_dmac_read(struct axi_dmac *p,unsigned r,uint32_t *v) { (void)p;*v=regs[r/4];return 0; }
static void accept_pending(void) {
  unsigned id=regs[0x404/4]; assert(hw_count<4);
  hw_ids[hw_count]=id;hw_addresses[hw_count]=regs[0x410/4];hw_count++;
  regs[0x428/4] &= ~(1U<<id);regs[0x404/4]=(id+1)&3;regs[0x408/4]=0;
}
static int axi_dmac_write(struct axi_dmac *p,unsigned r,uint32_t v) {
  (void)p;regs[r/4]=v;
  if(r==0x400 && v==0) { hw_count=0; regs[0x404/4]=regs[0x408/4]=regs[0x428/4]=0; }
  if(r==0x408 && v==1 && !defer_accept) accept_pending();
  return 0;
}
static void axi_dmac_transfer_stop(struct axi_dmac *p) { axi_dmac_write(p,0x400,0); }
static int ad9361_get_rx_lo_freq(struct ad9361_rf_phy *p,uint64_t *v) { (void)p;*v=1000000000;return 0; }
static int ad9361_get_rx_sampling_freq(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=current_fs;return 0; }
static int ad9361_get_rx_rf_bandwidth(struct ad9361_rf_phy *p,uint32_t *v) { (void)p;*v=current_bw;return 0; }
static struct tcp_pcb *tcp_new(void) { return &listener; }
static err_t tcp_bind(struct tcp_pcb *p,const void *a,unsigned n) { (void)p;(void)a;assert(n==5002);return 0; }
static struct tcp_pcb *tcp_listen(struct tcp_pcb *p) { return p; }
static void tcp_arg(struct tcp_pcb *p,void *v) { (void)p;(void)v; }
static void tcp_accept(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,err_t)) { (void)p;(void)f; }
static void tcp_recv(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,struct pbuf*,err_t)) { (void)p;(void)f; }
static void tcp_sent(struct tcp_pcb *p,err_t (*f)(void*,struct tcp_pcb*,u16_t)) { (void)p;(void)f; }
static void tcp_err(struct tcp_pcb *p,void (*f)(void*,err_t)) { (void)p;(void)f; }
static void tcp_nagle_disable(struct tcp_pcb *p) { (void)p; }
static void tcp_abort(struct tcp_pcb *p) { (void)p;aborts++;pending_bytes=0; }
static void pbuf_free(struct pbuf *p) { (void)p; }
static unsigned closes;
static err_t tcp_close(struct tcp_pcb *p) { (void)p;closes++;return ERR_OK; }
static unsigned tcp_sndbuf(struct tcp_pcb *p) { (void)p;return 65535-pending_bytes; }
static err_t tcp_write(struct tcp_pcb *p,const void *data,u16_t n,int flags) {
  (void)p;if(write_blocked || n>65535-pending_bytes) return ERR_MEM;
  if(flags&TCP_WRITE_FLAG_COPY) { assert(n==64);memcpy(last_header,data,n);copied_headers++; }
  else { referenced_payloads++;last_payload=data; }
  /* Match the GEM driver's per-pbuf cache maintenance, linked through --wrap. */
  Xil_DCacheFlushRange((INTPTR)data,n);
  pending_bytes+=n;return ERR_OK;
}
static err_t tcp_output(struct tcp_pcb *p) { (void)p;output_calls++;return ERR_OK; }
#endif
'''
harness = r'''
#include "rx_stream.c"
static void check_cache_transition(void) { assert(!payload_uncached && flushed>=1); }
static struct axi_adc adc;
static struct ad9361_rf_phy phy={&adc};
static struct axi_dmac dmac={DMA_DEV_TO_MEM,0xffffff};
static void complete_one(void) {
  unsigned id, address, i;
  assert(hw_count);id=hw_ids[0];address=hw_addresses[0];
  memmove(hw_ids,hw_ids+1,(hw_count-1)*sizeof(*hw_ids));
  memmove(hw_addresses,hw_addresses+1,(hw_count-1)*sizeof(*hw_addresses));hw_count--;
  regs[0x428/4] |= 1U<<id;
  for(i=0;i<RING_COUNT;i++) if((uint32_t)(uintptr_t)buffers[i]==address) {
    assert(slots[i].state==DMA);memset(buffers[i],(unsigned char)slots[i].sequence,BLOCK_BYTES);return;
  }
  assert(0);
}
static void ack_all(void) {
  unsigned count=pending_bytes;
  pending_bytes=0;
  assert(acknowledged(NULL,&pcb,(u16_t)count)==ERR_OK);
}
static void start(void) {
  defer_accept=0;write_blocked=0;adc_status=0;pending_bytes=0;
  assert(accept_stream(NULL,&pcb,ERR_OK)==ERR_OK);
  assert(hw_count==3 && stream.in_dma==3 && !stream.fault);
}
static void warmup(void) {
  adc_status=4;complete_one();rx_stream_poll();
  assert(stream.completed==1 && stream.next_ack==1 && stream.next_send==1);
  assert(adc_status==0 && copied_headers==0);
  complete_one();rx_stream_poll();
  assert(stream.completed==2 && stream.next_ack==2 && stream.next_send==2);
  assert(copied_headers==0);
}
int main(void) {
  unsigned i, guard, before;
  int real_before;
  assert(rx_stream_init(&dmac,&phy)==0 && flushed==1);
#if PLUTOSKY_STREAM_UNCACHED
  assert(payload_uncached && mmu_sections==sizeof(buffers)/MMU_SECTION_BYTES && skipped_flush_calls==0);
#else
  assert(!payload_uncached && mmu_sections==0);
#endif
  /* Only a fully contained, already-uncached RX payload may skip real cache
   * maintenance. Stack/header data and overlapping ranges must use the BSP. */
  real_before=flushed;
  Xil_DCacheFlushRange((INTPTR)buffers+32,1460);
  Xil_DCacheFlushRange((INTPTR)buffers+sizeof(buffers)-32,32);
#if PLUTOSKY_STREAM_UNCACHED
  assert(flushed==real_before && skipped_flush_calls==2);
#else
  assert(flushed==real_before+2 && skipped_flush_calls==0);
#endif
  real_before=flushed;
  Xil_DCacheFlushRange((INTPTR)last_header,64);
  Xil_DCacheFlushRange((INTPTR)buffers-1,32);
  Xil_DCacheFlushRange((INTPTR)buffers+sizeof(buffers)-16,32);
  Xil_DCacheFlushRange((INTPTR)buffers+sizeof(buffers),1);
  Xil_DCacheFlushRange((INTPTR)buffers,UINT32_MAX);
  assert(flushed==real_before+5);
  i=payload_uncached;payload_uncached=0;
  Xil_DCacheFlushRange((INTPTR)buffers,32);
  assert(flushed==real_before+6);payload_uncached=(int)i;
  start();warmup();complete_one();rx_stream_poll();
  ticks+=5000;pcb.nrtx=2;pcb.dupacks=3;pcb.snd_wnd=4096;pcb.cwnd=2920;
  sample_flow(ticks);
  assert(stream.observed_nrtx_max==2 && stream.observed_dupacks_max==3);
  assert(stream.sampled_snd_wnd==4096 && stream.sampled_cwnd==2920);
  assert(stream.max_block_ack_gap>=5000);
  pcb.nrtx=pcb.dupacks=0;pcb.snd_wnd=pcb.cwnd=65535;
  assert(copied_headers==1 && referenced_payloads>0 && last_payload!=NULL);
  assert(memcmp(last_header,"IQC1",4)==0 && last_header[32]==0 && last_header[40]==0);
  assert(slots[2].state==TCP && stream.next_ack==2);
  before=stream.send_offset;write_blocked=1;rx_stream_poll();assert(stream.send_offset==before);
  assert(stream.sndbuf_empty_polls>0);
  write_blocked=0;
  /* Partial ACKs must not release the no-copy block. */
  ack_all();assert(slots[2].state==TCP);
  before=stream.send_offset;write_blocked=1;rx_stream_poll();
  assert(stream.write_err_mem>0 && stream.send_offset==before);write_blocked=0;
  for(guard=0;guard<20 && stream.next_send<3;guard++) { rx_stream_poll();ack_all(); }
  assert(stream.next_send==3 && stream.next_ack==3 && slots[2].state==FREE);
  /* Run across multiple hardware-ID and DDR-ring wraps. */
  for(i=0;i<RING_COUNT*2+16;i++) {
    complete_one();rx_stream_poll();
    for(guard=0;guard<20 && stream.next_ack<stream.completed;guard++) { ack_all();rx_stream_poll(); }
    ack_all();assert(!stream.fault && stream.in_dma==3 && hw_count==3);
  }
  assert(stream.next_ack==stream.completed);
#if PLUTOSKY_STREAM_UNCACHED
  assert(invalidated==0 && barriers>=83 && skipped_flush_calls>0);
  assert(skipped_flush_calls==payload_flush_calls);
#else
  assert(invalidated>=83 && barriers==0 && skipped_flush_calls==0);
#endif
  /* ADC sticky overflow must fail and send an explicit terminal record. */
  adc_status=4;rx_stream_poll();assert(stream.fault==FAULT_ADC && hw_count==0);
  assert(stream.terminal_queued && (last_header[15]&0x80));
  /* The board closes once the terminal record is acknowledged, so a peer that
   * keeps the socket open cannot hold the DMA and the control port busy. */
  before=aborts;i=closes;
  rx_stream_poll();assert(rx_stream_active());
  for(guard=0;guard<4 && rx_stream_active();guard++) { ack_all();rx_stream_poll(); }
  assert(closes==i+1 && aborts==before && !rx_stream_active() && hw_count==0);
  copied_headers=0;start();warmup();
  /* The last old DONE bit must not complete a newly posted, unaccepted ID. */
  defer_accept=1;complete_one();rx_stream_poll();
  assert(stream.pending_slot<RING_COUNT && stream.in_dma==3);
  i=stream.pending_slot;regs[0x428/4] |= 1U<<slots[i].id;
  service_dma();assert(slots[i].state==DMA && !slots[i].accepted);
  accept_pending();defer_accept=0;service_dma();assert(slots[i].state==DMA && slots[i].accepted);
  abort_connection();copied_headers=0;start();warmup();
  complete_one();complete_one();complete_one();rx_stream_poll();
  assert(stream.fault==FAULT_STARVED && stream.starvation==1);
  abort_connection();copied_headers=0;start();warmup();
  write_blocked=1;
  for(i=0;i<RING_COUNT+2 && !stream.fault;i++) {
    complete_one();rx_stream_poll();
    /* Queued transfers still cover a late ACK: no fault before the DMA ran dry. */
    if(stream.fault) assert(stream.in_dma==0);
  }
  assert(stream.fault==FAULT_RING && stream.next_ack==2 && hw_count==0);
  assert(stream.ring_high_water==RING_COUNT);
  /* None of the oldest unacknowledged payload was overwritten. */
  for(i=0;i<BLOCK_BYTES;i++) assert(buffers[2][i]==2);
  /* A peer that acknowledges nothing after the fault is aborted after 10 s of silence. */
  before=aborts;
  ticks+=COUNTS_PER_SECOND*9;rx_stream_poll();assert(rx_stream_active());
  assert(acknowledged(NULL,&pcb,0)==ERR_OK); /* Any ACK restarts the wait. */
  ticks+=COUNTS_PER_SECOND*9;rx_stream_poll();assert(rx_stream_active() && aborts==before);
  ticks+=COUNTS_PER_SECOND*2;rx_stream_poll();
  assert(aborts==before+1 && !rx_stream_active() && hw_count==0);
  /* Ring full but 2 transfers still queued: a late ACK keeps the stream alive. */
  copied_headers=0;start();warmup();write_blocked=1;
  for(i=0;i<RING_COUNT+2 && stream.in_dma==3;i++) { complete_one();rx_stream_poll(); }
  assert(!stream.fault && stream.in_dma==2 && slots[stream.submitted%RING_COUNT].state!=FREE);
  write_blocked=0;
  for(guard=0;guard<100 && stream.in_dma<3 && !stream.fault;guard++) { rx_stream_poll();ack_all(); }
  assert(!stream.fault && stream.in_dma==3 && hw_count==3);
  abort_connection();
  abort_connection();copied_headers=0;start();ticks+=COUNTS_PER_SECOND;rx_stream_poll();
  assert(stream.fault==FAULT_TIMEOUT);
  abort_connection();copied_headers=0;start();
  before=aborts;assert(receive_data(NULL,&pcb,NULL,ERR_OK)==ERR_ABRT);
  assert(aborts==before+1 && !rx_stream_active() && hw_count==0);
  start();before=aborts;assert(accept_stream(NULL,&listener,ERR_OK)==ERR_ABRT);
  assert(aborts==before+1 && rx_stream_active());
  connection_error(NULL,-1);assert(!rx_stream_active());
  current_fs=12800000;current_bw=10000000;copied_headers=0;
  start();warmup();complete_one();rx_stream_poll();
  assert(stream.fs==12800000 && stream.bw==10000000 && copied_headers==1);
  assert(last_header[16]==0 && last_header[17]==0x50 && last_header[18]==0xc3);
  abort_connection();config_channels=2;copied_headers=0;
  start();warmup();complete_one();rx_stream_poll();
  assert(memcmp(last_header,"IQC2",4)==0 && last_header[4]==2 && last_header[13]==1);
  assert(last_header[52]==0 && last_header[53]==0x80 && last_header[54]==0);
  abort_connection();config_valid=0;before=aborts;
  assert(accept_stream(NULL,&pcb,ERR_OK)==ERR_ABRT);
  assert(aborts==before+1 && !rx_stream_active() && hw_count==0);
  config_valid=1;current_bw=14000000;
  assert(accept_stream(NULL,&pcb,ERR_OK)==ERR_ABRT && !rx_stream_active());
  puts("RX_STREAM_TEST_PASS cache_transition/range_guard/linker_wrap/queued_DMA/ID_handshake/wrap/ACK_lifetime/ERR_MEM/overflow/starvation/ring_full/timeout/reconnect/"
       "fault_close_after_terminal_ACK/fault_abort_silent_peer/ring_fault_only_when_DMA_dry");
  return 0;
}
'''
with tempfile.TemporaryDirectory(prefix='sdr-rx-stream-') as directory:
    temp = Path(directory)
    (temp / 'stub.h').write_text(stub)
    for header in ('xparameters.h', 'axi_dmac.h', 'ad9361_api.h', 'axi_adc_core.h',
                   'xil_cache.h', 'xil_mmu.h', 'xpseudo_asm.h', 'xtime_l.h', 'lwip/tcp.h'):
        target = temp / header
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('#include "stub.h"\n')
    (temp / 'test.c').write_text(harness)
    # Keep the real cache API in another object: --wrap operates on undefined
    # external references, exactly as with the BSP/GEM archive in the ARM ELF.
    (temp / 'cache.c').write_text('#include <stdint.h>\nextern int flushed;\n'
        'void Xil_DCacheFlushRange(uintptr_t a,unsigned n) {(void)a;(void)n;flushed++;}\n')
    executable = temp / 'test'
    for cached, blocks in ((False,32),(False,256),(True,32),(True,256)):
        # Old WSL PIE loaders can relocate a large-alignment BSS to a 4 KiB
        # boundary. The target ELF is fixed-address; match that here.
        subprocess.run(['gcc', '-std=c11', '-O2', '-no-pie', '-Wall', '-Wextra', '-Werror',
                        '-DPLUTOSKY_STREAM_UNCACHED='+str(int(not cached)),
                        '-DPLUTOSKY_STREAM_RING_BLOCKS='+str(blocks),
                        '-I'+str(temp), '-I'+str(app / 'src'), str(temp / 'test.c'),
                        str(temp / 'cache.c'), '-Wl,--wrap=Xil_DCacheFlushRange',
                        '-o', str(executable)], check=True)
        subprocess.run([str(executable)], check=True)
