/* SDR ICD v1.0 server: one TCP connection carries CONFIG/START/STOP, ACK and
 * DATA (docs/ICD/SDR_ICD_v1.0.xlsx). All calls run on CPU0's main loop.
 *
 * Data path: the same queued ADI DMAC -> 64 MiB DDR ring as rx_stream.c, owned
 * exclusively while a session runs. RX DMA always fills 256 KiB ring blocks;
 * each DATA message is a copied 32 B header (common + DATA header) followed by
 * pkt_samples x channels x 4 B referenced (no-copy) from the ring, so a
 * message may span blocks and the ring wrap. A block is reused only after TCP
 * acknowledged every byte of payload taken from it.
 *
 * Session: START -> ACK(START) -> DATA... Then STOP, n_blocks reached or an
 * acquisition fault ends it: the current message is completed, ACK(STOP) is
 * queued (status 0, or -EIO for a fault), and the ring is released once all
 * DATA is acknowledged. A CONFIG or START that arrives before that waits.
 */
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "parameters.h"
#include "icd_protocol.h"
#include "icd_server.h"
#include "rx_config.h"
#include "rx_stream.h"
#include "axi_dmac.h"
#include "ad9361_api.h"
#include "axi_adc_core.h"
#include "xil_cache.h"
#include "xpseudo_asm.h"
#include "xtime_l.h"
#include "lwip/tcp.h"

#define BLOCK_BYTES RX_STREAM_BLOCK_BYTES
#define RING_COUNT PLUTOSKY_STREAM_RING_BLOCKS
#define RING_BYTES ((uint64_t)RING_COUNT * BLOCK_BYTES)
#define DMA_DEPTH 3U /* Four hardware IDs; leave one ID out of flight. */
#define WARMUP_BLOCKS 2U /* Stale FIFO data after a DMA stop, see rx_stream.c. */
#define DATA_PREFIX_BYTES (ICD_HEADER_BYTES + ICD_DATA_HEADER_BYTES)
#define ACK_MESSAGE_BYTES (ICD_HEADER_BYTES + ICD_ACK_BYTES)
#define WRITE_CHUNK (16U * 1460U)
#define RECORD_COUNT 512U
#define ACK_QUEUE 8U
#define ADC_OVF_REG 0x88U
#define ADC_OVF_BIT 4U
#define FAULT_ADC 2U
#define FAULT_STARVED 4U
#define FAULT_TIMEOUT 8U
#define FAULT_RING 32U

enum session_state { IDLE, RUNNING, STOPPING, DRAINING };
enum slot_state { FREE, DMA, READY };

/* One queued DATA message: TCP byte position of its end, and ring payload end. */
struct record {
    uint64_t tcp_end, payload_end;
};

static struct axi_dmac *dma;
static struct ad9361_rf_phy *radio;
static uint8_t *ring;
static struct {
    uint8_t state, id, accepted;
} slots[RING_COUNT];

static struct {
    struct tcp_pcb *pcb;
    uint8_t input[256];
    size_t input_used;
    uint32_t rx_seq, tx_seq;
    int eof;
    /* CONFIG accepted on this connection. */
    int configured;
    unsigned mask, channels, gain_mode;
    int16_t gain_db;
    uint32_t fs, bw, pkt_samples, payload_bytes;
    uint64_t lo;
    /* ACKs wait for a DATA message boundary. */
    struct { uint8_t cmd; int32_t status; } acks[ACK_QUEUE];
    unsigned ack_head, ack_count;
    /* Session. Ring positions count bytes from the session's first block. */
    enum session_state state;
    int owns_ring;
    uint32_t n_blocks, sent_messages, fault;
    int32_t stop_status;
    uint64_t submitted, completed, released;
    uint32_t in_dma, pending_slot;
    uint8_t primed;
    XTime progress, last_submit;
    uint64_t send_pos, acked_payload, first_sample;
    uint32_t message_offset; /* Bytes of the current DATA message queued; 0 = boundary. */
    uint64_t tcp_queued, tcp_acked;
    struct record records[RECORD_COUNT];
    unsigned record_head, record_count;
} icd;

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint64_t get64(const uint8_t *p)
{
    return (uint64_t)get32(p) | (uint64_t)get32(p + 4) << 32;
}

