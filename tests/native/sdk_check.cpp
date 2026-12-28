// The contract of pulsebridge.hpp, built like a program of a user: installed headers and library only.
#include <algorithm>
#include <malloc.h>

#include <array>
#include <atomic>
#include <barrier>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <thread>
#include <type_traits>
#include <vector>

#include <pulsebridge.hpp>

using namespace std::chrono_literals;
using pulsebridge::Capture;
using pulsebridge::Config;
using pulsebridge::ReadState;
using pulsebridge::Sample;
using pulsebridge::Session;

#define CHECK(x) ((x) ? (void)0 : failed(#x, __LINE__))

static void failed(const char* expression, int line) {
    std::fprintf(stderr, "check failed at line %d: %s\n", line, expression);
    std::exit(1);
}

template <class Function>
static int error_of(Function function) {
    try {
        function();
    } catch (const std::system_error& e) {
        CHECK(e.code().category() == std::generic_category());
        return e.code().value();
    }
    return 0;
}

static long threads() {
    const std::filesystem::directory_iterator tasks("/proc/self/task");
    return std::distance(begin(tasks), end(tasks));
}

// Before any session. ThreadSanitizer starts a thread of its own with the first one of the program.
static const long idle_threads = [] {
    std::thread([] {}).join();
    std::this_thread::sleep_for(std::chrono::milliseconds(100));  // /proc may list a joined thread briefly.
    return threads();
}();

// A joined thread can still be listed for a moment while the kernel removes it. A leaked one stays.
static bool no_thread_is_left() {
    const auto limit = std::chrono::steady_clock::now() + 2s;
    while (threads() != idle_threads) {
        if (std::chrono::steady_clock::now() > limit) return false;
        std::this_thread::sleep_for(1ms);
    }
    return true;
}

static_assert(!std::is_copy_constructible_v<Session> && !std::is_copy_assignable_v<Session>);
static_assert(std::is_nothrow_move_constructible_v<Session> && std::is_nothrow_move_assignable_v<Session>);

static void results_of_a_read() {
    Session session(Config().every(1h));
    std::array<Sample, 8> buffer;
    CHECK(error_of([&] { (void)session.read(buffer); }) == EPERM);  // Not started.
    session.start();
    auto batch = session.read(buffer);
    CHECK(batch && batch.state == ReadState::ready && batch.samples.size() == 1);
    CHECK(batch.samples.data() == buffer.data() && batch.samples[0].index == 1);
    batch = session.read(buffer, 0ns);
    CHECK(batch && batch.state == ReadState::timeout && batch.samples.empty());
    CHECK(error_of([&] { (void)session.read(buffer, 0ns, 9); }) == EINVAL);  // More than the buffer holds.
    CHECK(error_of([&] { (void)session.read({}); }) == EINVAL);
    CHECK(!session.wait(1ms));
    session.stop();
    batch = session.read(buffer);
    CHECK(!batch && batch.state == ReadState::ended && batch.samples.empty());
    CHECK(session.wait());
    CHECK(session.status().outcome == PB_RT_COMPLETE && session.status().delivered == 1);
}

static void a_batch_is_partial_at_the_timeout() {
    Session session(Config().every(20ms).max_events(50).queue(64));
    session.start();
    std::array<Sample, 64> buffer;
    const auto part = session.read(buffer, 70ms, 40);
    CHECK(part.state == ReadState::ready && !part.samples.empty() && part.samples.size() < 40);
    std::uint64_t next = part.samples.back().index + 1;
    while (const auto batch = session.read(buffer, pulsebridge::forever, 8))
        for (const auto& s : batch.samples) CHECK(s.index == next++);
    CHECK(next == 51);
}

// A deadline that has passed gives a negative time. It must not become "no limit".
static void a_negative_timeout_does_not_wait(const std::string& directory) {
    Session session(Config().every(1h).capture(pulsebridge::Capture(directory + "/negative.jsonl")));
    session.start();
    std::vector<Sample> buffer(4);
    (void)session.read(buffer, 1s);  // The first sample is due at once.
    const auto begin = std::chrono::steady_clock::now();
    std::jthread rescue([&](std::stop_token done) {
        for (int i = 0; i < 100 && !done.stop_requested(); ++i) std::this_thread::sleep_for(20ms);
        if (!done.stop_requested()) session.cancel();
    });
    for (const pulsebridge::Duration timeout : {-1ns, pulsebridge::Duration(-5ms)}) {
        CHECK(session.read(buffer, timeout).state == ReadState::timeout);
        CHECK(!session.wait(timeout) && !session.wait_capture(timeout));
    }
    CHECK(std::chrono::steady_clock::now() - begin < 1s);
}

