//! Complete capture engine behind include/pb_capture.h: admission, bounded queue,
//! encoding, hash chain, writer thread, flush policy, accounting and shutdown.
//! Standard library only; unsafe code is limited to the C boundary and syscalls.

mod sha256;

use sha256::Sha256;
use std::ffi::{c_char, c_int, c_void};
use std::io;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::thread::{Builder, JoinHandle};
use std::time::{Duration, Instant};

const COUNTER_LIMIT: u32 = 1;
const DURATION_LIMIT: u32 = 2;
const INVALID_RECORD: u32 = 3;
const RECORD_LIMIT: u32 = 4;
const QUEUE_LIMIT: u32 = 5;
const BYTE_LIMIT: u32 = 6;
const FILE_LIMIT: u32 = 7;
const WRITE_FAILED: u32 = 8;
const FLUSH_FAILED: u32 = 9;
const SYNC_FAILED: u32 = 10;
const CLOSE_FAILED: u32 = 11;
const DRAIN_TIMEOUT: u32 = 12;
const CLEANUP_TIMEOUT: u32 = 13;

const EINVAL: c_int = 22;
const EBUSY: c_int = 16;
const EIO: c_int = 5;
const F_GETFD: c_int = 1;

const MAX_STRING: usize = 4096;
const CONTROL_RESERVE: u64 = 32768;
const SPILL: usize = 8192; // Python's usual buffered-file size.
const OPEN: &[u8] = b"{\"data\":";
const DIGEST: &[u8] = b",\"sha256\":\"";
const CLOSE: &[u8] = b"\"}\n";
const ENVELOPE: u64 = (OPEN.len() + DIGEST.len() + 64 + CLOSE.len()) as u64;
const SOURCE_KINDS: [&str; 3] = ["physical_usb", "software_fixture", "custom"];

extern "C" {
    fn write(fd: c_int, data: *const c_void, size: usize) -> isize;
    fn fsync(fd: c_int) -> c_int;
    fn close(fd: c_int) -> c_int;
    fn fcntl(fd: c_int, command: c_int, ...) -> c_int;
}

#[repr(C)]
pub struct PbConfig {
    max_pending_records: u64,
    max_pending_bytes: u64,
    max_record_bytes: u64,
    max_file_bytes: u64,
    max_duration_ns: u64,
    flush_records: u64,
    flush_interval_ns: u64,
    wake_records: u64,
    generation: u64,
    capture_id: *const c_char,
    session_id: *const c_char,
    header_body: *const c_char,
    header_length: usize,
    fd: i32,
    fsync: u32,
}

