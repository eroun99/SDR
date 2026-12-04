/*
 * sdr_server.c : 보드(Zynq Linux)에서 실행하는 I/Q 송신 서버 (SDR v1)
 *
 * 하는 일
 *   1) TCP 포트에서 PC 접속을 기다린다.
 *   2) CMD_CONFIG 를 받으면 sysfs 로 AD9361(ad9361-phy)을 설정한다.
 *   3) CMD_START 를 받으면 IIO 버퍼(cf-ad9361-lpc)를 켜고
 *      /dev/iio:deviceN 에서 읽은 I/Q 를 DATA 메시지로 보낸다.
 *
 * libiio 를 쓰지 않고 리눅스 IIO 의 기본 인터페이스(sysfs + 문자 장치)를 직접 쓴다.
 *
 * 빌드 (WSL 크로스 컴파일) : arm-linux-gnueabihf-gcc -std=c11 -O2 -Wall -Wextra -static -o sdr_server sdr_server.c -lm
 * 빌드 (Linux PC 시험용)   : gcc -std=c11 -O2 -Wall -Wextra -o sdr_server sdr_server.c -lm
 * 실행 : ./sdr_server [-p 포트] [--fake]
 *        --fake : AD9361 대신 가짜 톤을 만들어 보낸다 (보드 없이 프로토콜 시험)
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include "sdr.h"

#ifndef IIO_SYSFS
#define IIO_SYSFS "/sys/bus/iio/devices"
#endif

static int g_fake;
static uint32_t g_tx_seq;
static uint32_t g_rx_seq;

struct state {
	struct sdr_config cfg;
	char phy[512];     /* /sys/bus/iio/devices/iio:deviceX (ad9361-phy)    */
	char rx[512];      /* /sys/bus/iio/devices/iio:deviceY (cf-ad9361-lpc) */
	char rx_dev[600];   /* /dev/iio:deviceY                                 */
};

/* ------------------------------------------------------------ 공통 유틸 */

static int send_all(int fd, const void *buf, size_t len)
{
	const uint8_t *p = buf;
	while (len) {
		ssize_t n = send(fd, p, len, MSG_NOSIGNAL);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -errno;
		}
		if (n == 0)
			return -EPIPE;
		p += n;
		len -= n;
	}
	return 0;
}

static int recv_all(int fd, void *buf, size_t len)
{
	uint8_t *p = buf;
	while (len) {
		ssize_t n = recv(fd, p, len, 0);
		if (n == 0)
			return -ECONNRESET;   /* 상대가 연결을 끊음 */
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -errno;
		}
		p += n;
		len -= n;
	}
	return 0;
}

static int send_msg(int fd, uint8_t type, const void *payload, uint32_t len)
{
	struct sdr_hdr h = {
		.magic = SDR_MAGIC, .version = SDR_VERSION, .type = type,
		.seq = g_tx_seq++, .payload_len = len,
	};
	int ret = send_all(fd, &h, sizeof(h));
	if (!ret && len)
		ret = send_all(fd, payload, len);
	return ret;
}

static int send_ack(int fd, uint8_t cmd, int status)
{
	/* ICD에 정의된 세 가지 오류 코드로 외부 응답을 통일한다. */
	if (status < 0 && status != -EINVAL && status != -ENOSYS)
		status = (status == -ERANGE) ? -EINVAL : -EIO;
	struct sdr_ack a = { .cmd_type = cmd, .status = status };
	return send_msg(fd, SDR_RSP_ACK, &a, sizeof(a));
}

/* TCP 메시지 경계를 복원하고 송신 방향별 seq를 검사한다. */
static int recv_command(int fd, struct sdr_hdr *h, uint8_t payload[64])
{
	int ret = recv_all(fd, h, sizeof(*h));
	if (ret)
		return ret;
	if (h->magic != SDR_MAGIC || h->version != SDR_VERSION ||
	    h->reserved || h->seq != g_rx_seq || h->payload_len > 64) {
		fprintf(stderr, "bad header: magic=%08x version=%u reserved=%u seq=%u expected=%u len=%u\n",
		        h->magic, h->version, h->reserved, h->seq, g_rx_seq, h->payload_len);
		return -EPROTO;
	}
	g_rx_seq++;
	return h->payload_len ? recv_all(fd, payload, h->payload_len) : 0;
}