static void errors() {
    CHECK(error_of([] { const Session s(Config().queue(0)); }) == EINVAL);
    CHECK(error_of([] { const Session s(Config().every(-1ns)); }) == EINVAL);
    CHECK(error_of([] { Config().max_duration(-1ns); }) == EINVAL);
    CHECK(error_of([] { Config().response_timeout(-1ns); }) == EINVAL);
    CHECK(error_of([] { Config().software_device(0, -1ns); }) == EINVAL);
    CHECK(error_of([] { const Session s(Config().serial("relative")); }) == EINVAL);
    CHECK(error_of([] { const Session s(Config().serial("/dev/x", 9600)); }) == ENOTSUP);
    auto refused = Config();
    refused.native.synthetic.fail_handshake = ECONNREFUSED;
    Session session(refused);
    try {
        session.start();
        CHECK(false);
    } catch (const pulsebridge::SessionError& e) {
        CHECK(e.code().value() == ECONNREFUSED && e.reason() == PB_RT_REASON_HANDSHAKE_FAILED);
        CHECK(std::string(e.what()).find("handshake_failed") != std::string::npos);
    }
    CHECK(session.try_start() == EPERM && error_of([&] { session.start(); }) == EPERM);  // Only once.
    Session stopped{Config()};
    stopped.cancel();
    CHECK(stopped.try_start() == EPERM);
    CHECK(pulsebridge::name(PB_RT_NAME_STATE, 99) == "unknown");
}

static void the_destructor_ends_the_session() {
    const auto begin = std::chrono::steady_clock::now();
    {
        Session session(Config().every(1h));
        session.start();
        CHECK(threads() > idle_threads);
    }
    { const Session never_started{Config()}; }
    CHECK(no_thread_is_left());
    CHECK(std::chrono::steady_clock::now() - begin < 2s);

    // Every session has a queue of several megabytes, so one that is not freed is seen at once.
    // Under a sanitizer mallinfo2 reports nothing, and LeakSanitizer has this task.
    const auto allocated = [] { const auto m = ::mallinfo2(); return m.uordblks + m.hblkhd; };
    const auto empty = allocated();
    for (int i = 0; i < 10; ++i) {
        Session session(Config().every(1h).queue(65536));
        session.start();
    }
    CHECK(allocated() < empty + 1'000'000);
}

// The supported way to end a session that other threads use, at each stage of its life: close,
// join, destroy. A start, a read or a wait that does not return would block the join for ever.
static void a_close_ends_every_use(const std::string& directory) {
    enum class Moment { before_start, during_start, at_start, reading, recording };
    const auto allocated = [] { const auto m = ::mallinfo2(); return m.uordblks + m.hblkhd; };
    const auto empty = allocated();
    for (int i = 0; i < 100; ++i) {
        const auto moment = static_cast<Moment>(i % 5);
        // The handshake is answered so late that only the close can end this start.
        const bool slow = moment == Moment::during_start;
        Session session(Config().software_device(0, slow ? 30s : 0s).response_timeout(60s).every(1h).queue(65536));
        std::barrier<> together(2);
        std::atomic<int> started{-1}, reads{0};
        if (moment == Moment::before_start) CHECK(session.close());
        std::thread user([&] {
            together.arrive_and_wait();
            started = session.try_start();
            std::array<Sample, 8> buffer;
            while (started == 0 && session.read(buffer)) ++reads;
        });
        std::thread waiter([&] {
            while (session.status().state == PB_RT_CREATED) std::this_thread::yield();
            CHECK(session.wait());
        });
        together.arrive_and_wait();
        const auto reached = [&] {
            switch (moment) {
                case Moment::during_start: {  // A new session has an event too, so its presence proves nothing.
                    const auto events = session.events();
                    return std::ranges::any_of(events, [](const auto& e) { return e.code == PB_RT_EVENT_LINK_OPEN; });
                }
                case Moment::reading: case Moment::recording: return reads > 0;  // The next sample comes in an hour.
                default: return true;
            }
        };
        while (!reached()) std::this_thread::yield();
        const auto path = directory + "/close-" + std::to_string(i);
        if (moment == Moment::recording) session.start_capture(Capture(path));
        std::thread other([&] { CHECK(session.close()); });
        CHECK(session.close());
        CHECK(session.status().state == PB_RT_TERMINAL && session.close(0ns));
        other.join();
        waiter.join();
        user.join();
        if (moment == Moment::before_start) CHECK(started == EPERM);
        if (moment == Moment::during_start) CHECK(started == ECANCELED);
        if (moment == Moment::recording) CHECK(session.wait_capture(0ns));
        std::array<Sample, 8> buffer;
        if (moment != Moment::before_start) CHECK(session.read(buffer).state == ReadState::ended);
        CHECK(session.try_start() == EPERM);
    }
    CHECK(no_thread_is_left());
    CHECK(allocated() < empty + 1'000'000);
}

