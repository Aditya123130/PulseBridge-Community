# Capture engine prototypes

Development code for choosing the V8.4 capture architecture. Nothing here is packaged or used by PulseBridge;
production capture is still `pi/capture.py`.

| Engine | Files | State |
|---|---|---|
| Existing Python | `pi/capture.py` | Reference behavior |
| Optimized Python | `python_engine.py` | Tested |
| C++20 | `cpp/` | Tested |
| Rust | `rust/` | Tested with Rust 1.100.1; no thread-sanitizer run, which needs a nightly toolchain |

Both native engines implement `include/pb_capture.h` and are loaded by `native_engine.py` through `ctypes`. They use
only their standard library and Linux system calls.

Each engine handles one whole capture: admission, bounded queue, encoding, hash chain, writer thread, flushing,
accounting, cancellation and shutdown. File format, limits and error codes match the existing engine.

## Build and test

Linux, from the repository root, with the development dependencies installed:

```sh
mkdir -p /tmp/pb-engines
g++ -std=c++20 -O2 -fPIC -pthread -Wall -Wextra -Wpedantic -Wconversion -Werror -shared \
    prototypes/capture_engines/cpp/engine.cpp -o /tmp/pb-engines/libpbcapture_cpp.so
PB_ENGINE_LIBS=/tmp/pb-engines/libpbcapture_cpp.so python -B prototypes/capture_engines/tests/test_engines.py
```

Rust 1.81 or later, so a panic cannot unwind into C:

```sh
cargo build --release --manifest-path prototypes/capture_engines/rust/Cargo.toml --target-dir /tmp/pb-engines/rust
```

Then add `/tmp/pb-engines/rust/release/libpbcapture_rust.so` to `PB_ENGINE_LIBS`, separated by `:`. The same tests
run against every listed library. `measure.py` compares speed the same way.

## Wake policy

`wake_records=1` wakes the writer for every record, as the existing engine does. A larger value lets records queue
for up to half a flush interval. That saves work, but a cancel or failure can then discard more queued records, so
production use needs the owner's approval. Compare engines only at the same setting.

## Known limits

- Linux only.
- An engine must not be used after `fork`; its writer thread exists only in the parent.
- No engine writes a footer if the interpreter exits during a capture, so the file is visibly incomplete. How many
  records survive differs: after a burst of 400 records, the Python engines usually left none and the native ones all.
- Ctrl-C during a native wait is noticed within about 0.1 seconds.
