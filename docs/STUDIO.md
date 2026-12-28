# PulseBridge Studio — local research interface

Studio is an opt-in local interface over the existing synchronous SDK. It preserves
the legacy dashboard and CLI; it adds no runtime dependency, firmware/protocol
change, external service, trading or automatic remediation.
Studio was introduced in V8.3 and is included in the published V8.4.0 release. For the
qualification scope, see [V8.4 status](V84_STATUS.md). Since V8.5 the version labels come from
the `software` field of the status response, which the server reads from `pi/version.py`.
Studio does not report release or qualification status; it names a development build as
unreleased and not qualified.

## Start and trust boundary

```sh
python -m pulsebridge.studio --capture-root /absolute/operator/capture-directory --backend simulator --port 8081
```

The launcher connects at once. `--no-connect` waits for the page instead. `--engine python|native`,
`--profile` and `--rate` choose the first session; the page can close it and open another one.
An engine that is not installed is refused, never replaced: the launcher then exits with code 2.

The existing directory is mandatory. The launcher prompts securely for a32–256
character URL-safe operator token; it never prints or stores it. The same token
is entered in the page and retained only in browser memory. Open the displayed
`http://127.0.0.1:PORT` URL. `localhost` aliases and non-loopback binds are not
accepted. Serial acquisition is optional through `--backend serial --serial-port
DEVICE`; a simulator is explicitly labeled and does not establish hardware results.
The CLI owns its Client; an embedded StudioBroker never closes a caller's Client.

Directory-FD anchored no-follow evidence access currently requires POSIX support.
WSL/Linux is the qualified local environment; unsupported platforms reject startup
rather than falling back to insecure path resolution. Root-directory ancestors
and files are selected by the trusted operator, not a browser. Do not expose this
server through proxies, public hosting, LAN forwarding or shared multiuser cloud
services. A public repository does not authorize a public runtime service.

The operator token authorizes this local instance. Each page receives a separate
opaque browser-session capability, not an evidence identity. Both are required for
status/actions. There are no cookies, CORS grants, query tokens, token persistence,
arbitrary filesystem routes, uploads, executable rules, export API or shell calls.
Another process running as the same OS user remains inside the trusted-local
boundary; this is not an OS sandbox or authenticated remote multiuser service.

## The seven workspaces (V8.5)

| Workspace | What it shows and does |
|---|---|
| Session workspace | Connect and disconnect, simulator or serial, engine, profile and rate; state, identity, the configuration in use, what this server can do |
| Live signal lab | Accepted records per second, request latency, movement; window, move back, a pause of the display only, the same values as a table |
| Protocol inspector | Frame checks (CRC, sequence, boot, timeouts), the newest accepted records with filter and export, the event log |
| Performance lab | Stage times T0 to T5, one stage as a histogram, queues, CPU and memory of the server process, writer and viewer accounting, percentiles |
| Capture and replay | Start and stop a recording, verify, prepare, play at recorded speed, step, advance; replay outputs |
| Experiment builder | Paired comparison on the simulator, seeded fault campaigns, kept results, comparison and export |
| Diagnostics and settings | Problems with a next step, commands, findings, theme, diagnostic bundle, limits and qualification |

`Ctrl+K` searches workspaces and commands. All of it works with the keyboard alone.

**Sessions.** The launcher's Studio owns one session at a time and never reconnects by itself: a failed
session shows its error, and you connect again. With the Python engine a device that
disappears is shown as "link lost" while the engine goes on trying; with the native engine the session fails. Serial ports are limited to those the server found and
the one given at the start. A second command while one is pending is refused (`runtime_busy`). An
embedded `StudioBroker(client, ...)` only watches the caller's session; it offers no session control.

**Recordings.** Studio names each file and writes it only into the capture directory, with the default
policy (batches of 16) or the one you choose. `immediate` keeps its meaning and its higher CPU cost. "On
disk: not confirmed" stays until a stop that also forces the file to disk has ended. The catalog keeps
64 files (scan limit 256) and refreshes when a recording ends. File names are labels, not
browser-supplied paths. Modified or replaced entries are rejected as stale.

