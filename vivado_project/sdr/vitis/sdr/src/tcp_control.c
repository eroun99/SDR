/* Small lwIP RAW control server. All RF calls run from the main loop. */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "app_config.h"
#include "parameters.h"
#include "ad9361_api.h"
#include "lo_command.h"
#include "tcp_control.h"
#include "rx_stream.h"
#include "rx_config.h"
#include "lwip/init.h"
#include "lwip/tcp.h"
#include "lwip/priv/tcp_priv.h"
#include "lwip/etharp.h"
#include "netif/xadapter.h"
#include "xil_exception.h"
#include "xscugic.h"
#include "xtime_l.h"

static struct netif ethernet;
static struct ad9361_rf_phy *radio;
static tcp_snapshot_source snapshot_source;
static struct {
    struct tcp_pcb *pcb;
    char input[512];
    size_t input_used;
    /* Received bytes that did not fit in input yet (TCP window not reopened). */
    struct pbuf *held;
    u16_t held_offset;
    char output[512];
    size_t output_used;
    const uint8_t *iq_data;
    uint32_t iq_bytes;
    uint32_t iq_queued;
    int eof;
} client;
static XTime last_fast, last_slow, last_arp, last_link;

static void reset_client(void)
{
    if (client.held) pbuf_free(client.held);
    memset(&client, 0, sizeof(client));
}

static void client_error(void *arg, err_t error)
{
    (void)arg;
    (void)error;
    reset_client(); /* lwIP already freed the PCB; the held pbuf is ours. */
}

static void abort_client(void)
{
    struct tcp_pcb *pcb = client.pcb;
    reset_client();
    if (pcb) {
        tcp_recv(pcb, NULL);
        tcp_err(pcb, NULL);
        tcp_abort(pcb);
    }
}

/* Copy held bytes into the line buffer as it frees up. The receive window is
 * reopened only for copied bytes, so a fast sender is slowed, not dropped. */
static void pull_input(void)
{
    u16_t count;
    if (!client.pcb || !client.held) return;
    count = (u16_t)(client.held->tot_len - client.held_offset);
    if (count > sizeof(client.input) - client.input_used)
        count = (u16_t)(sizeof(client.input) - client.input_used);
    if (!count) return;
    pbuf_copy_partial(client.held, client.input + client.input_used, count, client.held_offset);
    client.input_used += count;
    client.held_offset = (u16_t)(client.held_offset + count);
    tcp_recved(client.pcb, count);
    if (client.held_offset == client.held->tot_len) {
        pbuf_free(client.held);
        client.held = NULL;
        client.held_offset = 0;
    }
}

static void flush_output(void)
{
    size_t count;
    err_t err;
    unsigned budget = 4;
    if (!client.pcb) return;
    if (client.output_used) {
        count = tcp_sndbuf(client.pcb);
        if (count > client.output_used) count = client.output_used;
        if (!count) return;
        err = tcp_write(client.pcb, client.output, (u16_t)count, TCP_WRITE_FLAG_COPY);
        if (err == ERR_OK) {
            client.output_used -= count;
            memmove(client.output, client.output + count, client.output_used);
        } else if (err != ERR_MEM) {
            abort_client();
            return;
        }
    }
    /* The text header must be queued before any binary payload. COPY keeps
     * queued bytes valid after the DMA buffer is released for the next frame. */
    while (!client.output_used && client.iq_data && budget--) {
        count = tcp_sndbuf(client.pcb);
        if (count > client.iq_bytes - client.iq_queued)
            count = client.iq_bytes - client.iq_queued;
        if (count > 4096) count = 4096;
        if (!count) break;
        err = tcp_write(client.pcb, client.iq_data + client.iq_queued,
                        (u16_t)count, TCP_WRITE_FLAG_COPY);
        if (err == ERR_MEM) break;
        if (err != ERR_OK) {
            abort_client();
            return;
        }
        client.iq_queued += (uint32_t)count;
        if (client.iq_queued == client.iq_bytes) client.iq_data = NULL;
    }
    /* Also flush previously accepted data after ERR_MEM. */
    tcp_output(client.pcb);
}

