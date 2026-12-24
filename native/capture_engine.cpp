// Complete capture engine: admission, bounded queue, encoding, hash chain,
// writer thread, flush policy, accounting, cancellation and shutdown.
#include "pb_capture.h"

#include <time.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <limits>
#include <memory>
#include <mutex>
#include <new>
#include <string>
#include <string_view>
#include <system_error>
#include <thread>
#include <utility>
#include <vector>

#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <sys/mman.h>
#include <unistd.h>

#include "json.h"
#include "sha256.h"

namespace {

using Clock = std::chrono::steady_clock;
using std::chrono::nanoseconds;

constexpr std::size_t kUuid = 36;
constexpr std::size_t kMaxString = 4096;
constexpr std::uint64_t kControlReserve = 32768;
constexpr std::size_t kFooter = 1024;  // Above the longest possible footer body.
constexpr std::size_t kSpill = 8192;  // Python's usual buffered-file size.
constexpr std::string_view kOpen = "{\"data\":";
constexpr std::string_view kDigest = ",\"sha256\":\"";
constexpr std::string_view kClose = "\"}\n";
constexpr std::size_t kEnvelope = kOpen.size() + kDigest.size() + 64 + kClose.size();
constexpr std::chrono::milliseconds kPlacementDwell{10};  // Least time between two moves of the writer.

std::uint64_t elapsed_ns(Clock::time_point from, Clock::time_point to) noexcept {
    const auto value = std::chrono::duration_cast<nanoseconds>(to - from).count();
    return value > 0 ? static_cast<std::uint64_t>(value) : 0;
}

// The sole owner of the output descriptor.
class Output {
public:
    explicit Output(int fd) noexcept : fd_(fd) {}
    Output(const Output&) = delete;
    Output& operator=(const Output&) = delete;
    ~Output() { (void)close(); }

    void release() noexcept { fd_ = -1; }
    void reserve(std::size_t size) { buffer_.reserve(size); }

    [[nodiscard]] bool append(std::string_view data) {
        buffer_.append(data);
        return buffer_.size() < kSpill || spill();
    }

    [[nodiscard]] bool spill() noexcept {
        std::size_t done = 0;
        bool ok = true;
        while (ok && done < buffer_.size()) {
            const auto count = ::write(fd_, buffer_.data() + done, buffer_.size() - done);
            if (count > 0) {
                done += static_cast<std::size_t>(count);
                ++writes;
            } else {
                // A write of nothing makes no progress, so it counts as a failure.
                ok = count < 0 && errno == EINTR;
                if (!ok) note(count < 0 ? errno : EIO);
            }
        }
        // Keep only the unwritten tail, so nothing is ever sent twice.
        bytes += done;
        buffer_.erase(0, done);
        return ok;
    }

    [[nodiscard]] bool sync() noexcept {
        int result;
        do result = ::fsync(fd_);
        while (result != 0 && errno == EINTR);
        if (result != 0) note(errno);
        return result == 0;
    }

    // Linux releases a descriptor even when close fails, so never retry it.
    [[nodiscard]] bool close() noexcept {
        if (fd_ < 0) return true;
        if (::close(std::exchange(fd_, -1)) == 0) return true;
        note(errno);
        return false;
    }

    std::uint64_t writes = 0, bytes = 0;
    int error = 0;  // errno of the first failed call.

private:
    void note(int code) noexcept {
        if (error == 0) error = code;
    }

