// What the page shows of the runtime snapshots: session, live plots, stages, recording, losses.
import {$, cells, count, duration, element, explain, fixed, known, pairs, pill, rows, text, tone, write} from "/studio-common.js";
import * as plots from "/studio-plots.js";
import * as table from "/studio-table.js";

const HISTORY = 300;
export const model = {view: null, points: [], after: 0, records: 0, boot: "", behind: 0, unread: 0, reading: false, frozen: null, record: null, missed: 0};

export function reset() {
  Object.assign(model, {view: null, points: [], after: 0, records: 0, boot: "", behind: 0, unread: 0, reading: false, frozen: null, record: null, missed: 0});
  table.clear();
  plots.forget();
}

/** Take one answer in. `rows` tells whether records were asked for. Returns true if the server has more history. */
export function accept(view, rows) {
  if (!view || view.schema_version !== 1 || !Array.isArray(view.history) || !Array.isArray(view.records) || !view.session) throw new Error("invalid_response");
  if (model.boot !== view.boot) {  // Another server process: its numbers start again.
    if (model.boot) reset();
    model.boot = view.boot;
  }
  if (model.after > view.sequence || model.records > view.records_total) {
    model.after = model.records = 0;
    return true;
  }
  const points = view.history.map(point => ({...point, at: Number(BigInt(point.taken_ns) / 1000000n), key: point.session}));
  if (points.length) model.after = points[points.length - 1].number;
  model.points = model.points.concat(points).slice(-HISTORY);
  if (rows) {
    model[model.reading ? "behind" : "unread"] += view.records_lost;  // Records that nobody wanted to see are not a delay.
    model.records = view.records_total;
    table.add(view.records, model.unread);
  }
  model.reading = rows;
  model.missed += view.history_lost;
  model.view = view;
  return view.history_more;
}

const modes = {none: "No session", simulation: "Simulator", live: "Live hardware", unknown: "Unknown source"};
const tones = {open: "success", connecting: "active", closing: "active", failed: "error", cleanup_incomplete: "error", disconnected: "neutral", closed: "neutral"};
const engines = {python: "Python", native: "Native C++"};
const engine = value => engines[value] ?? text(value);
export const isOpen = () => model.view?.session.state === "open";

