// Complete capture engine: admission, bounded queue, encoding, hash chain,
// writer thread, flush policy, accounting, cancellation and shutdown.
#include "../include/pb_capture.h"

#include <algorithm>
#include <array>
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
#include <unistd.h>

#include "json.hpp"
#include "sha256.hpp"

namespace {

using Clock = std::chrono::steady_clock;
using std::chrono::nanoseconds;

constexpr std::size_t kUuid = 36;
constexpr std::size_t kMaxString = 4096;
constexpr std::uint64_t kControlReserve = 32768;
constexpr std::size_t kSpill = 8192;  // Python's usual buffered-file size.
constexpr std::string_view kOpen = "{\"data\":";
constexpr std::string_view kDigest = ",\"sha256\":\"";
constexpr std::string_view kClose = "\"}\n";
constexpr std::size_t kEnvelope = kOpen.size() + kDigest.size() + 64 + kClose.size();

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
                ok = count < 0 && errno == EINTR;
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
        return result == 0;
    }

    // Linux releases a descriptor even when close fails, so never retry it.
    [[nodiscard]] bool close() noexcept {
        if (fd_ < 0) return true;
        return ::close(std::exchange(fd_, -1)) == 0;
    }

    std::uint64_t writes = 0, bytes = 0;

private:
    int fd_;
    std::string buffer_;
};

// Encoded bodies back to back, with their lengths in admission order.
struct Batch {
    std::string bytes;
    std::vector<std::uint32_t> sizes;
    void clear() noexcept {
        bytes.clear();
        sizes.clear();
    }
};

}  // namespace

struct pb_engine {
public:
    explicit pb_engine(const pb_config& config)
        : config_(config),
          capture_id_(config.capture_id, kUuid),
          session_id_(config.session_id, kUuid),
          header_(config.header_body, config.header_length),
          output_(config.fd) {
        // The strings above are owned copies; drop the borrowed pointers.
        config_.capture_id = config_.session_id = config_.header_body = nullptr;
        previous_.fill('0');
    }

    // A start failure must leave the descriptor with the caller.
    void start() {
        try {
            offer_started();
            writer_ = std::thread([this] { run(); });
        } catch (...) {
            output_.release();
            throw;
        }
    }

    bool offer(std::uint64_t generation, const pb_sample* sample) noexcept {
        const std::lock_guard lock(mutex_);
        if (generation != config_.generation || closed_) return false;
        std::uint64_t logical = 0;
        if (!open_offer(logical)) return false;
        if (sample == nullptr || !valid(*sample)) return reject(PB_INVALID_RECORD);
        const std::size_t before = incoming_.bytes.size();
        try {
            if (encode_sample(*sample, logical)) return admit(before, logical);
        } catch (...) {  // Only allocation can throw here.
            incoming_.bytes.resize(before);
            return reject(PB_BYTE_LIMIT);
        }
        incoming_.bytes.resize(before);
        return reject(PB_INVALID_RECORD);
    }