    int fd_;
    std::string buffer_;
};

// Memory for the queue buffers, mapped and unmapped directly (V8.5 A4-F6).
//
// The engine lives in a host process and uses that process's malloc. glibc raises its mmap
// threshold for the whole process when a large mapped block is freed, up to 32 MiB. One freed
// engine then made every later large block come from the host's main heap, where a small block
// above it keeps its touched pages resident. A mapping of its own returns every page at destroy
// and leaves the host's allocator as it was. AddressSanitizer builds keep the checked allocator,
// which has no such threshold and sees reads past the end.
template <typename T>
struct Mapped {
    using value_type = T;
    Mapped() noexcept = default;
    template <typename U>
    Mapped(const Mapped<U>&) noexcept {}
    [[nodiscard]] T* allocate(std::size_t n) {
#if defined(__SANITIZE_ADDRESS__)
        return std::allocator<T>().allocate(n);
#else
        if (n > std::numeric_limits<std::size_t>::max() / sizeof(T)) throw std::bad_alloc();
        void* const memory = ::mmap(nullptr, n * sizeof(T), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (memory == MAP_FAILED) throw std::bad_alloc();
        return static_cast<T*>(memory);
#endif
    }
    void deallocate(T* memory, std::size_t n) noexcept {
#if defined(__SANITIZE_ADDRESS__)
        std::allocator<T>().deallocate(memory, n);
#else
        (void)::munmap(memory, n * sizeof(T));
#endif
    }
    friend bool operator==(const Mapped&, const Mapped&) noexcept { return true; }
};
using QueueBytes = std::basic_string<char, std::char_traits<char>, Mapped<char>>;

// Encoded bodies back to back, with their lengths in admission order.
struct Batch {
    QueueBytes bytes;
    std::vector<std::uint32_t, Mapped<std::uint32_t>> sizes;
    std::vector<std::uint64_t, Mapped<std::uint64_t>> admitted;  // Logical admission time of each record.
    void clear() noexcept {
        bytes.clear();
        sizes.clear();
        admitted.clear();
    }
};

// Appends one record body to a queue buffer without growing it. Bytes that would pass the
// capacity reserved at start are counted, not stored. Start reserves room for every queued
// body plus one more of max_record_bytes, so a record that does not fit is longer than
// max_record_bytes and admission rejects it (RECORD_LIMIT) by its counted length.
class Bounded {
public:
    explicit Bounded(QueueBytes& bytes) noexcept : bytes_(bytes), base_(bytes.size()) {}
    void push_back(char c) noexcept { append(&c, 1); }
    void append(const char* text, std::size_t n) noexcept {
        if (!over_ && n <= bytes_.capacity() - bytes_.size()) bytes_.append(text, n);
        else over_ = true;
        length_ += n;
    }
    Bounded& operator+=(std::string_view text) noexcept {
        append(text.data(), text.size());
        return *this;
    }
    std::size_t base() const noexcept { return base_; }
    std::size_t length() const noexcept { return length_; }  // Of the body, stored or not.
    bool over() const noexcept { return over_; }
    void discard() noexcept { bytes_.resize(base_); }  // Shrinks only: never allocates.

private:
    QueueBytes& bytes_;
    std::size_t base_, length_ = 0;
    bool over_ = false;
};

void observe(pb_stage_histogram& h, std::uint64_t ns) noexcept {
    ++h.count;
    h.sum_ns += ns;
    h.max_ns = std::max(h.max_ns, ns);
    ++h.buckets[std::bit_width(ns)];
}

std::uint64_t clock_resolution() noexcept {
    timespec r{};
    return ::clock_getres(CLOCK_MONOTONIC, &r) == 0 ? static_cast<std::uint64_t>(r.tv_sec) * 1000000000u + static_cast<std::uint64_t>(r.tv_nsec) : 0;
}

// Blocks asynchronous signals while the writer is created, so it inherits the
// mask. The host's own threads keep receiving Ctrl-C and timers. Faults such as
// SIGSEGV stay deliverable, because blocking them would hide a crash.
class WriterSignals {
public:
    WriterSignals() noexcept {
        sigset_t blocked;
        sigfillset(&blocked);
        for (const int fault : {SIGSEGV, SIGBUS, SIGFPE, SIGILL, SIGABRT, SIGTRAP}) sigdelset(&blocked, fault);
        active_ = pthread_sigmask(SIG_SETMASK, &blocked, &previous_) == 0;
    }
    WriterSignals(const WriterSignals&) = delete;
    WriterSignals& operator=(const WriterSignals&) = delete;
    ~WriterSignals() {
        if (active_) pthread_sigmask(SIG_SETMASK, &previous_, nullptr);
    }

private:
    sigset_t previous_;
    bool active_ = false;
};

// Adaptive batch size from admission times (V8.5 A4 corrective, A4-F1); see
// pb_wake_config. pi/capture.py _AdaptiveTarget mirrors this arithmetic exactly.
//
// The EWMA of admission gaps has weight 1/64. A gap of at least the budget and
// at least 16 times the EWMA is idleness, not rate: the first such gap drops the
// target to 1 at once without entering the EWMA and remembers the target; a
// second one in a row is a low rate, enters the EWMA and forgets it. Every other
// change waits 32 admissions. Then a remembered target is restored if the rate
// still supports it; otherwise q = budget / 2 / EWMA (in quarters, q4) moves the
// target up when q >= 1.5 target + 0.5 and down when q <= target / 1.5 - 0.5,
// at most doubling or halving it. State is fixed size and nothing allocates.
struct AdaptiveTarget {
    static constexpr std::uint64_t kSecond = 1'000'000'000, kDwell = 32;
    std::uint64_t budget = 1, max_batch = 1, ewma = 1, last = 0, since = 0, resume = 1;
    bool idle = false;

    void reset(std::uint64_t budget_ns, std::uint64_t max) noexcept {
        budget = budget_ns;
        max_batch = max;
        ewma = budget_ns;
        since = 0;
        resume = 1;
        idle = false;
    }

    // Returns the new target for an admission at logical (ns); counts nothing.
    [[nodiscard]] std::uint64_t observe(std::uint64_t logical, std::uint64_t target) noexcept {
        const std::uint64_t gap = std::min(logical - std::min(logical, last), kSecond);
        last = logical;
        ++since;
        if (gap >= budget && gap >= 16 * ewma) {
            if (!idle) {
                idle = true;
                resume = target;
                return change(target, 1);
            }
            resume = 1;
        } else {
            idle = false;
        }
        const auto current = static_cast<std::int64_t>(ewma);
        ewma = static_cast<std::uint64_t>(current + (static_cast<std::int64_t>(gap) - current) / 64);
        if (since < kDwell) return target;
        const std::uint64_t q4 = budget * 2 / std::max<std::uint64_t>(ewma, 1);
        if (resume > 1) {
            const std::uint64_t remembered = std::exchange(resume, 1);
            if (target == 1 && 3 * q4 + 6 > 8 * remembered) return change(target, remembered);
        }
        if (q4 >= 6 * target + 2 && target < max_batch)
            return change(target, std::min({q4 / 4, 2 * target, max_batch}));
        if (target > 1 && 3 * q4 + 6 <= 8 * target)
            return change(target, std::max<std::uint64_t>({q4 / 4, (target + 1) / 2, 1}));
        return target;
    }

private:
    std::uint64_t change(std::uint64_t from, std::uint64_t to) noexcept {
        if (to != from) since = 0;
        return to;
    }
};

}  // namespace

struct pb_engine final {
public:
    explicit pb_engine(const pb_config& config)
        : config_(config),
          capture_id_(config.capture_id, kUuid),
          session_id_(config.session_id, kUuid),
          header_(config.header_body, config.header_length),
          output_(config.fd) {
        // The strings above are owned copies; drop the borrowed pointers.
        config_.capture_id = config_.session_id = config_.header_body = nullptr;
        policy_.budget_ns = std::min(policy_.budget_ns, config_.flush_interval_ns);
        previous_.fill('0');
    }