#[repr(C)]
pub struct PbSample {
    index: u64,
    request_started_ns: u64,
    received_ns: u64,
    classified_ns: u64,
    latency_ns: u64,
    movement_micro_pct: i64,
    request_id: u32,
    sequence: u32,
    nonce: u32,
    source_kind: u32,
    boot_id: *const c_char,
    symbol: *const c_char,
    source: *const c_char,
    boot_id_length: u32,
    symbol_length: u32,
    source_length: u32,
    reserved: u32,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct PbStatus {
    offered: u64,
    admitted: u64,
    rejected: u64,
    written: u64,
    failed: u64,
    discarded: u64,
    pending: u64,
    pending_bytes: u64,
    high_water_records: u64,
    high_water_bytes: u64,
    writer_waits: u64,
    flushes: u64,
    os_writes: u64,
    bytes_written: u64,
    max_flush_delay_ns: u64,
    closed: u32,
    cancelled: u32,
    writer_alive: u32,
    complete: u32,
    synced: u32,
    primary_error: u32,
    shutdown_error: u32,
    cleanup_error: u32,
}

struct Config {
    max_pending_records: u64,
    max_pending_bytes: u64,
    max_record_bytes: u64,
    max_file_bytes: u64,
    max_duration: Duration,
    flush_records: u64,
    flush_interval: Duration,
    wake_records: u64,
    generation: u64,
    capture_id: String,
    session_id: String,
    fsync: bool,
}

/// Encoded bodies back to back, with their lengths in admission order.
#[derive(Default)]
struct Batch {
    bytes: Vec<u8>,
    sizes: Vec<u32>,
}

impl Batch {
    fn clear(&mut self) {
        self.bytes.clear();
        self.sizes.clear();
    }
}

#[derive(Default)]
struct State {
    s: PbStatus,
    incoming: Batch,
    last_logical: u64,
    first_queued: u64,
    reserved: u64,
    waiting: bool,
}

struct Shared {
    config: Config,
    origin: Instant,
    state: Mutex<State>,
    wake: Condvar,
    ended: Condvar,
}

pub struct PbEngine {
    shared: Arc<Shared>,
    writer: Mutex<Option<JoinHandle<()>>>,
}

/// State updates are complete before any call that could panic, so a poisoned
/// lock still holds coherent counters.
fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

fn nanoseconds(value: Duration) -> u64 {
    u64::try_from(value.as_nanos()).unwrap_or(u64::MAX)
}

// --- canonical JSON, identical to Python's sorted ASCII encoding ---

fn put_unsigned(out: &mut Vec<u8>, mut value: u64) {
    let mut digits = [0u8; 20];
    let mut start = digits.len();
    loop {
        start -= 1;
        digits[start] = b'0' + (value % 10) as u8;
        value /= 10;
        if value == 0 {
            break;
        }
    }
    out.extend_from_slice(&digits[start..]);
}

fn put_field(out: &mut Vec<u8>, key: &str, value: u64) {
    out.extend_from_slice(key.as_bytes());
    put_unsigned(out, value);
}

fn put_string(out: &mut Vec<u8>, text: &str) {
    out.push(b'"');
    for c in text.chars() {
        match c {
            '"' => out.extend_from_slice(b"\\\""),
            '\\' => out.extend_from_slice(b"\\\\"),
            '\u{8}' => out.extend_from_slice(b"\\b"),
            '\u{c}' => out.extend_from_slice(b"\\f"),
            '\n' => out.extend_from_slice(b"\\n"),
            '\r' => out.extend_from_slice(b"\\r"),
            '\t' => out.extend_from_slice(b"\\t"),
            ' '..='~' => out.push(c as u8),
            _ => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.extend_from_slice(b"\\u");
                    for shift in [12, 8, 4, 0] {
                        out.push(b"0123456789abcdef"[usize::from(*unit >> shift & 15)]);
                    }
                }
            }
        }
    }
    out.push(b'"');
}

struct Sample<'a> {
    raw: &'a PbSample,
    boot_id: &'a str,
    symbol: &'a str,
    source: &'a str,
    source_kind: &'static str,
}

impl<'a> Sample<'a> {
    /// # Safety
    /// Every string pointer must be null or valid for its stated length.
    unsafe fn read(raw: &'a PbSample) -> Option<Self> {
        unsafe fn text<'a>(data: *const c_char, length: u32) -> Option<&'a str> {
            let length = usize::try_from(length).ok()?;
            if length == 0 {
                return Some("");
            }
            if data.is_null() || length > MAX_STRING {
                return None;
            }
            // SAFETY: non-null, and the caller guarantees the length.
            std::str::from_utf8(unsafe { std::slice::from_raw_parts(data.cast(), length) }).ok()
        }
        if raw.request_started_ns > raw.received_ns || raw.received_ns > raw.classified_ns {
            return None;
        }
        // SAFETY: forwarded from this function's contract.
        unsafe {
            Some(Sample {
                raw,
                boot_id: text(raw.boot_id, raw.boot_id_length)?,
                symbol: text(raw.symbol, raw.symbol_length)?,
                source: text(raw.source, raw.source_length)?,
                source_kind: SOURCE_KINDS.get(raw.source_kind as usize)?,
            })
        }
    }

    fn encode(&self, out: &mut Vec<u8>) {
        let raw = self.raw;
        out.extend_from_slice(b"\"boot_id\":");
        put_string(out, self.boot_id);
        put_field(out, ",\"classified_ns\":", raw.classified_ns);
        put_field(out, ",\"index\":", raw.index);
        put_field(out, ",\"latency_ns\":", raw.latency_ns);
        out.extend_from_slice(b",\"movement_micro_pct\":");
        if raw.movement_micro_pct < 0 {
            out.push(b'-');
        }
        put_unsigned(out, raw.movement_micro_pct.unsigned_abs());
        put_field(out, ",\"nonce\":", raw.nonce.into());
        put_field(out, ",\"received_ns\":", raw.received_ns);
        put_field(out, ",\"request_id\":", raw.request_id.into());
        put_field(out, ",\"request_started_ns\":", raw.request_started_ns);
        put_field(out, ",\"sequence\":", raw.sequence.into());
        out.extend_from_slice(b",\"source\":");
        put_string(out, self.source);
        out.extend_from_slice(b",\"source_kind\":\"");
        out.extend_from_slice(self.source_kind.as_bytes());
        out.extend_from_slice(b"\",\"symbol\":");
        put_string(out, self.symbol);
    }
}