static void put16(uint8_t *p, uint16_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
}

static void put32(uint8_t *p, uint32_t value)
{
    put16(p, (uint16_t)value);
    put16(p + 2, (uint16_t)(value >> 16));
}

static void put64(uint8_t *p, uint64_t value)
{
    put32(p, (uint32_t)value);
    put32(p + 4, (uint32_t)(value >> 32));
}

static void put_header(uint8_t *p, uint8_t type, uint32_t payload_len)
{
    put32(p, ICD_MAGIC);
    p[4] = ICD_VERSION;
    p[5] = type;
    put16(p + 6, 0);
    put32(p + 8, icd.tx_seq);
    put32(p + 12, payload_len);
}

/* The ICD defines 0, -EINVAL, -EIO and -ENOSYS (same mapping as sdr_server.c). */
static int32_t icd_status(int status)
{
    if (status >= 0) return ICD_STATUS_OK;
    if (status == -EINVAL || status == -ERANGE) return ICD_STATUS_EINVAL;
    if (status == -ENOSYS) return ICD_STATUS_ENOSYS;
    return ICD_STATUS_EIO;
}

static uint32_t reg_read(uint32_t reg)
{
    uint32_t value;
    axi_dmac_read(dma, reg, &value);
    return value;
}

static void queue_ack(uint8_t cmd, int status)
{
    unsigned index = (icd.ack_head + icd.ack_count) % ACK_QUEUE;
    /* process_input() stops parsing while the queue is full. */
    if (icd.ack_count == ACK_QUEUE) return;
    icd.acks[index].cmd = cmd;
    icd.acks[index].status = icd_status(status);
    icd.ack_count++;
}

static void end_session(void)
{
    if (icd.owns_ring) rx_stream_release_ring(); /* Also stops the DMA. */
    icd.owns_ring = 0;
    icd.state = IDLE;
    icd.message_offset = 0;
    icd.record_count = icd.record_head = 0;
    memset(slots, 0, sizeof(slots));
}

static void reset_connection(void)
{
    end_session();
    memset(&icd, 0, sizeof(icd));
}

static void abort_connection(void)
{
    struct tcp_pcb *pcb = icd.pcb;
    if (pcb) {
        tcp_arg(pcb, NULL);
        tcp_recv(pcb, NULL);
        tcp_sent(pcb, NULL);
        tcp_err(pcb, NULL);
        tcp_abort(pcb); /* Drops queued no-copy pbufs before the ring is reused. */
    }
    reset_connection();
}

/* Stop acquisition; ACK(STOP) follows the in-progress DATA message. */
static void request_stop(int status)
{
    if (icd.state != RUNNING) return;
    axi_dmac_transfer_stop(dma);
    icd.state = STOPPING;
    icd.stop_status = status;
}

static void fail_session(uint32_t reason)
{
    if (icd.state != RUNNING) return;
    icd.fault = reason;
    request_stop(-EIO);
    printf("ICD_FAULT reason=0x%08" PRIx32 " sent_blocks=%" PRIu32 " dma_completed=%" PRIu64 "\r\n",
           reason, icd.sent_messages, icd.completed);
}

static void release_blocks(void)
{
    /* Warm-up blocks carry no payload; later blocks need every byte acknowledged. */
    while (icd.released < icd.completed &&
           ((icd.released + 1) * BLOCK_BYTES <= icd.acked_payload)) {
        slots[icd.released % RING_COUNT].state = FREE;
        icd.released++;
    }
}