**What a missing number means.** A value that was not measured is `null` with a reason, and the page
says "Unavailable". It is never zero. A percentile needs enough records: 20 for p95, 100 for p99, 1,000 for p99.9.
Stage percentiles are upper limits of buckets that double in width. The session stages time one record
in 17 with the Python engine. T0 is the return of the host read that completed the reply, not the
arrival of a byte on a wire. T5 is the end of the final sync, once per file.

**Four kinds of loss, never added together.** *Not shown*: the viewer queue was full. *Page fell behind*:
this page did not fetch a record in time. *Not recorded*: the recording misses data. *Rejected replies*:
the frame checks refused it. The first two change only the picture, never the recording.

**Paired comparison.** Short runs in random order within each pair, whole-process CPU, 95 %
bootstrap interval. The result is labelled exploratory and is not a qualification. Every run is kept
and can be downloaded, also the unusable ones.

**Diagnostic bundle.** One JSON file with the last snapshot, findings and events. Tokens, recording
names and serial port names are left out.

Strict CaptureReader v1 verification reads a private stable copy. Incomplete input
does not mean corruption; invalid input does not permit partial replay. Recovery
does not run automatically, and recovery status is not guessed from a filename.
Summary fields unavailable in the current SDK remain unavailable; no timestamps,
device origin, temperature or physical latency are fabricated. Integrity hashes
are not authentication. Original evidence is never rewritten.

## Interface conventions

Every state shown with colour (connection, experiment, capture verification,
finding severity) is also written as text. The findings filter covers the retained page of eight
findings; it does not search other pages or the server. Each finding's evidence JSON can be copied;
if the clipboard is unavailable, the page says so. A plot leaves a gap where nothing was measured. It is
read with the pointer or, once focused, with the arrow keys, and each one has a table.

The page states are: locked, loading, disconnected, pending, failed, live, stale, paused and empty. A
stale page keeps the last values, says they are not live and holds back commands.

## Version-one local HTTP contract

Static allowlist: `/`, `/studio`, `/studio.css`, `/studio.js` and its modules `/studio-common.js`,
`/studio-evidence.js`, `/studio-plots.js`, `/studio-runtime.js`, `/studio-table.js`. There are only four
API routes. All JSON responses have `schema_version:1`, `ok:true,data:...` or
`ok:false,error:{code:...}` with a non2xxstatus. No raw exceptions, paths or secrets
are returned or logged. Encoded response limit128KiB includes the envelope.

- `POST /api/studio/v1/session`, body `{}`, operator Bearer header, exact Host and
  same-origin Origin. Returns scoped session_token/browser_id/lease_seconds.
- `GET /api/studio/v1/status?offset=N`, operator Bearer and X-Studio-Session. Offset
  is canonical integer0–1024. Supplied Origin must match; absent Origin is allowed
  only on an authenticated GET. Returns acquisition, events, capture inspection,
  experiment, last16outputs,8findings, separate diagnostic accounting, limits and
  unavailable/error states, plus `software` (version, development flag) and `engines`
  (installed in the server process, or null if the probe fails; V8.5). It touches a120second finite browser lease.
- `GET /api/studio/v1/runtime?after=N[&records=N][&timing=0|1]` (V8.5; no `records`, no records in the answer; `timing=0`, no time
  distributions, which are then `not_requested`), the same credentials as status. One session
  snapshot, shared by all pages and taken once a second (once in five seconds after no page asked for ten): a sequence number, monotonic and wall times,
  age and a stale mark, session, recording, comparison, commands, and the history after `after`. The
  server keeps 300 snapshots and 512 records; one answer holds at most 60 and 100. The distributions are read from the session only
  while a page asks for them; the session measures them all the time.