/* ------------------------------------------------------------ sysfs (IIO) */

static int sysfs_write(const char *dir, const char *attr, const char *val)
{
	char path[1024];
	if (snprintf(path, sizeof(path), "%s/%s", dir, attr) >= (int)sizeof(path))
		return -EIO;
	int fd = open(path, O_WRONLY);
	if (fd < 0) {
		fprintf(stderr, "open %s: %s\n", path, strerror(errno));
		return -errno;
	}
	ssize_t n;
	do { n = write(fd, val, strlen(val)); } while (n < 0 && errno == EINTR);
	int err = (n < 0) ? -errno : ((size_t)n == strlen(val) ? 0 : -EIO);
	close(fd);
	if (err)
		fprintf(stderr, "write %s=%s: %s\n", path, val, strerror(-err));
	return err;
}

static int sysfs_write_ll(const char *dir, const char *attr, long long v)
{
	char buf[32];
	snprintf(buf, sizeof(buf), "%lld", v);
	return sysfs_write(dir, attr, buf);
}

static int sysfs_read(const char *dir, const char *attr, char *out, size_t len)
{
	char path[1024];
	if (snprintf(path, sizeof(path), "%s/%s", dir, attr) >= (int)sizeof(path))
		return -EIO;
	FILE *f = fopen(path, "r");
	if (!f) {
		fprintf(stderr, "open %s: %s\n", path, strerror(errno));
		return -EIO;
	}
	int ret = fgets(out, len, f) ? 0 : -EIO;
	fclose(f);
	if (!ret)
		out[strcspn(out, "\r\n")] = 0;
	return ret;
}

/* /sys/bus/iio/devices/iio:device* 중 name 파일이 want 인 장치를 찾는다 */
static int find_iio_dev(const char *want, char *out, size_t outlen)
{
	DIR *d = opendir(IIO_SYSFS);
	struct dirent *e;
	int found = -ENODEV;

	if (!d)
		return -errno;
	while ((e = readdir(d))) {
		char path[512], name[64] = "";
		if (strncmp(e->d_name, "iio:device", 10))
			continue;
		snprintf(path, sizeof(path), IIO_SYSFS "/%s/name", e->d_name);
		FILE *f = fopen(path, "r");
		if (!f)
			continue;
		if (fgets(name, sizeof(name), f))
			name[strcspn(name, "\n")] = 0;
		fclose(f);
		if (!strcmp(name, want)) {
			snprintf(out, outlen, IIO_SYSFS "/%s", e->d_name);
			found = 0;
			break;
		}
	}
	closedir(d);
	return found;
}

static int n_channels(uint8_t mask)
{
	return ((mask & 1) ? 1 : 0) + ((mask & 2) ? 1 : 0);
}

static int validate_config(const struct sdr_config *c)
{
	if (!c->fc_hz || c->fc_hz > INT64_MAX || !c->fs_hz || !c->bw_hz ||
	    c->ch_mask == 0 || c->ch_mask > 3 || !c->pkt_samples || c->gain_mode > 2)
		return -EINVAL;
	/* DATA payload_len과 32-bit ARM 메모리 할당 크기의 오버플로 방지. */
	size_t stride = (size_t)n_channels(c->ch_mask) * 4;
	if (c->pkt_samples > (UINT32_MAX - sizeof(struct sdr_data_hdr)) / stride ||
	    c->pkt_samples > (SIZE_MAX - sizeof(struct sdr_data_hdr)) / stride)
		return -EINVAL;
	return 0;
}