static void service_dma(void)
{
    uint32_t busy, done, adc;
    unsigned i;
    XTime now;
    if (icd.state != RUNNING) return;
    XTime_GetTime(&now);
    busy = reg_read(AXI_DMAC_REG_TRANSFER_SUBMIT) & AXI_DMAC_QUEUE_FULL;
    if (icd.pending_slot < RING_COUNT && !busy) {
        slots[icd.pending_slot].accepted = 1;
        icd.pending_slot = RING_COUNT;
        icd.primed = 1;
    }
    done = reg_read(AXI_DMAC_REG_TRANSFER_DONE);
    /* Retire only accepted descriptors, in order (see rx_stream.c). */
    for (i = 0; i < DMA_DEPTH; i++) {
        unsigned index = (unsigned)(icd.completed % RING_COUNT);
        if (slots[index].state != DMA || !slots[index].accepted ||
            !(done & (1U << slots[index].id))) break;
        if (rx_stream_payload_uncached())
            dmb();
        else
            Xil_DCacheInvalidateRange((INTPTR)(ring + (size_t)index * BLOCK_BYTES), BLOCK_BYTES);
        slots[index].state = READY;
        icd.completed++;
        icd.in_dma--;
        icd.progress = now;
        /* The stopped FIFO may still raise overflow while block 0 drains. */
        if (icd.completed == 1) axi_adc_write(radio->rx_adc, ADC_OVF_REG, ADC_OVF_BIT);
    }
    release_blocks();
    /* All armed transfers drained before software replenished them: a gap.
     * If the next block is still owned by TCP, the cause is a full ring. */
    if (icd.primed && icd.in_dma == 0) {
        fail_session(slots[icd.submitted % RING_COUNT].state == FREE ? FAULT_STARVED : FAULT_RING);
        return;
    }
    while (!busy && icd.in_dma < DMA_DEPTH) {
        unsigned index = (unsigned)(icd.submitted % RING_COUNT);
        if (slots[index].state != FREE) break;
        slots[index].state = DMA;
        slots[index].id = (uint8_t)(reg_read(AXI_DMAC_REG_TRANSFER_ID) & 3U);
        slots[index].accepted = 0;
        axi_dmac_write(dma, AXI_DMAC_REG_DEST_ADDRESS,
                       (uint32_t)(uintptr_t)(ring + (size_t)index * BLOCK_BYTES));
        axi_dmac_write(dma, AXI_DMAC_REG_TRANSFER_SUBMIT, AXI_DMAC_TRANSFER_SUBMIT);
        icd.pending_slot = index;
        icd.submitted++;
        icd.in_dma++;
        icd.last_submit = now;
        busy = reg_read(AXI_DMAC_REG_TRANSFER_SUBMIT) & AXI_DMAC_QUEUE_FULL;
        if (!busy) {
            slots[index].accepted = 1;
            icd.pending_slot = RING_COUNT;
            icd.primed = 1;
        }
    }
    adc = 0;
    if (icd.completed > 1) axi_adc_read(radio->rx_adc, ADC_OVF_REG, &adc);
    if (adc & ADC_OVF_BIT)
        fail_session(FAULT_ADC);
    else if (now - icd.progress > COUNTS_PER_SECOND / 2 ||
             (busy && now - icd.last_submit > COUNTS_PER_SECOND / 2))
        fail_session(FAULT_TIMEOUT);
}

static int write_copy(const uint8_t *data, u16_t length)
{
    err_t err;
    if (tcp_sndbuf(icd.pcb) < length) return 0;
    err = tcp_write(icd.pcb, data, length, TCP_WRITE_FLAG_COPY);
    if (err == ERR_MEM) return 0;
    if (err != ERR_OK) {
        abort_connection();
        return -1;
    }
    icd.tx_seq++;
    icd.tcp_queued += length;
    return 1;
}

/* ACKs are whole messages, so they are only sent between DATA messages. */
static int send_acks(void)
{
    while (icd.pcb && icd.ack_count && icd.message_offset == 0) {
        uint8_t message[ACK_MESSAGE_BYTES];
        int ret;
        memset(message, 0, sizeof(message));
        put_header(message, ICD_TYPE_ACK, ICD_ACK_BYTES);
        message[ICD_HEADER_BYTES] = icd.acks[icd.ack_head].cmd;
        put32(message + ICD_HEADER_BYTES + 4, (uint32_t)icd.acks[icd.ack_head].status);
        ret = write_copy(message, sizeof(message));
        if (ret <= 0) return ret;
        icd.ack_head = (icd.ack_head + 1) % ACK_QUEUE;
        icd.ack_count--;
    }
    return icd.pcb ? 1 : -1;
}

