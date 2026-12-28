// PulseBridge Engineering Studio: sign-in, the one request at a time, commands and navigation.
import {$, choices, element, explain, known, pairs, pill, text, tone, write} from "/studio-common.js";
import * as evidence from "/studio-evidence.js";
import * as runtime from "/studio-runtime.js";
import * as table from "/studio-table.js";

const api = "/api/studio/v1/";
const PERIOD = 1000, HIDDEN_PERIOD = 5000, STATUS_EVERY = 5, DELIVERY_LIMIT = 4000;
const workspaces = {
  session: ["Session workspace", "Connect to the simulator or a device, see what is really running, and end it. The chosen engine is shown as the server reports it."],
  live: ["Live signal lab", "Rate, latency and movement of the present session. Pausing the display stops this page only; acquisition and recording go on."],
  protocol: ["Protocol inspector", "Frame checks, the accepted records with all their identities, and the events of the session. Raw bytes are not kept after the check."],
  performance: ["Performance lab", "Where the time of a record goes, how full the queues are, and what the server process costs. Percentiles from buckets are upper limits."],
  capture: ["Capture and replay", "Record the session, verify a recording, and replay it on its own clock. Recordings are never changed."],
  experiments: ["Experiment builder", "Compare two settings on the simulator, or run a declared fault campaign on a recording, and keep the results."],
  diagnostics: ["Diagnostics and settings", "Problems and what to do, the findings of the built-in rules, and the settings and limits of this Studio."],
};
/** Turns between two of the larger status answers. A short step is only for a workspace whose values move. */
function pace() {
  if (view === "performance") return 2;
  return ["capture", "experiments"].includes(view) && (status?.experiment || runtime.model.view?.playing) ? 1 : STATUS_EVERY;
}
let operator = "", session = "", status = null, view = "session", offset = 0;
let timer = null, seen = "", active = null, busy = false, stopped = false, stale = false, lastFetch = 0, turn = 0, tracked = null, compared = "", comparison = null;

function connection(value, kind) { pill("connection-status", value, kind); }

function select(name, push = false) {
  if (!Object.hasOwn(workspaces, name)) name = "session";
  view = name;
  write("view-title", workspaces[name][0]);
  write("view-description", workspaces[name][1]);
  document.querySelectorAll("[data-panel]").forEach(node => { node.hidden = !node.dataset.panel.split(" ").includes(name); });
  document.querySelectorAll("nav button").forEach(node => {
    if (node.dataset.view === name) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  });
  if (push && location.hash !== `#${name}`) history.pushState(null, "", `#${name}`);
  window.scrollTo(0, 0);
  turn = 0;
  runtime.draw(view);
  if (view === "protocol") table.refresh();
  if (session && !busy && !active) {  // The new workspace gets its values now, not at the next turn.
    clearTimeout(timer);
    timer = setTimeout(poll);
  }
}

