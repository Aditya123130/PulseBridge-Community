/* An independent C program that uses the native runtime as a host would: only
 * pb_runtime.h and the shared library, no C++ and no Python.
 *
 *   runtime_consumer DIRECTORY     runs every check; writes captures there
 *   runtime_consumer --layout      prints the size and member offsets of each struct
 */
#include <errno.h>
#include <pthread.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#include "pb_runtime.h"

#define CHECK(x) ((x) ? (void)0 : failed(#x, __LINE__))
#define SECOND INT64_C(1000000000)

static void failed(const char *expression, int line) {
    fprintf(stderr, "check failed at line %d: %s\n", line, expression);
    exit(1);
}

/* The layout of ABI version 1 on LP64. A change here is a new ABI version. */
_Static_assert(sizeof(void *) == 8, "LP64");
_Static_assert(sizeof(pb_rt_workload) == 48, "workload");
_Static_assert(sizeof(pb_rt_synthetic) == 64, "synthetic");
_Static_assert(sizeof(pb_rt_serial) == 24, "serial");
_Static_assert(sizeof(pb_rt_capture) == 104, "capture");
_Static_assert(sizeof(pb_rt_config) == 320, "config");
_Static_assert(sizeof(pb_rt_sample) == 120, "sample");
_Static_assert(sizeof(pb_rt_status_data) == 216, "status");
_Static_assert(sizeof(pb_rt_histogram) == 544, "histogram");
_Static_assert(sizeof(pb_rt_event) == 32, "event");
_Static_assert(sizeof(pb_rt_metrics_data) == 1784, "metrics");
_Static_assert(sizeof(pb_rt_stage) == 552, "stage");
_Static_assert(offsetof(pb_rt_observation, capture) == 112 + 3 * sizeof(pb_rt_stage), "observation");

static pb_rt_config defaults(void) {
    pb_rt_config config;
    CHECK(pb_rt_config_init(&config, sizeof config) == 0);
    return config;
}

static pb_runtime *create(const pb_rt_config *config) {
    pb_runtime *runtime = NULL;
    CHECK(pb_rt_create(config, sizeof *config, &runtime) == 0);
    CHECK(runtime != NULL);
    return runtime;
}

static pb_rt_status_data status_of(pb_runtime *runtime) {
    pb_rt_status_data status;
    CHECK(pb_rt_status(runtime, &status, sizeof status) == 0);
    CHECK(status.samples == status.queued + status.delivered + status.dropped + status.discarded);
    return status;
}

static void check_versions_and_arguments(void) {
    pb_rt_config config = defaults();
    pb_runtime *runtime = (pb_runtime *)&config; /* must be cleared by a failed create */
    pb_rt_status_data status;
    pb_rt_metrics_data metrics;
    pb_rt_sample sample;
    pb_rt_event event;
    uint32_t count = 7;

    CHECK(pb_rt_abi_version() == PB_RT_ABI_VERSION);
    CHECK((pb_rt_capabilities() & PB_RT_CAP_SYNTHETIC) != 0);
    CHECK((pb_rt_capabilities() & PB_RT_CAP_SERIAL) != 0);
    CHECK((pb_rt_capabilities() & PB_RT_CAP_REPLAY) == 0);
    CHECK(strlen(pb_rt_software_version()) > 0);
    CHECK(pb_rt_config_init(NULL, sizeof config) == EINVAL);
    CHECK(pb_rt_config_init(&config, sizeof config - 1) == EINVAL);

    CHECK(pb_rt_create(&config, sizeof config, NULL) == EINVAL);
    CHECK(pb_rt_create(NULL, sizeof config, &runtime) == EINVAL && runtime == NULL);
    CHECK(pb_rt_create(&config, sizeof config + 8, &runtime) == EINVAL && runtime == NULL);
    config.abi_version = PB_RT_ABI_VERSION + 1; /* a host built for a later version */
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == ENOTSUP && runtime == NULL);
    config = defaults();
    config.required_capabilities = PB_RT_CAP_REPLAY;
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == ENOTSUP && runtime == NULL);
    config = defaults();
    config.transport = PB_RT_TRANSPORT_SERIAL; /* without a port */
    CHECK(pb_rt_create(&config, sizeof config, &runtime) == EINVAL && runtime == NULL);

    CHECK(pb_rt_start(NULL) == EINVAL);
    CHECK(pb_rt_request_stop(NULL, 0) == EINVAL);
    CHECK(pb_rt_wait(NULL, 0) == EINVAL);
    CHECK(pb_rt_destroy(NULL) == EINVAL);
    CHECK(pb_rt_status(NULL, &status, sizeof status) == EINVAL);

    config = defaults();
    runtime = create(&config);
    CHECK(pb_rt_status(runtime, NULL, sizeof status) == EINVAL);
    CHECK(pb_rt_status(runtime, &status, sizeof status - 1) == EINVAL);
    CHECK(pb_rt_metrics(runtime, &metrics, 0) == EINVAL);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample + 1, 1, 0, &count) == EINVAL && count == 0);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 0, 0, &count) == EINVAL);
    CHECK(pb_rt_read(runtime, NULL, sizeof sample, 1, 0, &count) == EINVAL);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 1, 0, NULL) == EINVAL);
    CHECK(pb_rt_events(runtime, 0, &event, sizeof event - 1, 1, &count) == EINVAL);
    CHECK(status_of(runtime).state == PB_RT_CREATED); /* no error changed anything */
    CHECK(pb_rt_destroy(runtime) == 0);

    CHECK(strcmp(pb_rt_name(PB_RT_NAME_STATE, PB_RT_TERMINAL), "terminal") == 0);
    CHECK(strcmp(pb_rt_name(PB_RT_NAME_REASON, PB_RT_REASON_INTERNAL), "internal") == 0);
    CHECK(strcmp(pb_rt_name(PB_RT_NAME_EVENT, PB_RT_EVENT_TERMINAL), "terminal") == 0);
    CHECK(pb_rt_name(PB_RT_NAME_STATE, 5) == NULL && pb_rt_name(0, 0) == NULL && pb_rt_name(99, 1) == NULL);
}