    // A start failure must leave the descriptor with the caller.
    void start() {
        try {
            // Reserve here, not in the constructor: after this point the writer
            // allocates nothing, so running out of memory cannot stop it.
            const std::size_t line = std::max<std::size_t>(config_.max_record_bytes, header_.size() + kEnvelope);
            line_.reserve(line + kEnvelope);
            footer_.reserve(kFooter);
            output_.reserve(kSpill + line + kEnvelope);
            // Queued bodies are at most max_pending_bytes in all, and at most
            // max_pending_records of at most max_record_bytes each. The buffers swap, so both
            // get room for that and one record being encoded: offers never allocate.
            const std::uint64_t queued = std::min<std::uint64_t>(
                config_.max_pending_bytes, config_.max_pending_records * config_.max_record_bytes);
            const auto room = static_cast<std::size_t>(queued + config_.max_record_bytes);
            incoming_.bytes.reserve(room);
            outgoing_.bytes.reserve(room);
            incoming_.sizes.reserve(config_.max_pending_records);
            outgoing_.sizes.reserve(config_.max_pending_records);
            incoming_.admitted.reserve(config_.max_pending_records);
            outgoing_.admitted.reserve(config_.max_pending_records);
            unflushed_.reserve(PB_STAGE_FLUSH_CAPACITY);
            offer_started();
            const WriterSignals blocked;
            writer_ = std::thread([this] { run(); });
            // A2-T12: named here too, so the writer has its name once start returns, even before
            // it first runs. run() names itself as well, for what it does before this call.
            pthread_setname_np(writer_.native_handle(), "pb-capture");
        } catch (...) {
            output_.release();
            throw;
        }
    }

    bool offer(std::uint64_t generation, const pb_sample* sample) noexcept {
        bool result, notify;
        {
            const std::lock_guard lock(mutex_);
            result = offer_locked(generation, sample);
            notify = std::exchange(notify_after_unlock_, false);
        }
        if (notify) wake_.notify_one();  // Only IMMEDIATE_COLOCATED defers it; see admit.
        return result;
    }

    bool offer_locked(std::uint64_t generation, const pb_sample* sample) noexcept {
        if (generation != config_.generation) {
            ++progress_.refused_generation;
            return false;
        }
        if (closed_) {
            ++progress_.refused_closed;
            return false;
        }
        std::uint64_t logical = 0;
        if (!open_offer(logical)) return false;
        if (sample == nullptr || !valid(*sample)) return reject(PB_INVALID_RECORD);
        Bounded out(incoming_.bytes);  // Nothing below allocates or throws.
        if (encode_sample(out, *sample, logical)) return admit(out, logical);
        out.discard();
        return reject(PB_INVALID_RECORD);
    }

    void request_stop(bool cancel) noexcept {
        const std::lock_guard lock(mutex_);
        if (exited_) return;
        closed_ = true;
        // A cancel counts only while it can still discard records, as in the Python
        // engine. Later errors still fail the capture; only the label is protected.
        cancelled_ = cancelled_ || (cancel && !decided_);
        wake_.notify_all();
    }

    bool join(std::int64_t timeout_ns, bool record) {
        {
            std::unique_lock lock(mutex_);
            const auto ended = [this] { return exited_; };
            if (timeout_ns < 0) {
                ended_.wait(lock, ended);
            } else if (!ended_.wait_for(lock, nanoseconds(timeout_ns), ended)) {
                if (record && shutdown_ == PB_OK)
                    shutdown_ = pending_ != 0 ? PB_DRAIN_TIMEOUT : PB_CLEANUP_TIMEOUT;
                return false;
            }
        }
        // The writer needs no lock after setting exited_, so this is brief.
        const std::lock_guard join_lock(join_mutex_);
        if (writer_.joinable()) writer_.join();
        return true;
    }

    void status(pb_status& out) noexcept {
        const std::lock_guard lock(mutex_);
        out = {.offered = offered_, .admitted = admitted_, .rejected = rejected_, .written = written_,
               .failed = failed_, .discarded = discarded_, .pending = pending_, .pending_bytes = pending_bytes_,
               .high_water_records = high_records_, .high_water_bytes = high_bytes_, .writer_waits = waits_,
               .flushes = flushes_, .os_writes = os_writes_, .bytes_written = os_bytes_,
               .max_flush_delay_ns = max_flush_delay_, .closed = closed_, .cancelled = cancelled_,
               .writer_alive = !exited_, .complete = complete_, .synced = synced_, .primary_error = primary_,
               .shutdown_error = shutdown_, .cleanup_error = cleanup_, .os_error = os_error_};
    }

    bool set_wake(const pb_wake_config& wake) noexcept {
        if (wake.policy > PB_WAKE_IMMEDIATE_COLOCATED || wake.max_batch < 1 || wake.max_batch > 65536 ||
            wake.budget_ns < 1 || wake.budget_ns > config_.flush_interval_ns)
            return false;
        const std::lock_guard lock(mutex_);
        policy_ = wake;
        // Adaptive starts as immediate and grows only from measured gaps.
        target_ = wake.policy == PB_WAKE_BATCH ? wake.max_batch : 1;
        adaptive_.reset(wake.budget_ns, wake.max_batch);
        linger_until_ = {};
        // A new policy applies to records admitted after it: those already
        // queued (the lifecycle record, at least) were admitted under the old one and
        // are taken at once, never held for the new budget.
        take_queued_ = !incoming_.sizes.empty();
        wake_.notify_all();  // A waiting writer re-reads its deadline.
        return true;
    }

    void set_timing(bool enabled) noexcept {
        const std::lock_guard lock(mutex_);
        timing_ = enabled;
        if (!enabled) {
            stages_ = {};
            progress_.queue_wait_min_ns = progress_.write_min_ns = progress_.flush_min_ns = 0;
        }
    }

