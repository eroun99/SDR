/* Continuous RX: queued ADI DMAC descriptors -> DDR -> no-copy lwIP TCP.
 * All calls/callbacks execute on CPU0's main loop, never from an RF/DMA ISR.
 * A buffer remains owned by TCP until tcp_sent acknowledges header + payload.
 */
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "parameters.h"
#include "rx_stream.h"
#include "rx_config.h"
#include "axi_dmac.h"
#include "ad9361_api.h"
#include "axi_adc_core.h"
#include "xil_cache.h"
#include "xil_mmu.h"
#include "xpseudo_asm.h"
#include "xtime_l.h"
#include "lwip/tcp.h"

#define BLOCK_BYTES RX_STREAM_BLOCK_BYTES
#define BLOCK_SAMPLES (BLOCK_BYTES / 4U)
#define RING_COUNT PLUTOSKY_STREAM_RING_BLOCKS
#define DMA_DEPTH 3U /* Four hardware IDs; leave one ID out of flight. */
#define HEADER_BYTES 64U
#define WARMUP_BLOCKS 2U
#define ADC_OVF_REG 0x88U /* local HDL up_adc_common: sticky overflow, W1C bit 2 */
#define ADC_OVF_BIT 4U
#define FAULT_ADC 2U
#define FAULT_STARVED 4U
#define FAULT_TIMEOUT 8U
#define FAULT_DMA 16U
#define FAULT_RING 32U
/* After a fault: abort a peer that acknowledged nothing for this long. */
#define FAULT_CLOSE_SECONDS 10U
#define FLAG_DATA 1U
#define FLAG_END 0x80000000U
#define MMU_SECTION_BYTES (1024U * 1024U)

enum buffer_state { FREE, DMA, READY, TCP };
/* A9 attributes cover whole 1 MiB sections. Do not share any of these sections
 * with cached lwIP headers, the heap, stacks, or unrelated application data. */
static uint8_t buffers[RING_COUNT][BLOCK_BYTES] __attribute__((aligned(MMU_SECTION_BYTES)));
_Static_assert(sizeof(buffers) % MMU_SECTION_BYTES == 0, "RX ring must cover complete MMU sections");
_Static_assert(RING_COUNT == 32 || RING_COUNT == 256, "Use the measured 8 MiB or transient 64 MiB profile");
static int payload_uncached;
static uint64_t payload_flush_calls, payload_flush_bytes, skipped_flush_calls;

/* GNU ld --wrap redirects the GEM driver's external cache-flush calls here.
 * All other addresses retain the original BSP function and cache semantics.
 * The initial ring clean also reaches the real BSP function, BEFORE changing
 * MMU attributes. Never skip maintenance solely because data came from DMA. */
void __real_Xil_DCacheFlushRange(INTPTR address, uint32_t length);
void __wrap_Xil_DCacheFlushRange(INTPTR address, uint32_t length)
{
    uintptr_t start = (uintptr_t)address;
    uintptr_t base = (uintptr_t)buffers;
    int within_ring = start >= base && length <= sizeof(buffers) &&
                      start - base <= sizeof(buffers) - length;
    if (within_ring) {
        payload_flush_calls++;
        payload_flush_bytes += length;
        if (payload_uncached) {
            skipped_flush_calls++;
            /* Retain ordering before the GEM publishes its TX descriptor. */
            dmb();
            return;
        }
    }
    __real_Xil_DCacheFlushRange(address, length);
}
static struct {
    enum buffer_state state;
    uint8_t id, accepted;
    uint64_t sequence;
} slots[RING_COUNT];
static struct axi_dmac *dma;
static struct ad9361_rf_phy *radio;
static struct {
    struct tcp_pcb *pcb;
    uint32_t session, fs, bw, channels, fault, overflows, starvation;
    uint64_t lo, submitted, completed, next_send, next_ack;
    uint32_t in_dma, pending_slot, send_offset, ack_offset;
    uint8_t terminal_queued, primed;
    uint32_t terminal_acked; /* Bytes of the terminal header acknowledged. */
    XTime progress, last_submit, fault_time; /* fault_time: last ACK after the fault */
    XTime last_block_ack, max_block_ack_gap;
    uint32_t ring_high_water, observed_nrtx_max, observed_dupacks_max;
    uint32_t sampled_snd_wnd, sampled_cwnd, write_err_mem, output_errors, sndbuf_empty_polls;
} stream;
static uint32_t session_counter;
/* Set while the ICD server (port 5000) owns the RX DMA and this DDR ring. */
static int external_owner;