function controls() {
  const current = runtime.model.view, state = current?.session.state, pending = Boolean(current?.command);
  const experiment = status?.experiment?.status, phase = experiment?.state;
  const unavailable = busy || stale || !session;
  const closing = Boolean(status?.browser?.closing);
  const owned = Boolean(current?.controllable) && !unavailable && !pending;
  const stoppedItself = current?.session.error === "acquisition_stopped";
  const free = ["disconnected", "closed", "failed"].includes(state) && !stoppedItself;
  const recording = Boolean(current?.recording) && !current.recording.final;
  $("connect").disabled = !owned || !free;
  $("disconnect").disabled = !owned || !(state === "open" || stoppedItself || state === "cleanup_incomplete");
  $("cancel-command").disabled = unavailable || !["connect", "experiment_run"].includes(current?.command?.action);
  $("record-start").disabled = !owned || state !== "open" || recording;
  $("record-stop").disabled = !owned || !recording;
  $("paired-run").disabled = !owned || !free;
  $("paired-cancel").disabled = unavailable || current?.command?.action !== "experiment_run";
  $("paired-save").disabled = !comparison;
  const research = unavailable || !status || closing || Boolean(status.experiment?.pending) || phase === "preparing" || experiment?.shutdown_error === "cleanup_timeout";
  const left = $("research-left").value, right = $("research-right").value;
  for (const id of ["research-left", "research-right", "research-format"]) $(id).disabled = research;
  $("research-compare").disabled = research || !left || !right || left === right;
  $("research-export").disabled = research || (!left && !right) || (Boolean(left) && left === right);
  $("inspect").disabled = unavailable || !$("capture-select").value;
  for (const node of [$("prepare-replay"), $("fault-form").querySelector("button")]) node.disabled = unavailable || !$("capture-select").value || Boolean(status?.experiment);
  const ready = ["ready", "paused"].includes(phase);
  const allowed = {start: phase === "ready", step: ready, advance: ready, pause: phase === "running" || Boolean(current?.playing), resume: phase === "paused" && !current?.playing,
    read: (experiment?.pending || 0) > 0, cancel: ready || ["running", "preparing", "exhausted"].includes(phase), close: Boolean(experiment)};
  document.querySelectorAll("[data-action]").forEach(node => { node.disabled = unavailable || !allowed[node.dataset.action]; });
  $("play").disabled = unavailable || !ready;
  $("findings-previous").disabled = unavailable || $("findings-previous").dataset.end !== "false";
  $("findings-next").disabled = unavailable || $("findings-next").dataset.end !== "false";
  $("bundle").disabled = !status;
  $("logout").disabled = !session || busy;
  $("palette-open").disabled = !session;
}

function showFreshness() {
  const current = runtime.model.view;
  const old = !current || current.stale;
  connection("Connected · authenticated local session", "success");
  tone($("freshness"), old ? "warning" : "neutral");
  const age = known(current?.age_ns) ? `${(current.age_ns / 1e9).toFixed(1)} s old` : "not taken yet";
  write("freshness", `${old ? "Stale: the server has not taken a new snapshot. " : ""}${runtime.model.frozen ? "Display paused. " : ""}Snapshot ${text(current?.sequence)}, ${age} at ${new Date(lastFetch).toLocaleTimeString()}.${current?.controllable ? "" : " This session belongs to the program that started Studio; it can only be watched here."}`);
}

function showCommand() {
  const command = tracked && runtime.model.view.commands.find(item => item.request_id === tracked);
  if (!command || command.state === "pending" || command.state === "running") return;
  tracked = null;
  const name = command.action.replaceAll("_", " ");
  const failure = command.error ? explain(command.error) : null;
  write("command-status", failure ? `${name} failed: ${failure.problem} ${failure.help}` : `${name}: done.`);
}

function showPaired() {
  const progress = runtime.model.view.experiment;
  const kinds = {running: "active", waiting: "active", completed: "success", complete: "success", failed: "error", cancelled: "warning"};
  pill("paired-state", progress ? `${progress.state} · ${progress.runs_done} / ${progress.runs_planned} runs` : "None", kinds[progress?.state] ?? "neutral");
}

function failure(code) {
  if (["session_unavailable", "session_expired", "session_required", "authorization_required"].includes(code)) {
    lock();
    write("auth-message", "The server does not know this page any more. Sign in again.");
    return;
  }
  stale = true;
  connection(runtime.model.view ? "Stale · backend unavailable" : "Loading failed · no observations", "warning");
  tone($("freshness"), "error");
  if (status) evidence.renderPerformance(status, true);
  write("freshness", `${runtime.model.view ? `Last values kept from ${new Date(lastFetch).toLocaleTimeString()}; they are not live.` : "No values received."} Request failed (${code}). Studio tries again every second.`);
  write("bar-state", "No connection to the server");
  controls();
}
const reason = error => error.name === "AbortError" ? "timeout" : error.message;