static int apply_config(struct state *st, const struct sdr_config *c)
{
	static const char *gm[] = { "manual", "slow_attack", "fast_attack" };
	char value[128];
	int ret = validate_config(c);

	if (ret)
		return ret;
	if (g_fake)
		return 0;

	/* 다른 IIO 수신 프로그램이 쓰는 버퍼를 임의로 중지하지 않는다. */
	if (sysfs_read(st->rx, "buffer/enable", value, sizeof(value)))
		return -EIO;
	if (strcmp(value, "0")) {
		fprintf(stderr, "CONFIG: IIO buffer is active; stop the other capture first\n");
		return -EIO;
	}
	if ((ret = sysfs_write_ll(st->phy, "out_altvoltage0_RX_LO_frequency", (long long)c->fc_hz)) ||
	    (ret = sysfs_write_ll(st->phy, "in_voltage_sampling_frequency", c->fs_hz)) ||
	    (ret = sysfs_write_ll(st->phy, "in_voltage_rf_bandwidth", c->bw_hz)))
		return ret;
	for (int ch = 0; ch < 2; ch++) {
		char attr[64];
		if (!(c->ch_mask & (1u << ch)))
			continue;
		snprintf(attr, sizeof(attr), "in_voltage%d_gain_control_mode", ch);
		if ((ret = sysfs_write(st->phy, attr, gm[c->gain_mode])))
			return ret;
		if (c->gain_mode == SDR_GAIN_MANUAL) {
			snprintf(attr, sizeof(attr), "in_voltage%d_hardwaregain", ch);
			if ((ret = sysfs_write_ll(st->phy, attr, c->gain_db)))
				return ret;
		}
	}
	/* 드라이버가 반올림한 값까지 실제 설정을 콘솔에 출력한다. */
	const char *common[] = { "out_altvoltage0_RX_LO_frequency",
	                        "in_voltage_sampling_frequency", "in_voltage_rf_bandwidth" };
	for (size_t i = 0; i < sizeof(common) / sizeof(common[0]); i++) {
		if (sysfs_read(st->phy, common[i], value, sizeof(value)))
			return -EIO;
		printf("APPLIED %s=%s\n", common[i], value);
	}
	for (int ch = 0; ch < 2; ch++) {
		char attr[64];
		if (!(c->ch_mask & (1u << ch)))
			continue;
		const char *suffix[] = { "gain_control_mode", "hardwaregain" };
		for (size_t i = 0; i < 2; i++) {
			snprintf(attr, sizeof(attr), "in_voltage%d_%s", ch, suffix[i]);
			if (sysfs_read(st->phy, attr, value, sizeof(value)))
				return -EIO;
			printf("APPLIED %s=%s\n", attr, value);
		}
	}
	return 0;
}

/* RX 버퍼 켜기 : 채널 enable -> 버퍼 길이 -> 장치 열기 -> buffer enable */
static int rx_buffer_start(struct state *st)
{
	char attr[64];

	char value[16];
	if (sysfs_read(st->rx, "buffer/enable", value, sizeof(value)) || strcmp(value, "0"))
		return -EIO;
	for (int v = 0; v < 4; v++) {
		int on = (st->cfg.ch_mask >> (v / 2)) & 1;  /* voltage0,1 = RX1  voltage2,3 = RX2 */
		snprintf(attr, sizeof(attr), "scan_elements/in_voltage%d_en", v);
		if (sysfs_write(st->rx, attr, on ? "1" : "0"))
			return -EIO;
	}
	if (sysfs_write_ll(st->rx, "buffer/length", (long long)st->cfg.pkt_samples * 4))
		return -EIO;

	int fd = open(st->rx_dev, O_RDONLY);
	if (fd < 0) {
		fprintf(stderr, "open %s: %s\n", st->rx_dev, strerror(errno));
		return -errno;
	}
	if (sysfs_write(st->rx, "buffer/enable", "1")) {
		close(fd);
		return -EIO;
	}
	return fd;
}

static void rx_buffer_stop(struct state *st, int fd)
{
	sysfs_write(st->rx, "buffer/enable", "0");
	close(fd);
}

/* ------------------------------------------------------------ 가짜 신호 (--fake) */

static void fake_fill(int16_t *buf, uint32_t n, int n_ch, uint64_t first, uint32_t fs)
{
	const double f0 = fs / 16.0;   /* fs/16 위치의 톤 */
	for (uint32_t i = 0; i < n; i++) {
		double ph = 2.0 * M_PI * f0 * (double)(first + i) / fs;
		for (int ch = 0; ch < n_ch; ch++) {
			double a = (ch == 0) ? 1000.0 : 500.0;
			buf[(i * n_ch + ch) * 2 + 0] = (int16_t)lrint(a * cos(ph));
			buf[(i * n_ch + ch) * 2 + 1] = (int16_t)lrint(a * sin(ph));
		}
	}
}

