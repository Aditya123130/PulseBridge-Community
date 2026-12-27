# V8.5 stage A3: allocation architecture

## The confirmed problem

The only steady-state allocations of the runtime's threads were the capture engine's queue buffers growing while a
record was encoded on the acquisition thread ([baseline](V85_A3_ALLOCATION_BASELINE.md)). Nothing else needed
changing, so A3 changes only that.

## The change (smallest that resolves it)

| Element | Before (A2) | After (A3) |
|---|---|---|
| Queue buffers (`incoming_`, `outgoing_`, two `std::string`, swapped by the writer) | Grew on demand by doubling; an allocation failure while encoding was caught and reported as `BYTE_LIMIT` | **Reserved once in `pb_engine_start`** to `min(max_pending_bytes, max_pending_records × max_record_bytes) + max_record_bytes` each; never grow |
| Encoding of a record | Appended to the `std::string`, which could allocate | Through `Bounded`, a non-allocating writer over the reserved buffer: bytes beyond the capacity are **counted, not stored**; `noexcept` |
| Record that does not fit | — | Its counted length exceeds `max_record_bytes`, so admission refuses it as `RECORD_LIMIT`, and its partial bytes are removed (`discard`) before anything can see them |
| Size and logical-index vectors | Reserved to `max_pending_records` (A1) | Unchanged |
| JSON helpers (`native/json.h`) | Took `std::string&` | Templates over the output type, using only `push_back` and `append(const char*, size_t)`; with `std::string` they behave as before |

Not added, by the roadmap's rule to reject what evidence does not support: no custom allocator, no memory pool, no
size classes, no lock-free queue, no new thread. The queue is still the A1 double buffer under one mutex, which has
one producer and one consumer and swaps whole batches; a lease scheme with generations would only add states.

## Ownership

| Resource | Owner | Lifetime |
|---|---|---|
| Queue buffers, size and index vectors | The engine (`pb_engine`) | `pb_engine_start` to `pb_engine_destroy`; reserved once |
| `incoming_` | The producer (acquisition thread) under the engine mutex | Swapped with `outgoing_` by the writer under the mutex |
| `outgoing_` | The writer thread, outside the mutex | Cleared (capacity kept) after it is written |
| Encoder `Bounded` | The offering call, on the stack | One `pb_engine_offer` |
| Line, footer and output buffers of the writer | The writer | Reserved in start (A1) |
| Capture file descriptor | The caller until start succeeds, then the engine | Closed by the writer at the end |

There are no leases, so no stale lease, no duplicate ownership and no generation counter are possible: a buffer is
always owned by exactly one side, and the swap is the only transfer, under the mutex.

## Errors stay explicit

Every refusal fails the capture with a primary error and stops admission, as in A2: `RECORD_LIMIT`, `QUEUE_LIMIT`,
`BYTE_LIMIT`, `FILE_LIMIT`, `INVALID_RECORD`. Nothing is dropped silently: the refused record is counted in `rejected`,
and the acquisition keeps running (a capture failure is not fatal to the session, A1). A start that cannot reserve
fails with an out-of-memory start error and leaves the file descriptor with the caller.

**Behaviour change:** in A2 a capture whose buffers could not grow failed during the session with `BYTE_LIMIT`; in A3
the same shortage makes **start** fail. This is earlier and explicit, but a configuration near the maximum
(512 MiB of address space, see [memory bounds](V85_A3_MEMORY_BOUND_ANALYSIS.md)) may now be refused at start on a
system with strict overcommit (`vm.overcommit_memory=2`) where it used to start. The defaults reserve 16.1 MiB of
address space, of which only touched pages become resident.