- `POST /api/studio/v1/action`, the same two credentials and same-origin Origin,
  body `{request_id,action,arguments}`. Request ID is1–128 printable ASCII. Commands
  are inspect/prepare/start/step/advance/play/pause/resume/read/cancel/close/compare/export_result/logout
  and, for the session that Studio owns, connect_options/connect/disconnect/record_start/record_stop/
  experiment_run/experiment_result/cancel_command. A session command returns at once; its end is in `commands`.

Inspect arguments: `{capture_id}`. Prepare: `{capture_id,campaign:null|mapping}`.
Every experiment control requires its exact current `experiment_id`; advance also
requires canonical uint64 logical_ns. Logout takes `{}`. Unknown fields reject.
Server typed campaign checks enforce supported models, seed, probability, ranges
and bounds. Exact uint64seed/time and signed int64delta accept canonical decimal
strings; booleans, floats, repeated minus, leading zeros and overflow reject.

POST body limit16KiB, canonical single Content-Length, application/json, no
Transfer-Encoding, duplicate headers/JSONkeys or NaN/Infinity. Header/body absolute
deadline2seconds, finite socket intervals, one-request connections,8workers and
backlog8. The request line and headers are read by a small strict parser: HTTP/1.0 or
1.1, one field a line, no folded lines. Workers start when they are needed, stay for later
requests and end with the server. Without a request the server wakes every two seconds. Authorization uses constant-time comparison. Exact numeric Host and
Origin checks defend the scoped local contract; CSP permits only bundled same-
origin assets and no inline script. Rendering uses textContent, not untrusted HTML.

Successful request IDs cache16responses per page. At most256unique ordinary
commands per session; reusing an evicted ID rejects rather than replaying its side
effects. Failed attempted IDs also cannot be replayed silently; inspect actual
state and use a new ID. Cleanup cancel/close/logout remain available when the
ordinary command budget is exhausted, as do disconnect, record_stop and cancel_command. Cleanup actions are owner-fenced and can be
retried with new IDs. Reopen a page session to obtain a new ordinary command budget.
Only one request can own a page at a time; concurrent requests reject409.

## Ownership, lifecycles and cleanup

At most4browser sessions own at most4experiments globally. Every browser has an
independent SDK event subscription(capacity16), diagnostic owners, command ledger,
inspection result and bounded output history. Another browser's experiment ID or
a delayed ID from a previous experiment cannot target a replacement.

Rooted catalog snapshots retain4global copy slots, including returned copies and
failed cleanup. A private duplicated directory FD anchors each copy independently
of root close/reuse. Source identity is checked before/after copy; source/target
descriptors close before successful ownership transfer. Cleanup failures retain
resources and reject further work when bounds are exhausted. Catalog sweep retries
failed cleanup without closing a healthy returned snapshot still owned by SDK work.
Explicit catalog close stops admission and claims completed copies at the same
lock boundary. A copy already in flight can finish using its duplicated
directory descriptor. That close reports pending cleanup and leaves the copy
to its holder. A later explicit close may reclaim completed copies. The broker
retires its snapshot holders before closing the catalog.

Each replay uses ReplayConfig(max_records10000,pending32records/1MiB) and32MiB
reader input limit. Campaigns additionally cap source/affected10000, outputs50000,
targets256 and duplication extras4; tighter caller limits remain tighter. Prepare
has a1second finite SDK wait; bounded controls/close0.5second; read polls up to8
available outputs with timeout0. A timeout reports pending/retained ownership,
never fabricated completion. SDK read/step must actually exhaust input; reaching
an expected count alone cannot set complete. All-omission can complete with zero
outputs. `play` (V8.5) follows the recorded times at 0.25, 1, 4 or 16 times the speed while the page is open.
If the page or the recording is too dense, playback gets slower and says so; it never skips a record. The
clock only goes forward. There is no raw UART/partial replay or new fault model.