    void progress(pb_progress& out) noexcept {
        const std::lock_guard lock(mutex_);
        const std::uint64_t now = elapsed_ns(origin_, Clock::now());
        out = progress_;
        out.version = PB_PROGRESS_VERSION;
        out.snapshot_ns = now;
        out.origin_ns = static_cast<std::uint64_t>(
            std::chrono::duration_cast<nanoseconds>(origin_.time_since_epoch()).count());
        out.offered = offered_;
        out.admitted = admitted_;
        out.rejected = rejected_;
        out.written = written_;
        out.failed = failed_;
        out.discarded = discarded_;
        out.pending = pending_;
        out.pending_bytes = pending_bytes_;
        out.high_water_records = high_records_;
        out.high_water_bytes = high_bytes_;
        if (timing_) out.flags |= PB_PROGRESS_TIMING;
        if (synced_) out.flags |= PB_PROGRESS_DURABLE;
        if (!exited_) out.flags |= PB_PROGRESS_WRITER_ALIVE;
        if (pressured_) {
            out.flags |= PB_PROGRESS_PRESSURE;
            out.pressure_ns += now - std::min(now, pressured_since_);
        }
        if (pending_ != 0) {
            // The writer's batch is older than anything still in the queue.
            const std::uint64_t oldest = held_ != 0 ? held_oldest_ : first_queued_;
            out.flags |= PB_PROGRESS_OLDEST;
            out.oldest_pending_ns = now - std::min(now, oldest);
        }
    }

    void stage_stats(pb_stage_stats& out) noexcept {
        const std::lock_guard lock(mutex_);
        out = stages_;
        out.enabled = timing_;
        out.clock_resolution_ns = resolution_;
    }

    void wake_stats(pb_wake_stats& out) noexcept {
        const std::lock_guard lock(mutex_);
        out = wake_stats_;
        out.target_batch = target_;
        out.ewma_gap_ns = adaptive_.ewma;
    }

private:
    // --- admission; every function below runs with mutex_ held ---

    [[nodiscard]] bool pressure() const noexcept {
        return pending_ * 2 >= config_.max_pending_records || pending_bytes_ * 2 >= config_.max_pending_bytes;
    }

    // One stage of one record. A stage that would end before it began is a clock error:
    // it is counted and never becomes a duration.
    void observe_stage(pb_stage_histogram& h, std::uint64_t& least, std::uint64_t from, std::uint64_t to) noexcept {
        if (to < from) {
            ++progress_.clock_anomalies;
            return;
        }
        const std::uint64_t ns = to - from;
        if (h.count == 0 || ns < least) least = ns;
        observe(h, ns);
    }

    // A record left the queue's budget. Pressure begins at half a limit and ends at a quarter
    // of both, so a queue that hovers at half does not count an episode per record, and the
    // clock is read only when an episode ends.
    void released() noexcept {
        if (!pressured_ || pending_ * 4 > config_.max_pending_records ||
            pending_bytes_ * 4 > config_.max_pending_bytes)
            return;
        pressured_ = false;
        const std::uint64_t now = elapsed_ns(origin_, Clock::now());
        progress_.pressure_ns += now - std::min(now, pressured_since_);
    }

    // Adaptive batch size from admission times; see AdaptiveTarget.
    void observe_gap(std::uint64_t logical) noexcept {
        const std::uint64_t next = adaptive_.observe(logical, target_);
        if (next != target_) {
            target_ = next;
            ++wake_stats_.target_changes;
        }
    }

    // IMMEDIATE and its co-located form take every record at once.
    [[nodiscard]] bool immediate() const noexcept {
        return policy_.policy == PB_WAKE_IMMEDIATE || policy_.policy == PB_WAKE_IMMEDIATE_COLOCATED;
    }

    // Whether a waiting writer must run now for this admission.
    [[nodiscard]] bool must_wake() const noexcept {
        return immediate() || !armed_ || incoming_.sizes.size() >= target_ || pressure();
    }

    bool open_offer(std::uint64_t& logical) noexcept {
        if (offered_ == std::numeric_limits<std::uint64_t>::max()) {
            fail(PB_COUNTER_LIMIT);
            return false;
        }
        ++offered_;
        logical = std::max(last_logical_, elapsed_ns(origin_, Clock::now()));
        return logical <= config_.max_duration_ns || reject(PB_DURATION_LIMIT);
    }

    bool reject(std::uint32_t code) noexcept {
        ++rejected_;
        fail(code);
        return false;
    }

    void fail(std::uint32_t code) noexcept {
        if (primary_ == PB_OK) primary_ = code;
        closed_ = true;
        wake_.notify_all();
    }

    static bool valid(const pb_sample& s) noexcept {
        return s.source_kind <= PB_SOURCE_CUSTOM && s.boot_id_length <= kMaxString &&
               s.symbol_length <= kMaxString && s.source_length <= kMaxString &&
               (s.boot_id != nullptr || s.boot_id_length == 0) &&
               (s.symbol != nullptr || s.symbol_length == 0) &&
               (s.source != nullptr || s.source_length == 0) &&
               s.request_started_ns <= s.received_ns && s.received_ns <= s.classified_ns;
    }

    void encode_prefix(Bounded& out, std::string_view kind, std::uint64_t logical) noexcept {
        out += "{\"capture_id\":\"";
        out += capture_id_;
        out += "\",\"generation\":";
        pb::append_integer(out, config_.generation);
        out += ",\"kind\":\"";
        out += kind;
        out += "\",\"logical_ns\":";
        pb::append_integer(out, logical);
        out += ",\"payload\":{";
    }

    void encode_suffix(Bounded& out) noexcept {
        out += "},\"seq\":";
        pb::append_integer(out, admitted_ + 1);
        out += ",\"session_id\":\"";
        out += session_id_;
        out += "\"}";
    }