async function request(path, body) {
  if (active) throw new Error("request_busy");
  const controller = new AbortController();
  let settle;
  const done = new Promise(resolve => { settle = resolve; });
  const mine = active = {controller, done, superseded: false}, owner = `${operator}\n${session}`;
  const deadline = setTimeout(() => controller.abort(), 6000);
  try {
    const headers = {Authorization:`Bearer ${operator}`};
    if (session) headers["X-Studio-Session"] = session;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let response, raw;
    try {
      response = await fetch(api + path, {method:body === undefined ? "GET" : "POST",headers,body:body === undefined ? undefined : JSON.stringify(body),cache:"no-store",credentials:"omit",redirect:"error",signal:controller.signal});
      raw = await response.text();
    } catch (error) {
      if (error.name === "AbortError") throw error;
      throw new Error("server_unreachable");
    }
    if (raw.length > 131072) throw new Error("response_limit");
    let envelope;
    try { envelope = JSON.parse(raw); } catch { throw new Error("invalid_response"); }
    if (!envelope || envelope.schema_version !== 1 || typeof envelope.ok !== "boolean") throw new Error("invalid_response");
    if (!response.ok || !envelope.ok) {
      const code = envelope.error?.code;
      throw new Error(typeof code === "string" && /^[a-z0-9_]{1,80}$/i.test(code) ? code : "request_failed");
    }
    // An answer can arrive although the request was given up. A refresh must not go on then: its next request would be in the way of the command.
    if (mine.superseded || owner !== `${operator}\n${session}`) throw new Error("superseded");
    return envelope.data;
  } catch (error) {
    // A command took its place, or the page was locked meanwhile: this is no failure.
    if (mine.superseded || owner !== `${operator}\n${session}`) throw new Error("superseded");
    throw error;
  } finally { clearTimeout(deadline); active = null; settle(); }
}
// The server may still be at a reading that this page gave up for the command. It refuses the
// command then before it does anything, so the same request can be sent again.
async function deliver(body) {
  const token = session, end = Date.now() + DELIVERY_LIMIT;
  for (;;) {
    try { return await request("action", body); }
    catch (error) { if (error.message !== "request_in_progress" || Date.now() >= end) throw error; }
    await new Promise(resolve => setTimeout(resolve, 50));
    if (session !== token) throw new Error("superseded");  // Locked meanwhile.
  }
}
function decimal(id, signed = false) {
  const value = $(id).value;
  if (!(signed ? /^(0|[1-9][0-9]*|-[1-9][0-9]*)$/ : /^(0|[1-9][0-9]*)$/).test(value)) throw new Error("Enter a canonical decimal integer.");
  const parsed = BigInt(value);
  if (parsed < (signed ? -(1n << 63n) : 0n) || parsed > (signed ? (1n << 63n)-1n : (1n << 64n)-1n)) throw new Error("Enter a canonical integer within the declared bounds.");
  return value;
}
function integer(id, minimum, maximum) {
  const value = $(id).value;
  if (!/^(0|[1-9][0-9]*)$/.test(value)) throw new Error("Enter a bounded whole number.");
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < minimum || number > maximum) throw new Error("Configuration is outside its declared bounds.");
  return number;
}

function schedule() {
  clearTimeout(timer);
  if (!session || stopped || busy) return;
  timer = setTimeout(poll, document.hidden ? HIDDEN_PERIOD : runtime.model.view?.command || runtime.model.view?.playing ? PERIOD / 4 : PERIOD);
}