static uint32_t reg_read(uint32_t reg)
{
    uint32_t value;
    axi_dmac_read(dma, reg, &value);
    return value;
}

static void stop_dma(void)
{
    axi_dmac_transfer_stop(dma);
}

static void sample_flow(XTime now)
{
    uint64_t used = stream.submitted - stream.next_ack;
    XTime gap = now - stream.last_block_ack;
    if (used > stream.ring_high_water) stream.ring_high_water = (uint32_t)used;
    if (gap > stream.max_block_ack_gap) stream.max_block_ack_gap = gap;
    if (!stream.pcb) return;
    stream.sampled_snd_wnd = stream.pcb->snd_wnd;
    stream.sampled_cwnd = stream.pcb->cwnd;
    if (stream.pcb->nrtx > stream.observed_nrtx_max)
        stream.observed_nrtx_max = stream.pcb->nrtx;
    if (stream.pcb->dupacks > stream.observed_dupacks_max)
        stream.observed_dupacks_max = stream.pcb->dupacks;
}

static void print_flow(void)
{
    printf("STREAM_FLOW session=%" PRIu32 " ring_used=%" PRIu64 "/%u ring_peak=%" PRIu32
           " max_block_ack_gap_us=%" PRIu64 " nrtx_observed_max=%" PRIu32
           " dupacks_observed_max=%" PRIu32 " snd_wnd=%" PRIu32 " cwnd=%" PRIu32
           " write_err_mem=%" PRIu32 " output_errors=%" PRIu32 " sndbuf_empty_polls=%" PRIu32 "\r\n",
           stream.session, stream.submitted - stream.next_ack, (unsigned)RING_COUNT, stream.ring_high_water,
           (uint64_t)stream.max_block_ack_gap * 1000000U / COUNTS_PER_SECOND,
           stream.observed_nrtx_max, stream.observed_dupacks_max,
           stream.sampled_snd_wnd, stream.sampled_cwnd, stream.write_err_mem, stream.output_errors,
           stream.sndbuf_empty_polls);
}

static void fail_stream(uint32_t reason)
{
    XTime now;
    if (stream.fault) return;
    XTime_GetTime(&now);
    sample_flow(now);
    stream.fault = reason;
    stream.fault_time = now;
    stop_dma();
    printf("STREAM_FAULT session=%" PRIu32 " reason=0x%08" PRIx32
           " dma_completed=%" PRIu64 " acked_data_blocks=%" PRIu64 "\r\n",
           stream.session, reason, stream.completed,
           stream.next_ack > WARMUP_BLOCKS ? stream.next_ack - WARMUP_BLOCKS : 0);
    print_flow();
}

static void clear_connection(void)
{
    stop_dma();
    /* PCB can already be freed in an error callback: use stored samples only. */
    if (stream.pcb && !stream.fault) print_flow();
    if (stream.pcb)
        printf("STREAM_CACHE session=%" PRIu32 " policy=%s payload_flush_calls=%" PRIu64
               " requested_bytes=%" PRIu64 " skipped_calls=%" PRIu64 "\r\n",
               stream.session, payload_uncached ? "uncached" : "cached",
               payload_flush_calls, payload_flush_bytes, skipped_flush_calls);
    stream.pcb = NULL;
    memset(slots, 0, sizeof(slots));
}

static void connection_error(void *arg, err_t error)
{
    (void)arg;
    (void)error;
    clear_connection();
}

static void abort_connection(void)
{
    struct tcp_pcb *pcb = stream.pcb;
    if (pcb) {
        tcp_arg(pcb, NULL);
        tcp_recv(pcb, NULL);
        tcp_sent(pcb, NULL);
        tcp_err(pcb, NULL);
        tcp_abort(pcb); /* Release lwIP references before releasing buffer ownership. */
    }
    clear_connection();
}