function render() {
  const {view} = model, {session, telemetry, recording} = view, counters = telemetry.counters ?? {};
  const missing = name => telemetry.unavailable?.[name]?.replaceAll("_", " ") ?? telemetry.unavailable?.all?.replaceAll("_", " ") ?? "not reported";
  const last = model.points[model.points.length - 1];
  const rate = isOpen() ? last?.rate : null;

  const lifecycle = session.error === "link_lost" ? "link lost" : session.state.replaceAll("_", " ");
  write("top-session", lifecycle);
  tone($("top-session"), session.error === "link_lost" ? "warning" : tones[session.state] ?? "neutral");
  write("top-mode", modes[view.mode] ?? view.mode);
  write("top-engine", session.engine ? engine(session.engine) : "None");
  write("lifecycle", lifecycle);
  write("source-kind", view.mode === "simulation" ? "software_fixture · SIMULATED" : modes[view.mode] ?? view.mode);
  write("delivered", count(counters.samples));
  write("rate-latest", fixed(rate));
  const queue = telemetry.queue;
  write("queue-overview", queue ? `${queue.queued} / ${queue.capacity}` : "Unavailable");
  const progress = recording?.detail?.progress;
  write("recording-overview", recording ? recording.state.replaceAll("_", " ") : "None");
  write("recording-overview-note", progress ? `${count(progress.written)} records written` : "No recording in this session");

  const failure = session.error ? explain(session.error) : null;
  pairs("acquisition-identity", {
    state: lifecycle, error: failure ? failure.problem : "none", next_step: failure ? failure.help : "none",
    session_id: [session.session_id, "no session"], generation: [session.generation, "no session"],
    connected: session.connected === null || session.connected === undefined ? [null, "no session"] : session.connected ? "yes" : "no",
    last_sample: known(telemetry.last_sample_age_ns) ? `${duration(telemetry.last_sample_age_ns)} before the snapshot` : [null, missing("last_sample_age_ns")]});
  const options = session.options;
  pairs("session-options", options ? {
    source: options.backend === "simulator" ? "simulator" : "serial device", port: options.port, engine: engine(session.engine), profile: options.profile,
    rate: options.rate === null ? "default of the profile" : options.rate === 0 ? "without pause" : `${options.rate} / s`,
    timeout: `${options.timeout} s`, threshold: options.threshold, board_profile: options.board_profile, baud: options.baud,
    data_plane: [session.data_plane, "not reported by this engine"]} : {configuration: [null, "no session"]});

  const absent = [null, missing("error_counters")];
  pairs("protocol-counters", {requests: [counters.requests, missing("counters")], accepted_samples: [counters.samples, missing("counters")],
    crc_errors: counters.crc_errors ?? absent, format_errors: counters.format_errors ?? absent, stale_replies: counters.stale_replies ?? absent,
    duplicate_sequences: counters.duplicate_sequences ?? absent, sequence_gaps: counters.sequence_gaps ?? absent,
    boot_changes: counters.boot_changes ?? absent, timeouts: counters.timeouts ?? absent, io_errors: counters.io_errors ?? absent});
  pairs("queue-details", queue ? {waiting: queue.queued, capacity: queue.capacity, highest: queue.high_water, offered: queue.offered,
    taken_by_studio: queue.delivered, not_shown: queue.dropped, discarded_at_close: queue.discarded,
    refused: [queue.refused, "not reported by this engine"], oldest: known(queue.oldest_age_ns) ? duration(queue.oldest_age_ns) : [null, "nothing waits"]} : {queue: [null, missing("queue")]});
  renderRecording(recording, progress);
  renderLosses(queue, counters, progress, missing);
  renderProblems(view);

  const lost = progress ? progress.rejected + progress.failed + progress.discarded : null;
  write("bar-state", `${lifecycle} · ${modes[view.mode] ?? view.mode}`);
  write("bar-rate", known(rate) ? `${fixed(rate)} records/s` : "");
  write("bar-recording", recording ? `Recording ${recording.state.replaceAll("_", " ")}${lost ? ` · ${count(lost)} not recorded` : ""}` : "Not recording");
  write("bar-losses", `Not shown ${count(notShown(queue))} · page fell behind ${count(model.behind)}`);
  write("bar-display", model.frozen ? "Display paused" : "");
}

function renderRecording(recording, progress) {
  const state = recording?.state ?? "none";
  pill("recording-state", recording ? state.replaceAll("_", " ") : "None", recording?.error || state === "failed" ? "error" : state === "recording" || state === "active" ? "success" : recording ? "active" : "neutral");
  if (recording?.final && recording.complete === true) tone($("recording-state"), "success");
  const detail = recording?.detail;
  pairs("recording-details", recording ? {
    file: recording.name, error: recording.error ? explain(recording.error).problem : "none",
    engine: recording.engine ? `${engine(recording.engine)} (asked: ${recording.engine_requested})` : [null, "not started"],
    policy: recording.policy ? `${recording.policy}${known(recording.batch_records) ? `, ${recording.batch_records} records` : ""}` : [null, "not started"],
    durability: recording.durability ?? [null, "not started"], size_limit: known(recording.limit_bytes) ? `${recording.limit_bytes / 1048576} MiB` : [null, "not started"],
    finished: recording.final ? recording.complete === true ? "yes, complete" : "yes, not complete" : "no",
    on_disk: progress ? progress.durable ? "yes, synced" : "not confirmed" : [null, "not started"]} : {recording: [null, "none in this session"]});
  pairs("writer-details", progress ? {
    offered: progress.offered, admitted: progress.admitted, written: progress.written, handed_to_the_system: progress.flushed,
    waiting: progress.pending, highest_waiting: progress.high_water_records, waiting_bytes: progress.pending_bytes,
    oldest_waiting: known(progress.oldest_pending_ns) ? duration(progress.oldest_pending_ns) : [null, "nothing waits"],
    not_recorded: progress.rejected + progress.failed + progress.discarded, under_pressure: progress.under_pressure ? "yes" : "no",
    pressure_episodes: progress.pressure_episodes, writer_running: progress.writer_alive ? "yes" : "no",
    forced_to_disk: known(detail?.stage_timing?.sync_ns) ? duration(detail.stage_timing.sync_ns) : [null, "only when stopping, if chosen"]} : {writer: [null, "no recording"]});
}