static void check_illegal_calls(void) {
    pb_rt_config config = defaults();
    pb_runtime *runtime;
    pb_rt_sample sample;
    uint32_t count;
    config.synthetic.reply_delay_ns = 1000000;
    runtime = create(&config);
    CHECK(pb_rt_wait(runtime, 0) == EPERM);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 1, 0, &count) == EPERM && count == 0);
    CHECK(pb_rt_start(runtime) == 0);
    CHECK(pb_rt_start(runtime) == EPERM);
    CHECK(pb_rt_destroy(runtime) == EBUSY);
    CHECK(pb_rt_wait(runtime, 1) == ETIMEDOUT);
    CHECK(status_of(runtime).state == PB_RT_RUNNING);
    CHECK(pb_rt_request_stop(runtime, 0) == 0);
    CHECK(pb_rt_wait(runtime, 10 * SECOND) == 0);
    CHECK(pb_rt_start(runtime) == EPERM);
    CHECK(pb_rt_request_stop(runtime, 1) == 0); /* allowed, and has no effect */
    CHECK(status_of(runtime).outcome == PB_RT_COMPLETE && status_of(runtime).cancel_requested == 0);
    CHECK(pb_rt_destroy(runtime) == 0);

    runtime = create(&config); /* stopped before it was started */
    CHECK(pb_rt_request_stop(runtime, 0) == 0);
    CHECK(status_of(runtime).state == PB_RT_TERMINAL && status_of(runtime).outcome == PB_RT_CANCELLED);
    CHECK(pb_rt_start(runtime) == EPERM);
    CHECK(pb_rt_wait(runtime, 0) == 0);
    CHECK(pb_rt_read(runtime, &sample, sizeof sample, 1, -1, &count) == ENODATA);
    CHECK(pb_rt_destroy(runtime) == 0);
}