/** Read the snapshot, and the larger status answer if the open workspace needs it. */
async function refresh(all = false, timing = view === "performance" && !document.hidden) {
  for (let pages = 0, more = true; more && pages < 8; pages++) {
    // Records and time distributions are asked for only while they are on the screen.
    const rows = view === "protocol" && !document.hidden;
    more = runtime.accept(await request(`runtime?after=${runtime.model.after}${rows ? `&records=${runtime.model.records}` : ""}&timing=${Number(timing)}`), rows);
  }
  // The end of a command or of a recording changes the lists in the status answer.
  const now = JSON.stringify([runtime.model.view.commands.map(item => [item.request_id, item.state]), runtime.model.view.recording?.final]);
  if (all || !status || turn % pace() === 0 || now !== seen) {
    const data = await request(`status?offset=${offset}`);
    evidence.check(data);
    status = data;
    seen = now;
    evidence.render(data);
  }
  turn += 1;
  lastFetch = Date.now();
  stale = false;
  runtime.render();
  evidence.renderPlaying(runtime.model.view.playing);
  showFreshness();
  showCommand();
  showPaired();
  controls();
  if (!document.hidden) runtime.draw(view);
}

async function poll() {
  if (!session || busy || stopped || active) return;
  try {
    await refresh();
    const current = runtime.model.view, run = current.commands.findLast(item => item.action === "experiment_run")?.request_id;
    if (current.experiment && current.command?.action !== "experiment_run" && run && run !== compared) {
      comparison = await request("action", {request_id: crypto.randomUUID(), action: "experiment_result", arguments: {}});
      evidence.renderPaired(comparison);
      compared = run;
      controls();
    }
  } catch (error) { if (!stopped && error.message !== "superseded") failure(reason(error)); }
  finally { schedule(); }
}

async function pausePoll() {
  clearTimeout(timer);
  while (active) {
    active.superseded = true;
    active.controller.abort();
    await active.done;
  }
}

const replayActions = ["start", "step", "advance", "pause", "resume", "read", "cancel", "close", "play"];
const longActions = ["connect", "disconnect", "record_start", "record_stop", "experiment_run"];

async function command(action, build = () => ({})) {
  if (busy || !session || (stale && action !== "logout")) return;
  busy = true;
  controls();
  const name = action.replaceAll("_", " "), owner = status?.browser?.id, token = session;
  try {
    let values;
    try {
      values = build();
      if (replayActions.includes(action)) {
        if (!status?.experiment?.id) throw new Error("No replay is prepared.");
        values.experiment_id = status.experiment.id;
      }
    } catch (error) { write("command-status", error.message); return; }
    write("command-status", `Sending ${name}…`);
    await pausePoll();
    const id = crypto.randomUUID();
    const data = await deliver({request_id: id, action, arguments: values});
    if (action === "logout") { lock(); return; }
    if (longActions.includes(action)) {
      tracked = id;
      write("command-status", `${name}: accepted by the server, not finished yet.`);
    } else if (action === "connect_options") write("command-status", "Connection options read.");
    else if (data?.pending && action === "close") write("command-status", "close: not finished in time. Select Close experiment again.");
    else write("command-status", data?.pending ? `${name}: pending; the server goes on with it.` : `${name}: done.`);
    if (action === "connect_options") showOptions(data);
    await refresh(true);
    if (action === "export_result") {
      const valid = () => !stopped && session === token && status?.browser?.id === owner && !status.browser.closing &&
        values.result_ids.every(result => status.research?.results?.some(item => item.result_id === result));
      if (!valid()) throw new Error("stale_result");
      await evidence.downloadArtifact(data?.artifact, values.format, valid);
    }
  } catch (error) {
    const code = reason(error);
    if (code === "superseded") return;
    if (action === "logout") {
      lock();
      write("auth-message", "Page locked. If the server did not hear it, it cleans up when the lease ends.");
      return;
    }
    if (action === "export_result") write("research-export-status", `Export failed (${code}). No download requested.`);
    const {problem, help} = explain(code);
    write("command-status", `${name} failed: ${problem} ${help}`);
    if (["timeout", "server_unreachable", "invalid_response", "response_limit", "invalid_artifact", "artifact_integrity"].includes(code)) failure(code);
  } finally {
    busy = false;
    controls();
    schedule();
  }
}