/** Passed over while the viewer queue was full, or left in it when the session closed. */
const notShown = queue => queue ? queue.dropped + queue.discarded : null;

function renderLosses(queue, counters, progress, missing) {
  const rejected = ["crc_errors", "format_errors", "stale_replies", "duplicate_sequences"].map(name => counters[name]);
  pairs("inspect-losses", {
    not_shown: queue ? count(notShown(queue)) : [null, missing("queue")],
    page_fell_behind: count(model.behind),
    not_recorded: progress ? count(progress.rejected + progress.failed + progress.discarded) : [null, "no recording"],
    rejected_replies: rejected.every(known) ? count(rejected.reduce((sum, item) => sum + item, 0)) : [null, missing("error_counters")]});
}

function renderProblems(view) {
  const signature = `${view.boot}:${view.problems_total}:${view.commands.map(item => item.state).join()}:${view.commands.at(-1)?.request_id}`;
  if ($("problem-rows").dataset.signature === signature) return;
  $("problem-rows").dataset.signature = signature;
  write("problem-note", view.problems_total ? `${view.problems.length} of ${view.problems_total} problems kept, newest first.` : "No problems reported.");
  rows("problem-rows", view.problems.slice().reverse().map(item => {
    const {problem, help} = explain(item.code);
    return cells([item.number, item.area.replaceAll("_", " "), problem, help], [1, 2, 3]);
  }), 4, "No problems reported. This does not prove that everything works.");
  rows("command-rows", view.commands.slice().reverse().map(item => cells(
    [item.action.replaceAll("_", " "), item.error ? `${item.state}: ${explain(item.error).problem}` : item.state, item.request_id], [0, 1])), 3, "No session commands yet.");
  const command = view.commands.at(-1);
  pairs("inspect-command", command ? {command: command.action.replaceAll("_", " "), state: command.state, error: command.error ? explain(command.error).problem : "none", request: command.request_id} : {command: [null, "none yet"]});
}

export function chosen(record) {
  model.record = record;
  if (!record) return;
  const host = element("dl");
  host.id = "inspect-record-list";
  $("inspect-record").replaceChildren(host);
  pairs("inspect-record-list", {number: record.number, symbol: record.symbol, movement: `${text(record.movement_pct)} %`, source: `${record.source} (${record.source_kind})`,
    boot: record.boot_id, sequence: record.sequence, request: record.request_id, nonce: record.nonce, generation: record.generation,
    request_latency: `${text(record.latency_us)} µs`, request_started_ns: record.request_started_ns, received_ns: record.received_ns, processed_ns: record.classified_ns});
}

const names = {exchange: "Request and reply", host: "Host work", lateness: "Later than planned", validate: "T0–T1 check frame", process: "T1–T2 process",
  accept: "T2–T3 admit", queue_wait: "T3 to writer", write: "T3–T4 written", flush: "T3 to system"};
const order = Object.keys(names);

function stages() {
  const {telemetry, recording} = model.view;
  const all = {...telemetry.timing?.stages, ...recording?.detail?.stage_timing?.stages};
  return order.filter(name => all[name]).map(name => ({name: names[name], mean: all[name].mean_ns, p99: all[name].p99_upper_ns, raw: all[name]}));
}