static void finish_stopping(void)
{
    if (icd.state != STOPPING || icd.message_offset) return;
    queue_ack(ICD_TYPE_STOP, icd.stop_status);
    printf("ICD_STOP status=%d fault=0x%08" PRIx32 " sent_blocks=%" PRIu32 " samples_per_channel=%" PRIu64 "\r\n",
           (int)icd_status(icd.stop_status), icd.fault, icd.sent_messages, icd.first_sample);
    icd.state = DRAINING;
}

static int begin_message(void)
{
    uint8_t prefix[DATA_PREFIX_BYTES];
    struct record *record;
    int ret;
    if (icd.send_pos + icd.payload_bytes > icd.completed * BLOCK_BYTES) return 0;
    if (icd.record_count == RECORD_COUNT) return 0;
    put_header(prefix, ICD_TYPE_DATA, ICD_DATA_HEADER_BYTES + icd.payload_bytes);
    put64(prefix + ICD_HEADER_BYTES, icd.first_sample);
    put16(prefix + ICD_HEADER_BYTES + 8, (uint16_t)icd.channels);
    put16(prefix + ICD_HEADER_BYTES + 10, ICD_FMT_CI16);
    put32(prefix + ICD_HEADER_BYTES + 12, icd.pkt_samples);
    ret = write_copy(prefix, sizeof(prefix));
    if (ret <= 0) return ret;
    record = &icd.records[(icd.record_head + icd.record_count) % RECORD_COUNT];
    record->tcp_end = icd.tcp_queued + icd.payload_bytes;
    record->payload_end = icd.send_pos + icd.payload_bytes;
    icd.record_count++;
    icd.message_offset = DATA_PREFIX_BYTES;
    return 1;
}

static void send_data(void)
{
    unsigned budget = 8;
    while (icd.pcb && budget--) {
        uint32_t remaining, count;
        size_t offset;
        err_t err;
        if (icd.message_offset == 0) {
            int ret = send_acks();
            if (ret < 0) return;
            /* Keep message order: no DATA while an earlier ACK is waiting. */
            if (!ret || icd.state != RUNNING) break;
            ret = begin_message();
            if (ret < 0) return;
            if (!ret) break;
        }
        remaining = DATA_PREFIX_BYTES + icd.payload_bytes - icd.message_offset;
        offset = (size_t)(icd.send_pos % RING_BYTES);
        count = tcp_sndbuf(icd.pcb);
        if (count > remaining) count = remaining;
        if (count > RING_BYTES - offset) count = (uint32_t)(RING_BYTES - offset);
        if (count > WRITE_CHUNK) count = WRITE_CHUNK;
        if (!count) break;
        err = tcp_write(icd.pcb, ring + offset, (u16_t)count, TCP_WRITE_FLAG_MORE); /* no COPY */
        if (err == ERR_MEM) break;
        if (err != ERR_OK) {
            abort_connection();
            return;
        }
        icd.send_pos += count;
        icd.tcp_queued += count;
        icd.message_offset += count;
        if (icd.message_offset == DATA_PREFIX_BYTES + icd.payload_bytes) {
            icd.message_offset = 0;
            icd.sent_messages++;
            icd.first_sample += icd.pkt_samples;
            if (icd.n_blocks && icd.sent_messages == icd.n_blocks) request_stop(0);
        }
        service_dma();
    }
    finish_stopping();
    if (icd.pcb && icd.message_offset == 0 && send_acks() < 0) return;
    if (icd.pcb) tcp_output(icd.pcb);
}

static err_t acknowledged(void *arg, struct tcp_pcb *pcb, u16_t length)
{
    (void)arg;
    (void)pcb;
    icd.tcp_acked += length;
    while (icd.record_count && icd.records[icd.record_head].tcp_end <= icd.tcp_acked) {
        icd.acked_payload = icd.records[icd.record_head].payload_end;
        icd.record_head = (icd.record_head + 1) % RECORD_COUNT;
        icd.record_count--;
    }
    release_blocks();
    return ERR_OK;
}

