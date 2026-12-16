/* PulseBridge capture engine ABI, shared by the C++20 and Rust prototypes.
 *
 * One engine owns one output descriptor, one bounded queue and one writer
 * thread. It never calls back into its host and never needs the Python GIL.
 *
 * Ownership: pb_engine_start takes the descriptor only when it returns 0. Every
 * pointer argument is borrowed for the duration of the call. pb_engine_destroy
 * refuses to free an engine whose writer has not been joined. The caller must
 * not use an engine concurrently with, or after, a successful destroy.
 */
#ifndef PB_CAPTURE_H
#define PB_CAPTURE_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#define PB_ABI_VERSION 1u

typedef struct pb_engine pb_engine;

enum { PB_SOURCE_PHYSICAL_USB = 0, PB_SOURCE_SOFTWARE_FIXTURE = 1, PB_SOURCE_CUSTOM = 2 };

/* Finite error codes; the host maps them to the existing public strings. */
enum {
    PB_OK = 0,
    PB_COUNTER_LIMIT = 1,
    PB_DURATION_LIMIT = 2,
    PB_INVALID_RECORD = 3,
    PB_RECORD_LIMIT = 4,
    PB_QUEUE_LIMIT = 5,
    PB_BYTE_LIMIT = 6,
    PB_FILE_LIMIT = 7,
    PB_WRITE_FAILED = 8,
    PB_FLUSH_FAILED = 9,
    PB_SYNC_FAILED = 10,
    PB_CLOSE_FAILED = 11,
    PB_DRAIN_TIMEOUT = 12,
    PB_CLEANUP_TIMEOUT = 13
};

typedef struct {
    uint64_t max_pending_records;
    uint64_t max_pending_bytes;
    uint64_t max_record_bytes;
    uint64_t max_file_bytes;
    uint64_t max_duration_ns;
    uint64_t flush_records;
    uint64_t flush_interval_ns;
    /* 1 wakes the writer for every record. A larger value lets that many queue
     * first, for at most half a flush interval, so a cancel can discard more. */
    uint64_t wake_records;
    uint64_t generation;
    const char *capture_id;  /* exactly 36 canonical UUID characters */
    const char *session_id;  /* exactly 36 canonical UUID characters */
    const char *header_body; /* canonical JSON header body from the host */
    size_t header_length;
    int32_t fd;
    uint32_t fsync;
} pb_config;

typedef struct {
    uint64_t index;
    uint64_t request_started_ns;
    uint64_t received_ns;
    uint64_t classified_ns;
    uint64_t latency_ns;
    int64_t movement_micro_pct;
    uint32_t request_id;
    uint32_t sequence;
    uint32_t nonce;
    uint32_t source_kind;
    const char *boot_id; /* UTF-8, at most 4096 bytes each */
    const char *symbol;
    const char *source;
    uint32_t boot_id_length;
    uint32_t symbol_length;
    uint32_t source_length;
    uint32_t reserved;
} pb_sample;

/* flushes, os_writes and bytes_written are final once the writer has ended. */
typedef struct {
    uint64_t offered, admitted, rejected, written, failed, discarded;
    uint64_t pending, pending_bytes, high_water_records, high_water_bytes;
    uint64_t writer_waits, flushes, os_writes, bytes_written, max_flush_delay_ns;
    uint32_t closed, cancelled, writer_alive, complete, synced;
    uint32_t primary_error, shutdown_error, cleanup_error;
} pb_status;

uint32_t pb_abi_version(void);
const char *pb_engine_name(void);

/* Returns 0, or a positive errno value with the descriptor still caller-owned. */
int pb_engine_start(const pb_config *config, pb_engine **out);

/* Returns 1 if admitted, else 0. sample == NULL offers one invalid record. */
int pb_engine_offer(pb_engine *engine, uint64_t generation, const pb_sample *sample);

void pb_engine_request_stop(pb_engine *engine, int cancel);

/* Returns 1 once the writer thread is joined, 0 on timeout. A negative timeout
 * waits without limit. With record_timeout, a timeout becomes a permanent
 * shutdown error, matching CaptureHandle.wait. */
int pb_engine_join(pb_engine *engine, int64_t timeout_ns, int record_timeout);

void pb_engine_status(pb_engine *engine, pb_status *out);

/* Returns 0, or EBUSY while the writer is not joined. */
int pb_engine_destroy(pb_engine *engine);

#ifdef __cplusplus
}
#endif
#endif