    bool encode_sample(Bounded& out, const pb_sample& s, std::uint64_t logical) noexcept {
        static constexpr std::string_view kinds[] = {"physical_usb", "software_fixture", "custom"};
        const auto number = [&out](std::string_view key, auto value) {
            out += key;
            pb::append_integer(out, value);
        };
        encode_prefix(out, "sample", logical);
        out += "\"boot_id\":";
        if (!pb::append_string(out, {s.boot_id, s.boot_id_length})) return false;
        number(",\"classified_ns\":", s.classified_ns);
        number(",\"index\":", s.index);
        number(",\"latency_ns\":", s.latency_ns);
        number(",\"movement_micro_pct\":", s.movement_micro_pct);
        number(",\"nonce\":", s.nonce);
        number(",\"received_ns\":", s.received_ns);
        number(",\"request_id\":", s.request_id);
        number(",\"request_started_ns\":", s.request_started_ns);
        number(",\"sequence\":", s.sequence);
        out += ",\"source\":";
        if (!pb::append_string(out, {s.source, s.source_length})) return false;
        out += ",\"source_kind\":\"";
        out += kinds[s.source_kind];
        out += "\",\"symbol\":";
        if (!pb::append_string(out, {s.symbol, s.symbol_length})) return false;
        encode_suffix(out);
        return true;
    }

    bool admit(Bounded& out, std::uint64_t logical) noexcept {
        const std::size_t body = out.length();
        const std::uint64_t size = body + kEnvelope;
        std::uint32_t code = PB_OK;
        // over() implies the first test by the reservation in start; it is checked too, so a
        // wrong reservation rejects the record instead of queueing a truncated body.
        if (size > config_.max_record_bytes || out.over()) code = PB_RECORD_LIMIT;
        else if (pending_ >= config_.max_pending_records) code = PB_QUEUE_LIMIT;
        else if (pending_bytes_ + size > config_.max_pending_bytes) code = PB_BYTE_LIMIT;
        else if (reserved_ + size + kControlReserve > config_.max_file_bytes) code = PB_FILE_LIMIT;
        if (code != PB_OK) {
            out.discard();
            return reject(code);
        }
        // Both reserved to max_pending_records at start, so neither allocates.
        incoming_.sizes.push_back(static_cast<std::uint32_t>(body));
        incoming_.admitted.push_back(logical);
        ++admitted_;
        ++pending_;
        pending_bytes_ += size;
        reserved_ += size;
        high_records_ = std::max(high_records_, pending_);
        high_bytes_ = std::max(high_bytes_, pending_bytes_);
        if (!pressured_ && pressure()) {
            pressured_ = true;
            pressured_since_ = logical;
            ++progress_.pressure_episodes;
        }
        if (policy_.policy == PB_WAKE_ADAPTIVE) observe_gap(logical);
        last_logical_ = logical;
        if (incoming_.sizes.size() == 1) first_queued_ = logical;
        const bool colocated = policy_.policy == PB_WAKE_IMMEDIATE_COLOCATED;
        if (colocated) producer_cpu_ = sched_getcpu();
        if (waiting_ && must_wake()) {
            // One notify per wait: the writer re-reads the queue when it runs.
            waiting_ = false;
            ++wake_stats_.notifies;
            // A co-located writer runs on this CPU: woken under the lock, it would only
            // block on it, so offer notifies it once the lock is released.
            if (colocated) notify_after_unlock_ = true;
            else wake_.notify_one();
        }
        return true;
    }

    void offer_started() {
        const std::lock_guard lock(mutex_);
        std::uint64_t logical = 0;
        if (!open_offer(logical)) return;
        Bounded out(incoming_.bytes);
        encode_prefix(out, "lifecycle", logical);
        out += "\"state\":\"active\"";
        encode_suffix(out);
        admit(out, logical);
        // Never left deferred: no later offer is certain to consume it.
        if (std::exchange(notify_after_unlock_, false)) wake_.notify_one();
    }

    // --- writer thread ---

    // Appends stay within the capacity reserved by start, so nothing throws here.
    [[nodiscard]] bool write_line(std::string_view body) {
        if (body.size() + kEnvelope > config_.max_record_bytes) return false;
        pb::Sha256 hash;
        hash.update(previous_.data(), previous_.size());
        hash.update("\n", 1);
        hash.update(body.data(), body.size());
        previous_ = hash.finish_hex();
        line_.clear();
        line_.append(kOpen).append(body).append(kDigest);
        line_.append(previous_.data(), previous_.size()).append(kClose);
        return output_.append(line_);
    }

    [[nodiscard]] bool flush() noexcept {
        const bool waiting = std::exchange(since_flush_, 0) != 0;
        if (!output_.spill()) return false;
        last_flush_ = Clock::now();
        const std::uint64_t delay = waiting ? elapsed_ns(oldest_, last_flush_) : 0;
        const std::uint64_t flushed = elapsed_ns(origin_, last_flush_);
        const std::lock_guard lock(mutex_);
        ++flushes_;
        progress_.flushed = written_;  // Every line appended so far has left the buffer.
        max_flush_delay_ = std::max(max_flush_delay_, delay);
        if (timing_)
            for (const auto admitted : unflushed_) observe_stage(stages_.flush, progress_.flush_min_ns, admitted, flushed);
        unflushed_.clear();
        return true;
    }

    // The interval runs from the previous flush, as in the Python engine, so a
    // record after a pause reaches the file at once.
    [[nodiscard]] Clock::time_point flush_deadline() const noexcept {
        return last_flush_ + nanoseconds(config_.flush_interval_ns);
    }

    [[nodiscard]] bool flush_due() const noexcept {
        return since_flush_ != 0 && (since_flush_ >= config_.flush_records ||
                                     Clock::now() >= flush_deadline());
    }

    // Drops the unwritten remainder of the batch and everything still queued.
    void discard_locked(std::size_t from) noexcept {
        const auto drop = [this](std::uint32_t body) {
            --pending_;
            pending_bytes_ -= body + kEnvelope;
            ++discarded_;
        };
        for (; from < outgoing_.sizes.size(); ++from) drop(outgoing_.sizes[from]);
        for (const auto body : incoming_.sizes) drop(body);
        outgoing_.clear();
        incoming_.clear();
        held_ = 0;
        released();
    }