static err_t receive_data(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t error)
{
    (void)arg;
    (void)pcb;
    (void)error;
    /* Data port is board -> PC only. Close it to stop acquisition. */
    if (p) pbuf_free(p);
    abort_connection();
    return ERR_ABRT;
}

static err_t acknowledged(void *arg, struct tcp_pcb *pcb, u16_t length)
{
    uint32_t remaining = length;
    (void)arg;
    (void)pcb;
    if (stream.fault) XTime_GetTime(&stream.fault_time);
    while (remaining && stream.next_ack < stream.next_send + (stream.send_offset != 0)) {
        unsigned index = (unsigned)(stream.next_ack % RING_COUNT);
        uint32_t count = HEADER_BYTES + BLOCK_BYTES - stream.ack_offset;
        if (count > remaining) count = remaining;
        stream.ack_offset += count;
        remaining -= count;
        if (stream.ack_offset == HEADER_BYTES + BLOCK_BYTES) {
            if (!stream.fault) {
                XTime now;
                XTime_GetTime(&now);
                if (now - stream.last_block_ack > stream.max_block_ack_gap)
                    stream.max_block_ack_gap = now - stream.last_block_ack;
                stream.last_block_ack = now;
            }
            slots[index].state = FREE;
            stream.next_ack++;
            stream.ack_offset = 0;
        }
    }
    /* Any remaining bytes belong to the terminal, header-only record. */
    if (stream.terminal_queued) stream.terminal_acked += remaining;
    return ERR_OK;
}

static void put32(uint8_t *p, uint32_t value)
{
    unsigned i;
    for (i = 0; i < 4; i++) p[i] = (uint8_t)(value >> (i * 8));
}

static void put64(uint8_t *p, uint64_t value)
{
    put32(p, (uint32_t)value);
    put32(p + 4, (uint32_t)(value >> 32));
}

static void make_header(uint8_t header[HEADER_BYTES], uint64_t sequence, int terminal)
{
    memset(header, 0, HEADER_BYTES);
    memcpy(header, stream.channels == 2 ? "IQC2" : "IQC1", 4);
    header[4] = stream.channels == 2 ? 2 : 1;
    header[6] = HEADER_BYTES;
    put32(header + 8, stream.session);
    put32(header + 12, (terminal ? FLAG_END | stream.fault : FLAG_DATA) |
                      (stream.channels == 2 ? 0x100U : 0U));
    put32(header + 16, stream.fs);
    put32(header + 20, stream.bw);
    put64(header + 24, stream.lo);
    put64(header + 32, sequence);
    put64(header + 40, sequence * (BLOCK_SAMPLES / stream.channels));
    put32(header + 48, terminal ? 0 : BLOCK_BYTES);
    put32(header + 52, terminal ? 0 : BLOCK_SAMPLES / stream.channels);
    put32(header + 56, stream.overflows);
    put32(header + 60, stream.starvation);
}

