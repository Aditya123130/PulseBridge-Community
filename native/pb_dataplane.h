/* PulseBridge native data plane ABI, version 1 (V8.5).
 *
 * A separate library from the capture engine (pb_capture.h, ABI version 2),
 * which this interface does not change. One data plane owns one protocol 3
 * binary frame reassembly buffer and the six rolling analysis windows of one
 * acquisition session. It performs, in one call per received chunk, exactly the
 * work of the Python reference path (pi/protocol.py BinaryFrames.feed and
 * parse_binary, the identity and sequence checks of SerialWorker.exchange, and
 * pi/engine.py Analyzer.process), which remains the oracle and the fallback.
 *
 * Compatibility: a host must check pb_dp_abi_version and pb_dp_abi_matches
 * before any other call. Any change to a struct, a code or a function's meaning
 * needs a new version; there is no compatibility between versions.
 *
 * Ownership and threads: a data plane is used by one thread at a time; the host
 * serializes calls. Pointer arguments are borrowed for the duration of a call.
 * It allocates only in pb_dp_create, never calls back into its host, needs no
 * Python GIL, and no C++ exception crosses this interface.
 *
 * Clock: the *_ns timestamps are CLOCK_MONOTONIC nanoseconds, the clock of
 * Python's time.perf_counter_ns() and time.monotonic_ns() on Linux.
 */
#ifndef PB_DATAPLANE_H
#define PB_DATAPLANE_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
#define PB_DP_NOEXCEPT noexcept
extern "C" {
#else
#define PB_DP_NOEXCEPT
#endif

#define PB_DP_ABI_VERSION 1u
#define PB_DP_SYMBOLS 6u
#define PB_DP_WINDOW 128u
/* A call sees at most a 33-byte tail plus a 4096-byte chunk: 121 frames. */
#define PB_DP_MAX_EVENTS 128u

typedef struct pb_dataplane pb_dataplane;

#pragma GCC visibility push(default)

/* Feed error kinds, reported in first-occurrence order like collections.Counter. */
enum { PB_DP_FORMAT_ERRORS = 1, PB_DP_CRC_ERRORS = 2, PB_DP_PARSER_OVERFLOWS = 3 };

/* Rejections of CRC-valid frames, in arrival order. */
enum {
    PB_DP_STALE_REQUEST = 1,   /* nonce or request id differs */
    PB_DP_STALE_BOOT = 2,      /* boot id differs from the handshake */
    PB_DP_DUPLICATE = 3,       /* same boot, sequence difference 0 */
    PB_DP_OUT_OF_ORDER = 4     /* same boot, sequence difference >= 2^31 */
};

enum { PB_DP_WARMUP = 0, PB_DP_STAY = 1, PB_DP_BUY = 2, PB_DP_SELL = 3 };

/* Expected boot comparison mode. */
enum { PB_DP_BOOT_ANY = 0, PB_DP_BOOT_EQUAL = 1, PB_DP_BOOT_NEVER = 2 };

typedef struct {
    double threshold;   /* finite, > 0 */
    uint32_t ready_n;   /* 128 by default, 100 with imported history */
    uint32_t reserved;  /* 0 */
} pb_dp_config;

/* Identity the host owns. The data plane reads it and reports the update. */
typedef struct {
    uint32_t nonce;
    uint32_t request_id;
    uint32_t expected_mode;   /* PB_DP_BOOT_* */
    uint32_t expected_boot;
    uint32_t boot_valid;
    uint32_t boot;
    uint32_t sequence_valid;
    uint32_t sequence;
} pb_dp_identity;

typedef struct {
    uint32_t history_n;
    uint32_t decision;     /* PB_DP_* decision */
    uint32_t has_mean;
    uint32_t has_std;
    uint32_t has_z;
    uint32_t stats_valid;
    double mean_pct;
    double std_pct;
    double z;
} pb_dp_analysis;

typedef struct {
    uint32_t accepted;          /* 1 when a frame passed every check */
    uint32_t error_kinds;       /* entries used in error_order */
    uint32_t error_order[3];
    uint32_t format_errors;
    uint32_t crc_errors;
    uint32_t parser_overflows;
    uint32_t events;            /* entries used in event_codes */
    uint32_t frames;            /* CRC-valid frames parsed in this call */
    /* The accepted frame. */
    uint32_t nonce;
    uint32_t request_id;
    uint32_t boot;
    uint32_t sequence;
    uint32_t esp_us;
    int32_t ppm;
    uint32_t symbol;
    uint32_t sequence_gap;      /* difference - 1 when the difference exceeds 1 */
    uint32_t boot_changed;      /* the previous valid boot differs */
    uint32_t window_lengths[PB_DP_SYMBOLS];  /* after the append */
    uint32_t reserved;
    uint64_t parse_end_ns;      /* feed finished (the Python "parser" stage) */
    uint64_t analysis_start_ns; /* identity checks finished */
    uint64_t analysis_end_ns;   /* classification finished */
    pb_dp_analysis analysis;
    uint8_t event_codes[PB_DP_MAX_EVENTS];
} pb_dp_result;

uint32_t pb_dp_abi_version(void) PB_DP_NOEXCEPT;
/* 1 when the host's struct sizes equal this library's. */
int pb_dp_abi_matches(size_t config, size_t identity, size_t analysis, size_t result) PB_DP_NOEXCEPT;

/* 0, or EINVAL for an invalid config, or ENOMEM. */
int pb_dp_create(const pb_dp_config* config, pb_dataplane** out) PB_DP_NOEXCEPT;
void pb_dp_destroy(pb_dataplane* plane) PB_DP_NOEXCEPT;
/* Clears the reassembly buffer only (BinaryFrames()); windows are kept. */
void pb_dp_reset_frames(pb_dataplane* plane) PB_DP_NOEXCEPT;

/* One received binary chunk. Returns 0, or EINVAL for a null pointer.
 * The identity is updated in place when a frame is accepted. */
int pb_dp_feed_binary(pb_dataplane* plane, const uint8_t* chunk, size_t length,
                      pb_dp_identity* identity, pb_dp_result* result) PB_DP_NOEXCEPT;

/* Analyzer.process for a movement of ppm / 10000 percent; |ppm| <= 1000000.
 * Returns 0, or EINVAL. */
int pb_dp_analyze(pb_dataplane* plane, uint32_t symbol, int32_t ppm,
                  pb_dp_analysis* analysis) PB_DP_NOEXCEPT;
/* RingWindow.append without scoring (history import). */
int pb_dp_window_append(pb_dataplane* plane, uint32_t symbol, int32_t ppm) PB_DP_NOEXCEPT;
/* Copies up to capacity values, oldest first; returns the window length. */
uint32_t pb_dp_window_values(const pb_dataplane* plane, uint32_t symbol, int32_t* out,
                             uint32_t capacity) PB_DP_NOEXCEPT;
uint32_t pb_dp_window_length(const pb_dataplane* plane, uint32_t symbol) PB_DP_NOEXCEPT;

/* CRC-16/CCITT-FALSE, for conformance tests. */
uint16_t pb_dp_crc16(const uint8_t* data, size_t length) PB_DP_NOEXCEPT;
/* The correctly rounded quotient used for the variance, for conformance tests. */
double pb_dp_ratio(uint64_t numerator, uint64_t denominator) PB_DP_NOEXCEPT;

#pragma GCC visibility pop

#ifdef __cplusplus
}
#endif
#endif
