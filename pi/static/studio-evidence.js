// What the page shows of the status answer: captures, replay, findings, events, results, versions.
import {$, cells, choices, element, option, pairs, pill, pretty, rows, text, tone, write} from "/studio-common.js";

const EVENTS = 256, EVENT_ROWS = 100;
const severityTone = value => /crit|error|fail|fatal/i.test(value) ? "error" : /warn/i.test(value) ? "warning" : "neutral";
const captureTone = {complete_verified: "success", verified: "success", incomplete: "warning", invalid: "error"};
const experimentTone = {preparing: "active", running: "active", completed: "success", cancelled: "warning", failed: "error"};
let log = [], unseen = 0, source = "";

export function reset() {
  log = [];
  unseen = 0;
  source = "";
}
export const events = () => log;

/** Hand a file to the browser. Whether it reached the disk is not known here. */
export function save(filename, content) {
  const url = URL.createObjectURL(new Blob([content], {type: "application/json"}));
  const anchor = element("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.hidden = true;
  try { document.body.append(anchor); anchor.click(); }
  finally { anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
}

/** The server sends its newest events; this page adds them up to a longer, limited log. */
function takeEvents(answer) {
  const items = Array.isArray(answer?.items) ? answer.items : [];
  for (const item of items) {
    const key = `${item.session_id}:${item.generation}`;
    const previous = log.findLast(old => `${old.session_id}:${old.generation}` === key)?.event_seq ?? 0;
    if (item.event_seq <= previous) continue;
    if (key === source && item.event_seq > previous + 1) unseen += item.event_seq - previous - 1;
    source = key;
    log.push(item);
  }
  log = log.slice(-EVENTS);
  renderEvents();
}

export function renderEvents() {
  const query = $("event-filter").value.trim().toLowerCase();
  const found = log.filter(item => !query || JSON.stringify(item).toLowerCase().includes(query));
  const signature = `${query}:${found.length}:${found.at(-1)?.session_id}:${found.at(-1)?.event_seq}`;
  write("event-note", `${found.length} of ${log.length} events kept by this page (limit ${EVENTS}), newest first${found.length > EVENT_ROWS ? `, ${EVENT_ROWS} shown` : ""}.${unseen ? ` ${unseen} went by unseen.` : ""}`);
  if ($("events").dataset.signature === signature) return;
  $("events").dataset.signature = signature;
  rows("events", found.slice(-EVENT_ROWS).reverse().map(item => {
    const details = Array.isArray(item.details) && item.details.length ? ` · ${JSON.stringify(item.details)}` : "";
    const row = cells([item.event_seq, item.kind, "", `${item.component}: ${item.reason}${details}`], [1, 3]);
    const badge = element("span", item.severity, "pill");
    tone(badge, severityTone(text(item.severity)));
    row.children[2].replaceChildren(badge);
    return row;
  }), 4, log.length ? "No event matches the filter." : "No events yet.");
}

export function check(data) {
  if (!data || data.schema_version !== 1 || !data.browser || !Array.isArray(data.captures) || !Array.isArray(data.outputs) ||
      !data.diagnostics || !Array.isArray(data.diagnostics.findings)) throw new Error("invalid_response");
}

export function render(data) {
  const {acquisition} = data;
  write("browser-id", `Browser owner ${data.browser.id}`);
  write("health-evidence", pretty(acquisition?.health_evidence));
  rows("timing-rows", Object.entries(acquisition?.timings || {}).slice(0, 8).map(([name, timing]) =>
    cells([name.replaceAll("_", " "), timing.count, timing.p50_ns, timing.p95_ns, timing.p99_ns, timing.lifetime_count])), 6,
  data.acquisition_error ? `Not available: ${data.acquisition_error}` : "No timing observations available.");
  takeEvents(data.events);
  renderPerformance(data, false);
  renderSoftware(data.software);
  choices("capture-select", data.captures.length ? data.captures.map(item => [item.id, item.name]) : [["", "No recordings available"]]);
  renderInspection(data.capture_inspection);
  renderExperiment(data);
  renderFindings(data.diagnostics);
  renderOutputs(data.outputs);
  renderResearch(data.research);
  write("configuration", pretty({capabilities: data.capabilities, limits: data.limits, limitations: data.limitations,
    acquisition_availability: acquisition?.availability, acquisition_limitations: acquisition?.limitations, acquisition_error: data.acquisition_error}));
}

function renderInspection(inspection) {
  const host = $("capture-result"), signature = JSON.stringify(inspection ?? null);
  if (!inspection || host.dataset.signature === signature) return;
  host.dataset.signature = signature;
  const nodes = [element("pre", pretty(inspection))];
  nodes[0].tabIndex = 0;
  if (typeof inspection.state === "string") {
    const row = element("div", undefined, "capture-state"), badge = element("span", inspection.state, "pill");
    tone(badge, captureTone[inspection.state] ?? "neutral");
    row.append(element("span", "Strict verification result", "subtle"), badge);
    nodes.unshift(row);
  }
  host.replaceChildren(...nodes);
}

function renderExperiment({experiment}) {
  const state = experiment?.status?.state;
  pill("experiment-state", state ?? "None", experimentTone[state] ?? "neutral");
  write("experiment-details", experiment ? pretty({kind: experiment.kind, id: experiment.id, campaign: experiment.campaign, status: experiment.status}) : "No experiment prepared.");
}

export function renderPlaying(playing) {
  pill("playing", playing ? `Playing ${playing.speed} × · ${playing.logical_ns} ns${playing.behind ? " · slower than asked" : ""}` : "Not playing", playing ? "active" : "neutral");
}

function renderResearch(research) {
  const results = Array.isArray(research?.results) ? research.results.slice(0, 4) : [];
  const entries = [["", "No result selected"], ...results.map(item => [item.result_id,
    `${item.kind} / ${item.model ?? "baseline"} / ${item.complete ? "complete" : "incomplete"} / delivered ${text(item.delivered)} / observed ${text(item.observed)} / ${item.result_id}`])];
  choices("research-left", entries);
  choices("research-right", entries);
  write("research-summary", `${results.length} / 4 retained results · ${text(research?.evicted ?? 0)} evicted · error ${text(research?.error ?? "none")}`);
  write("research-comparison", research?.comparison ? pretty(research.comparison) : "No comparison requested.");
}

const measures = {records_per_second: "Records per second", cpu_us_per_record: "CPU µs per record", latency_p50_us: "Latency p50 µs", latency_p99_us: "Latency p99 µs"};
const armName = arm => `${arm.engine}, ${arm.policy ? `${arm.policy} recording` : "no recording"}`;

export function renderPaired(result) {
  const host = $("paired-result");
  const [first, second] = result.arms.map(armName), good = result.runs.filter(run => run.error === null).length;
  const head = names => { const row = element("tr"); row.append(...names.map(name => { const cell = element("th", name); cell.scope = "col"; return cell; })); const node = element("thead"); node.append(row); return node; };
  const wrap = (label, names, body) => {
    const node = element("div", undefined, "table-wrap"), grid = element("table"), part = element("tbody");
    node.tabIndex = 0;
    node.setAttribute("role", "region");
    node.setAttribute("aria-label", label);
    part.append(...body);
    grid.append(head(names), part);
    node.append(grid);
    return node;
  };
  const summary = wrap("Ratios of the pairs", ["Measure", "Pairs", "Median ratio", "Lowest", "Highest"], Object.entries(result.summary).map(([name, item]) =>
    cells([measures[name] ?? name, item.pairs, item.median_ratio, item.lowest, item.highest])));
  const runs = element("details");
  runs.append(element("summary", `All ${result.runs.length} runs`), wrap("All runs", ["Pair", "Arm", "Order", "Records", "Records / s", "CPU µs / record", "p50 µs", "p99 µs", "Error"], result.runs.map(run =>
    cells([run.pair, armName(result.arms[run.arm]), run.position, run.records, run.records_per_second, run.cpu_us_per_record, run.latency_p50_us, run.latency_p99_us, run.error ?? "none"]))));
  host.replaceChildren(element("h3", `Ratio: “${second}” divided by “${first}”`), element("p", result.note),
    element("p", `State ${result.state} · ${good} of ${result.runs.length} runs usable · ${result.seconds} s each at ${result.rate || "no fixed"} records/s · seed ${result.seed}`), summary, runs);
}

// Every performance figure is labelled; an unknown value is never drawn as zero.
const STALE_NS = 2e9;
function labelled(id, rows, label) {
  const nodes = rows.map(([name, value, reason]) => {
    const tr = element("tr"), known = value !== null && value !== undefined && label !== "Unavailable";
    const kind = known ? label : "Unavailable", badge = element("span", kind, "pill");
    badge.dataset.tone = {Live:"active", Stale:"warning"}[kind] ?? "neutral";
    const cell = element("td", known ? value : (reason || "Not measured")); cell.append(" ", badge);
    tr.append(element("th", name), cell);
    tr.firstChild.scope = "row";
    return tr;
  });
  $(id).replaceChildren(...nodes);
}
export function renderPerformance(data, failed) {
  const acquisition = data?.acquisition, age = data?.observation_age_ns;
  const label = !acquisition ? "Unavailable" : failed || !(age <= STALE_NS) ? "Stale" : "Live";
  write("perf-provenance", !acquisition ? "Acquisition observations are unavailable." :
    `${label} · observation age ${text(age)} ns${failed ? " · the last refresh failed" : ""}.`);
  const timing = acquisition?.timings?.request_classification, count = timing?.count ?? 0;
  const none = count === 0 ? "No recent observations" : "Not reported";
  labelled("perf-latency", [
    ["p50", timing?.p50_ns, none], ["p90", timing?.p90_ns, none], ["p95", timing?.p95_ns, none],
    ["p99", timing?.p99_ns, none], ["p99.9", timing?.p999_ns, "Needs 10,000 observations"]
  ], label);
  const rolling = acquisition?.rolling_rates || {}, queue = acquisition?.queue;
  const rate = name => { const value = rolling[name]?.per_second; return typeof value === "number" ? `${value.toFixed(1)} / s` : null; };
  labelled("perf-flow", [
    ["Samples accepted", rate("samples_accepted")], ["Valid frames", rate("frames_valid")],
    ["Queue occupancy", queue ? `${queue.occupancy} / ${queue.capacity}` : null],
    ["Queue high-water", queue?.high_water], ["Dropped (handoff full)", queue?.dropped],
    ["Discarded (close)", queue?.discarded]
  ], label);
  const engines = data?.engines, engine = item => item ? `${item.native ? "native installed" : `native unavailable (${text(item.native_unavailable)})`} · auto selects ${item.auto} · interface ${item.native_interface}` : null;
  pairs("perf-engines", engines ? {data_plane:engine(engines.data_plane), capture:engine(engines.capture)} : null);
}
function renderSoftware(software) {
  const version = typeof software?.version === "string" ? software.version : null, development = software?.development === true;
  write("software-label", version ? `${version} ${development ? "development build" : "software build"}` : "Version unavailable");
  write("software-release", !version ? "The server did not report its version." : development
    ? `PulseBridge Community ${version} is an unreleased development build. It has not passed software qualification.`
    : `PulseBridge Community ${version}. Release and qualification status are not reported by this interface.`);
  write("software-footer", version ? `local ${version} ${development ? "development build" : "build"}` : "version unavailable");
}
function renderFindings(data) {
  const expanded = new Set(Array.from($("findings").querySelectorAll(".finding")).filter(node => node.querySelector("details")?.open).map(node => node.dataset.findingId));
  const focused = document.activeElement?.closest(".finding")?.dataset.findingId;
  const nodes = data.findings.slice(0, 8).map(finding => {
    const node = element("article", undefined, "finding"); node.dataset.findingId = finding.finding_id;
    node.dataset.tone = severityTone(text(finding.severity)); node.dataset.severity = text(finding.severity);
    const head = element("div", undefined, "finding-head"), severity = element("span", finding.severity, "pill");
    severity.dataset.tone = node.dataset.tone;
    head.append(severity, element("h3", `${finding.rule_id} · v${finding.rule_version} · ${finding.severity} · ${finding.state}`));
    node.append(head);
    node.append(element("p", finding.explanation));
    node.append(element("p", `Source ${finding.source_id} / generation ${finding.generation} · ${finding.provenance} · ${finding.clock_domain}`));
    node.append(element("p", `Interpretation: ${finding.interpretation}. Last evidence: ${finding.last_ns} ns.`));
    node.append(element("p", `Investigation: ${finding.action}`));
    node.append(element("p", `Limitations: ${finding.limitations}`));
    const details = element("details"); details.open = expanded.has(finding.finding_id);
    const evidence = pretty({evidence:finding.evidence, threshold:finding.threshold, identities:finding.identities, first_ns:finding.first_ns, last_ns:finding.last_ns});
    const copy = element("button", "Copy evidence JSON", "copy"); copy.type = "button";
    copy.addEventListener("click", () => copyText(copy, evidence));
    details.append(element("summary", "Evidence, thresholds and identities"), element("pre", evidence), copy);
    node.append(details); return node;
  });
  updateSeverityOptions(data.findings.slice(0, 8));
  if (!nodes.length) nodes.push(element("p", "No findings in this retained page. This is not proof of fault-free operation."));
  $("findings").replaceChildren(...nodes);
  filterFindings();
  if (focused) { const node = nodes.find(item => item.dataset.findingId === focused); node?.querySelector("summary")?.focus({preventScroll:true}); }
  write("finding-page", `${data.offset}–${data.offset + data.findings.length} / ${data.retained} retained · ${data.evicted} evicted`);
  $("findings-previous").dataset.end = String(data.offset === 0);
  $("findings-next").dataset.end = String(data.offset + 8 >= data.retained);
  write("diagnostic-summary", `${data.retained} retained findings · ${data.evicted} evicted.`);
}
function updateSeverityOptions(findings) {
  const select = $("finding-severity"), previous = select.value;
  const values = [...new Set(findings.map(finding => text(finding.severity)))].sort();
  if (previous && !values.includes(previous)) values.push(previous);
  const signature = JSON.stringify(values);
  if (select.dataset.signature === signature) return;
  select.dataset.signature = signature;
  select.replaceChildren(option("", "All severities"), ...values.map(value => option(value)));
  select.value = previous;
}
export function filterFindings() {
  const severity = $("finding-severity").value, query = $("finding-search").value.trim().toLowerCase();
  const findings = Array.from($("findings").querySelectorAll(".finding"));
  let shown = 0;
  findings.forEach(node => {
    const visible = (!severity || node.dataset.severity === severity) && (!query || node.textContent.toLowerCase().includes(query));
    node.hidden = !visible; if (visible) shown += 1;
  });
  write("finding-filter-status", severity || query ? `${shown} of ${findings.length} findings on this retained page match. Other pages are not searched.` : "Filters apply to the findings of the current retained page only.");
}
async function copyText(button, value) {
  try { await navigator.clipboard.writeText(value); write("command-status", "Evidence JSON copied to the clipboard."); }
  catch { write("command-status", "The clipboard is not available here; select the evidence text instead."); }
  button.focus({preventScroll:true});
}
function renderOutputs(outputs) {
  const nodes = outputs.slice(-16).map(output => {
    const node = element("article", undefined, output.derived ? "output derived" : "output");
    node.append(element("h3", `${output.derived ? "DERIVED EXPERIMENT" : "ORIGINAL DECODED REPLAY"} · output ${text(output.output_sequence)} / source ${text(output.original_sequence)}`));
    node.append(element("p", output.truncated ? "Projection truncated · consult original configured source for full evidence." : "Bounded output projection."));
    node.append(element("pre", pretty(output))); return node;
  });
  $("outputs").replaceChildren(...(nodes.length ? nodes : [element("p", "No outputs read yet. Use Read outputs or Play.")]));
}

export async function downloadArtifact(artifact, format, valid) {
  const filename = format === "bundle" ? "pulsebridge-evidence.json" : "pulsebridge-result.json";
  if (!artifact || artifact.filename !== filename || artifact.mime_type !== "application/json" || artifact.encoding !== "base64" ||
      !Number.isSafeInteger(artifact.bytes) || artifact.bytes < 1 || artifact.bytes > 40960 ||
      typeof artifact.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(artifact.sha256) ||
      typeof artifact.content !== "string" || artifact.content.length > 54616 || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(artifact.content)) throw new Error("invalid_artifact");
  const binary = atob(artifact.content);
  if (binary.length !== artifact.bytes || btoa(binary) !== artifact.content) throw new Error("invalid_artifact");
  const bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), value => value.toString(16).padStart(2, "0")).join("");
  if (digest !== artifact.sha256) throw new Error("artifact_integrity");
  if (!valid()) throw new Error("stale_result");
  save(filename, bytes);
  write("research-export-status", `${filename}: prepared; browser download requested (${artifact.bytes} bytes). Filesystem durability is not confirmed.`);
}