Expiry/logout/server shutdown mark an owner closing before cancellation. In-flight
work retains references; late completion cannot resurrect the closed session.
Shutdown reports pending_sessions/pending_cleanup/incomplete and can be retried.
The launcher keeps the broker alive and waits for cooperative cleanup; a stuck
filesystem may therefore delay exit. Finite waits do not terminate arbitrary IO.
No unrelated Client/capture is closed by an embedded broker. Ctrl-C completes a running
recording and closes the session. A hard process kill, and also SIGTERM, is outside graceful cleanup guarantees:
the recording then has no completion mark.

## Bounded evidence and diagnostics

Last16output projections keep at most8payload keys and128characters per string.
Symbol/movement/index/state are prioritized; omitted structure/fields set an
explicit truncated flag. Original payload and derived payload remain separate.
Original capture/session/generation/sequence/time, derived copy/campaign identity
and transformation are preserved. No projection is exported as an authentic new
capture. Integers outside JavaScript's safe range serialize as decimal strings;
the browser never converts full uint64controls through Number.

Live diagnostic owner:32findings/32sources; each experiment:32findings/1source.
Combined retention64, page8. New experiments explicitly retire/count their previous
findings without resetting live diagnosis. Closed experiment findings remain until
replacement. Missing acquisition evidence is evaluated as unknown, not healthy.
Rule evidence does not establish a physical root cause or calibrated confidence.
Source counters S, planned outputs P, delivered/discarded/pending populations and
retired/evicted diagnostic histories are never combined into one fake count.

Events are generation-scoped SDK subscriptions. If acquisition restarts, old
subscription events remain explicitly identified by their original session and
generation; Studio does not silently relabel old events as new-generation evidence.

The browser retains at most300snapshots, 2,000records, 256events and16output cards, has one outstanding
request,1second scheduled poll (0.25second while a command or playback runs, 5seconds in a
hidden tab) and6second abort deadline. It asks for records only while the Protocol inspector is
open, for time distributions only while the Performance lab is open or a bundle is saved, and for the larger status answer when a list can have changed, else every fifth poll. Failed requests retain
last observations with stale/error presentation and disable unsafe controls. Refresh
requires authentication; pagehide clears secrets and back-cache restoration locks
the view. Expiry handles disconnected pages; unload does not promise synchronous
network cleanup. A page that goes away asks to be signed out, which frees one of the four places; if that
request does not arrive, the lease ends after 120 seconds. Diagnostic disclosure state/focus survive ordinary refreshes.

Encoded bytes are not a process-RSS ceiling. Python counters grow logarithmically;
runtime/browser resources are measured separately. No approved Studio performance
SLA exists. Capture overhead30.8293%throughput/+49.3303%CPU and no-fault framework
26.42%throughput/+36.20%CPU are different preserved workloads, not additive. Major
optimization staysV8.4. Large diagnostic snapshot cost informed bounded paging;
do not insert1024findings directly into the legacy256KiB HTTP cache.

## Qualification boundaries

Local regression, real Chromium interactions, negative security tests, semantic
mutation probes and30minute campaign evidence are reported separately. No physical
Raspberry Pi/ESP32, integrated hosted, ARM64 or8/24/72hour qualification is inferred.
The three Studio browser test files run in Chromium and in Firefox; WebKit is not tested. This is not a full WCAG
certification. Current dependency-alert status requires separate exact-source evidence; local
pip-audit/Bandit/CodeQL results do not establish inaccessible alert clearance.

V8.4.0 performance acceptance and physical qualification are deferred; see
[V8.4 status](V84_STATUS.md).

## Phase7 research closure extension

The Experiment builder retains at most4 owner-scoped research results
and expose actual comparison and fixed-name JSON/evidence downloads. These use
the existing authenticated action route with the same request/response limits.
Artifacts larger than40KiB reject without truncation. Capture record export and
large evidence verification remain CLI/SDK operations. A browser download request
is not proof of disk persistence. See [RESEARCH.md](RESEARCH.md) for contracts,
clock/population limitations, exclusive exports and cooperative ownership.