static void service_dma(void)
{
    uint32_t busy, done, adc;
    unsigned i;
    XTime now;
    if (!stream.pcb || stream.fault) return;
    XTime_GetTime(&now);
    busy = reg_read(AXI_DMAC_REG_TRANSFER_SUBMIT) & AXI_DMAC_QUEUE_FULL;
    if (stream.pending_slot < RING_COUNT && !busy) {
        slots[stream.pending_slot].accepted = 1;
        stream.pending_slot = RING_COUNT;
        stream.primed = 1;
    }
    done = reg_read(AXI_DMAC_REG_TRANSFER_DONE);
    /* Retire only accepted descriptors: DONE may still contain an old ID bit
     * until a posted SUBMIT has crossed the hardware request handshake. */
    for (i = 0; i < DMA_DEPTH; i++) {
        unsigned index = (unsigned)(stream.completed % RING_COUNT);
        if (slots[index].state != DMA || !slots[index].accepted ||
            !(done & (1U << slots[index].id))) break;
        if (payload_uncached) {
            /* DMA completion precedes subsequent CPU reads/GEM descriptor use. */
            dmb();
        } else {
            Xil_DCacheInvalidateRange((INTPTR)buffers[index], BLOCK_BYTES);
        }
        slots[index].state = READY;
        stream.completed++;
        stream.in_dma--;
        stream.progress = now;
        sample_flow(now);
        if (stream.completed <= WARMUP_BLOCKS) {
            /* Drop two blocks while the previously stopped FIFO drains.
             * Clearing its sticky overflow before DMA starts is insufficient:
             * the overflow source can still be asserted until FIFO space opens.
             * Block 1 can already be entering the DMA before block 0's DDR
             * completion. Discard block 1 too; never clear overflow after it. */
            slots[index].state = FREE;
            stream.next_send = stream.next_ack = stream.completed;
            if (stream.completed == 1)
                axi_adc_write(radio->rx_adc, ADC_OVF_REG, ADC_OVF_BIT);
        }
    }
    /* A conservative continuity failure: all armed transfers drained before
     * software replenished them. Do not hide this by restarting the DMA.
     * The DMA writes only submitted slots, so a slot still owned by TCP is not
     * a fault until the queued transfers ran out: then the ring was full. */
    if (stream.primed && stream.in_dma == 0) {
        if (slots[stream.submitted % RING_COUNT].state != FREE) {
            fail_stream(FAULT_RING);
        } else {
            stream.starvation++;
            fail_stream(FAULT_STARVED);
        }
        return;
    }
    while (!busy && stream.in_dma < DMA_DEPTH) {
        unsigned index = (unsigned)(stream.submitted % RING_COUNT);
        uint32_t id;
        if (slots[index].state != FREE) break;
        id = reg_read(AXI_DMAC_REG_TRANSFER_ID) & 3U;
        slots[index].state = DMA;
        slots[index].id = (uint8_t)id;
        slots[index].accepted = 0;
        slots[index].sequence = stream.submitted;
        axi_dmac_write(dma, AXI_DMAC_REG_DEST_ADDRESS, (uint32_t)(uintptr_t)buffers[index]);
        axi_dmac_write(dma, AXI_DMAC_REG_TRANSFER_SUBMIT, AXI_DMAC_TRANSFER_SUBMIT);
        stream.pending_slot = index;
        stream.submitted++;
        stream.in_dma++;
        if (stream.submitted - stream.next_ack > stream.ring_high_water)
            stream.ring_high_water = (uint32_t)(stream.submitted - stream.next_ack);
        stream.last_submit = now;
        busy = reg_read(AXI_DMAC_REG_TRANSFER_SUBMIT) & AXI_DMAC_QUEUE_FULL;
        if (!busy) {
            slots[index].accepted = 1;
            stream.pending_slot = RING_COUNT;
            stream.primed = 1;
        }
    }
    /* The board routes cpack/DMA backpressure through util_adcfifo to adc_dovf.
     * Local HDL register 0x88 is sticky, unlike channel PN/over-range status. */
    adc = 0;
    if (stream.completed > 1) axi_adc_read(radio->rx_adc, ADC_OVF_REG, &adc);
    if (adc & ADC_OVF_BIT) {
        stream.overflows++;
        fail_stream(FAULT_ADC);
    } else if (now - stream.progress > COUNTS_PER_SECOND / 2 ||
               (busy && now - stream.last_submit > COUNTS_PER_SECOND / 2)) {
        fail_stream(FAULT_TIMEOUT);
    }
}