static int settings_match_config(void)
{
    uint32_t fs, bw;
    uint64_t lo;
    if (rx_config_rx_mask() != icd.mask) return 0;
    if (ad9361_get_rx_sampling_freq(radio, &fs) || ad9361_get_rx_rf_bandwidth(radio, &bw) ||
        ad9361_get_rx_lo_freq(radio, &lo)) return 0;
    return (fs > icd.fs ? fs - icd.fs : icd.fs - fs) <= RX_CONFIG_FS_READBACK_TOLERANCE_HZ &&
           bw == icd.bw && (lo > icd.lo ? lo - icd.lo : icd.lo - lo) <= 10U;
}

static int start_session(uint32_t n_blocks)
{
    XTime now;
    if (!icd.configured) return -EINVAL;
    if (!rx_config_ready()) return -EIO;
    /* 5001 SET_LO/SET_RX may have changed the radio after CONFIG. */
    if (!settings_match_config()) {
        icd.configured = 0;
        return -EIO;
    }
    if (rx_stream_claim_ring()) return -EIO; /* Legacy 5002 session owns the DMA. */
    icd.owns_ring = 1;
    memset(slots, 0, sizeof(slots));
    icd.state = RUNNING;
    icd.n_blocks = n_blocks;
    icd.sent_messages = icd.fault = 0;
    icd.stop_status = 0;
    icd.submitted = icd.completed = 0;
    icd.released = 0;
    icd.in_dma = 0;
    icd.pending_slot = RING_COUNT;
    icd.primed = 0;
    icd.send_pos = icd.acked_payload = (uint64_t)WARMUP_BLOCKS * BLOCK_BYTES;
    icd.first_sample = 0;
    icd.message_offset = 0;
    /* ACK(START) is queued before any DATA can be. */
    queue_ack(ICD_TYPE_START, 0);
    printf("ICD_START n_blocks=%" PRIu32 " pkt_samples=%" PRIu32 " rx_mask=%u fs_hz=%" PRIu32
           " bytes_per_second=%" PRIu32 "\r\n",
           n_blocks, icd.pkt_samples, icd.mask, icd.fs, icd.fs * 4U * icd.channels);
    axi_dmac_transfer_stop(dma);
    axi_dmac_write(dma, AXI_DMAC_REG_IRQ_MASK, 3);
    axi_dmac_write(dma, AXI_DMAC_REG_IRQ_PENDING, 3);
    axi_dmac_write(dma, AXI_DMAC_REG_FLAGS, 0);
    axi_dmac_write(dma, AXI_DMAC_REG_X_LENGTH, BLOCK_BYTES - 1);
    axi_dmac_write(dma, AXI_DMAC_REG_Y_LENGTH, 0);
    axi_dmac_write(dma, AXI_DMAC_REG_DEST_STRIDE, 0);
    axi_adc_write(radio->rx_adc, ADC_OVF_REG, ADC_OVF_BIT);
    axi_dmac_write(dma, AXI_DMAC_REG_CTRL, AXI_DMAC_CTRL_ENABLE);
    XTime_GetTime(&now);
    icd.progress = icd.last_submit = now;
    service_dma();
    return 0;
}

static int apply_config(const uint8_t *p)
{
    uint64_t fc = get64(p), applied_lo = 0;
    uint32_t fs = get32(p + 8), bw = get32(p + 12), pkt = get32(p + 20);
    unsigned mask = p[16], gain_mode = p[17];
    int16_t gain_db = (int16_t)(p[18] | p[19] << 8);
    unsigned channels = mask == RX_CONFIG_MASK_BOTH ? 2U : 1U;
    int ret;
    if (fc < RX_CONFIG_LO_MIN_HZ || fc > RX_CONFIG_LO_MAX_HZ ||
        mask < RX_CONFIG_MASK_RX1 || mask > RX_CONFIG_MASK_BOTH ||
        gain_mode > RX_CONFIG_GAIN_FAST_ATTACK || !pkt || pkt > ICD_PKT_SAMPLES_MAX ||
        !rx_config_rates_valid(mask, fs, bw)) return -EINVAL;
    if (rx_stream_connected()) return -EIO; /* Legacy 5002 capture is running. */
    ret = rx_config_apply_rates(mask, fs, bw);
    if (!ret) ret = rx_config_set_lo(fc, &applied_lo);
    if (!ret) ret = rx_config_set_gain(gain_mode, gain_db);
    if (ret) return ret;
    icd.mask = mask;
    icd.channels = channels;
    icd.fs = fs;
    icd.bw = bw;
    icd.lo = fc;
    icd.gain_mode = gain_mode;
    icd.gain_db = gain_db;
    icd.pkt_samples = pkt;
    icd.payload_bytes = pkt * 4U * channels;
    icd.configured = 1;
    return 0;
}