    // One wait of the writer. armed says whether the writer will wake by itself
    // in time for every record already queued; until it is, admission notifies.
    void wait_locked(std::unique_lock<std::mutex>& lock, Clock::time_point until, bool armed, bool held) {
        if (writer_cpu_ >= 0 || policy_.policy == PB_WAKE_IMMEDIATE_COLOCATED) place_writer();
        waiting_ = true;
        armed_ = armed;
        ++waits_;
        if (held) ++wake_stats_.held_waits;
        const bool timed = wake_.wait_until(lock, until) == std::cv_status::timeout;
        ++(timed ? wake_stats_.wakes_timed : wake_stats_.wakes_notified);
        waiting_ = armed_ = false;
    }

    // IMMEDIATE_COLOCATED: the writer waits on the CPU of the last admission, within its own
    // CPU set and at most once per kPlacementDwell, so a notify wakes a thread on the
    // producer's CPU. Under any other policy it gets its own CPU set back. A failed call
    // leaves the writer where it is; it never runs outside its own set.
    void place_writer() noexcept {
        if (!placeable_) return;
        if (policy_.policy != PB_WAKE_IMMEDIATE_COLOCATED) {
            placeable_ = pthread_setaffinity_np(pthread_self(), sizeof own_cpus_, &own_cpus_) == 0;
            writer_cpu_ = -1;
            return;
        }
        const int cpu = producer_cpu_;
        if (cpu < 0 || cpu >= CPU_SETSIZE || cpu == writer_cpu_ || !CPU_ISSET(static_cast<std::size_t>(cpu), &own_cpus_))
            return;
        const auto now = Clock::now();
        if (writer_cpu_ >= 0 && now < placed_ + kPlacementDwell) return;
        cpu_set_t one;
        CPU_ZERO(&one);
        CPU_SET(static_cast<std::size_t>(cpu), &one);
        if (pthread_setaffinity_np(pthread_self(), sizeof one, &one) != 0) return;
        writer_cpu_ = cpu;
        placed_ = now;
        ++placements_;
    }

    // Waits for work. Returns false once admission is closed and nothing is left.
    bool take_batch() {
        const auto limit = origin_ + nanoseconds(config_.max_duration_ns);
        std::unique_lock lock(mutex_);
        for (;;) {
            if (cancelled_ || primary_ != PB_OK) discard_locked(0);
            const auto now = Clock::now();
            if (const std::size_t queued = incoming_.sizes.size(); queued != 0) {
                const auto first = origin_ + nanoseconds(first_queued_);
                const auto due = first + nanoseconds(policy_.budget_ns);
                if (closed_ || take_queued_ || immediate() || queued >= target_ ||
                    pressure() || now >= due || now >= limit) {
                    take_queued_ = false;
                    batch_first_ = first;
                    taken_ = elapsed_ns(origin_, now);
                    time_batch_ = timing_;  // Without timing the writer reads no clock per record.
                    wake_stats_.max_queue_wait_ns = std::max(wake_stats_.max_queue_wait_ns, elapsed_ns(first, now));
                    ++wake_stats_.batches;
                    wake_stats_.batched_records += queued;
                    wake_stats_.max_batch_taken = std::max<std::uint64_t>(wake_stats_.max_batch_taken, queued);
                    // Two or more records within a budget suggest more are coming:
                    // stay armed for one budget, so the next record needs no notify,
                    // before sleeping without a deadline.
                    linger_until_ = !immediate() && queued >= 2
                                        ? now + nanoseconds(policy_.budget_ns) : Clock::time_point{};
                    std::swap(incoming_, outgoing_);
                    held_ = queued;
                    held_oldest_ = first_queued_;
                    return true;
                }
                if (flush_due()) return true;  // Written records reach the file on time.
                auto until = std::min(due, limit);
                if (since_flush_ != 0) until = std::min(until, flush_deadline());
                wait_locked(lock, until, true, true);
                continue;
            }
            if (closed_) return false;
            if (now >= limit) {
                fail(PB_DURATION_LIMIT);
                continue;
            }
            if (flush_due()) return true;
            auto until = since_flush_ != 0 ? std::min(limit, flush_deadline()) : limit;
            // While lingering, a record admitted now is due after linger_until_.
            const bool linger = linger_until_ > now;
            if (linger) until = std::min(until, linger_until_);
            else linger_until_ = {};
            wait_locked(lock, until, linger, false);
        }
    }

    std::uint32_t drain() {
        last_flush_ = Clock::now();
        while (take_batch()) {
            std::size_t offset = 0;
            for (std::size_t i = 0; i < outgoing_.sizes.size(); ++i) {
                const std::uint32_t body = outgoing_.sizes[i];
                {
                    const std::lock_guard lock(mutex_);
                    if (cancelled_ || primary_ != PB_OK) {
                        discard_locked(i);
                        break;
                    }
                }
                const bool ok = write_line(std::string_view(outgoing_.bytes).substr(offset, body));
                offset += body;
                const std::uint64_t done = time_batch_ ? elapsed_ns(origin_, Clock::now()) : 0;
                {
                    const std::lock_guard lock(mutex_);
                    --pending_;
                    pending_bytes_ -= body + kEnvelope;
                    ++(ok ? written_ : failed_);
                    if (--held_ != 0) held_oldest_ = outgoing_.admitted[i + 1];
                    released();
                    if (ok && time_batch_ && timing_) {
                        const std::uint64_t admitted = outgoing_.admitted[i];
                        observe_stage(stages_.queue_wait, progress_.queue_wait_min_ns, admitted, taken_);
                        observe_stage(stages_.write, progress_.write_min_ns, admitted, done);
                        if (unflushed_.size() < PB_STAGE_FLUSH_CAPACITY) unflushed_.push_back(admitted);
                        else ++stages_.dropped;
                    }
                    if (!ok) {
                        fail(PB_WRITE_FAILED);
                        discard_locked(i + 1);
                        return PB_WRITE_FAILED;
                    }
                }
                // Only for the reported delay: a batch's first record counts from admission.
                if (since_flush_++ == 0) oldest_ = i == 0 ? batch_first_ : Clock::now();
                // Only the record count is checked here. A deadline that passes inside a batch is
                // served after its last record: a flush in between would restart the interval and
                // leave the rest of the batch waiting for another one (V8.5 A4-F8).
                if (since_flush_ >= config_.flush_records && !flush()) {
                    const std::lock_guard lock(mutex_);
                    fail(PB_FLUSH_FAILED);
                    discard_locked(i + 1);
                    return PB_FLUSH_FAILED;
                }
            }
            outgoing_.clear();
            if (flush_due() && !flush()) return PB_FLUSH_FAILED;
        }
        return PB_OK;
    }