static err_t accept_stream(void *arg, struct tcp_pcb *pcb, err_t error)
{
    int ret;
    (void)arg;
    if (error != ERR_OK || stream.pcb || external_owner) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    memset(&stream, 0, sizeof(stream));
    memset(slots, 0, sizeof(slots));
    stream.pcb = pcb;
    stream.session = ++session_counter;
    stream.channels = rx_config_channels();
    stream.pending_slot = RING_COUNT;
    payload_flush_calls = payload_flush_bytes = skipped_flush_calls = 0;
    ret = ad9361_get_rx_lo_freq(radio, &stream.lo);
    if (!ret) ret = ad9361_get_rx_sampling_freq(radio, &stream.fs);
    if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &stream.bw);
    if (ret || !rx_config_ready() || !rx_config_values_valid(stream.fs, stream.bw)) {
        stream.fault = FAULT_DMA;
        abort_connection();
        return ERR_ABRT;
    }
    tcp_arg(pcb, NULL);
    tcp_recv(pcb, receive_data);
    tcp_sent(pcb, acknowledged);
    tcp_err(pcb, connection_error);
    tcp_nagle_disable(pcb);
    /* UART output can block for milliseconds. Print before arming the DMA. */
    printf("STREAM_START session=%" PRIu32 " fs_hz=%" PRIu32 " bytes_per_second=%" PRIu32
           " block_bytes=%u buffers=%u cache=%s mode=queued_dma_tcp_nocopy\r\n",
           stream.session, stream.fs, stream.fs * 4 * stream.channels, BLOCK_BYTES, RING_COUNT,
           payload_uncached ? "uncached" : "cached");
    stop_dma();
    axi_dmac_write(dma, AXI_DMAC_REG_IRQ_MASK, 3);
    axi_dmac_write(dma, AXI_DMAC_REG_IRQ_PENDING, 3);
    axi_dmac_write(dma, AXI_DMAC_REG_FLAGS, 0);
    axi_dmac_write(dma, AXI_DMAC_REG_X_LENGTH, BLOCK_BYTES - 1);
    axi_dmac_write(dma, AXI_DMAC_REG_Y_LENGTH, 0);
    axi_dmac_write(dma, AXI_DMAC_REG_DEST_STRIDE, 0);
    /* Pre-stream FIFO overflow is expected while acquisition was stopped. */
    axi_adc_write(radio->rx_adc, ADC_OVF_REG, ADC_OVF_BIT);
    axi_dmac_write(dma, AXI_DMAC_REG_CTRL, AXI_DMAC_CTRL_ENABLE);
    XTime_GetTime(&stream.progress);
    stream.last_block_ack = stream.progress;
    stream.last_submit = stream.progress;
    service_dma();
    return ERR_OK;
}

static void send_data(void)
{
    unsigned budget = 8;
    while (stream.pcb && budget--) {
        uint8_t header[HEADER_BYTES];
        unsigned index = (unsigned)(stream.next_send % RING_COUNT);
        err_t result;
        uint32_t count;
        if (stream.next_send >= stream.completed) {
            if (stream.fault && !stream.terminal_queued) {
                make_header(header, stream.next_send > WARMUP_BLOCKS ?
                            stream.next_send - WARMUP_BLOCKS : 0, 1);
                result = tcp_write(stream.pcb, header, HEADER_BYTES, TCP_WRITE_FLAG_COPY);
                if (result == ERR_OK) {
                    stream.terminal_queued = 1;
                } else if (result == ERR_MEM) stream.write_err_mem++;
                else abort_connection();
            }
            break;
        }
        if (stream.send_offset == 0) {
            make_header(header, stream.next_send - WARMUP_BLOCKS, 0);
            result = tcp_write(stream.pcb, header, HEADER_BYTES, TCP_WRITE_FLAG_COPY);
            if (result == ERR_MEM) { stream.write_err_mem++; break; }
            if (result != ERR_OK) { abort_connection(); break; }
            slots[index].state = TCP;
            stream.send_offset = HEADER_BYTES;
        }
        count = tcp_sndbuf(stream.pcb);
        if (count > HEADER_BYTES + BLOCK_BYTES - stream.send_offset)
            count = HEADER_BYTES + BLOCK_BYTES - stream.send_offset;
        /* Bound CPU time between DMA polls, and pack multiple MSS per call. */
        if (count > 16U * 1460U) count = 16U * 1460U;
        if (!count) { stream.sndbuf_empty_polls++; break; }
        result = tcp_write(stream.pcb, buffers[index] + stream.send_offset - HEADER_BYTES,
                           (u16_t)count, TCP_WRITE_FLAG_MORE); /* no COPY */
        if (result == ERR_MEM) { stream.write_err_mem++; break; }
        if (result != ERR_OK) { abort_connection(); break; }
        stream.send_offset += count;
        if (stream.send_offset == HEADER_BYTES + BLOCK_BYTES) {
            stream.next_send++;
            stream.send_offset = 0;
        }
        service_dma();
    }
    /* Retry previously queued segments too, including after tcp_write or the
     * GEM output path temporarily ran out of descriptors/pbufs. */
    if (stream.pcb && tcp_output(stream.pcb) != ERR_OK) stream.output_errors++;
}