static err_t received(void *arg, struct tcp_pcb *pcb, struct pbuf *p, err_t err)
{
    (void)arg;
    (void)pcb;
    if (!p) {
        client.eof = 1;
        return ERR_OK;
    }
    if (err != ERR_OK) {
        pbuf_free(p);
        abort_client();
        return ERR_ABRT;
    }
    /* Still holding earlier bytes: lwIP keeps this pbuf and offers it again. */
    if (client.held) return ERR_MEM;
    client.held = p;
    client.held_offset = 0;
    pull_input();
    return ERR_OK;
}

/* A client with nothing in progress. Without TCP keepalive a peer that vanished
 * (sleep, cable, crash) stays connected forever, so a new connection replaces it. */
static int client_idle(void)
{
    return !client.iq_data && !client.output_used && !client.held &&
           !memchr(client.input, '\n', client.input_used);
}

static err_t accepted(void *arg, struct tcp_pcb *pcb, err_t err)
{
    (void)arg;
    if (err != ERR_OK || (client.pcb && !client_idle())) {
        tcp_abort(pcb);
        return ERR_ABRT;
    }
    if (client.pcb) {
        printf("TCP_REPLACE_IDLE_CLIENT port=%u\r\n", LO_CONTROL_PORT);
        abort_client();
    }
    reset_client();
    client.pcb = pcb;
    tcp_recv(pcb, received);
    tcp_err(pcb, client_error);
    tcp_nagle_disable(pcb);
    return ERR_OK;
}

static int change_lo(uint64_t requested, uint64_t *applied)
{
    uint64_t previous;
    int ret, rollback;
    if (rx_stream_active()) return -EBUSY;
    if (!rx_config_ready()) return -EIO;
    ret = ad9361_get_rx_lo_freq(radio, &previous);
    if (ret) return ret;
    ret = ad9361_set_rx_lo_freq(radio, requested);
    if (!ret) ret = ad9361_get_rx_lo_freq(radio, applied);
    if (!ret && (*applied > requested ? *applied - requested : requested - *applied) > 10)
        ret = -EIO;
    if (!ret) {
        printf("APPLIED source=driver_readback lo_hz=%" PRIu64 "\r\n", *applied);
        return 0;
    }
    rollback = ad9361_set_rx_lo_freq(radio, previous);
    printf("LO_CHANGE_FAIL status=%d rollback_status=%d previous_hz=%" PRIu64 "\r\n",
           ret, rollback, previous);
    return ret;
}