/** Draw what the open workspace needs, and only that. */
export function draw(workspace) {
  if (!model.view) return;
  const source = model.frozen ?? {points: model.points, period: model.view.period_ns / 1e6};
  const {points, period} = source, newest = points[points.length - 1];
  const within = (seconds, back = 0) => points.filter(point => newest.at - point.at >= back * 1000 && newest.at - point.at <= (seconds + back) * 1000);
  if (workspace === "live") {
    const seconds = Number($("live-window").value), back = Number($("live-back").value);
    const part = newest ? within(seconds, back) : [], base = {points: part, seconds, period, back, end: newest ? newest.at - back * 1000 : undefined};
    write("live-back-value", back ? `${back} s back` : "latest");
    plots.linePlot("plot-rate", {...base, name: "Accepted records per second", series: [{name: "Records / s", get: point => point.rate}]});
    plots.linePlot("plot-latency", {...base, name: "Request latency in microseconds", series: [
      {name: "Median", get: point => point.latency_median_us}, {name: "Largest", get: point => point.latency_max_us}]});
    plots.linePlot("plot-movement", {...base, name: "Movement of the last record in percent", signed: true, digits: 3, series: [{name: "Movement %", get: point => point.movement_pct}]});
    write("live-note", !newest ? "No observations yet." : `${model.frozen ? "Display paused; the server goes on counting. " : ""}${part.length} snapshots${model.missed ? `, ${count(model.missed)} missed by this page` : ""}. A gap in a line means that nothing was measured.`);
    if ($("live-table-box").open) rows("live-rows", part.slice(-60).reverse().map(point => cells([`${((newest.at - point.at) / 1000).toFixed(0)} s`,
      fixed(point.rate), fixed(point.latency_median_us), fixed(point.latency_max_us), fixed(point.movement_pct, 3), count(point.shown)])), 6, "No observations yet.");
  }
  if (workspace === "protocol") table.draw();
  if (workspace === "performance") {
    const part = newest ? within(HISTORY) : [], base = {points: part, seconds: HISTORY, period}, found = stages();
    plots.stagePlot("plot-stages", found);
    rows("stage-rows", found.map(({name, raw}) => cells([name, count(raw.count), duration(raw.mean_ns), duration(raw.p50_upper_ns), duration(raw.p95_upper_ns), duration(raw.p99_upper_ns), duration(raw.max_ns)])), 7, "No stage times yet. Connect, and start a recording for the writer stages.");
    const timing = model.view.telemetry.timing;
    write("stage-note", timing ? `The session stages time one record in ${text(timing.every)}: ${count(timing.sampled)} of ${count(timing.samples)}. A percentile needs enough records: 20 for p95 and 100 for p99. Stages overlap, so do not add them up. T5 is the end of the final sync, once per file.` : "");
    const chosenStage = $("histogram-stage");
    plots.histogram("plot-histogram", chosenStage.selectedOptions[0].textContent, model.view.recording?.detail?.stage_timing?.stages?.[chosenStage.value]?.buckets);
    plots.linePlot("plot-queue", {...base, name: "Records waiting", digits: 0, series: [{name: "For the viewer", get: point => point.queued}, {name: "For the writer", get: point => point.recording_pending}]});
    plots.linePlot("plot-cpu", {...base, name: "CPU of the server process in percent of one core", series: [{name: "CPU %", get: point => point.cpu_percent}]});
    plots.linePlot("plot-memory", {...base, name: "Memory of the server process in MiB", series: [{name: "MiB", get: point => known(point.resident_bytes) ? point.resident_bytes / 1048576 : null}]});
    if ($("resource-table-box").open) rows("resource-rows", part.slice(-60).reverse().map(point => cells([`${((newest.at - point.at) / 1000).toFixed(0)} s`,
      count(point.queued), count(point.recording_pending), fixed(point.cpu_percent), known(point.resident_bytes) ? fixed(point.resident_bytes / 1048576) : "Unavailable"])), 5, "No observations yet.");
  }
}

export function freeze(paused) {
  model.frozen = paused ? {points: model.points, period: model.view ? model.view.period_ns / 1e6 : 1000} : null;
  table.freeze(paused);
  if (model.view) write("bar-display", paused ? "Display paused" : "");
}

export {render};
