/*
 * sdr.h : SDR(SDR Protocol) v1 - 보드 <-> PC I/Q 전송 프로토콜 정의
 *
 * 전송 계층 : TCP 1개 연결 (보드가 서버, 기본 포트 5000)
 * 바이트 순서 : 모든 정수는 little-endian (Zynq ARM, x86 PC 모두 LE)
 *
 * 모든 메시지 = [공통 헤더 16 B] + [payload, payload_len 바이트]
 *
 *  흐름 예)
 *    PC  -> CMD_CONFIG  (LO, fs, 대역폭, 채널, 이득, 블록 크기)
 *    PC  <- RSP_ACK
 *    PC  -> CMD_START   (보낼 블록 수, 0 = 무한)
 *    PC  <- RSP_ACK
 *    PC  <- DATA, DATA, DATA ...   (seq 1 씩 증가)
 *    PC  -> CMD_STOP    (또는 블록 수를 다 보내면 자동 종료)
 *    PC  <- RSP_ACK
 */
#ifndef SDR_H
#define SDR_H

#include <stdint.h>

#define SDR_MAGIC        0x50524453u   /* LE bytes: 53 44 52 50; ICD 바이트 표기는 오타 */
#define SDR_VERSION      1
#define SDR_DEFAULT_PORT 5000

enum sdr_type {
	SDR_CMD_CONFIG = 0x10,  /* PC -> 보드 : struct sdr_config      */
	SDR_CMD_START  = 0x11,  /* PC -> 보드 : struct sdr_start       */
	SDR_CMD_STOP   = 0x12,  /* PC -> 보드 : payload 없음             */
	SDR_RSP_ACK    = 0x20,  /* 보드 -> PC : struct sdr_ack         */
	SDR_DATA       = 0x30,  /* 보드 -> PC : struct sdr_data_hdr + 샘플 */
};

enum sdr_gain_mode {
	SDR_GAIN_MANUAL      = 0,
	SDR_GAIN_SLOW_ATTACK = 1,
	SDR_GAIN_FAST_ATTACK = 2,
};

enum sdr_fmt {
	SDR_FMT_CI16 = 1,       /* int16 I, int16 Q 반복 (채널 순서대로 인터리브) */
};

#pragma pack(push, 1)

/* 공통 헤더 : 16 B */
struct sdr_hdr {
	uint32_t magic;          /* SDR_MAGIC                         */
	uint8_t  version;        /* SDR_VERSION                       */
	uint8_t  type;           /* enum sdr_type                     */
	uint16_t reserved;       /* 예약 (0)                           */
	uint32_t seq;            /* 보내는 쪽이 메시지마다 1 씩 증가    */
	uint32_t payload_len;    /* 헤더 뒤에 오는 바이트 수            */
};

/* CMD_CONFIG payload : 24 B */
struct sdr_config {
	uint64_t fc_hz;          /* RF 수신 중심 주파수 (Hz)            */
	uint32_t fs_hz;          /* 샘플레이트 (Hz)                    */
	uint32_t bw_hz;          /* RF 대역폭 (Hz)                     */
	uint8_t  ch_mask;        /* bit0 = RX1, bit1 = RX2             */
	uint8_t  gain_mode;      /* enum sdr_gain_mode                */
	int16_t  gain_db;        /* MANUAL 일 때 이득 (dB)             */
	uint32_t pkt_samples;    /* DATA 1개에 담을 복소 샘플 수(채널당) */
};

/* CMD_START payload : 4 B */
struct sdr_start {
	uint32_t n_blocks;       /* 보낼 DATA 개수, 0 = STOP 까지 계속 */
};

/* RSP_ACK payload : 8 B */
struct sdr_ack {
	uint8_t  cmd_type;       /* 응답 대상 명령의 type              */
	uint8_t  reserved[3];
	int32_t  status;         /* 0 = 성공, 음수 = -errno            */
};

/* DATA payload 앞부분 : 16 B, 뒤에 n_samples * n_ch * 4 B 샘플이 이어짐 */
struct sdr_data_hdr {
	uint64_t first_sample;   /* 이 블록 첫 샘플의 누적 번호 (연속성 확인용) */
	uint16_t num_ch;         /* 채널 수 (1 또는 2)                 */
	uint16_t fmt;            /* enum sdr_fmt                      */
	uint32_t n_samples;      /* 채널당 샘플 수                      */
};

#pragma pack(pop)

/* 이 구현은 Zynq ARM / x86의 little-endian 환경에서 실행한다. */
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "SDR requires little-endian serialization on this target"
#endif
_Static_assert(sizeof(struct sdr_hdr) == 16, "ICD HEADER size");
_Static_assert(sizeof(struct sdr_config) == 24, "ICD CONFIG size");
_Static_assert(sizeof(struct sdr_start) == 4, "ICD START size");
_Static_assert(sizeof(struct sdr_ack) == 8, "ICD ACK size");
_Static_assert(sizeof(struct sdr_data_hdr) == 16, "ICD DATA prefix size");

#endif /* SDR_H */