    std::string_view footer(bool& complete) {
        const std::lock_guard lock(mutex_);
        decided_ = true;  // From here the footer's content is fixed.
        complete = primary_ == PB_OK && !cancelled_ && rejected_ == 0 && discarded_ == 0 && failed_ == 0;
        auto& out = footer_;
        const auto number = [&out](std::string_view key, std::uint64_t value) {
            out += key;
            pb::append_integer(out, value);
        };
        number("{\"admitted\":", admitted_);
        out += cancelled_ ? ",\"cancelled\":true" : ",\"cancelled\":false";
        out.append(",\"capture_id\":\"").append(capture_id_).append("\"");
        out += complete ? ",\"complete\":true" : ",\"complete\":false";
        number(",\"discarded\":", discarded_);
        number(",\"failed\":", failed_);
        number(",\"generation\":", config_.generation);
        out += ",\"kind\":\"footer\"";
        number(",\"offered\":", offered_);
        number(",\"pending\":", pending_);
        number(",\"rejected\":", rejected_);
        out.append(",\"session_id\":\"").append(session_id_).append("\"");
        number(",\"written\":", written_);
        out += "}";
        return out;
    }

    std::uint32_t produce(bool& complete) {
        if (!write_line(header_)) return PB_WRITE_FAILED;
        if (const auto code = drain(); code != PB_OK) return code;
        bool clean = false;
        if (!write_line(footer(clean))) return PB_WRITE_FAILED;
        if (!flush()) return PB_FLUSH_FAILED;
        if (config_.fsync != 0) {
            const auto started = Clock::now();
            if (!output_.sync()) return PB_SYNC_FAILED;
            const auto synced = Clock::now();
            const std::lock_guard lock(mutex_);
            synced_ = true;
            progress_.durable = progress_.flushed;  // The sync covers the whole file.
            progress_.durable_ns = elapsed_ns(origin_, synced);
            if (timing_) {
                stages_.synced = 1;
                stages_.sync_ns = elapsed_ns(started, synced);
            }
        }
        complete = clean;
        return PB_OK;
    }

    void run() noexcept {
        pthread_setname_np(pthread_self(), "pb-capture");
        placeable_ = pthread_getaffinity_np(pthread_self(), sizeof own_cpus_, &own_cpus_) == 0;
        bool complete = false;
        std::uint32_t code;
        try {
            code = produce(complete);
        } catch (...) {  // Unexpected: nothing above allocates. Still fail visibly.
            code = PB_WRITE_FAILED;
        }
        {
            const std::lock_guard lock(mutex_);
            closed_ = true;
            if (code != PB_OK) {
                fail(code);
                discard_locked(0);
            }
        }
        // Like a Python buffered file, closing makes one last attempt to save
        // the remaining tail, so already accepted bytes are not dropped early.
        const bool saved = output_.spill();
        const bool closed = output_.close();
        const std::lock_guard lock(mutex_);
        if (!saved || !closed) cleanup_ = PB_CLOSE_FAILED;
        if (saved) progress_.flushed = written_;
        os_writes_ = output_.writes;
        os_bytes_ = output_.bytes;
        os_error_ = static_cast<std::uint32_t>(output_.error);
        complete_ = complete && primary_ == PB_OK && cleanup_ == PB_OK && shutdown_ == PB_OK;
        exited_ = true;
        ended_.notify_all();
    }

    pb_config config_;
    const std::string capture_id_, session_id_, header_;
    const Clock::time_point origin_ = Clock::now();

    std::mutex mutex_;
    std::condition_variable wake_, ended_;
    Batch incoming_;
    std::uint64_t offered_ = 0, admitted_ = 0, rejected_ = 0, written_ = 0, failed_ = 0, discarded_ = 0;
    std::uint64_t pending_ = 0, pending_bytes_ = 0, high_records_ = 0, high_bytes_ = 0;
    std::uint64_t last_logical_ = 0, first_queued_ = 0, reserved_ = 0;
    std::uint64_t waits_ = 0, flushes_ = 0, os_writes_ = 0, os_bytes_ = 0, max_flush_delay_ = 0;
    std::uint32_t primary_ = PB_OK, shutdown_ = PB_OK, cleanup_ = PB_OK, os_error_ = 0;
    bool take_queued_ = true;  // Whatever start queues (the lifecycle record) is never held.
    bool closed_ = false, cancelled_ = false, waiting_ = false, exited_ = false, decided_ = false;
    bool armed_ = false;  // The waiting writer has a deadline covering every queued record.
    bool notify_after_unlock_ = false;  // Set by admit, consumed by offer (IMMEDIATE_COLOCATED).
    int producer_cpu_ = -1;  // CPU of the last admission under IMMEDIATE_COLOCATED.
    pb_wake_config policy_{PB_WAKE_BATCH, 16, 2'000'000};  // The default, until set_wake.
    std::uint64_t target_ = policy_.max_batch;
    AdaptiveTarget adaptive_;
    pb_wake_stats wake_stats_{};
    bool timing_ = true;
    pb_stage_stats stages_{};
    pb_progress progress_{};  // Only the fields with no counter of their own above.
    std::uint64_t held_ = 0, held_oldest_ = 0;  // Records the writer took and has not finished.
    bool pressured_ = false;
    std::uint64_t pressured_since_ = 0;
    const std::uint64_t resolution_ = clock_resolution();
    std::vector<std::uint64_t> unflushed_;  // Admission times written since the last flush.
    Clock::time_point linger_until_{};
    bool complete_ = false, synced_ = false;

