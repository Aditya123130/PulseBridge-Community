# V8.5 stage A0: owner approval record

The owner decided the two items that blocked A0 on 2026-12-21, in the instruction titled "PulseBridge
Community V8.5 — A0 Owner Approval and Stage A1 Implementation". This file records those decisions
and their limits. It adds none.

## Decision 1: native runtime architecture — approved

Approved from the [native runtime ADR](V85_A0_NATIVE_RUNTIME_ADR.md):

- the standalone C++20 runtime and its new C interface;
- the native Linux serial transport architecture (built in stage A2);
- the proposed resource budgets and benchmark workloads;
- native-first development of the internal data plane;
- the Python SDK as reference implementation and compatibility layer.

Conditions: the existing public interfaces, the capture format and the Python default stay as they
are. The approval does **not** cover changing the default engine, breaking an existing interface,
merging, or releasing V8.5.

## Decision 2: median latency cost of batching — accepted until stage A4

The owner accepts, provisionally, a rise of the median host-path latency from about 128 µs to about
143 µs with the Python capture engine at 3,000 events/s.

- This is a **temporary, accepted trade-off**. It is not a resolved performance improvement.
- V85-D22 stays in the [defect register](V85_DEFECT_REGISTER.md) as a performance obligation of
  stage A4.
- Batching is not to be reverted to improve this one metric at the expense of the mandatory
  throughput budget.

## Authorized for stage A1

A0 approval documents; the A1 implementation; local commits; justified defect corrections; full
regression and qualification; non-force pushes to the V8.5 development branch; GitHub-hosted CI on
free infrastructure.

## Not authorized

Merging into main; changing the default engine; breaking public APIs or capture formats; force
pushes; release tags or publication; PyPI publication; V8.3.1 maintenance; V8.6 development; Rust;
repository settings changes; paid infrastructure; destructive storage cleanup; starting A2 before
the A1 acceptance review.

## Still open from before

Endurance runs E2 and E3, a file-system check of the Ubuntu disk, and every merge, tag, release or
wiki step remain the owner's decisions.
