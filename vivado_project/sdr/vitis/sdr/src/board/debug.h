/* Xilinx xpqueue.h uses an unqualified include. Keep lwIP's private include
 * directory off the global search path so its errno.h cannot shadow libc. */
#include "lwip/debug.h"