function lock() {
  operator = session = "";
  status = tracked = null;
  stale = false;
  offset = turn = 0;
  compared = "";
  comparison = null;
  clearTimeout(timer);
  runtime.reset();
  evidence.reset();
  if ($("pause-display").getAttribute("aria-pressed") === "true") showPaused(false);
  $("palette").close();
  $("auth-panel").hidden = false;
  for (const id of ["studio-content", "inspector", "inspector-resize"]) $(id).hidden = true;
  connection("Locked · authentication required", "neutral");
  write("browser-id", "No browser owner");
  write("bar-state", "Locked");
  for (const id of ["bar-rate", "bar-recording", "bar-losses", "bar-display"]) write(id, "");
  write("top-session", "None");
  tone($("top-session"), "neutral");
  write("top-mode", "No session");
  write("top-engine", "None");
  $("operator-token").value = "";
  controls();
}

function showOptions(data) {
  const {engines, defaults} = data;
  $("connect-form").dataset.ready = "true";
  choices("connect-port", data.ports.map(port => [port, port === "auto" ? "auto (find the device)" : port]));
  choices("connect-profile", data.profiles.map(name => [name, name]));
  $("connect-engine").querySelector("[value=native]").disabled = !engines.native;
  const form = $("connect-form");
  if (!form.dataset.touched) {
    $("connect-backend").value = defaults.backend;
    $("connect-port").value = data.ports.includes(defaults.port) ? defaults.port : "auto";
    $("connect-engine").value = defaults.engine;
    $("connect-profile").value = defaults.profile;
    $("connect-rate").value = defaults.rate ?? "";
  }
  $("record-limit").max = data.limit_mib;
  write("connect-note", engines.native ? `Both engines are installed. ${data.ports.length - 1} serial port(s) found.` : `Python engine only: the native engine is not available (${text(engines.native_unavailable)}). ${data.ports.length - 1} serial port(s) found.`);
  pairs("engine-capabilities", {python_engine: "installed", native_engine: engines.native ? "installed" : [null, text(engines.native_unavailable).replaceAll("_", " ")],
    native_interface: [engines.native_interface, "not installed"], native_capabilities: [Array.isArray(engines.native_capabilities) ? engines.native_capabilities.join(", ") : engines.native_capabilities, "not installed"],
    default_engine: engines.default, automatic_change_of_engine: "never", automatic_reconnect: "no; connect again yourself", platform: "native engine on Linux only"});
}

$("auth-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (active || busy) return;
  operator = $("operator-token").value;
  $("operator-token").value = "";
  const button = $("auth-form").querySelector("button");
  button.disabled = true;
  write("auth-message", "Opening authenticated session…");
  try {
    const data = await request("session", {});
    if (!data || typeof data.session_token !== "string") throw new Error("invalid_response");
    session = data.session_token;
    stopped = false;
    const chosen = document.activeElement, elsewhere = chosen && chosen !== document.body && !$("auth-panel").contains(chosen);
    $("auth-panel").hidden = true;
    for (const id of ["studio-content", "inspector", "inspector-resize"]) $(id).hidden = false;
    if (!elsewhere) $("main").focus({preventScroll: true});  // Now, not later: the person may already be on the way to a control.
    write("auth-message", "");
    write("command-status", "No command sent.");
    connection("Loading authenticated observations…", "active");
    await poll();
    await command("connect_options");
    runtime.draw(view);
  } catch (error) {
    operator = session = "";
    write("auth-message", reason(error) === "server_unreachable" ? "The local server does not answer. Is Studio still running?" : "Authentication failed. Check the operator token and local server.");
  } finally { button.disabled = false; }
});

