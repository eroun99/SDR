#ifndef SDR_ICD_PROTOCOL_H
#define SDR_ICD_PROTOCOL_H
/* SDR ICD v1.0 (docs/ICD/SDR_ICD_v1.0.xlsx), same wire format as sw/board/sdr.h.
 * All integers are little-endian. Every message = 16 B header + payload_len B.
 * The ICD prints the magic bytes as "53 44 52 00"; 0x50524453 little-endian is
 * 53 44 52 50, which the existing Linux server and PC clients use. */
#include <stdint.h>

#define ICD_MAGIC 0x50524453U
#define ICD_VERSION 1U
#define ICD_PORT_DEFAULT 5000U

#define ICD_TYPE_CONFIG 0x10U
#define ICD_TYPE_START 0x11U
#define ICD_TYPE_STOP 0x12U
#define ICD_TYPE_ACK 0x20U
#define ICD_TYPE_DATA 0x30U

#define ICD_HEADER_BYTES 16U
#define ICD_CONFIG_BYTES 24U
#define ICD_START_BYTES 4U
#define ICD_ACK_BYTES 8U
#define ICD_DATA_HEADER_BYTES 16U
/* Same command payload limit as the Linux reference server. */
#define ICD_MAX_COMMAND_PAYLOAD 64U

#define ICD_FMT_CI16 1U
#define ICD_PKT_SAMPLES_MAX 65536U

/* ICD status values. Other driver errors are reported as ICD_STATUS_EIO. */
#define ICD_STATUS_OK 0
#define ICD_STATUS_EINVAL (-22)
#define ICD_STATUS_EIO (-5)
#define ICD_STATUS_ENOSYS (-38)

#endif