    void request_stop(bool cancel) noexcept {
        const std::lock_guard lock(mutex_);
        if (exited_) return;
        closed_ = true;
        cancelled_ = cancelled_ || cancel;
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

    bool joined() noexcept {
        const std::lock_guard join_lock(join_mutex_);
        return !writer_.joinable();
    }

    void status(pb_status& out) noexcept {
        const std::lock_guard lock(mutex_);
        out = {offered_,      admitted_,    rejected_,   written_,   failed_,          discarded_,
               pending_,      pending_bytes_, high_records_, high_bytes_, waits_,       flushes_,
               os_writes_,    os_bytes_,    max_flush_delay_, closed_, cancelled_,     !exited_,
               complete_,     synced_,      primary_,    shutdown_,  cleanup_};
    }

private:
    // --- admission; every function below runs with mutex_ held ---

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

    void encode_prefix(std::string_view kind, std::uint64_t logical) {
        auto& out = incoming_.bytes;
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

    void encode_suffix() {
        auto& out = incoming_.bytes;
        out += "},\"seq\":";
        pb::append_integer(out, admitted_ + 1);
        out += ",\"session_id\":\"";
        out += session_id_;
        out += "\"}";
    }

    bool encode_sample(const pb_sample& s, std::uint64_t logical) {
        static constexpr std::string_view kinds[] = {"physical_usb", "software_fixture", "custom"};
        auto& out = incoming_.bytes;
        const auto number = [&out](std::string_view key, auto value) {
            out += key;
            pb::append_integer(out, value);
        };
        encode_prefix("sample", logical);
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
        encode_suffix();
        return true;
    }

    bool admit(std::size_t before, std::uint64_t logical) {
        const std::size_t body = incoming_.bytes.size() - before;
        const std::uint64_t size = body + kEnvelope;
        std::uint32_t code = PB_OK;
        if (size > config_.max_record_bytes) code = PB_RECORD_LIMIT;
        else if (pending_ >= config_.max_pending_records) code = PB_QUEUE_LIMIT;
        else if (pending_bytes_ + size > config_.max_pending_bytes) code = PB_BYTE_LIMIT;
        else if (reserved_ + size + kControlReserve > config_.max_file_bytes) code = PB_FILE_LIMIT;
        if (code != PB_OK) {
            incoming_.bytes.resize(before);
            return reject(code);
        }
        incoming_.sizes.push_back(static_cast<std::uint32_t>(body));  // May throw; counts follow.
        ++admitted_;
        ++pending_;
        pending_bytes_ += size;
        reserved_ += size;
        high_records_ = std::max(high_records_, pending_);
        high_bytes_ = std::max(high_bytes_, pending_bytes_);
        last_logical_ = logical;
        if (incoming_.sizes.size() == 1) first_queued_ = logical;
        if (waiting_ && batch_ready()) wake_.notify_one();
        return true;
    }

    // Half-full limits also count, so a small queue cannot fill while waiting.
    [[nodiscard]] bool batch_ready() const noexcept {
        const std::uint64_t queued = incoming_.sizes.size();
        return queued >= config_.wake_records || queued * 2 >= config_.max_pending_records ||
               pending_bytes_ * 2 >= config_.max_pending_bytes;
    }

    void offer_started() {
        const std::lock_guard lock(mutex_);
        std::uint64_t logical = 0;
        if (!open_offer(logical)) return;
        encode_prefix("lifecycle", logical);
        incoming_.bytes += "\"state\":\"active\"";
        encode_suffix();
        admit(0, logical);
    }

    // --- writer thread ---

    [[nodiscard]] bool write_line(std::string_view body) {
        pb::Sha256 hash;
        hash.update(previous_.data(), previous_.size());
        hash.update("\n", 1);
        hash.update(body.data(), body.size());
        previous_ = hash.finish_hex();
        line_.clear();
        line_.append(kOpen).append(body).append(kDigest);
        line_.append(previous_.data(), previous_.size()).append(kClose);
        return line_.size() <= config_.max_record_bytes && output_.append(line_);
    }

    [[nodiscard]] bool flush() noexcept {
        const auto delay = since_flush_ == 0 ? 0 : elapsed_ns(oldest_, Clock::now());
        since_flush_ = 0;
        if (!output_.spill()) return false;
        const std::lock_guard lock(mutex_);
        ++flushes_;
        max_flush_delay_ = std::max(max_flush_delay_, delay);
        return true;
    }

    [[nodiscard]] bool flush_due() const noexcept {
        return since_flush_ != 0 && (since_flush_ >= config_.flush_records ||
                                     elapsed_ns(oldest_, Clock::now()) >= config_.flush_interval_ns);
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
    }

    // Waits for work. Returns false once admission is closed and nothing is left.
    bool take_batch() {
        const auto limit = origin_ + nanoseconds(config_.max_duration_ns);
        const auto hold = nanoseconds(config_.wake_records == 1 ? 0 : config_.flush_interval_ns / 2);
        std::unique_lock lock(mutex_);
        for (;;) {
            if (cancelled_ || primary_ != PB_OK) discard_locked(0);
            const auto now = Clock::now();
            const bool queued = !incoming_.sizes.empty();
            const auto first = origin_ + nanoseconds(first_queued_);
            if (queued && (closed_ || batch_ready() || now >= first + hold)) {
                batch_first_ = first;
                std::swap(incoming_, outgoing_);
                return true;
            }
            if (closed_) return false;
            if (now >= limit) {
                fail(PB_DURATION_LIMIT);
                continue;
            }
            if (flush_due()) return true;
            auto until = limit;
            if (since_flush_ != 0) until = std::min(until, oldest_ + nanoseconds(config_.flush_interval_ns));
            // Below the threshold nobody wakes the writer, so it looks by itself.
            if (config_.wake_records != 1) until = std::min(until, (queued ? first : now) + hold);
            waiting_ = true;
            ++waits_;
            wake_.wait_until(lock, until);
            waiting_ = false;
        }
    }

    std::uint32_t drain() {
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
                {
                    const std::lock_guard lock(mutex_);
                    --pending_;
                    pending_bytes_ -= body + kEnvelope;
                    ++(ok ? written_ : failed_);
                    if (!ok) {
                        fail(PB_WRITE_FAILED);
                        discard_locked(i + 1);
                        return PB_WRITE_FAILED;
                    }
                }
                // Time spent queued counts towards the flush deadline.
                if (since_flush_++ == 0) oldest_ = i == 0 ? batch_first_ : Clock::now();
                if (flush_due() && !flush()) {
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

    std::string footer(bool& complete) {
        const std::lock_guard lock(mutex_);
        complete = primary_ == PB_OK && !cancelled_ && rejected_ == 0 && discarded_ == 0 && failed_ == 0;
        std::string out;
        const auto number = [&out](std::string_view key, std::uint64_t value) {
            out += key;
            pb::append_integer(out, value);
        };
        number("{\"admitted\":", admitted_);
        out += cancelled_ ? ",\"cancelled\":true" : ",\"cancelled\":false";
        out += ",\"capture_id\":\"" + capture_id_ + "\"";
        out += complete ? ",\"complete\":true" : ",\"complete\":false";
        number(",\"discarded\":", discarded_);
        number(",\"failed\":", failed_);
        number(",\"generation\":", config_.generation);
        out += ",\"kind\":\"footer\"";
        number(",\"offered\":", offered_);
        number(",\"pending\":", pending_);
        number(",\"rejected\":", rejected_);
        out += ",\"session_id\":\"" + session_id_ + "\"";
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
            if (!output_.sync()) return PB_SYNC_FAILED;
            const std::lock_guard lock(mutex_);
            synced_ = true;
        }
        complete = clean;
        return PB_OK;
    }

    void run() noexcept {
        bool complete = false;
        std::uint32_t code;
        try {
            code = produce(complete);
        } catch (...) {  // Only allocation can throw here.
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
        os_writes_ = output_.writes;
        os_bytes_ = output_.bytes;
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
    std::uint32_t primary_ = PB_OK, shutdown_ = PB_OK, cleanup_ = PB_OK;
    bool closed_ = false, cancelled_ = false, waiting_ = false, exited_ = false;
    bool complete_ = false, synced_ = false;

    // Writer thread only, after start.
    Output output_;
    Batch outgoing_;
    std::string line_;
    std::array<char, 64> previous_;
    std::uint64_t since_flush_ = 0;
    Clock::time_point oldest_{}, batch_first_{};

    std::mutex join_mutex_;
    std::thread writer_;
};

namespace {

bool acceptable(const pb_config* c) noexcept {
    constexpr auto horizon = static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()) / 4;
    return c != nullptr && c->capture_id != nullptr && c->session_id != nullptr && c->header_body != nullptr &&
           c->header_length != 0 && c->header_length < kControlReserve / 2 && c->fd >= 0 && c->generation != 0 &&
           c->max_pending_records != 0 && c->max_pending_bytes != 0 && c->max_record_bytes >= 256 &&
           c->max_record_bytes <= 65536 && c->max_file_bytes >= kControlReserve + c->max_record_bytes &&
           c->flush_records != 0 && c->wake_records != 0 && c->flush_interval_ns != 0 && c->flush_interval_ns < horizon &&
           c->max_duration_ns != 0 && c->max_duration_ns < horizon;
}

}  // namespace

extern "C" {

uint32_t pb_abi_version(void) { return PB_ABI_VERSION; }

const char* pb_engine_name(void) { return "cpp20"; }

int pb_engine_start(const pb_config* config, pb_engine** out) {
    if (out == nullptr) return EINVAL;
    *out = nullptr;
    if (!acceptable(config)) return EINVAL;
    if (::fcntl(config->fd, F_GETFD) < 0) return errno;
    try {
        auto engine = std::make_unique<pb_engine>(*config);
        engine->start();
        *out = engine.release();
        return 0;
    } catch (const std::bad_alloc&) {
        return ENOMEM;
    } catch (const std::system_error& error) {
        return error.code().value() > 0 ? error.code().value() : EAGAIN;
    } catch (...) {
        return EIO;
    }
}

int pb_engine_offer(pb_engine* engine, uint64_t generation, const pb_sample* sample) {
    return engine != nullptr && engine->offer(generation, sample);
}

void pb_engine_request_stop(pb_engine* engine, int cancel) {
    if (engine != nullptr) engine->request_stop(cancel != 0);
}

int pb_engine_join(pb_engine* engine, int64_t timeout_ns, int record_timeout) {
    if (engine == nullptr) return 1;
    constexpr std::int64_t longest = std::numeric_limits<std::int64_t>::max() / 4;
    return engine->join(std::min<std::int64_t>(timeout_ns, longest), record_timeout != 0);
}

void pb_engine_status(pb_engine* engine, pb_status* out) {
    if (engine != nullptr && out != nullptr) engine->status(*out);
}

int pb_engine_destroy(pb_engine* engine) {
    if (engine == nullptr) return 0;
    if (!engine->joined()) return EBUSY;
    delete engine;
    return 0;
}

}  // extern "C"