// --- admission ---

impl State {
    fn discard(&mut self, sizes: &[u32]) {
        for &body in sizes {
            self.s.pending -= 1;
            self.s.pending_bytes -= u64::from(body) + ENVELOPE;
            self.s.discarded += 1;
        }
    }

    fn discard_incoming(&mut self) {
        let sizes = std::mem::take(&mut self.incoming.sizes);
        self.discard(&sizes);
        self.incoming.clear();
    }

    /// Half-full limits also count, so a small queue cannot fill while waiting.
    fn batch_ready(&self, config: &Config) -> bool {
        let queued = self.incoming.sizes.len() as u64;
        queued >= config.wake_records
            || queued * 2 >= config.max_pending_records
            || self.s.pending_bytes * 2 >= config.max_pending_bytes
    }

    fn stopped_early(&self) -> bool {
        self.s.cancelled != 0 || self.s.primary_error != 0
    }
}

impl Shared {
    fn fail(&self, state: &mut State, code: u32) {
        if state.s.primary_error == 0 {
            state.s.primary_error = code;
        }
        state.s.closed = 1;
        self.wake.notify_all();
    }

    fn reject(&self, state: &mut State, code: u32) -> bool {
        state.s.rejected += 1;
        self.fail(state, code);
        false
    }

    /// `payload` is None for an invalid record. `room` bounds its encoded size.
    fn offer(&self, generation: u64, kind: &str, room: usize, payload: Option<&dyn Fn(&mut Vec<u8>)>) -> bool {
        let mut guard = lock(&self.state);
        let state = &mut *guard;
        let config = &self.config;
        if generation != config.generation || state.s.closed != 0 {
            return false;
        }
        if state.s.offered == u64::MAX {
            self.fail(state, COUNTER_LIMIT);
            return false;
        }
        state.s.offered += 1;
        let elapsed = self.origin.elapsed();
        let logical = state.last_logical.max(nanoseconds(elapsed));
        if logical > nanoseconds(config.max_duration) {
            return self.reject(state, DURATION_LIMIT);
        }
        let Some(payload) = payload else {
            return self.reject(state, INVALID_RECORD);
        };
        // Reserving first means nothing below can allocate, so none of it fails.
        if state.incoming.bytes.try_reserve(room + 512).is_err() || state.incoming.sizes.try_reserve(1).is_err() {
            return self.reject(state, BYTE_LIMIT);
        }
        let before = state.incoming.bytes.len();
        let sequence = state.s.admitted + 1;
        let out = &mut state.incoming.bytes;
        out.extend_from_slice(b"{\"capture_id\":\"");
        out.extend_from_slice(config.capture_id.as_bytes());
        put_field(out, "\",\"generation\":", generation);
        out.extend_from_slice(b",\"kind\":\"");
        out.extend_from_slice(kind.as_bytes());
        put_field(out, "\",\"logical_ns\":", logical);
        out.extend_from_slice(b",\"payload\":{");
        payload(out);
        put_field(out, "},\"seq\":", sequence);
        out.extend_from_slice(b",\"session_id\":\"");
        out.extend_from_slice(config.session_id.as_bytes());
        out.extend_from_slice(b"\"}");
        let body = out.len() - before;
        let size = body as u64 + ENVELOPE;
        let code = if size > config.max_record_bytes {
            RECORD_LIMIT
        } else if state.s.pending >= config.max_pending_records {
            QUEUE_LIMIT
        } else if state.s.pending_bytes + size > config.max_pending_bytes {
            BYTE_LIMIT
        } else if state.reserved + size + CONTROL_RESERVE > config.max_file_bytes {
            FILE_LIMIT
        } else {
            0
        };
        if code != 0 {
            state.incoming.bytes.truncate(before);
            return self.reject(state, code);
        }
        state.incoming.sizes.push(body as u32); // At most max_record_bytes, 65536.
        state.s.admitted += 1;
        state.s.pending += 1;
        state.s.pending_bytes += size;
        state.reserved += size;
        state.s.high_water_records = state.s.high_water_records.max(state.s.pending);
        state.s.high_water_bytes = state.s.high_water_bytes.max(state.s.pending_bytes);
        state.last_logical = logical;
        if state.incoming.sizes.len() == 1 {
            state.first_queued = logical;
        }
        if state.waiting && state.batch_ready(config) {
            self.wake.notify_one();
        }
        true
    }
}