static void process_commands(void)
{
    char response[192];
    unsigned budget = 4;
    while (client.pcb && !client.iq_data && budget-- &&
           sizeof(client.output) - client.output_used >= sizeof(response)) {
        char *newline = memchr(client.input, '\n', client.input_used);
        size_t length, consumed;
        uint64_t frequency = 0;
        uint32_t fs = 0, bw = 0;
        struct control_request request;
        int action, ret, count;
        pull_input();
        newline = memchr(client.input, '\n', client.input_used);
        if (!newline) {
            if (client.input_used == sizeof(client.input)) abort_client();
            break;
        }
        length = (size_t)(newline - client.input);
        consumed = length + 1;
        action = control_command_parse(client.input, length, &request);
        if (action >= 0) frequency = request.frequency;
        memmove(client.input, client.input + consumed, client.input_used - consumed);
        client.input_used -= consumed;
        if (action < 0) {
            count = snprintf(response, sizeof(response), "ERR status=%d command=SET_LO_SET_RX_STATUS_IQ\n", action);
        } else if (action == CONTROL_SET_LO) {
            ret = change_lo(frequency, &frequency);
            if (ret) count = snprintf(response, sizeof(response), "ERR status=%d operation=SET_LO\n", ret);
            else count = snprintf(response, sizeof(response), "OK lo_hz=%" PRIu64 "\n", frequency);
        } else if (action == CONTROL_SET_RX || action == CONTROL_SET_RF) {
            ret = rx_stream_active() ? -EBUSY :
                  (action == CONTROL_SET_RF ? rx_config_apply_profile(request.channels, request.bw) :
                                             rx_config_apply(request.fs, request.bw));
            if (!ret) ret = ad9361_get_rx_sampling_freq(radio, &fs);
            if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &bw);
            if (ret) count = snprintf(response, sizeof(response),
                "ERR status=%d operation=%s rollback=%d config_ready=%u stage=%s failed_adc_hz=%" PRIu32 " failed_fs_hz=%" PRIu32 "\n",
                ret, action == CONTROL_SET_RF ? "SET_RF" : "SET_RX",
                ret == -EBUSY ? 0 : rx_config_rollback_status(), (unsigned)rx_config_ready(),
                ret == -EBUSY ? "BUSY" : rx_config_failure_stage(),
                ret == -EBUSY ? 0U : rx_config_failure_adc_hz(),
                ret == -EBUSY ? 0U : rx_config_failure_fs_hz());
            else count = snprintf(response, sizeof(response),
                "OK fs_hz=%" PRIu32 " bw_hz=%" PRIu32 " rx_channels=%u config_ready=1\n",
                fs, bw, rx_config_active_channels());
        } else if (action == CONTROL_IQ) {
            const int16_t *iq = NULL;
            uint32_t samples = 0, sequence = 0;
            ret = rx_stream_active() ? -EBUSY : (!rx_config_ready() ? -EIO : (snapshot_source ? 0 : -ENOSYS));
            if (!ret) ret = ad9361_get_rx_lo_freq(radio, &frequency);
            if (!ret) ret = ad9361_get_rx_sampling_freq(radio, &fs);
            if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &bw);
            if (!ret) ret = snapshot_source(&iq, &samples, &sequence);
            if (!ret && (!iq || !samples || samples > RX_CAPTURE_SAMPLES)) ret = -EIO;
            if (ret) {
                count = snprintf(response, sizeof(response), "ERR status=%d operation=IQ\n", ret);
            } else {
                count = snprintf(response, sizeof(response),
                    "IQ1 seq=%" PRIu32 " fs_hz=%" PRIu32 " bw_hz=%" PRIu32
                    " lo_hz=%" PRIu64 " samples=%" PRIu32 " bytes=%" PRIu32 " fmt=ci16le gaps=1 rx_channels=%u\n",
                    sequence, fs, bw, frequency, samples, samples * 4 * rx_config_active_channels(),
                    rx_config_active_channels());
                client.iq_data = (const uint8_t *)iq;
                client.iq_bytes = samples * 4 * rx_config_active_channels();
                client.iq_queued = 0;
            }
        } else {
            ret = ad9361_get_rx_lo_freq(radio, &frequency);
            if (!ret) ret = ad9361_get_rx_sampling_freq(radio, &fs);
            if (!ret) ret = ad9361_get_rx_rf_bandwidth(radio, &bw);
            if (ret) count = snprintf(response, sizeof(response), "ERR status=%d operation=STATUS\n", ret);
            else count = snprintf(response, sizeof(response),
                "OK rx=%s lo_hz=%" PRIu64 " fs_hz=%" PRIu32 " bw_hz=%" PRIu32
                " stream_active=%u stream_fault=0x%08" PRIx32 " config_ready=%u rx_channels=%u\n",
                rx_config_rx_mask() == 3 ? "RX1+RX2" : (rx_config_rx_mask() == 2 ? "RX2" : "RX1"),
                frequency, fs, bw, (unsigned)rx_stream_active(), rx_stream_fault(),
                (unsigned)rx_config_ready(), rx_config_active_channels());
        }
        if (count < 0 || (size_t)count >= sizeof(response)) {
            abort_client();
            return;
        }
        memcpy(client.output + client.output_used, response, (size_t)count);
        client.output_used += (size_t)count;
    }
    pull_input();
    flush_output();
    if (client.pcb && client.eof && !client.output_used && !client.iq_data && !client.held &&
        !memchr(client.input, '\n', client.input_used)) {
        /* A final partial command without newline is discarded. */
        struct tcp_pcb *pcb = client.pcb;
        tcp_recv(pcb, NULL);
        tcp_err(pcb, NULL);
        if (tcp_close(pcb) == ERR_OK) {
            reset_client();
        } else {
            tcp_recv(pcb, received);
            tcp_err(pcb, client_error);
        }
    }
}