static void check_session(const char *directory) {
    enum { EVENTS = 500 };
    pb_rt_config config = defaults();
    pb_runtime *runtime;
    pb_rt_sample samples[64];
    pb_rt_status_data status;
    pb_rt_metrics_data metrics;
    pb_rt_event events[PB_RT_EVENT_CAPACITY];
    uint64_t next = 0, last_event = 0;
    uint32_t count, i;
    char path[4096];
    int rc;

    CHECK(snprintf(path, sizeof path, "%s/consumer.jsonl", directory) < (int)sizeof path);
    config.max_events = EVENTS;
    config.sample_capacity = EVENTS;
    config.capture.path = path;
    config.capture.path_length = (uint32_t)strlen(path);
    config.session_id = "00000000-0000-4000-8000-000000000001";
    runtime = create(&config);
    memset(path, 0, sizeof path); /* borrowed only during create */
    config.session_id = NULL;
    CHECK(pb_rt_start(runtime) == 0);
    while ((rc = pb_rt_read(runtime, samples, sizeof samples[0], 64, 10 * SECOND, &count)) == 0) {
        for (i = 0; i < count; ++i, ++next) {
            CHECK(samples[i].index == next + 1 && samples[i].sequence == next + 1 && samples[i].symbol == next % 6);
            CHECK(samples[i].due_ns <= samples[i].request_started_ns);
            CHECK(samples[i].request_started_ns <= samples[i].written_ns);
            CHECK(samples[i].written_ns <= samples[i].received_ns);
            CHECK(samples[i].received_ns <= samples[i].classified_ns);
            CHECK(samples[i].source_kind == 1); /* software_fixture */
        }
    }
    CHECK(rc == ENODATA && next == EVENTS);
    CHECK(pb_rt_wait(runtime, 10 * SECOND) == 0);
    status = status_of(runtime);
    CHECK(status.state == PB_RT_TERMINAL && status.outcome == PB_RT_COMPLETE);
    CHECK(status.reason == PB_RT_REASON_EVENT_LIMIT && status.os_error == 0);
    CHECK(status.samples == EVENTS && status.delivered == EVENTS && status.dropped == 0);
    CHECK(status.capture_state == PB_RT_CAPTURE_COMPLETE && status.capture_written == EVENTS + 1);
    CHECK(strcmp(status.session_id, "00000000-0000-4000-8000-000000000001") == 0);
    CHECK(strlen(status.capture_id) == 36);
    CHECK(pb_rt_metrics(runtime, &metrics, sizeof metrics) == 0);
    CHECK(metrics.requests == EVENTS && metrics.responses == EVENTS && metrics.exchange.count == EVENTS);
    CHECK(metrics.acquire_cpu_ns > 0 && metrics.start_ns > 0 && metrics.running_ns > 0 && metrics.stop_ns > 0);
    CHECK(pb_rt_events(runtime, 0, events, sizeof events[0], 3, &count) == 0 && count == 3);
    CHECK(events[0].code == PB_RT_EVENT_CREATED && events[0].sequence == 1);
    last_event = events[2].sequence;
    CHECK(pb_rt_events(runtime, last_event, events, sizeof events[0], PB_RT_EVENT_CAPACITY, &count) == 0);
    CHECK(count > 0 && events[0].sequence == last_event + 1);
    CHECK(events[count - 1].code == PB_RT_EVENT_TERMINAL && events[count - 1].detail == PB_RT_COMPLETE);
    CHECK(pb_rt_destroy(runtime) == 0);

    /* An existing file is never replaced, and a failed start leaves a usable report. */
    CHECK(snprintf(path, sizeof path, "%s/consumer.jsonl", directory) < (int)sizeof path);
    config.capture.path = path;
    runtime = create(&config);
    CHECK(pb_rt_start(runtime) == EIO);
    status = status_of(runtime);
    CHECK(status.outcome == PB_RT_FAILED && status.reason == PB_RT_REASON_CAPTURE_START_FAILED);
    CHECK(status.os_error == EEXIST && status.capture_state == PB_RT_CAPTURE_NONE);
    CHECK(pb_rt_destroy(runtime) == 0);
    {
        struct stat file;
        CHECK(stat(path, &file) == 0 && file.st_size > 0 && (file.st_mode & 0777) == 0600);
    }
}

static void *stop_later(void *argument) {
    CHECK(pb_rt_request_stop((pb_runtime *)argument, 1) == 0);
    return NULL;
}

/* A host thread in an unlimited wait is released by another thread's cancel. */
static void check_threads(void) {
    pb_rt_config config = defaults();
    pb_runtime *runtime;
    pthread_t thread;
    config.synthetic.reply_delay_ns = 100000;
    runtime = create(&config);
    CHECK(pb_rt_start(runtime) == 0);
    CHECK(pthread_create(&thread, NULL, stop_later, runtime) == 0);
    CHECK(pb_rt_wait(runtime, -1) == 0);
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(status_of(runtime).outcome == PB_RT_CANCELLED && status_of(runtime).queued == 0);
    CHECK(pb_rt_destroy(runtime) == 0);
}