static void a_move_keeps_one_owner() {
    Session first(Config().every(1ms));
    first.start();
    pb_runtime* const runtime = first.native_handle();
    Session second = std::move(first);
    CHECK(second.native_handle() == runtime && first.native_handle() == nullptr);
    CHECK(first.close() && second.status().state == PB_RT_RUNNING);  // Nothing is left to close there.
    Session third(Config().every(1h));
    third.start();
    third = std::move(second);  // Ends the session that third had.
    CHECK(third.native_handle() == runtime && third.status().state == PB_RT_RUNNING);
    std::vector<Session> all;
    all.push_back(std::move(third));
    all.clear();
    CHECK(no_thread_is_left());
}

static void a_config_can_be_copied_and_reused(const std::string& directory) {
    auto original = Config().max_events(5).capture(Capture(directory + "/one").immediate());
    auto copy = original;
    original = Config();  // The copy must not refer to it.
    copy.capture(Capture(directory + "/two").batch(4));
    Session session(copy);
    session.start();
    CHECK(session.wait(5s));
    CHECK(session.status().capture_state == PB_RT_CAPTURE_COMPLETE);
    CHECK(std::filesystem::exists(directory + "/two") && !std::filesystem::exists(directory + "/one"));
    CHECK(session.capture_status().written == 6);
}

static void captures_of_a_running_session(const std::string& directory) {
    Session session(Config().every(200us).queue(65536));
    CHECK(error_of([&] { session.start_capture(Capture(directory + "/early")); }) == EPERM);
    session.start();
    CHECK(error_of([&] { session.stop_capture(); }) == EPERM);
    CHECK(error_of([&] { (void)session.wait_capture(); }) == EPERM);
    for (const char* name : {"/a", "/b"}) {
        session.start_capture(Capture(directory + name).fsync());
        CHECK(error_of([&] { session.start_capture(Capture(directory + "/second")); }) == EBUSY);
        CHECK(!session.wait_capture(5ms));
        session.stop_capture();
        CHECK(session.wait_capture(5s));
        CHECK(session.status().capture_state == PB_RT_CAPTURE_COMPLETE);
    }
    CHECK(error_of([&] { session.start_capture(Capture(directory + "/a")); }) == EEXIST);
    session.start_capture(Capture(directory + "/cancelled"));
    session.cancel_capture();
    CHECK(session.wait_capture(5s) && session.status().capture_state == PB_RT_CAPTURE_CANCELLED);
    CHECK(session.status().state == PB_RT_RUNNING);
    session.stop();
    CHECK(session.wait(5s));
}

static void readers_on_several_threads_share_the_samples() {
    constexpr std::uint64_t count = 20000;
    Session session(Config().max_events(count).queue(65536));
    session.start();
    std::atomic<std::uint64_t> samples = 0, sum = 0;
    {
        std::vector<std::jthread> readers;
        for (int i = 0; i < 4; ++i)
            readers.emplace_back([&] {
                std::array<Sample, 32> buffer;
                while (const auto batch = session.read(buffer, 5ms, 16)) {
                    samples += batch.samples.size();
                    for (const auto& s : batch.samples) sum += s.index;
                }
            });
    }
    CHECK(session.wait(5s));
    CHECK(session.status().dropped == 0 && samples == count && sum == count * (count + 1) / 2);
    CHECK(session.metrics().responses == count && session.observe().samples == count);
}

static void events_after_a_sequence() {
    Session session(Config().max_events(3));
    session.start();
    CHECK(session.wait(5s));
    const auto all = session.events();
    CHECK(all.size() > 3 && all.front().code == PB_RT_EVENT_CREATED && all.back().code == PB_RT_EVENT_TERMINAL);
    CHECK(session.events(all[2].sequence).size() == all.size() - 3 && session.events(all.back().sequence).empty());
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    const std::string directory = argv[1];
    results_of_a_read();
    a_batch_is_partial_at_the_timeout();
    a_negative_timeout_does_not_wait(directory);
    errors();
    the_destructor_ends_the_session();
    a_close_ends_every_use(directory);
    a_move_keeps_one_owner();
    a_config_can_be_copied_and_reused(directory);
    captures_of_a_running_session(directory);
    readers_on_several_threads_share_the_samples();
    events_after_a_sequence();
    std::puts("ok");
}
