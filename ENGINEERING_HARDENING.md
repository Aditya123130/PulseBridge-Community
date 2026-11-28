# Community runtime hardening

The dashboard defaults to 127.0.0.1. It has no authentication or TLS. Binding a
non-loopback address is suitable only for a deliberately trusted network with
appropriate firewall controls. Do not expose it as a public service. Host
headers do not authenticate clients, and synthetic telemetry can still contain
local device paths and operational information.

The dashboard permits eight request workers and a backlog of eight connections.
It accepts one HTTP request per connection, caps lines at 4096 bytes, aggregate
headers at 16384 bytes, and header lines at 34 including request and terminator.
Transfer-Encoding and nonzero/ambiguous Content-Length are rejected. Header
reception has a two-second absolute deadline and at most one-second individual
socket waits. Response writes have a two-second absolute deadline. Snapshot
JSON is cached for 100 ms and limited to 256 KiB. Overload closes new clients;
it does not queue unbounded workers or promise availability to every client.

Shutdown interrupts active sockets and waits at most two seconds for request
workers. The telemetry shutdown_incomplete flag identifies a worker still
blocked in non-network code. The server cannot safely cancel an arbitrary
Python callback or an indefinitely stalled filesystem operation.

Output consumers own final resource closure, including when a bounded receiver
join expires before the consumer recovers. Ownership checks preserve a newer
event sink. A permanently blocked filesystem/terminal writer may remain a daemon
until the operating system releases it; streams are not closed underneath an
active writer. PTY fixture writes are nonblocking, handle partial writes and
check cancellation while waiting for a reader.

Run application type checks with python -m pyright after installing .[quality].
The checked configuration targets Python 3.10 and covers all pi modules in basic
mode, with explicit wire, analysis, recording and parsed CLI schemas. It is not
a claim of strict typing for every internal dictionary or external JSON input.
No blanket type-error suppression is configured.

Run native firmware sanitizers with:
python tools/native_sanitizers.py --out /tmp/pulsebridge-native-results
These compile the actual sketch with test-only Arduino shims. Real ESP-IDF/
Arduino core builds and physical board operation are separate validation gates.