const number = (id, name) => {
  const raw = $(id).value.trim();
  if (!raw) return {};
  const value = Number(raw);
  if (!Number.isFinite(value) || !$(id).checkValidity()) throw new Error($(id).validationMessage || "Enter a number within the limits.");
  return {[name]: value};
};
$("connect-form").addEventListener("input", () => { $("connect-form").dataset.touched = "true"; });
$("connect-backend").addEventListener("change", () => { if ($("connect-backend").value === "serial") command("connect_options"); });
$("connect-form").addEventListener("submit", event => {
  event.preventDefault();
  command("connect", () => ({backend: $("connect-backend").value, port: $("connect-port").value, engine: $("connect-engine").value,
    profile: $("connect-profile").value, rate: null, ...number("connect-rate", "rate")}));
});
$("disconnect").addEventListener("click", () => command("disconnect"));
$("cancel-command").addEventListener("click", () => command("cancel_command"));
$("record-form").addEventListener("submit", event => {
  event.preventDefault();
  command("record_start", () => ({engine: $("record-engine").value, policy: $("record-policy").value || null, fsync: $("record-sync").checked,
    ...number("record-batch", "batch_records"), ...number("record-limit", "limit_mib")}));
});
$("record-stop").addEventListener("click", () => command("record_stop"));
$("paired-form").addEventListener("submit", event => {
  event.preventDefault();
  command("experiment_run", () => ({preset: $("paired-preset").value, engine: $("paired-engine").value, ...number("paired-pairs", "pairs"),
    ...number("paired-seconds", "seconds"), ...number("paired-rate", "rate")}));
});
$("paired-cancel").addEventListener("click", () => command("cancel_command"));
$("paired-save").addEventListener("click", () => {
  evidence.save("pulsebridge-comparison.json", JSON.stringify({schema_version: 1, qualification: "exploratory; simulator only; no limit judged", ...comparison}, null, 1));
  write("command-status", "Comparison with every run: browser download requested.");
});

function showPaused(paused) {
  $("pause-display").setAttribute("aria-pressed", String(paused));
  write("pause-display", paused ? "Resume display" : "Pause display");
  runtime.freeze(paused);
}
$("pause-display").addEventListener("click", () => { showPaused($("pause-display").getAttribute("aria-pressed") !== "true"); runtime.draw(view); });
for (const id of ["live-window", "live-back", "histogram-stage"]) $(id).addEventListener("input", () => runtime.draw(view));
for (const id of ["live-table-box", "resource-table-box"]) $(id).addEventListener("toggle", () => runtime.draw(view));
table.setup(record => runtime.chosen(record));
$("record-export").addEventListener("click", () => {
  const records = table.visible();
  if (!records.length) { write("command-status", "No records to export."); return; }
  evidence.save("pulsebridge-shown-records.json", JSON.stringify({schema_version: 1, kind: "shown_records", complete: false, mode: runtime.model.view.mode,
    note: "The records that this page kept. This is not a recording: records may be missing.", page_fell_behind: runtime.model.behind, records}, null, 1));
  write("command-status", `${records.length} shown records: browser download requested. Use a recording for complete data.`);
});
$("event-filter").addEventListener("input", evidence.renderEvents);
$("bundle").addEventListener("click", async () => {
  if (!busy && !stale) {  // A bundle has the time distributions too, which an ordinary answer leaves out.
    busy = true;
    controls();
    try { await pausePoll(); await refresh(false, true); }
    catch { /* The values that the page has are saved. */ }
    finally { busy = false; controls(); schedule(); }
    if (!runtime.model.view || !status) return;  // Locked meanwhile.
  }
  // No tokens, port names or file names: a port name can hold the serial number of a device.
  const {session: current, recording, ...rest} = runtime.model.view, port = current.options?.port;
  const shared = {...rest, records: [], history: runtime.model.points, recording: recording && {...recording, name: "removed"},
    session: {...current, options: current.options && {...current.options, port: port === "auto" ? port : "removed"}}};
  const {captures, capture_inspection: inspected, browser, ...other} = status;
  evidence.save("pulsebridge-diagnostics.json", JSON.stringify({schema_version: 1, kind: "diagnostic_bundle", created: new Date().toISOString(), page_stale: stale,
    runtime: shared, status: {...other, outputs: [], recordings: captures.length, recording_verified: inspected?.state ?? null, browser_closing: browser.closing}, events: evidence.events()}, null, 1));
  write("command-status", "Diagnostic bundle: browser download requested.");
});