// --- writer thread ---

struct Writer {
    shared: Arc<Shared>,
    fd: c_int,
    buffer: Vec<u8>,
    batch: Batch,
    previous: [u8; 64],
    since_flush: u64,
    oldest: Instant,
    batch_first: Instant,
    os_writes: u64,
    bytes_written: u64,
}

impl Writer {
    fn spill(&mut self) -> Result<(), ()> {
        let mut done = 0;
        let mut result = Ok(());
        while done < self.buffer.len() {
            let rest = &self.buffer[done..];
            // SAFETY: the slice is valid, and this writer owns the descriptor.
            let count = unsafe { write(self.fd, rest.as_ptr().cast(), rest.len()) };
            if count > 0 {
                done += count as usize;
                self.os_writes += 1;
            } else if count == 0 || io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
                result = Err(());
                break;
            }
        }
        // Keep only the unwritten tail, so nothing is ever sent twice.
        self.bytes_written += done as u64;
        self.buffer.drain(..done);
        result
    }

    fn sync(&mut self) -> Result<(), ()> {
        loop {
            // SAFETY: this writer owns the descriptor.
            if unsafe { fsync(self.fd) } == 0 {
                return Ok(());
            }
            if io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
                return Err(());
            }
        }
    }

    fn write_line(&mut self, body: &[u8]) -> Result<(), ()> {
        let mut hash = Sha256::new();
        hash.update(&self.previous);
        hash.update(b"\n");
        hash.update(body);
        self.previous = hash.finish_hex();
        if body.len() as u64 + ENVELOPE > self.shared.config.max_record_bytes {
            return Err(());
        }
        for part in [OPEN, body, DIGEST, &self.previous, CLOSE] {
            self.buffer.extend_from_slice(part);
        }
        if self.buffer.len() < SPILL { Ok(()) } else { self.spill() }
    }

    fn flush(&mut self) -> Result<(), ()> {
        let delay = if self.since_flush == 0 { 0 } else { nanoseconds(self.oldest.elapsed()) };
        self.since_flush = 0;
        self.spill()?;
        let mut state = lock(&self.shared.state);
        state.s.flushes += 1;
        state.s.max_flush_delay_ns = state.s.max_flush_delay_ns.max(delay);
        Ok(())
    }

    fn flush_due(&self) -> bool {
        self.since_flush != 0
            && (self.since_flush >= self.shared.config.flush_records
                || self.oldest.elapsed() >= self.shared.config.flush_interval)
    }

    /// Waits for work. Returns false once admission is closed and nothing is left.
    fn take_batch(&mut self) -> bool {
        let shared = Arc::clone(&self.shared);
        let config = &shared.config;
        let limit = shared.origin + config.max_duration;
        let hold = if config.wake_records == 1 { Duration::ZERO } else { config.flush_interval / 2 };
        let mut guard = lock(&shared.state);
        loop {
            let state = &mut *guard;
            if state.stopped_early() {
                state.discard_incoming();
            }
            let now = Instant::now();
            let queued = !state.incoming.sizes.is_empty();
            let first = shared.origin + Duration::from_nanos(state.first_queued);
            if queued && (state.s.closed != 0 || state.batch_ready(config) || now >= first + hold) {
                self.batch_first = first;
                std::mem::swap(&mut state.incoming, &mut self.batch);
                return true;
            }
            if state.s.closed != 0 {
                return false;
            }
            if now >= limit {
                shared.fail(state, DURATION_LIMIT);
                continue;
            }
            if self.flush_due() {
                return true;
            }
            let mut until = limit;
            if self.since_flush != 0 {
                until = until.min(self.oldest + config.flush_interval);
            }
            // Below the threshold nobody wakes the writer, so it looks by itself.
            if config.wake_records != 1 {
                until = until.min(if queued { first } else { now } + hold);
            }
            state.waiting = true;
            state.s.writer_waits += 1;
            guard = shared
                .wake
                .wait_timeout(guard, until.saturating_duration_since(now))
                .unwrap_or_else(PoisonError::into_inner)
                .0;
            guard.waiting = false;
        }
    }

    fn drain(&mut self) -> Result<(), u32> {
        let shared = Arc::clone(&self.shared);
        while self.take_batch() {
            let mut batch = std::mem::take(&mut self.batch);
            let mut offset = 0;
            for (i, &body) in batch.sizes.iter().enumerate() {
                {
                    let mut state = lock(&shared.state);
                    if state.stopped_early() {
                        state.discard(&batch.sizes[i..]);
                        break;
                    }
                }
                let end = offset + body as usize;
                let result = self.write_line(&batch.bytes[offset..end]);
                offset = end;
                {
                    let mut state = lock(&shared.state);
                    state.s.pending -= 1;
                    state.s.pending_bytes -= u64::from(body) + ENVELOPE;
                    if result.is_err() {
                        state.s.failed += 1;
                        state.discard(&batch.sizes[i + 1..]);
                        return Err(WRITE_FAILED);
                    }
                    state.s.written += 1;
                }
                // Time spent queued counts towards the flush deadline.
                if self.since_flush == 0 {
                    self.oldest = if i == 0 { self.batch_first } else { Instant::now() };
                }
                self.since_flush += 1;
                if self.flush_due() && self.flush().is_err() {
                    lock(&shared.state).discard(&batch.sizes[i + 1..]);
                    return Err(FLUSH_FAILED);
                }
            }
            batch.clear();
            self.batch = batch; // Keep its capacity for the next swap.
            if self.flush_due() {
                self.flush().map_err(|()| FLUSH_FAILED)?;
            }
        }
        Ok(())
    }

    fn footer(&self) -> (String, bool) {
        let config = &self.shared.config;
        let s = lock(&self.shared.state).s;
        let cancelled = s.cancelled != 0;
        let complete = s.primary_error == 0 && !cancelled && s.rejected == 0 && s.discarded == 0 && s.failed == 0;
        let body = format!(
            "{{\"admitted\":{},\"cancelled\":{},\"capture_id\":\"{}\",\"complete\":{},\"discarded\":{},\
             \"failed\":{},\"generation\":{},\"kind\":\"footer\",\"offered\":{},\"pending\":{},\
             \"rejected\":{},\"session_id\":\"{}\",\"written\":{}}}",
            s.admitted, cancelled, config.capture_id, complete, s.discarded, s.failed, config.generation,
            s.offered, s.pending, s.rejected, config.session_id, s.written
        );
        (body, complete)
    }

    fn produce(&mut self, header: &[u8]) -> Result<bool, u32> {
        self.write_line(header).map_err(|()| WRITE_FAILED)?;
        self.drain()?;
        let (footer, complete) = self.footer();
        self.write_line(footer.as_bytes()).map_err(|()| WRITE_FAILED)?;
        self.flush().map_err(|()| FLUSH_FAILED)?;
        if self.shared.config.fsync {
            self.sync().map_err(|()| SYNC_FAILED)?;
            lock(&self.shared.state).s.synced = 1;
        }
        Ok(complete)
    }

    fn run(mut self, header: Vec<u8>) {
        let shared = Arc::clone(&self.shared);
        let result = catch_unwind(AssertUnwindSafe(|| self.produce(&header))).unwrap_or(Err(WRITE_FAILED));
        {
            let mut state = lock(&shared.state);
            state.s.closed = 1;
            if let Err(code) = result {
                shared.fail(&mut state, code);
                state.discard_incoming();
                // Only an unexpected panic can leave taken records unaccounted.
                let s = &mut state.s;
                s.discarded += s.pending;
                s.pending = 0;
                s.pending_bytes = 0;
            }
        }
        // Like a Python buffered file, closing makes one last attempt to save
        // the remaining tail, so already accepted bytes are not dropped early.
        let saved = self.spill().is_ok();
        // SAFETY: the writer owns the descriptor and never uses it again. Linux
        // releases a descriptor even when close fails, so it is never retried.
        let closed = unsafe { close(self.fd) } == 0;
        let mut state = lock(&shared.state);
        let s = &mut state.s;
        if !saved || !closed {
            s.cleanup_error = CLOSE_FAILED;
        }
        s.os_writes = self.os_writes;
        s.bytes_written = self.bytes_written;
        let clean = s.primary_error == 0 && s.cleanup_error == 0 && s.shutdown_error == 0;
        s.complete = u32::from(result == Ok(true) && clean);
        s.writer_alive = 0;
        shared.ended.notify_all();
    }
}