static void handle_command(uint8_t type, const uint8_t *payload, uint32_t length)
{
    int ret;
    switch (type) {
    case ICD_TYPE_CONFIG:
        if (icd.state == RUNNING) {
            queue_ack(type, -EINVAL); /* Only STOP is valid while streaming. */
            return;
        }
        icd.configured = 0;
        ret = length == ICD_CONFIG_BYTES ? apply_config(payload) : -EINVAL;
        printf("ICD_CONFIG fc_hz=%" PRIu64 " fs_hz=%" PRIu32 " bw_hz=%" PRIu32
               " ch_mask=%u gain_mode=%u gain_db=%d pkt_samples=%" PRIu32 " status=%d\r\n",
               length == ICD_CONFIG_BYTES ? get64(payload) : 0,
               length == ICD_CONFIG_BYTES ? get32(payload + 8) : 0,
               length == ICD_CONFIG_BYTES ? get32(payload + 12) : 0,
               length == ICD_CONFIG_BYTES ? payload[16] : 0,
               length == ICD_CONFIG_BYTES ? payload[17] : 0,
               length == ICD_CONFIG_BYTES ? (int16_t)(payload[18] | payload[19] << 8) : 0,
               length == ICD_CONFIG_BYTES ? get32(payload + 20) : 0, (int)icd_status(ret));
        queue_ack(type, ret);
        return;
    case ICD_TYPE_START:
        if (icd.state == RUNNING) {
            queue_ack(type, -EINVAL);
            return;
        }
        ret = length == ICD_START_BYTES ? start_session(get32(payload)) : -EINVAL;
        if (ret) queue_ack(type, ret);
        return;
    case ICD_TYPE_STOP:
        if (length) {
            queue_ack(type, -EINVAL);
        } else if (icd.state == RUNNING) {
            request_stop(0);
        } else if (icd.state == IDLE || icd.state == DRAINING) {
            queue_ack(type, 0);
        }
        /* STOPPING: the session's own ACK(STOP) answers this STOP too. */
        return;
    default:
        queue_ack(type, -ENOSYS);
        return;
    }
}

static void process_input(void)
{
    while (icd.pcb && icd.input_used >= ICD_HEADER_BYTES) {
        const uint8_t *h = icd.input;
        uint32_t length = get32(h + 12);
        size_t total;
        uint8_t type = h[5];
        if (get32(h) != ICD_MAGIC || h[4] != ICD_VERSION || h[6] || h[7] ||
            get32(h + 8) != icd.rx_seq || length > ICD_MAX_COMMAND_PAYLOAD) {
            printf("ICD_PROTOCOL_ERROR magic=0x%08" PRIx32 " version=%u seq=%" PRIu32
                   " expected=%" PRIu32 " len=%" PRIu32 "\r\n",
                   get32(h), h[4], get32(h + 8), icd.rx_seq, length);
            abort_connection();
            return;
        }
        total = ICD_HEADER_BYTES + length;
        if (icd.input_used < total) break;
        /* A CONFIG/START after STOP runs once the session ended: its DATA must be
         * acknowledged before the ring is reused or the radio is retuned. */
        if ((type == ICD_TYPE_START || type == ICD_TYPE_CONFIG) &&
            (icd.state == STOPPING || icd.state == DRAINING)) break;
        if (icd.ack_count == ACK_QUEUE) break;
        icd.rx_seq++;
        handle_command(type, h + ICD_HEADER_BYTES, length);
        if (!icd.pcb) return;
        memmove(icd.input, icd.input + total, icd.input_used - total);
        icd.input_used -= total;
    }
}