/* 가짜 모드에서 실제 샘플레이트처럼 보내도록 시간 맞춤 */
static void fake_pace(const struct timespec *t0, uint64_t samples, uint32_t fs)
{
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	double elapsed = (now.tv_sec - t0->tv_sec) + (now.tv_nsec - t0->tv_nsec) / 1e9;
	double ahead = (double)samples / fs - elapsed;
	if (ahead > 0) {
		struct timespec d = { (time_t)ahead, (long)((ahead - (time_t)ahead) * 1e9) };
		nanosleep(&d, NULL);
	}
}

/* ------------------------------------------------------------ 스트리밍 */

static int read_full(int fd, void *buf, size_t len)
{
	uint8_t *p = buf;
	while (len) {
		ssize_t n = read(fd, p, len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -errno;
		}
		if (n == 0)
			return -EIO;
		p += n;
		len -= n;
	}
	return 0;
}

/* 스트리밍 중에 PC 가 보낸 명령이 있는지 확인 (STOP 이면 1) */
static int poll_stop(int cfd)
{
	struct pollfd p = { .fd = cfd, .events = POLLIN };
	struct sdr_hdr h;
	uint8_t payload[64];

	if (poll(&p, 1, 0) <= 0)
		return 0;
	int ret = recv_command(cfd, &h, payload);
	if (ret)
		return ret;
	if (h.type == SDR_CMD_STOP && h.payload_len == 0)
		return 1;
	/* 스트리밍 중 CONFIG/START는 ICD의 상태 오류로 처리한다. */
	int status = (h.type == SDR_CMD_CONFIG || h.type == SDR_CMD_START ||
	              h.type == SDR_CMD_STOP) ? -EINVAL : -ENOSYS;
	return send_ack(cfd, h.type, status);
}

static int stream(int cfd, struct state *st, uint32_t n_blocks)
{
	const int n_ch = n_channels(st->cfg.ch_mask);
	const uint32_t ns = st->cfg.pkt_samples;
	const size_t bytes = (size_t)ns * n_ch * 4;
	struct {
		struct sdr_data_hdr dh;
		int16_t s[];
	} *pkt = malloc(sizeof(struct sdr_data_hdr) + bytes);
	uint64_t sample = 0;
	struct timespec t0;
	int ret = 0, fd = -1;

	if (!pkt)
		return send_ack(cfd, SDR_CMD_START, -ENOMEM);
	if (!g_fake) {
		fd = rx_buffer_start(st);
		if (fd < 0) {
			free(pkt);
			return send_ack(cfd, SDR_CMD_START, fd);
		}
	}
	/* 버퍼 준비가 성공한 경우에만 START 성공을 반환한다. */
	ret = send_ack(cfd, SDR_CMD_START, 0);
	if (ret)
		goto done;
	clock_gettime(CLOCK_MONOTONIC, &t0);

	for (uint32_t b = 0; n_blocks == 0 || b < n_blocks; b++) {
		if (g_fake) {
			fake_fill(pkt->s, ns, n_ch, sample, st->cfg.fs_hz);
			fake_pace(&t0, sample + ns, st->cfg.fs_hz);
		} else if ((ret = read_full(fd, pkt->s, bytes))) {
			fprintf(stderr, "IIO read: %s\n", strerror(-ret));
			break;
		}
		pkt->dh.first_sample = sample;
		pkt->dh.num_ch = n_ch;
		pkt->dh.fmt = SDR_FMT_CI16;
		pkt->dh.n_samples = ns;
		if ((ret = send_msg(cfd, SDR_DATA, pkt, sizeof(pkt->dh) + bytes)))
			break;
		sample += ns;

		int s = poll_stop(cfd);
		if (s) {
			ret = s < 0 ? s : 0;
			break;
		}
	}

done:
	if (!g_fake)
		rx_buffer_stop(st, fd);
	free(pkt);
	printf("stream end: %llu samples/ch\n", (unsigned long long)sample);
	if (ret == -ECONNRESET || ret == -EPIPE || ret == -EPROTO)
		return ret;
	return send_ack(cfd, SDR_CMD_STOP, ret);
}