// --- C interface ---

/// Copies and checks the configuration. Returns None if anything is invalid.
///
/// # Safety
/// The pointers must satisfy the header's contract for pb_engine_start.
unsafe fn read_config(c: &PbConfig) -> Option<(Config, Vec<u8>)> {
    const HORIZON: u64 = i64::MAX as u64 / 4;
    let acceptable = !c.capture_id.is_null()
        && !c.session_id.is_null()
        && !c.header_body.is_null()
        && c.header_length != 0
        && (c.header_length as u64) < CONTROL_RESERVE / 2
        && c.fd >= 0
        && c.generation != 0
        && c.max_pending_records != 0
        && c.max_pending_bytes != 0
        && (256..=65536).contains(&c.max_record_bytes)
        && c.max_file_bytes >= CONTROL_RESERVE + c.max_record_bytes
        && c.flush_records != 0
        && c.wake_records != 0
        && (1..HORIZON).contains(&c.flush_interval_ns)
        && (1..HORIZON).contains(&c.max_duration_ns);
    if !acceptable {
        return None;
    }
    // SAFETY: non-null, and the header fixes or states each length.
    let bytes = |data: *const c_char, length| unsafe { std::slice::from_raw_parts(data.cast::<u8>(), length) };
    let identity = |data| std::str::from_utf8(bytes(data, 36)).ok().map(str::to_owned);
    let config = Config {
        max_pending_records: c.max_pending_records,
        max_pending_bytes: c.max_pending_bytes,
        max_record_bytes: c.max_record_bytes,
        max_file_bytes: c.max_file_bytes,
        max_duration: Duration::from_nanos(c.max_duration_ns),
        flush_records: c.flush_records,
        flush_interval: Duration::from_nanos(c.flush_interval_ns),
        wake_records: c.wake_records,
        generation: c.generation,
        capture_id: identity(c.capture_id)?,
        session_id: identity(c.session_id)?,
        fsync: c.fsync != 0,
    };
    Some((config, bytes(c.header_body, c.header_length).to_vec()))
}