void tcp_control_set_snapshot_source(tcp_snapshot_source source)
{
    snapshot_source = source;
}

int tcp_control_iq_busy(void)
{
    return client.iq_data != NULL;
}

int tcp_control_init(struct ad9361_rf_phy *phy)
{
    struct tcp_pcb *listener, *bound;
    ip_addr_t address, mask, gateway;
    unsigned char mac[6] = {0x02, 0x0a, 0x35, 0x00, 0x01, 0x02};
    err_t err;
    radio = phy;
    /* Match the BSP's lwIP RAW interrupt dispatch, without a second timer ISR. */
    Xil_ExceptionInit();
    XScuGic_DeviceInitialize(XPAR_SCUGIC_SINGLE_DEVICE_ID);
    Xil_ExceptionRegisterHandler(XIL_EXCEPTION_ID_IRQ_INT,
        (Xil_ExceptionHandler)XScuGic_DeviceInterruptHandler,
        (void *)XPAR_SCUGIC_SINGLE_DEVICE_ID);
    lwip_init();
    IP4_ADDR(&address, 192, 168, 10, 2);
    IP4_ADDR(&mask, 255, 255, 255, 0);
    IP4_ADDR(&gateway, 192, 168, 10, 1);
    if (!xemac_add(&ethernet, &address, &mask, &gateway, mac, XPAR_XEMACPS_0_BASEADDR))
        return -ENODEV;
    netif_set_default(&ethernet);
    netif_set_up(&ethernet);
    Xil_ExceptionEnableMask(XIL_EXCEPTION_IRQ);
    listener = tcp_new();
    if (!listener) return -ENOMEM;
    err = tcp_bind(listener, IP_ADDR_ANY, LO_CONTROL_PORT);
    if (err != ERR_OK) {
        tcp_abort(listener);
        return -EADDRINUSE;
    }
    bound = tcp_listen(listener);
    if (!bound) {
        tcp_abort(listener);
        return -ENOMEM;
    }
    tcp_accept(bound, accepted);
    XTime_GetTime(&last_fast);
    last_slow = last_arp = last_link = last_fast;
    printf("TCP_LISTEN ip=192.168.10.2 port=%u commands=SET_LO_Hz,SET_RF_channels_bw,SET_RX_fs_bw,STATUS,IQ\r\n", LO_CONTROL_PORT);
    return 0;
}

void tcp_control_poll(void)
{
    XTime now;
    xemacif_input(&ethernet);
    XTime_GetTime(&now);
    /* RAW BSP disables LWIP_TIMERS: explicitly service TCP/ARP on CPU0. */
    if (now - last_fast >= COUNTS_PER_SECOND / 4) {
        last_fast = now;
        tcp_fasttmr();
    }
    if (now - last_slow >= COUNTS_PER_SECOND / 2) {
        last_slow = now;
        tcp_slowtmr();
    }
    /* ARP ages entries and retries requests in ARP_TMR_INTERVAL (1000 ms) ticks. */
    if (now - last_arp >= (uint64_t)COUNTS_PER_SECOND / 1000U * ARP_TMR_INTERVAL) {
        last_arp = now;
        etharp_tmr();
    }
    if (now - last_link >= COUNTS_PER_SECOND) {
        last_link = now;
        eth_link_detect(&ethernet);
        xemacpsif_resetrx_on_no_rxdata(&ethernet);
    }
    process_commands();
}