/* ------------------------------------------------------------ 연결 처리 */

static void serve_client(int cfd, struct state *st)
{
	struct sdr_hdr h;
	uint8_t payload[64];
	int configured = 0;

	g_tx_seq = 0;
	g_rx_seq = 0;
	for (;;) {
		if (recv_command(cfd, &h, payload))
			return;

		switch (h.type) {
		case SDR_CMD_CONFIG: {
			int ret = -EINVAL;
			struct sdr_config cfg;
			configured = 0;
			if (h.payload_len == sizeof(struct sdr_config)) {
				memcpy(&cfg, payload, sizeof(cfg));
				ret = apply_config(st, &cfg);
				configured = (ret == 0);
				if (configured)
					st->cfg = cfg;
				printf("CONFIG fc_hz=%llu fs_hz=%u bw_hz=%u ch_mask=%u gain_mode=%u gain_db=%d pkt_samples=%u -> %d\n",
				       (unsigned long long)cfg.fc_hz, cfg.fs_hz, cfg.bw_hz,
				       cfg.ch_mask, cfg.gain_mode, cfg.gain_db, cfg.pkt_samples, ret);
			}
			if (send_ack(cfd, h.type, ret))
				return;
			break;
		}
		case SDR_CMD_START: {
			struct sdr_start s = { 0 };
			if (!configured || h.payload_len != sizeof(s)) {
				if (send_ack(cfd, h.type, -EINVAL))
					return;
				break;
			}
			memcpy(&s, payload, sizeof(s));
			printf("START n_blocks=%u\n", s.n_blocks);
			int ret = stream(cfd, st, s.n_blocks);
			if (ret)
				return;
			break;
		}
		case SDR_CMD_STOP:
			if (send_ack(cfd, h.type, h.payload_len ? -EINVAL : 0))
				return;
			break;
		default:
			fprintf(stderr, "unknown type 0x%02x\n", h.type);
			if (send_ack(cfd, h.type, -ENOSYS))
				return;
		}
	}
}

int main(int argc, char **argv)
{
	setvbuf(stdout, NULL, _IOLBF, 0);
	struct state st = { 0 };
	int port = SDR_DEFAULT_PORT;

	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--fake"))
			g_fake = 1;
		else if (!strcmp(argv[i], "-p") && i + 1 < argc)
			port = atoi(argv[++i]);
		else {
			fprintf(stderr, "usage: %s [-p port] [--fake]\n", argv[0]);
			return 1;
		}
	}

	if (!g_fake) {
		if (find_iio_dev("ad9361-phy", st.phy, sizeof(st.phy)) ||
		    find_iio_dev("cf-ad9361-lpc", st.rx, sizeof(st.rx))) {
			fprintf(stderr, "IIO 장치(ad9361-phy / cf-ad9361-lpc)를 찾지 못함\n");
			return 1;
		}
		snprintf(st.rx_dev, sizeof(st.rx_dev), "/dev/%s", strrchr(st.rx, '/') + 1);
		printf("phy=%s\nrx=%s (%s)\n", st.phy, st.rx, st.rx_dev);
	} else {
		printf("FAKE mode (AD9361 미사용, fs/16 톤 생성)\n");
	}

	int sfd = socket(AF_INET, SOCK_STREAM, 0);
	int one = 1;
	setsockopt(sfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(port),
				 .sin_addr.s_addr = htonl(INADDR_ANY) };
	if (bind(sfd, (struct sockaddr *)&a, sizeof(a)) || listen(sfd, 1)) {
		perror("bind/listen");
		return 1;
	}
	signal(SIGPIPE, SIG_IGN);
	printf("listening on tcp/%d\n", port);

	for (;;) {
		int cfd = accept(sfd, NULL, NULL);
		if (cfd < 0)
			continue;
		setsockopt(cfd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
		printf("client connected\n");
		serve_client(cfd, &st);
		close(cfd);
		printf("client disconnected\n");
	}
}