fn start(config: Config, header: Vec<u8>, fd: c_int) -> io::Result<PbEngine> {
    let origin = Instant::now();
    let generation = config.generation;
    let mut state = State::default();
    state.s.writer_alive = 1;
    let shared = Arc::new(Shared {
        config,
        origin,
        state: Mutex::new(state),
        wake: Condvar::new(),
        ended: Condvar::new(),
    });
    shared.offer(generation, "lifecycle", 64, Some(&|out| out.extend_from_slice(b"\"state\":\"active\"")));
    let writer = Writer {
        shared: Arc::clone(&shared),
        fd,
        buffer: Vec::with_capacity(2 * SPILL),
        batch: Batch::default(),
        previous: [b'0'; 64],
        since_flush: 0,
        oldest: origin,
        batch_first: origin,
        os_writes: 0,
        bytes_written: 0,
    };
    // Writer has no Drop, so a failed spawn leaves the descriptor with the caller.
    let handle = Builder::new().name("pb-capture".into()).spawn(move || writer.run(header))?;
    Ok(PbEngine { shared, writer: Mutex::new(Some(handle)) })
}

#[no_mangle]
pub extern "C" fn pb_abi_version() -> u32 {
    1
}

#[no_mangle]
pub extern "C" fn pb_engine_name() -> *const c_char {
    b"rust\0".as_ptr().cast()
}