static err_t received(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err)
{
    (void)arg;
    if (!p) {
        icd.eof = 1;
        return ERR_OK;
    }
    if (err != ERR_OK) {
        pbuf_free(p);
        abort_connection();
        return ERR_ABRT;
    }
    /* Backpressure: lwIP keeps refused data and delivers it again later. */
    if (p->tot_len > sizeof(icd.input) - icd.input_used) return ERR_MEM;
    pbuf_copy_partial(p, icd.input + icd.input_used, p->tot_len, 0);
    icd.input_used += p->tot_len;
    tcp_recved(pcb, p->tot_len);
    pbuf_free(p);
    return ERR_OK;
}

static void connection_error(void *arg, err_t error)
{
    (void)arg;
    (void)error;
    reset_connection(); /* lwIP already freed the PCB and its queued pbufs. */
}

static void close_connection(void)
{
    struct tcp_pcb *pcb = icd.pcb;
    /* ICD: an ACK is not guaranteed when the connection ends. Unacknowledged
     * no-copy DATA would keep referencing the ring, so abort in that case. */
    if (icd.state != IDLE || icd.record_count || icd.ack_count) {
        abort_connection();
        return;
    }
    tcp_arg(pcb, NULL);
    tcp_recv(pcb, NULL);
    tcp_sent(pcb, NULL);
    tcp_err(pcb, NULL);
    if (tcp_close(pcb) != ERR_OK) {
        tcp_abort(pcb);
    }
    reset_connection();
}

static err_t accepted(void *arg, struct tcp_pcb *pcb, err_t err)
{
    (void)arg;
    if (err != ERR_OK) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (icd.pcb) {
        /* One client. An idle previous client may be a dead half-open
         * connection (no keepalive in this lwIP build): replace it. */
        if (icd.state != IDLE || icd.record_count) {
            tcp_abort(pcb);
            return ERR_ABRT;
        }
        printf("ICD_REPLACE_IDLE_CLIENT\r\n");
        abort_connection();
    }
    reset_connection();
    icd.pcb = pcb;
    tcp_arg(pcb, NULL);
    tcp_recv(pcb, received);
    tcp_sent(pcb, acknowledged);
    tcp_err(pcb, connection_error);
    tcp_nagle_disable(pcb);
    printf("ICD_CONNECT port=%u\r\n", ICD_PORT);
    return ERR_OK;
}

int icd_server_init(struct axi_dmac *dmac, struct ad9361_rf_phy *phy)
{
    struct tcp_pcb *listener, *bound;
    dma = dmac;
    radio = phy;
    ring = rx_stream_ring();
    if (!dma || !radio || !ring || rx_stream_ring_blocks() != RING_COUNT) return -EINVAL;
    memset(&icd, 0, sizeof(icd));
    listener = tcp_new();
    if (!listener) return -ENOMEM;
    if (tcp_bind(listener, IP_ADDR_ANY, ICD_PORT) != ERR_OK) {
        tcp_abort(listener);
        return -EADDRINUSE;
    }
    bound = tcp_listen(listener);
    if (!bound) {
        tcp_abort(listener);
        return -ENOMEM;
    }
    tcp_accept(bound, accepted);
    printf("ICD_LISTEN ip=192.168.10.2 port=%u protocol=SDR_ICD_v1.0 max_pkt_samples=%u\r\n",
           ICD_PORT, ICD_PKT_SAMPLES_MAX);
    return 0;
}

void icd_server_poll(void)
{
    if (!icd.pcb) return;
    service_dma();
    send_data();
    process_input();
    send_data();
    if (icd.pcb && icd.state == DRAINING && !icd.record_count) end_session();
    if (icd.pcb && icd.eof) {
        if (icd.state == RUNNING) request_stop(0);
        close_connection();
    }
}

int icd_server_streaming(void)
{
    return icd.state != IDLE;
}