int rx_stream_init(struct axi_dmac *dmac, struct ad9361_rf_phy *phy)
{
    struct tcp_pcb *listener, *bound;
    unsigned offset;
    dma = dmac;
    radio = phy;
    if (dma->direction != DMA_DEV_TO_MEM || dma->max_length < BLOCK_BYTES - 1)
        return -EINVAL;
    if ((uintptr_t)buffers & (MMU_SECTION_BYTES - 1)) return -EINVAL;
    /* Clean dirty startup BSS before changing attributes. There is no active
     * RX DMA yet. NORM_NONCACHE covers both inner and outer cacheability. */
    payload_uncached = 0;
    Xil_DCacheFlushRange((INTPTR)buffers, sizeof(buffers));
#if PLUTOSKY_STREAM_UNCACHED
    for (offset = 0; offset < sizeof(buffers); offset += MMU_SECTION_BYTES)
        Xil_SetTlbAttributes((INTPTR)buffers + offset, NORM_NONCACHE);
    dmb();
    payload_uncached = 1;
#else
    (void)offset;
#endif
    printf("RX_CACHE policy=%s base=0x%08" PRIxPTR " bytes=%u section_bytes=%u\r\n",
           payload_uncached ? "uncached" : "cached", (uintptr_t)buffers,
           (unsigned)sizeof(buffers), MMU_SECTION_BYTES);
    listener = tcp_new();
    if (!listener) return -ENOMEM;
    if (tcp_bind(listener, IP_ADDR_ANY, IQ_STREAM_PORT) != ERR_OK) {
        tcp_abort(listener);
        return -EADDRINUSE;
    }
    bound = tcp_listen(listener);
    if (!bound) { tcp_abort(listener); return -ENOMEM; }
    tcp_accept(bound, accept_stream);
    printf("IQ_LISTEN ip=192.168.10.2 port=%u protocol=IQC1_1RX_IQC2_2RX block_bytes=%u\r\n",
           IQ_STREAM_PORT, BLOCK_BYTES);
    return 0;
}

/* After a fault the session is over: once the terminal header is acknowledged,
 * close so the board is not held busy by a peer that keeps the socket open (no
 * TCP keepalive here). A peer that stops acknowledging the backlog is aborted. */
static void finish_faulted(void)
{
    struct tcp_pcb *pcb = stream.pcb;
    XTime now;
    if (!pcb || !stream.fault) return;
    if (stream.terminal_acked >= HEADER_BYTES) {
        printf("STREAM_CLOSE session=%" PRIu32 " reason=terminal_acknowledged fault=0x%08" PRIx32 "\r\n",
               stream.session, stream.fault);
        tcp_arg(pcb, NULL);
        tcp_recv(pcb, NULL);
        tcp_sent(pcb, NULL);
        tcp_err(pcb, NULL);
        /* Everything was acknowledged, so lwIP holds no ring references. */
        if (tcp_close(pcb) != ERR_OK) tcp_abort(pcb);
        clear_connection();
        return;
    }
    XTime_GetTime(&now);
    if (now - stream.fault_time > (XTime)COUNTS_PER_SECOND * FAULT_CLOSE_SECONDS) {
        printf("STREAM_CLOSE session=%" PRIu32 " reason=terminal_not_acknowledged fault=0x%08" PRIx32 "\r\n",
               stream.session, stream.fault);
        abort_connection();
    }
}

void rx_stream_poll(void)
{
    if (!stream.pcb) return;
    service_dma();
    send_data();
    finish_faulted();
}

/* True while either data protocol owns the RX DMA: blocks retune and snapshots. */
int rx_stream_active(void) { return stream.pcb != NULL || external_owner; }
int rx_stream_connected(void) { return stream.pcb != NULL; }

int rx_stream_claim_ring(void)
{
    if (stream.pcb || external_owner) return -EBUSY;
    external_owner = 1;
    memset(slots, 0, sizeof(slots));
    return 0;
}

void rx_stream_release_ring(void)
{
    stop_dma();
    external_owner = 0;
}

uint8_t *rx_stream_ring(void) { return &buffers[0][0]; }
uint32_t rx_stream_ring_blocks(void) { return RING_COUNT; }
int rx_stream_payload_uncached(void) { return payload_uncached; }
uint32_t rx_stream_fault(void) { return stream.fault; }