/// # Safety
/// See include/pb_capture.h. The same applies to every function below.
#[no_mangle]
pub unsafe extern "C" fn pb_engine_start(config: *const PbConfig, out: *mut *mut PbEngine) -> c_int {
    if out.is_null() {
        return EINVAL;
    }
    // SAFETY: out is non-null and writable by contract.
    unsafe { *out = std::ptr::null_mut() };
    // SAFETY: config is null or valid by contract.
    let Some(raw) = (unsafe { config.as_ref() }) else {
        return EINVAL;
    };
    let result = catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: the pointers are valid by contract.
        let Some((config, header)) = (unsafe { read_config(raw) }) else {
            return Err(io::Error::from_raw_os_error(EINVAL));
        };
        // SAFETY: F_GETFD only inspects the descriptor.
        if unsafe { fcntl(raw.fd, F_GETFD) } < 0 {
            return Err(io::Error::last_os_error());
        }
        start(config, header, raw.fd)
    }));
    match result {
        Ok(Ok(engine)) => {
            // SAFETY: as above.
            unsafe { *out = Box::into_raw(Box::new(engine)) };
            0
        }
        Ok(Err(error)) => error.raw_os_error().filter(|code| *code > 0).unwrap_or(EIO),
        Err(_) => EIO,
    }
}

#[no_mangle]
pub unsafe extern "C" fn pb_engine_offer(engine: *mut PbEngine, generation: u64, sample: *const PbSample) -> c_int {
    // SAFETY: both pointers are null or valid by contract.
    let (Some(engine), raw) = (unsafe { (engine.as_ref(), sample.as_ref()) }) else {
        return 0;
    };
    // SAFETY: the sample's string pointers are valid by contract.
    let sample = raw.and_then(|raw| unsafe { Sample::read(raw) });
    let admitted = match &sample {
        Some(s) => {
            // One input byte becomes at most six output bytes.
            let room = 6 * (s.boot_id.len() + s.symbol.len() + s.source.len()) + 512;
            engine.shared.offer(generation, "sample", room, Some(&|out| s.encode(out)))
        }
        None => engine.shared.offer(generation, "sample", 0, None),
    };
    c_int::from(admitted)
}

#[no_mangle]
pub unsafe extern "C" fn pb_engine_request_stop(engine: *mut PbEngine, cancel: c_int) {
    // SAFETY: null or valid by contract.
    let Some(engine) = (unsafe { engine.as_ref() }) else { return };
    let mut state = lock(&engine.shared.state);
    if state.s.writer_alive != 0 {
        state.s.closed = 1;
        state.s.cancelled |= u32::from(cancel != 0);
        engine.shared.wake.notify_all();
    }
}

#[no_mangle]
pub unsafe extern "C" fn pb_engine_join(engine: *mut PbEngine, timeout_ns: i64, record_timeout: c_int) -> c_int {
    // SAFETY: null or valid by contract.
    let Some(engine) = (unsafe { engine.as_ref() }) else { return 1 };
    let shared = &engine.shared;
    let mut state = lock(&shared.state);
    if let Ok(timeout) = u64::try_from(timeout_ns) {
        state = shared
            .ended
            .wait_timeout_while(state, Duration::from_nanos(timeout), |state| state.s.writer_alive != 0)
            .unwrap_or_else(PoisonError::into_inner)
            .0;
    } else {
        state = shared
            .ended
            .wait_while(state, |state| state.s.writer_alive != 0)
            .unwrap_or_else(PoisonError::into_inner);
    }
    if state.s.writer_alive != 0 {
        if record_timeout != 0 && state.s.shutdown_error == 0 {
            state.s.shutdown_error = if state.s.pending != 0 { DRAIN_TIMEOUT } else { CLEANUP_TIMEOUT };
        }
        return 0;
    }
    drop(state);
    // The writer only releases its lock after this point, so this is brief.
    let mut writer = lock(&engine.writer);
    if let Some(handle) = writer.take() {
        let _ = handle.join(); // run() reports every failure through the status.
    }
    1
}

#[no_mangle]
pub unsafe extern "C" fn pb_engine_status(engine: *mut PbEngine, out: *mut PbStatus) {
    // SAFETY: both pointers are null or valid by contract.
    if let (Some(engine), Some(out)) = unsafe { (engine.as_ref(), out.as_mut()) } {
        *out = lock(&engine.shared.state).s;
    }
}

#[no_mangle]
pub unsafe extern "C" fn pb_engine_destroy(engine: *mut PbEngine) -> c_int {
    // SAFETY: null or valid by contract.
    let Some(borrowed) = (unsafe { engine.as_ref() }) else { return 0 };
    if lock(&borrowed.writer).is_some() {
        return EBUSY;
    }
    // SAFETY: created by Box::into_raw, joined, and unused after this call.
    drop(unsafe { Box::from_raw(engine) });
    0
}
