# V8.5 stage A6: the C++ SDK

`pulsebridge.hpp` is a C++20 header over the [C ABI](V85_A1_C_ABI_SPECIFICATION.md). It adds ownership,
exceptions and `std::span`, and nothing else: the engine is `libpulsebridge_runtime.so`. Programs need
Linux and that library. They do not need Python.

```cpp
#include <array>
#include <cstdio>
#include <pulsebridge.hpp>

int main() {
    using namespace std::chrono_literals;
    pulsebridge::Session session(pulsebridge::Config().software_device().every(50ms).max_duration(1s));
    session.start();
    std::array<pulsebridge::Sample, 64> buffer;
    while (const auto batch = session.read(buffer))
        for (const auto& sample : batch.samples)
            std::printf("%llu %d ppm\n", static_cast<unsigned long long>(sample.index), sample.movement_ppm);
}
```

## Get it

From the source, as a directory to install or move anywhere:

```bash
python native/build.py --sdk --out /opt/pulsebridge
export PKG_CONFIG_PATH=/opt/pulsebridge/lib/pkgconfig
g++ -std=c++20 live.cpp $(pkg-config --cflags --libs pulsebridge-runtime) -Wl,-rpath,/opt/pulsebridge/lib -o live
```

From an installed native wheel: `python -m pulsebridge.native_sdk` prints the paths of the header
directory, the library and the program.

A program needs a C library at least as new as the one the library was built with. For the native
wheels of the release workflow that is glibc 2.28.

## Classes

| | |
|---|---|
| `Config` | A copyable description of a session. `native` gives every field of `pb_rt_config` |
| `Capture(path)` | Where and how to record: `immediate()`, `batch(n)`, `fsync()`; `native` for the rest |
| `Session(config)` | One session. It can be moved, not copied |
| `start()` / `try_start()` | Throws `SessionError` / returns the error number |
| `read(buffer, timeout, wanted)` | A `Batch`: the filled part of the buffer and a `ReadState` |
| `close(timeout)` | Cancel and wait, from any thread and at any moment; `false` at the timeout |
| `stop()`, `cancel()`, `wait(timeout)` | End early; `wait` is `false` at the timeout |
| `start_capture`, `stop_capture`, `cancel_capture`, `wait_capture` | Record part of a session |
| `status`, `metrics`, `observe`, `capture_status`, `events` | Snapshots, the structures of the C ABI |

## Rules

- **Errors.** A wrong call or configuration throws `std::system_error` with the error number of the C
  ABI. `SessionError` adds the reason. A timeout and the end of a session are results, not errors.
- `pulsebridge::forever` is the only timeout without a limit, and the default. A negative timeout, such
  as `deadline - now` after the deadline, returns at once. A negative time in a `Config` is `EINVAL`.
- **A failure during a session** ends the reads. `status()` then says why.
- **Lifetime.** `batch.samples` refers to your buffer, not to the session. Samples are copied.
- **Destructor.** It cancels and waits. If a disk still blocks after five seconds it leaves the runtime
  allocated, because freeing it would be unsafe.
- **Threads.** Every method may be called from any thread. Moving and destroying need that no other
  thread uses the session.
- **Ending a session that other threads use.** Call `close()`, join those threads, then destroy the
  session. `close()` may come before, during or after `start()`. After it, no call waits any more, so the
  joins end. Destroying a session while another thread is still inside one of its functions is
  undefined behaviour. In that case the library refuses to free the runtime while `start()` or
  `start_capture()` runs, which leaves it allocated. That is a safeguard, not a supported way to end.
- **Compatibility.** The header is compiled into your program. No C++ type crosses the library's
  boundary, so the compilers may differ. The constructor checks the ABI version.

## Examples

`examples/cpp` has one program each for a live session, bulk reads, recording, statistics,
cancellation, error handling and the software device. `tests/test_cpp_sdk.py` builds them against an
installed SDK outside the checkout and runs them with an empty environment.