    // Writer thread only, after start.
    Output output_;
    Batch outgoing_;
    std::string line_, footer_;
    std::array<char, 64> previous_;
    std::uint64_t since_flush_ = 0, taken_ = 0;
    bool time_batch_ = false;
    Clock::time_point oldest_{}, batch_first_{}, last_flush_{};
    cpu_set_t own_cpus_{};  // The writer's CPU set when it started.
    bool placeable_ = false;  // own_cpus_ is known, so the writer can be moved and moved back.
    int writer_cpu_ = -1;  // The one CPU the writer is placed on, or -1 for its own set.
    std::uint64_t placements_ = 0;
    Clock::time_point placed_{};

    std::mutex join_mutex_;
    std::thread writer_;
};

namespace {

// Both identifiers are spliced into JSON, so accept only lowercase UUID text.
bool is_uuid(const char* text) noexcept {
    if (text == nullptr) return false;
    for (std::size_t i = 0; i < kUuid; ++i) {
        const char c = text[i];
        const bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? c != '-' : !((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    }
    return true;
}

bool acceptable(const pb_config* c) noexcept {
    const auto within = [](std::uint64_t value, std::uint64_t low, std::uint64_t high) {
        return value >= low && value <= high;
    };
    constexpr std::uint64_t second = 1'000'000'000;
    return c != nullptr && is_uuid(c->capture_id) && is_uuid(c->session_id) && c->header_body != nullptr &&
           within(c->header_length, 1, kControlReserve / 2) && c->fd >= 0 && c->generation != 0 &&
           within(c->max_pending_records, 1, 65536) && within(c->max_pending_bytes, 1, 1u << 28) &&
           within(c->max_record_bytes, 256, 65536) &&
           within(c->max_file_bytes, kControlReserve + c->max_record_bytes, std::uint64_t{1} << 40) &&
           within(c->flush_records, 1, 65536) && within(c->flush_interval_ns, 1, 60 * second) &&
           within(c->max_duration_ns, 1, 86400 * second);
}

}  // namespace

extern "C" {

uint32_t pb_abi_version(void) noexcept { return PB_ABI_VERSION; }

int pb_abi_matches(size_t config, size_t sample, size_t status) noexcept {
    return config == sizeof(pb_config) && sample == sizeof(pb_sample) && status == sizeof(pb_status);
}

int pb_engine_start(const pb_config* config, pb_engine** out) noexcept {
    if (out == nullptr) return EINVAL;
    *out = nullptr;
    if (!acceptable(config)) return EINVAL;
    const int flags = ::fcntl(config->fd, F_GETFL);
    if (flags < 0) return errno;
    if ((flags & O_ACCMODE) == O_RDONLY) return EBADF;
    std::unique_ptr<pb_engine> engine;
    try {
        engine = std::make_unique<pb_engine>(*config);
        engine->start();
    } catch (const std::bad_alloc&) {
        return ENOMEM;
    } catch (const std::system_error& error) {
        return error.code().value() > 0 ? error.code().value() : EAGAIN;
    } catch (...) {
        return EIO;
    }
    *out = engine.release();
    return 0;
}

int pb_engine_offer(pb_engine* engine, uint64_t generation, const pb_sample* sample) noexcept {
    return engine != nullptr && engine->offer(generation, sample);
}

void pb_engine_request_stop(pb_engine* engine, int cancel) noexcept {
    if (engine != nullptr) engine->request_stop(cancel != 0);
}

int pb_engine_join(pb_engine* engine, int64_t timeout_ns, int record_timeout) noexcept {
    if (engine == nullptr) return 1;
    constexpr std::int64_t longest = std::numeric_limits<std::int64_t>::max() / 4;
    try {
        return engine->join(std::min<std::int64_t>(timeout_ns, longest), record_timeout != 0);
    } catch (...) {  // A failed thread join leaves the writer owned, as a timeout does.
        return 0;
    }
}

void pb_engine_status(pb_engine* engine, pb_status* out) noexcept {
    if (engine != nullptr && out != nullptr) engine->status(*out);
}

int pb_engine_set_wake(pb_engine* engine, const pb_wake_config* config, size_t size) noexcept {
    if (engine == nullptr || config == nullptr || size != sizeof(pb_wake_config)) return EINVAL;
    return engine->set_wake(*config) ? 0 : EINVAL;
}

int pb_engine_wake_stats(pb_engine* engine, pb_wake_stats* out, size_t size) noexcept {
    if (engine == nullptr || out == nullptr || size != sizeof(pb_wake_stats)) return EINVAL;
    engine->wake_stats(*out);
    return 0;
}

int pb_engine_set_timing(pb_engine* engine, int enabled) noexcept {
    if (engine == nullptr) return EINVAL;
    engine->set_timing(enabled != 0);
    return 0;
}

int pb_engine_stage_stats(pb_engine* engine, pb_stage_stats* out, size_t size) noexcept {
    if (engine == nullptr || out == nullptr || size != sizeof(pb_stage_stats)) return EINVAL;
    engine->stage_stats(*out);
    return 0;
}

int pb_engine_progress(pb_engine* engine, pb_progress* out, size_t size) noexcept {
    if (engine == nullptr || out == nullptr || size != sizeof(pb_progress)) return EINVAL;
    engine->progress(*out);
    return 0;
}

int pb_engine_destroy(pb_engine* engine) noexcept {
    if (engine == nullptr) return 0;
    // Joining an ended writer is brief; a running one keeps its engine.
    if (pb_engine_join(engine, 0, 0) == 0) return EBUSY;
    delete engine;
    return 0;
}

}  // extern "C"
