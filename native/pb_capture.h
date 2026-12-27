/* PulseBridge native capture engine ABI, version 2.
 *
 * One engine owns one output descriptor, one bounded queue and one writer
 * thread. It never calls back into its host and never needs the Python GIL.
 *
 * Compatibility: a host must check pb_abi_version and pb_abi_matches before any
 * other call. Any change to a struct, a code or a function's meaning needs a new
 * version; there is no compatibility between versions.
 *
 * Ownership: pb_engine_start takes the descriptor only when it returns 0, and
 * then also stores a non-null engine. Every pointer argument is borrowed for the
 * duration of the call. No C++ exception crosses this interface.
 *
 * Threads: every function except destroy may be called from any thread. The
 * caller must not use an engine during or after a successful destroy. An engine
 * does not survive fork; a child process must not call into it.
 */
#ifndef PB_CAPTURE_H
#define PB_CAPTURE_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
#define PB_NOEXCEPT noexcept
extern "C" {
#else
#define PB_NOEXCEPT
#endif

#define PB_ABI_VERSION 2u

typedef struct pb_engine pb_engine;

#pragma GCC visibility push(default)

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

/* Limits match CaptureConfig; start refuses anything outside these ranges. */
typedef struct {
    uint64_t max_pending_records; /* 1..65536 */
    uint64_t max_pending_bytes;   /* 1..2^28 */
    uint64_t max_record_bytes;    /* 256..65536 */
    uint64_t max_file_bytes;      /* max_record_bytes + 32768 .. 2^40 */
    uint64_t max_duration_ns;     /* 1 ns..24 h */
    uint64_t flush_records;       /* 1..65536 */
    uint64_t flush_interval_ns;   /* 1 ns..60 s */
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

/* Counters are coherent with each other. os_writes and bytes_written are filled
 * in when the writer ends. os_error is the errno of the first failed system call. */
typedef struct {
    uint64_t offered, admitted, rejected, written, failed, discarded;
    uint64_t pending, pending_bytes, high_water_records, high_water_bytes;
    uint64_t writer_waits, flushes, os_writes, bytes_written, max_flush_delay_ns;
    uint32_t closed, cancelled, writer_alive, complete, synced;
    uint32_t primary_error, shutdown_error, cleanup_error, os_error;
} pb_status;

uint32_t pb_abi_version(void) PB_NOEXCEPT;

/* Returns 1 if the host's struct sizes equal this library's, else 0. */
int pb_abi_matches(size_t config, size_t sample, size_t status) PB_NOEXCEPT;

/* Returns 0, or a positive errno value with the descriptor still caller-owned. */
int pb_engine_start(const pb_config *config, pb_engine **out) PB_NOEXCEPT;

/* Returns 1 if admitted, else 0. sample == NULL offers one invalid record. */
int pb_engine_offer(pb_engine *engine, uint64_t generation, const pb_sample *sample) PB_NOEXCEPT;

/* Closes admission at once. With cancel, queued records are discarded; one
 * record already being written may still finish. */
void pb_engine_request_stop(pb_engine *engine, int cancel) PB_NOEXCEPT;

/* Returns 1 once the writer thread is joined, 0 on timeout. A negative timeout
 * waits without limit. With record_timeout, a timeout becomes a permanent
 * shutdown error, matching CaptureHandle.wait. */
int pb_engine_join(pb_engine *engine, int64_t timeout_ns, int record_timeout) PB_NOEXCEPT;

void pb_engine_status(pb_engine *engine, pb_status *out) PB_NOEXCEPT;

/* Returns 0, or EBUSY while the writer is still running. */
int pb_engine_destroy(pb_engine *engine) PB_NOEXCEPT;

/* Writer wake policy (V8.5). Additive to ABI 2: a host detects these symbols
 * and passes the size of the struct it was compiled with.
 *
 * IMMEDIATE wakes a waiting writer for every admitted record, as V8.4 did.
 * BATCH wakes the writer once max_batch records are queued. Until
 * pb_engine_set_wake is called the policy is BATCH with 16 records and a budget
 * of 2 ms, or the flush interval if that is shorter. ADAPTIVE sizes the batch from
 * an EWMA of admission gaps (weight 1/64): about the records expected in half
 * the budget, at least 1 and at most max_batch. The size changes only after 32
 * admissions, with hysteresis (up at 1.5 times, down at two thirds, each with
 * half a record of margin) and at most doubling or halving, except that an idle
 * gap (at least the budget and 16 times the average) drops it to 1 at once, and
 * the size held before an isolated idle gap is restored after 32 admissions if
 * the rate still supports it (V8.5 A4 corrective, A4-F1).
 *
 * IMMEDIATE_COLOCATED (V8.5 A4) wakes the writer for every admitted record,
 * exactly as IMMEDIATE, and also places it: before each wait the writer moves to
 * the CPU on which the last record was admitted, if that CPU is in the writer's
 * own CPU set, at most once per 10 ms, and the producer notifies it after
 * releasing the engine's lock. A notify then wakes a thread on the producer's own
 * CPU instead of interrupting another one. The writer shares that CPU with the
 * producer and does not migrate while it waits, so on a busy CPU it is delayed by
 * the OS scheduler like any thread. Under any other policy it gets its own CPU set
 * back. Native engine only; it is not the default.
 *
 * After taking two or more records the writer keeps a deadline one budget
 * ahead, so the records that follow need no notify. Under every policy a
 * waiting writer is also woken for the first record it has no deadline for, at half the record or byte limit, and on stop, cancel
 * and failure. It takes the queue no later than budget_ns after the oldest
 * queued record was admitted, plus scheduling delay, which a general-purpose
 * OS does not bound. After that the record follows the unchanged flush rule,
 * so the time from admission to a flush grows from at most the flush interval
 * (IMMEDIATE, when the writer keeps up) to at most the budget plus the flush
 * interval; budget_ns may not exceed the flush interval. Admission, ordering,
 * accounting, flushing, sync and the file format are unchanged. */
enum { PB_WAKE_IMMEDIATE = 0, PB_WAKE_BATCH = 1, PB_WAKE_ADAPTIVE = 2, PB_WAKE_IMMEDIATE_COLOCATED = 3 };

typedef struct {
    uint32_t policy;    /* PB_WAKE_* */
    uint32_t max_batch; /* 1..65536 */
    uint64_t budget_ns; /* 1..flush interval */
} pb_wake_config;

/* Counters since start. notifies counts notify calls by producers. The wakes_*
 * counters count the writer's returns from waiting, so a notify that found no
 * waiter, or two notifies merged into one wake, are not wakes. A timed return
 * may also be spurious. held_waits counts waits taken with records queued.
 * max_queue_wait_ns is the longest time from admitting a batch's oldest record
 * to the writer taking the batch. */
typedef struct {
    uint64_t notifies, wakes_notified, wakes_timed, batches, batched_records, max_batch_taken;
    uint64_t target_batch, target_changes, ewma_gap_ns, max_queue_wait_ns, held_waits;
} pb_wake_stats;

/* Returns 0, or EINVAL for an invalid policy or size. May be called at any
 * time; a waiting writer is woken to apply it. */
int pb_engine_set_wake(pb_engine *engine, const pb_wake_config *config, size_t size) PB_NOEXCEPT;

/* Returns 0, or EINVAL if size is not sizeof(pb_wake_stats). */
int pb_engine_wake_stats(pb_engine *engine, pb_wake_stats *out, size_t size) PB_NOEXCEPT;

/* Capture stage timing (V8.5 M11). Additive to ABI 2, like the wake policy.
 *
 * While timing is on, every record is timed from its admission (the logical
 * time it carries) to three points on the writer thread:
 *   queue_wait  the writer takes the record from the queue;
 *   write       its line is in the writer's buffer;
 *   flush       the flush that hands that buffer to the operating system
 *               returns. This is when the record becomes visible to readers.
 * Flush times are kept for at most PB_STAGE_FLUSH_CAPACITY records between two
 * flushes; a record beyond that is counted in dropped instead of timed. A
 * histogram bucket k counts durations d with bit width k: d == 0 for k == 0,
 * otherwise 2^(k-1) <= d < 2^k ns. sync_ns is the final fsync's duration and is
 * valid only when synced is 1; without fsync durability is not measured. Stages
 * are measured on the monotonic clock, whose resolution is reported. Timing is
 * on from start. Turning it off discards what was measured, so a capture
 * without timing reports none; turning it on again times only later records. */
#define PB_STAGE_BUCKETS 65
#define PB_STAGE_FLUSH_CAPACITY 4096

typedef struct {
    uint64_t count, sum_ns, max_ns;
    uint64_t buckets[PB_STAGE_BUCKETS];
} pb_stage_histogram;

typedef struct {
    uint64_t enabled, clock_resolution_ns, dropped, synced, sync_ns;
    pb_stage_histogram queue_wait, write, flush;
} pb_stage_stats;

/* Returns 0. May be called at any time. */
int pb_engine_set_timing(pb_engine *engine, int enabled) PB_NOEXCEPT;

/* Returns 0, or EINVAL if size is not sizeof(pb_stage_stats). */
int pb_engine_stage_stats(pb_engine *engine, pb_stage_stats *out, size_t size) PB_NOEXCEPT;

/* Progress, loss and pressure (V8.5 A5, M11 and M12). Additive to ABI 2, like the
 * wake policy. The fields of one snapshot are coherent with each other:
 *   offered == admitted + rejected
 *   admitted == written + failed + discarded + pending
 *   durable <= flushed <= written
 * Records are those of pb_status: every sample, and the lifecycle record that opens the
 * file. The header and the footer are never counted.
 *
 *   written   the line is in the writer's buffer (T4)
 *   flushed   a flush returned after that, so the operating system has the line
 *   durable   the final fsync returned after that (T5). It stays 0 without fsync, and
 *             PB_PROGRESS_DURABLE is set only when that sync succeeded. It is what the
 *             kernel reported, not a promise about a power loss.
 * After a failure, written - flushed records may or may not be in the file.
 *
 * An offer after the capture closed, or with another generation, never enters the
 * offered population: it is counted in refused_closed or refused_generation. */
#define PB_PROGRESS_VERSION 1
enum {
    PB_PROGRESS_TIMING = 1,       /* stage timing is on; the *_min_ns fields can be valid */
    PB_PROGRESS_OLDEST = 2,       /* oldest_pending_ns is valid: a record is pending */
    PB_PROGRESS_DURABLE = 4,      /* durable and durable_ns are valid */
    PB_PROGRESS_PRESSURE = 8,     /* the queue is under pressure now */
    PB_PROGRESS_WRITER_ALIVE = 16
};

typedef struct {
    uint32_t version;   /* PB_PROGRESS_VERSION */
    uint32_t flags;     /* PB_PROGRESS_* */
    uint64_t snapshot_ns; /* logical time of this snapshot, comparable with logical_ns */
    uint64_t origin_ns;   /* CLOCK_MONOTONIC at logical time 0 */
    uint64_t offered, admitted, rejected, written, failed, discarded, pending, pending_bytes;
    uint64_t high_water_records, high_water_bytes;
    uint64_t refused_closed, refused_generation;
    uint64_t flushed, durable;
    uint64_t durable_ns;        /* logical time at which the final sync returned */
    uint64_t oldest_pending_ns; /* age of the oldest pending record */
    /* Pressure begins when half of a queue limit is used, and ends at a quarter of both.
     * pressure_ns includes an episode that has not ended. */
    uint64_t pressure_episodes, pressure_ns;
    uint64_t clock_anomalies;   /* stage durations that would be negative: not in a histogram */
    /* Smallest duration of each stage; valid when that stage's count is not 0. */
    uint64_t queue_wait_min_ns, write_min_ns, flush_min_ns;
} pb_progress;

/* Returns 0, or EINVAL if size is not sizeof(pb_progress). Never waits for the disk. */
int pb_engine_progress(pb_engine *engine, pb_progress *out, size_t size) PB_NOEXCEPT;

#pragma GCC visibility pop

#ifdef __cplusplus
}
#endif
#endif