function selectedResults() {
  const ids = [$("research-left").value, $("research-right").value].filter(Boolean);
  const retained = status?.research?.results ?? [];
  if (!ids.length || new Set(ids).size !== ids.length || !ids.every(id => retained.some(item => item.result_id === id))) throw new Error("Select one or two distinct retained results.");
  return ids;
}
for (const id of ["research-left", "research-right", "research-format", "capture-select"]) $(id).addEventListener("change", controls);
$("research-compare").addEventListener("click", () => command("compare", () => {
  const ids = selectedResults();
  if (ids.length !== 2) throw new Error("Select two retained results.");
  return {left_id: ids[0], right_id: ids[1]};
}));
$("research-export").addEventListener("click", () => command("export_result", () => ({result_ids: selectedResults(), format: $("research-format").value})));
$("inspect").addEventListener("click", () => command("inspect", () => ({capture_id: $("capture-select").value})));
$("prepare-replay").addEventListener("click", () => command("prepare", () => ({capture_id: $("capture-select").value, campaign: null})));
$("play").addEventListener("click", () => command("play", () => ({speed: Number($("play-speed").value)})));
$("fault-model").addEventListener("change", () => {
  $("fault-copies").disabled = $("fault-model").value !== "duplicate";
  $("fault-delta").disabled = $("fault-model").value !== "alter";
});
$("fault-form").addEventListener("submit", event => {
  event.preventDefault();
  command("prepare", () => {
    const model = $("fault-model").value;
    const campaign = {model, seed: decimal("fault-seed"), probability_ppm: integer("fault-probability", 0, 1000000), max_outputs: integer("fault-outputs", 1, 50000)};
    if (model === "duplicate") campaign.extra_copies = integer("fault-copies", 1, 4);
    if (model === "alter") campaign.movement_delta = decimal("fault-delta", true);
    return {capture_id: $("capture-select").value, campaign};
  });
});
document.querySelectorAll("[data-action]").forEach(node => node.addEventListener("click", () =>
  command(node.dataset.action, () => node.dataset.action === "advance" ? {logical_ns: decimal("logical-time")} : {})));
$("logout").addEventListener("click", () => command("logout"));

async function page(next) {
  offset = Math.min(1024, Math.max(0, next));
  await pausePoll();
  turn = 0;
  await poll();
}
$("findings-previous").addEventListener("click", () => page(offset - 8));
$("findings-next").addEventListener("click", () => page(offset + 8));
$("finding-severity").addEventListener("change", evidence.filterFindings);
$("finding-search").addEventListener("input", evidence.filterFindings);

// Navigation, theme, inspector width and command search.
document.querySelectorAll("nav button").forEach(node => node.addEventListener("click", () => select(node.dataset.view, true)));
window.addEventListener("popstate", () => select(location.hash.slice(1)));

