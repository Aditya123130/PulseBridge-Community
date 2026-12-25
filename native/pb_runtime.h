/* PulseBridge native runtime ABI, version 1 (V8.5 stages A1 and A2).
 *
 * One runtime owns one acquisition session: the transport, the data plane, an
 * optional capture and a bounded queue of samples for the host. It needs no
 * Python. It is separate from the capture engine (pb_capture.h, ABI 2) and the
 * data plane (pb_dataplane.h, ABI 1), which it uses unchanged.
 * docs/V85_A1_C_ABI_SPECIFICATION.md is the full contract.
 *
 * Compatibility: a host must check pb_rt_abi_version before any other call. Within
 * a version, functions and capability bits may be added. Changing a struct, a code
 * or a meaning needs a new version. Every struct is passed with its size, and a
 * size other than this version's returns EINVAL.
 *
 * Errors: functions return 0 or a positive errno value, and an error changes no
 * state, except EIO and ECANCELED from pb_rt_start. EINVAL: a null pointer, a wrong size or an
 * invalid value. EPERM: not allowed in the current state. ENOTSUP: another ABI
 * version, or a capability this build does not have. ETIMEDOUT: the deadline passed.
 * No C++ exception crosses this interface. Why a session ended is a code in
 * pb_rt_status_data, not a return value.
 *
 * Ownership: pointer arguments, and pointers inside a config, are borrowed for the
 * duration of the call; the runtime copies what it keeps. Samples and events are
 * copied to the host's buffers. The runtime never calls back into its host.
 *
 * Threads: every function except destroy may be called from any thread at any time.
 * The caller must not use a runtime during or after a successful destroy. A runtime
 * does not survive fork; a child process must not call into it.
 *
 * Clock: every *_ns time point is CLOCK_MONOTONIC nanoseconds.
 */
#ifndef PB_RUNTIME_H
#define PB_RUNTIME_H
#include <stddef.h>
#include <stdint.h>