/* A capture of the running session, and a read that waits for several samples (A6). */
static void check_live_capture(const char *directory) {
    pb_rt_config config = defaults();
    pb_rt_capture capture = config.capture;
    pb_rt_sample samples[16];
    pb_runtime *runtime;
    pb_status status;
    uint32_t count;
    char path[4096];
    CHECK((pb_rt_capabilities() & PB_RT_CAP_LIVE_CAPTURE) && (pb_rt_capabilities() & PB_RT_CAP_BATCH_READ));
    CHECK(snprintf(path, sizeof path, "%s/live.jsonl", directory) < (int)sizeof path);
    capture.path = path;
    capture.path_length = (uint32_t)strlen(path);
    config.synthetic.reply_delay_ns = 10000;
    runtime = create(&config);
    CHECK(pb_rt_start(runtime) == 0);
    CHECK(pb_rt_capture_start(runtime, &capture, sizeof capture) == 0);
    CHECK(pb_rt_read_batch(runtime, samples, sizeof samples[0], 16, 16, 10 * SECOND, &count) == 0 && count == 16);
    CHECK(pb_rt_capture_stop(runtime, 0) == 0 && pb_rt_capture_wait(runtime, 10 * SECOND) == 0);
    CHECK(pb_rt_capture_status(runtime, &status, sizeof status) == 0);
    CHECK(status.written == status.offered && status.written > 0 && status.primary_error == PB_OK);
    CHECK(status_of(runtime).state == PB_RT_RUNNING);
    CHECK(pb_rt_request_stop(runtime, 1) == 0 && pb_rt_wait(runtime, 10 * SECOND) == 0);
    CHECK(pb_rt_destroy(runtime) == 0);
}

#define SIZE(type) printf("%s %zu\n", #type, sizeof(type))
#define AT(type, member) printf("%s.%s %zu\n", #type, #member, offsetof(type, member))

static void print_layout(void) {
    SIZE(pb_rt_workload); AT(pb_rt_workload, interval_ns); AT(pb_rt_workload, schedule_ns); AT(pb_rt_workload, schedule_length);
    SIZE(pb_rt_synthetic); AT(pb_rt_synthetic, reply_delay_ns); AT(pb_rt_synthetic, disconnect_after); AT(pb_rt_synthetic, fail_handshake);
    SIZE(pb_rt_serial); AT(pb_rt_serial, device_seed);
    SIZE(pb_rt_capture); AT(pb_rt_capture, path_length); AT(pb_rt_capture, max_pending_records); AT(pb_rt_capture, wake_budget_ns); AT(pb_rt_capture, reserved);
    SIZE(pb_rt_config); AT(pb_rt_config, required_capabilities); AT(pb_rt_config, threshold); AT(pb_rt_config, generation);
    AT(pb_rt_config, session_id); AT(pb_rt_config, workload); AT(pb_rt_config, synthetic); AT(pb_rt_config, serial); AT(pb_rt_config, capture);
    SIZE(pb_rt_stage); AT(pb_rt_stage, min_ns);
    SIZE(pb_rt_observation); AT(pb_rt_observation, snapshot_ns); AT(pb_rt_observation, frames);
    AT(pb_rt_observation, oldest_queued_ns); AT(pb_rt_observation, validate); AT(pb_rt_observation, accept);
    AT(pb_rt_observation, capture); AT(pb_rt_observation, wake); AT(pb_rt_observation, stages);
    SIZE(pb_rt_sample); AT(pb_rt_sample, classified_ns); AT(pb_rt_sample, z); AT(pb_rt_sample, movement_ppm); AT(pb_rt_sample, flags);
    SIZE(pb_rt_status_data); AT(pb_rt_status_data, capture_os_error); AT(pb_rt_status_data, samples); AT(pb_rt_status_data, capture_pending);
    AT(pb_rt_status_data, session_id); AT(pb_rt_status_data, capture_id);
    SIZE(pb_rt_histogram); AT(pb_rt_histogram, buckets);
    SIZE(pb_rt_metrics_data); AT(pb_rt_metrics_data, acquire_cpu_ns); AT(pb_rt_metrics_data, exchange); AT(pb_rt_metrics_data, lateness);
    SIZE(pb_rt_event); AT(pb_rt_event, detail); AT(pb_rt_event, os_error);
}

int main(int argc, char **argv) {
    if (argc != 2) {
        fprintf(stderr, "usage: runtime_consumer DIRECTORY | --layout\n");
        return 2;
    }
    if (strcmp(argv[1], "--layout") == 0) {
        print_layout();
        return 0;
    }
    check_versions_and_arguments();
    check_illegal_calls();
    check_session(argv[1]);
    check_threads();
    check_live_capture(argv[1]);
    puts("runtime consumer: all checks passed");
    return 0;
}