const dark = window.matchMedia("(prefers-color-scheme: light)");
function theme(choice) {
  document.documentElement.dataset.theme = choice === "system" ? (dark.matches ? "light" : "dark") : choice;
  $("theme-select").value = choice;
  runtime.draw(view);
}
dark.addEventListener("change", () => { if ($("theme-select").value === "system") theme("system"); });
$("theme").addEventListener("click", () => theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"));
$("theme-select").addEventListener("change", () => theme($("theme-select").value));

const handle = $("inspector-resize");
function widen(pixels) {
  const width = Math.round(Math.min(520, Math.max(220, pixels)));
  document.documentElement.style.setProperty("--st-inspector", `${width}px`);
  handle.setAttribute("aria-valuenow", String(width));
}
handle.addEventListener("pointerdown", event => handle.setPointerCapture(event.pointerId));
handle.addEventListener("pointermove", event => { if (handle.hasPointerCapture(event.pointerId)) widen(document.documentElement.clientWidth - event.clientX); });
handle.addEventListener("keydown", event => {
  const step = {ArrowLeft: 20, ArrowRight: -20}[event.key];
  if (!step) return;
  event.preventDefault();
  widen(Number(handle.getAttribute("aria-valuenow")) + step);
});
let resized = 0;
new ResizeObserver(() => { cancelAnimationFrame(resized); resized = requestAnimationFrame(() => runtime.draw(view)); }).observe($("main"));

const searchable = [
  ...Object.entries(workspaces).map(([name, [title]]) => [`Go to ${title}`, name, null]),
  ["Connect", "session", "connect"], ["Disconnect", "session", "disconnect"], ["Cancel command", "session", "cancel-command"],
  ["Pause or resume the display", "live", "pause-display"], ["Export shown records", "protocol", "record-export"],
  ["Start recording", "capture", "record-start"], ["Stop recording", "capture", "record-stop"], ["Verify the chosen recording", "capture", "inspect"],
  ["Prepare replay", "capture", "prepare-replay"], ["Play the replay", "capture", "play"], ["Run paired comparison", "experiments", "paired-run"],
  ["Download diagnostic bundle", "diagnostics", "bundle"], ["Switch theme", null, "theme"], ["Lock Studio", null, "logout"],
];
let found = [], at = 0;
function search() {
  const words = $("palette-input").value.toLowerCase().split(/\s+/).filter(Boolean);
  found = searchable.filter(([label]) => words.every(word => label.toLowerCase().includes(word)));
  at = Math.min(at, Math.max(0, found.length - 1));
  $("palette-list").replaceChildren(...found.map(([label, , id], index) => {
    const node = element("li", label);
    node.id = `palette-${index}`;
    node.setAttribute("role", "option");
    node.setAttribute("aria-selected", String(index === at));
    if (id && $(id).disabled) { node.setAttribute("aria-disabled", "true"); node.append(element("small", "not possible now")); }
    node.addEventListener("click", () => run(index));
    return node;
  }));
  if (found.length) $("palette-input").setAttribute("aria-activedescendant", `palette-${at}`);
  else { $("palette-input").removeAttribute("aria-activedescendant"); $("palette-list").append(element("li", "No command matches.")); }
  $(`palette-${at}`)?.scrollIntoView({block: "nearest"});
}
function run(index) {
  const [, workspace, id] = found[index] ?? [];
  if (!workspace && !id || (id && $(id).disabled)) return;
  $("palette").close();
  if (workspace) select(workspace, true);
  if (id) $(id).click();
}
function openPalette() {
  if (!session || $("palette").open) return;
  $("palette-input").value = "";
  at = 0;
  $("palette").showModal();
  search();
}
$("palette-open").addEventListener("click", openPalette);
$("palette-input").addEventListener("input", () => { at = 0; search(); });
$("palette-input").addEventListener("keydown", event => {
  if (event.key === "Enter") { event.preventDefault(); run(at); return; }
  const step = {ArrowUp: -1, ArrowDown: 1}[event.key];
  if (!step || !found.length) return;
  event.preventDefault();
  at = (at + step + found.length) % found.length;
  search();
});
document.addEventListener("keydown", event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") { event.preventDefault(); openPalette(); }
});

document.addEventListener("visibilitychange", () => { if (!document.hidden && session) { clearTimeout(timer); poll(); } });
window.addEventListener("pagehide", () => {
  stopped = true;
  clearTimeout(timer);
  active?.controller.abort();
  // Free the place of this page at once. If this does not arrive, the server ends the lease later.
  if (session) fetch(`${api}action`, {method: "POST", keepalive: true, credentials: "omit", redirect: "error",
    headers: {Authorization: `Bearer ${operator}`, "X-Studio-Session": session, "Content-Type": "application/json"},
    body: JSON.stringify({request_id: crypto.randomUUID(), action: "logout", arguments: {}})}).catch(() => {});
  operator = session = "";
});
window.addEventListener("pageshow", event => { if (event.persisted) lock(); });
theme("system");
select(location.hash.slice(1));
controls();