#include "pb_capture.h"
#ifdef __cplusplus
#define PB_RT_NOEXCEPT noexcept
extern "C" {
#else
#define PB_RT_NOEXCEPT
#endif

#define PB_RT_ABI_VERSION 1u

typedef struct pb_runtime pb_runtime;

#pragma GCC visibility push(default)

/* Capability bits. A host names the ones it needs in required_capabilities. */
#define PB_RT_CAP_SERIAL UINT64_C(0x01)    /* a serial port */
#define PB_RT_CAP_CAPTURE UINT64_C(0x02)   /* capture files */
#define PB_RT_CAP_REPLAY UINT64_C(0x04)    /* a recorded capture as input; absent */
#define PB_RT_CAP_SYNTHETIC UINT64_C(0x08) /* the deterministic software device */
#define PB_RT_CAP_SCHEDULE UINT64_C(0x10)  /* request times supplied by the host */
#define PB_RT_CAP_LIVE_CAPTURE UINT64_C(0x20) /* pb_rt_capture_*: captures of a running session (A6) */
#define PB_RT_CAP_BATCH_READ UINT64_C(0x40)   /* pb_rt_read_batch (A6) */

enum { PB_RT_TRANSPORT_SYNTHETIC = 1, PB_RT_TRANSPORT_SERIAL = 2 };

/* Lifecycle. A runtime only moves to a higher state. */
enum {
    PB_RT_CREATED = 0,
    PB_RT_RUNNING = 1,
    PB_RT_STOPPING = 2,   /* no sample is admitted; an open capture drains or discards */
    PB_RT_FINALIZING = 3, /* the capture's queue is empty; stop and cancel change nothing */
    PB_RT_TERMINAL = 4    /* nothing changes any more */
};

/* How the session ended. PB_RT_NONE until terminal. */
enum {
    PB_RT_NONE = 0,
    PB_RT_COMPLETE = 1,
    PB_RT_CANCELLED = 2,
    PB_RT_FAILED = 3,    /* a session error; see reason and os_error */
    PB_RT_INCOMPLETE = 4 /* the session ended normally, the capture did not complete */
};

/* The first cause that ended the session: set when it occurs, never overwritten. */
enum {
    PB_RT_REASON_NONE = 0,
    PB_RT_REASON_STOP = 1,
    PB_RT_REASON_CANCEL = 2,
    PB_RT_REASON_EVENT_LIMIT = 3,
    PB_RT_REASON_DURATION_LIMIT = 4,
    PB_RT_REASON_WORKLOAD_END = 5,
    /* Session errors: the outcome is PB_RT_FAILED. */
    PB_RT_REASON_OPEN_FAILED = 6,
    PB_RT_REASON_HANDSHAKE_FAILED = 7,
    PB_RT_REASON_LINK_LOST = 8,
    PB_RT_REASON_CAPTURE_START_FAILED = 9,
    PB_RT_REASON_THREAD_FAILED = 10,
    PB_RT_REASON_OUT_OF_MEMORY = 11,
    PB_RT_REASON_INTERNAL = 12
};

/* Capture state, with the meaning of CaptureStatus.state in the Python SDK. */
enum {
    PB_RT_CAPTURE_NONE = 0, /* not requested, or not started */
    PB_RT_CAPTURE_RECORDING = 1,
    PB_RT_CAPTURE_STOPPING = 2,
    PB_RT_CAPTURE_COMPLETE = 3,
    PB_RT_CAPTURE_CANCELLED = 4,
    PB_RT_CAPTURE_FAILED = 5,
    PB_RT_CAPTURE_INCOMPLETE = 6
};

/* When requests are sent. CLOSED_LOOP sends the next one as soon as the previous
 * exchange ends. The others are open loop: request i is due at a fixed offset from
 * the start of the session, a late request is sent at once, and its lateness is
 * reported (pb_rt_metrics_data.lateness). One request is outstanding at a time. */
enum {
    PB_RT_WORKLOAD_CLOSED_LOOP = 0,
    PB_RT_WORKLOAD_PERIODIC = 1, /* i * interval_ns */
    PB_RT_WORKLOAD_BURST = 2,    /* (i / burst_events) * period_ns + (i % burst_events) * interval_ns */
    PB_RT_WORKLOAD_SCHEDULE = 3  /* schedule_ns[i]; the session ends after the last one */
};
#define PB_RT_MAX_SCHEDULE UINT64_C(1048576)

typedef struct {
    uint32_t kind;                /* PB_RT_WORKLOAD_* */
    uint32_t reserved;            /* 0 */
    uint64_t interval_ns;         /* PERIODIC: 1 ns..1 h; BURST: 0..1 h */
    uint64_t period_ns;           /* BURST: 1 ns..1 h */
    uint64_t burst_events;        /* BURST: 1..2^20 */
    const uint64_t *schedule_ns;  /* SCHEDULE: nondecreasing offsets, copied by create */
    uint64_t schedule_length;     /* SCHEDULE: 1..PB_RT_MAX_SCHEDULE */
} pb_rt_workload;

/* The synthetic device: a software fixture that answers Protocol 3 binary requests
 * with the firmware's seeded sample sequence. Its samples are never measurements of
 * hardware, and their source kind is always software_fixture. The faults are
 * deterministic; an *_every field of n acts on every nth request, 0 is never. */
typedef struct {
    uint32_t seed;             /* 0 selects 42, as the firmware does */
    uint32_t read_chunk;       /* largest read in bytes, 1..4096; 0 is 4096 */
    uint64_t reply_delay_ns;   /* 0..1 h */
    uint64_t corrupt_every;    /* the reply has a wrong CRC, so the request times out */
    uint64_t drop_every;       /* no reply */
    uint64_t stale_every;      /* a reply to another request comes first */
    uint64_t duplicate_every;  /* the reply is sent twice */
    uint64_t disconnect_after; /* the link closes after this many requests */
    uint32_t fail_open;        /* errno value returned by open, 0 for success */
    uint32_t fail_handshake;   /* errno value returned by the handshake, 0 for success */
} pb_rt_synthetic;

/* A serial port with a device that speaks Protocol 3, always 8N1 without flow control.
 * Used only with PB_RT_TRANSPORT_SERIAL. The handshake is at 115200 baud and the session
 * at baud. When requests are so far apart that the device ends the session (2 s), the
 * runtime shakes hands again, and the samples carry a new nonce. It never reopens a port.
 * docs/V85_A2_SERIAL_CONFIGURATION_SPEC.md is the full contract. */
typedef struct {
    const char *port;       /* a path that begins with /dev/ */
    uint32_t port_length;   /* 6..4095 bytes without NUL */
    uint32_t baud;          /* 460800 or 921600; create returns ENOTSUP for another one */
    uint32_t board_profile; /* 1..5: the only board to accept; 0: any */
    uint32_t device_seed;   /* seed of the device's sample sequence; 0: the firmware's default */
} pb_rt_serial;

/* Capture limits have the ranges of CaptureConfig in the Python SDK. */
typedef struct {
    const char *path;             /* a new file; an existing one is never replaced */
    const char *capture_id;       /* 36 characters of a lowercase UUID; NULL: random */
    uint32_t path_length;         /* 0: no capture; else 1..4095 bytes without NUL */
    uint32_t fsync;               /* 0 or 1 */
    uint64_t max_pending_records; /* 1..65536 */
    uint64_t max_pending_bytes;   /* 1..2^28 */
    uint64_t max_record_bytes;    /* 256..65536 */
    uint64_t max_file_bytes;      /* max_record_bytes + 32768 .. 2^40 */
    uint64_t max_duration_ns;     /* 1 ns..24 h */
    uint64_t flush_records;       /* 1..65536 */
    uint64_t flush_interval_ns;   /* 1 ns..60 s */
    uint64_t wake_budget_ns;      /* 1 ns..flush_interval_ns */
    uint32_t wake_policy;         /* PB_WAKE_* of pb_capture.h: 0 immediate, 1 batch, 2 adaptive, 3 co-located */
    uint32_t wake_max_batch;      /* 1..65536 */
    uint32_t stage_timing;        /* 0 or 1 */
    uint32_t reserved;            /* 0 */
} pb_rt_capture;

/* Fill with pb_rt_config_init, then change what is needed. */
typedef struct {
    uint32_t abi_version;           /* PB_RT_ABI_VERSION */
    uint32_t transport;             /* PB_RT_TRANSPORT_* */
    uint64_t required_capabilities; /* create returns ENOTSUP if one is missing */
    uint64_t max_events;            /* requests to send; 0: no limit */
    uint64_t max_duration_ns;       /* running time; 0: no limit */
    uint64_t response_timeout_ns;   /* 1 ns..1 h, per request */
    double threshold;               /* analysis threshold, finite and > 0 */
    uint32_t ready_n;               /* samples before decisions start, 2..128 */
    uint32_t sample_capacity;       /* samples queued for the host, 1..65536 */
    uint32_t nonce;                 /* session nonce; 0: random */
    uint32_t reserved;              /* 0 */
    uint64_t generation;            /* >= 1 */
    const char *session_id;         /* 36 characters of a lowercase UUID; NULL: random */
    pb_rt_workload workload;
    pb_rt_synthetic synthetic;
    pb_rt_serial serial;
    pb_rt_capture capture;
} pb_rt_config;

enum { PB_RT_HAS_MEAN = 1, PB_RT_HAS_STD = 2, PB_RT_HAS_Z = 4, PB_RT_STATS_VALID = 8 };

/* One accepted sample. mean_pct, std_pct and z are 0 unless their flag is set. */
typedef struct {
    uint64_t index;              /* from 1, one per accepted sample, as in the Python SDK */
    uint64_t due_ns;             /* when the request was due; request_started_ns in closed loop */
    uint64_t request_started_ns; /* before the write */
    uint64_t written_ns;
    uint64_t received_ns;        /* the read that completed the reply returned */
    uint64_t classified_ns;
    double mean_pct, std_pct, z;
    int32_t movement_ppm;        /* 1e-4 percent */
    uint32_t symbol;             /* index as in Protocol 3; see pb_rt_name */
    uint32_t decision;           /* 0 warmup, 1 stay, 2 buy, 3 sell */
    uint32_t history_n;
    uint32_t request_id;
    uint32_t nonce;
    uint32_t sequence;
    uint32_t sequence_gap;       /* samples missing before this one */
    uint32_t boot_id;
    uint32_t device_us;          /* the device's own clock */
    uint32_t source_kind;        /* PB_SOURCE_* of pb_capture.h */
    uint32_t flags;              /* PB_RT_HAS_*, PB_RT_STATS_VALID */
} pb_rt_sample;

/* One coherent snapshot: samples == queued + delivered + dropped + discarded.
 * capture_* are the capture engine's own counters and codes (pb_capture.h). */
typedef struct {
    uint32_t state, outcome, reason;
    uint32_t os_error;         /* errno of the session error, or 0 */
    uint32_t stop_requested;   /* a stop or cancel took effect */
    uint32_t cancel_requested; /* a cancel took effect */
    uint32_t capture_state;    /* PB_RT_CAPTURE_* */
    uint32_t capture_primary_error, capture_cleanup_error, capture_os_error;
    uint64_t samples;   /* accepted while running */
    uint64_t queued;    /* waiting for pb_rt_read */
    uint64_t delivered; /* copied out by pb_rt_read */
    uint64_t dropped;   /* refused because the queue was full */
    uint64_t discarded; /* removed by a cancel */
    /* Records of the capture file: every sample, and one lifecycle record that opens it. */
    uint64_t capture_offered, capture_admitted, capture_rejected, capture_written;
    uint64_t capture_failed, capture_discarded, capture_pending;
    char session_id[40]; /* 36 characters and NUL */
    char capture_id[40]; /* empty without a capture */
} pb_rt_status_data;

/* Bucket k counts durations d of bit width k: d == 0 for k == 0, otherwise
 * 2^(k-1) <= d < 2^k ns. */
#define PB_RT_BUCKETS 65
typedef struct {
    uint64_t count, sum_ns, max_ns;
    uint64_t buckets[PB_RT_BUCKETS];
} pb_rt_histogram;

/* Counters of the acquisition thread, coherent with each other. */
typedef struct {
    uint64_t requests, responses; /* requests sent, samples accepted from the link */
    uint64_t timeouts;            /* requests without a valid reply in time */
    uint64_t abandoned;           /* requests interrupted by stop, cancel or a lost link */
    uint64_t format_errors, crc_errors, parser_overflows;
    uint64_t stale_replies, duplicate_replies, out_of_order_replies;
    uint64_t sequence_gaps, boot_changes;
    uint64_t reads, bytes_rx, bytes_tx;
    uint64_t start_ns;       /* duration of pb_rt_start's work, successful or not */
    uint64_t stop_ns;        /* from leaving the running state to terminal */
    uint64_t running_ns;     /* time in the running state so far */
    uint64_t acquire_cpu_ns; /* CPU time of the acquisition thread, set when terminal */
    pb_rt_histogram exchange; /* request_started_ns to classified_ns */
    pb_rt_histogram host;     /* received_ns to classified_ns */
    pb_rt_histogram lateness; /* due_ns to request_started_ns; empty in closed loop */
} pb_rt_metrics_data;

/* Stage timing and pressure of one session (V8.5 A5, M11 and M12). Additive to ABI 1:
 * no struct above changed, and a host that looks symbols up at run time can test for
 * pb_rt_observe. One coherent snapshot of the runtime; the capture engine's three parts
 * are each coherent and are read one after the other, so while the session runs a later
 * part may include a record that an earlier one does not.
 *
 * Every time is CLOCK_MONOTONIC of this host. The device's own clock is only
 * pb_rt_sample.device_us and is never subtracted from a host time.
 *   T0 received   the read that completed the frame returned (pb_rt_sample.received_ns):
 *                 not the time at which the device sent it
 *   T1 validated  framing, CRC and session identity were checked
 *   T2 processed  analysis finished (pb_rt_sample.classified_ns)
 *   T3 accepted   the capture admitted the record
 *   T4 written    stages.write and stages.flush, from T3
 *   T5 durable    capture.durable_ns, one time for all records the final sync covers
 * A count of 0 means that nothing was measured, never a duration of 0. */
#define PB_RT_OBSERVATION_VERSION 1

typedef struct {
    pb_rt_histogram durations;
    uint64_t min_ns; /* valid when durations.count is not 0 */
} pb_rt_stage;

typedef struct {
    uint32_t version;       /* PB_RT_OBSERVATION_VERSION */
    uint32_t state;         /* PB_RT_* state */
    uint32_t capture_state; /* PB_RT_CAPTURE_* */
    uint32_t epoch_nonce;   /* session nonce of the current epoch */
    uint64_t snapshot_ns;
    /* An epoch begins with each handshake: 1 is the first, 0 means that no exchange has
     * finished: the epoch, its nonce and epoch_requests change when an exchange finishes. The sequence is not compared across epochs. All other counters, here and in
     * pb_rt_metrics_data, are cumulative over the epochs of the session. */
    uint64_t epoch, epoch_started_ns, epoch_requests, epoch_samples;
    uint64_t samples;
    uint64_t frames;           /* CRC-valid frames, including replies that were not accepted */
    uint64_t clock_anomalies;  /* durations refused as negative: one bad reading can refuse several */
    /* The queue to pb_rt_read. The age counts from T0 of its oldest sample, 0 if empty. */
    uint64_t queued, queue_capacity, queue_high_water, oldest_queued_ns;
    pb_rt_stage validate; /* T0 to T1 */
    pb_rt_stage process;  /* T1 to T2 */
    pb_rt_stage accept;   /* T2 to T3: samples the capture admitted */
    pb_progress capture;  /* the engine's counters (pb_capture.h), zero without a capture */
    pb_wake_stats wake;
    pb_stage_stats stages;
} pb_rt_observation;

/* Diagnostic events. The runtime keeps the newest PB_RT_EVENT_CAPACITY. */
#define PB_RT_EVENT_CAPACITY 64
enum {
    PB_RT_EVENT_CREATED = 1,
    PB_RT_EVENT_LINK_OPEN = 2,
    PB_RT_EVENT_LINK_READY = 3,
    PB_RT_EVENT_CAPTURE_STARTED = 4,
    PB_RT_EVENT_RUNNING = 5,
    PB_RT_EVENT_STOP_REQUESTED = 6,
    PB_RT_EVENT_CANCEL_REQUESTED = 7,
    PB_RT_EVENT_FIRST_TIMEOUT = 8,  /* later ones are only counted */
    PB_RT_EVENT_FIRST_DROP = 9,     /* the host queue was full; later ones are only counted */
    PB_RT_EVENT_CAPTURE_ENDED = 10, /* the capture failed while running, or pb_rt_capture_stop; detail: its error code or 0.
                                        After a stop the writer still drains: pb_rt_capture_status has the result */
    PB_RT_EVENT_STOPPING = 11,      /* detail: PB_RT_REASON_* */
    PB_RT_EVENT_LINK_CLOSED = 12,   /* also after an open or handshake that failed */
    PB_RT_EVENT_FINALIZING = 13,
    PB_RT_EVENT_TERMINAL = 14       /* detail: outcome */
};

typedef struct {
    uint64_t sequence; /* from 1, without gaps */
    uint64_t time_ns;
    uint64_t detail;
    uint32_t code;     /* PB_RT_EVENT_* */
    uint32_t os_error;
} pb_rt_event;

uint32_t pb_rt_abi_version(void) PB_RT_NOEXCEPT;
uint64_t pb_rt_capabilities(void) PB_RT_NOEXCEPT;

/* Writes the defaults: the synthetic device, closed loop, no capture, no limit. */
int pb_rt_config_init(pb_rt_config *config, size_t size) PB_RT_NOEXCEPT;

/* Validates the config and reserves memory. Starts no thread and opens no link or file.
 * On an error *out is NULL. */
int pb_rt_create(const pb_rt_config *config, size_t size, pb_runtime **out) PB_RT_NOEXCEPT;

/* Opens the link, shakes hands, starts the capture. Blocks until the session runs
 * or has failed: about 2.4 s with a serial port, because a device keeps an earlier
 * session for 2 s. A stop from another thread ends the wait. EPERM: it was already started or stopped. EIO: the session failed;
 * pb_rt_status has the reason and the errno. ECANCELED: a stop arrived first. After
 * EIO and ECANCELED the runtime is terminal, everything it opened is closed, and the
 * capture file it created is removed. */
int pb_rt_start(pb_runtime *runtime) PB_RT_NOEXCEPT;

/* Ends the session. Never waits for the link or the disk. Without cancel, records
 * already admitted to the capture are written and queued samples stay readable. With
 * cancel, both are discarded and counted. Repeated requests change nothing, except
 * that a cancel may follow a stop until the state is finalizing. Returns 0 in every
 * state; in a state it cannot affect, it has no effect. */
int pb_rt_request_stop(pb_runtime *runtime, int cancel) PB_RT_NOEXCEPT;

/* Waits until terminal. A negative timeout waits without limit. ETIMEDOUT changes
 * nothing. EPERM before start, when nothing could end the wait. */
int pb_rt_wait(pb_runtime *runtime, int64_t timeout_ns) PB_RT_NOEXCEPT;

int pb_rt_status(pb_runtime *runtime, pb_rt_status_data *out, size_t size) PB_RT_NOEXCEPT;
int pb_rt_metrics(pb_runtime *runtime, pb_rt_metrics_data *out, size_t size) PB_RT_NOEXCEPT;

/* Copies one snapshot. It never waits for a link, a disk or a reader, and allocates nothing. */
int pb_rt_observe(pb_runtime *runtime, pb_rt_observation *out, size_t size) PB_RT_NOEXCEPT;

/* Copies up to capacity samples, oldest first, after waiting for the first one.
 * size is sizeof(pb_rt_sample). ETIMEDOUT: none came in time. ENODATA: none is left
 * and none will come. EPERM before start. *count is 0 on every error. A negative
 * timeout waits without limit. A full queue drops the newest sample and counts it. */
int pb_rt_read(pb_runtime *runtime, pb_rt_sample *out, size_t size, uint32_t capacity,
               int64_t timeout_ns, uint32_t *count) PB_RT_NOEXCEPT;

/* pb_rt_read that waits for more than one sample (A6): until wanted samples are queued, the
 * timeout passes or none can come any more, and then copies up to capacity. A timeout with
 * fewer samples returns 0 and those; ETIMEDOUT means none. 1 <= wanted <= capacity, and
 * wanted must not exceed the session's sample_capacity. A timeout of 0 never waits. A larger
 * wanted costs fewer wake-ups per sample and delays the first one: near sample_capacity, a
 * slow host loses samples. Several threads may read; every sample goes to one of them. */
int pb_rt_read_batch(pb_runtime *runtime, pb_rt_sample *out, size_t size, uint32_t capacity,
                     uint32_t wanted, int64_t timeout_ns, uint32_t *count) PB_RT_NOEXCEPT;

/* Captures of a running session (A6), one at a time, by the same engine and into the same
 * format as pb_rt_config.capture. Acquisition never waits for them. The capture functions and
 * the capture fields of pb_rt_status and pb_rt_observe mean the newest capture, which may be
 * the config's; read what an ended capture reports before starting the next one.
 *
 * start creates the file and its writer. When it returned 0, every sample accepted from then
 * on is offered to the capture, and none accepted before the call; samples accepted during the
 * call may be. EPERM: the session is not running, or a stop came first. EBUSY: another capture
 * is being started, or its writer has not ended (pb_rt_capture_wait). Any other value is the
 * errno of the file or the thread; the system can also report EPERM or EBUSY for the file.
 * After an error no file is left behind and the session goes on unchanged.
 *
 * stop closes admission at once and never waits for the disk: no sample accepted after it
 * returned is in the file. Without cancel admitted records are written; with cancel they are
 * discarded and counted. Repeated calls change nothing, except that a cancel may follow a stop.
 * The session goes on. EPERM without a capture.
 *
 * wait returns 0 when the writer has ended and the file is closed, ETIMEDOUT otherwise. A
 * negative timeout waits without limit, also for a capture that nobody stops. EPERM without a
 * capture. Do not call it, or any other function, while another thread destroys the runtime.
 *
 * The session's outcome includes the newest capture when the session ends. A capture that was
 * cancelled with pb_rt_capture_stop does not make the session incomplete. */
int pb_rt_capture_start(pb_runtime *runtime, const pb_rt_capture *capture, size_t size) PB_RT_NOEXCEPT;
int pb_rt_capture_stop(pb_runtime *runtime, int cancel) PB_RT_NOEXCEPT;
int pb_rt_capture_wait(pb_runtime *runtime, int64_t timeout_ns) PB_RT_NOEXCEPT;
/* The engine's own status (pb_capture.h), all zero without a capture. size is sizeof(pb_status). */
int pb_rt_capture_status(pb_runtime *runtime, pb_status *out, size_t size) PB_RT_NOEXCEPT;

/* Copies up to capacity events with a sequence above after, oldest first. A first
 * sequence above after + 1 shows that older events were overwritten. */
int pb_rt_events(pb_runtime *runtime, uint64_t after, pb_rt_event *out, size_t size,
                 uint32_t capacity, uint32_t *count) PB_RT_NOEXCEPT;

/* Frees a runtime that is created or terminal. EBUSY otherwise, and until every start has
 * returned: stop it and wait. */
int pb_rt_destroy(pb_runtime *runtime) PB_RT_NOEXCEPT;

/* The public name of a code, or NULL. The text is static. Capture errors have the
 * names of the Python SDK. */
enum {
    PB_RT_NAME_STATE = 1,
    PB_RT_NAME_OUTCOME = 2,
    PB_RT_NAME_REASON = 3,
    PB_RT_NAME_CAPTURE_STATE = 4,
    PB_RT_NAME_CAPTURE_ERROR = 5,
    PB_RT_NAME_EVENT = 6,
    PB_RT_NAME_SYMBOL = 7,
    PB_RT_NAME_DECISION = 8
};
const char *pb_rt_name(uint32_t kind, uint32_t code) PB_RT_NOEXCEPT;
/* The software version this library was built from. The text is static. */
const char *pb_rt_software_version(void) PB_RT_NOEXCEPT;

#pragma GCC visibility pop

#ifdef __cplusplus
}
#endif
#endif
