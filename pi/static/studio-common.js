// Small shared pieces of the Studio page. Text is always set as text, never as markup.
export const $ = id => document.getElementById(id);
export const text = value => value === null || value === undefined ? "Unavailable" : typeof value === "object" ? JSON.stringify(value) : String(value);
export const pretty = value => value == null ? "Unavailable" : JSON.stringify(value, null, 2);

export function write(id, value) {
  const node = $(id), next = text(value);
  if (node.textContent !== next) node.textContent = next;  // Unchanged text is not announced or painted again.
}

export function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = text(value);
  if (className) node.className = className;
  return node;
}

export function option(value, label) {
  const node = element("option", label ?? value);
  node.value = value;
  return node;
}

/** Fill a select only when its entries changed, and keep the choice if it still exists. */
export function choices(id, entries) {
  const select = $(id), signature = JSON.stringify(entries), previous = select.value;
  if (select.dataset.signature === signature) return;
  select.dataset.signature = signature;
  select.replaceChildren(...entries.map(([value, label]) => option(value, label)));
  if (entries.some(([value]) => value === previous)) select.value = previous;
}

export function tone(node, value) {
  if (node.dataset.tone !== value) node.dataset.tone = value;
}

export function pill(id, value, kind) {
  write(id, value);
  tone($(id), kind);
}

/** A list of names and values. The value may be [value, reason]: the reason is shown if it is missing. */
export function pairs(id, value) {
  const entries = value && typeof value === "object" ? Object.entries(value).slice(0, 40) : [["Observation", null]];
  const signature = JSON.stringify(entries), host = $(id);
  if (host.dataset.signature === signature) return;
  host.dataset.signature = signature;
  host.replaceChildren(...entries.flatMap(([key, item]) => {
    const [shown, reason] = Array.isArray(item) ? item : [item, null];
    const known = shown !== null && shown !== undefined;
    return [element("dt", key.replaceAll("_", " ")), element("dd", known || !reason ? shown : `Unavailable: ${reason}`)];
  }));
}

export function cells(values, words = []) {
  const row = element("tr");
  values.forEach((value, index) => row.append(element("td", value, words.includes(index) ? "words" : undefined)));
  return row;
}

export function rows(id, nodes, columns, empty) {
  if (!nodes.length) {
    const cell = element("td", empty, "words");
    cell.colSpan = columns;
    const row = element("tr");
    row.append(cell);
    nodes = [row];
  }
  $(id).replaceChildren(...nodes);
}

const units = [[1e9, "s"], [1e6, "ms"], [1e3, "µs"], [1, "ns"]];
export function duration(ns) {
  if (typeof ns !== "number" || !Number.isFinite(ns)) return "Unavailable";
  const [size, unit] = units.find(([limit]) => Math.abs(ns) >= limit) ?? units[3];
  return `${Number((ns / size).toPrecision(3))} ${unit}`;
}
export const known = value => typeof value === "number" && Number.isFinite(value);
export const count = value => known(value) ? value.toLocaleString("en") : "Unavailable";
export const fixed = (value, digits = 1) => known(value) ? value.toFixed(digits) : "Unavailable";
export const token = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** What a stable error code of the server means and what helps. A code that is not listed is shown as it is. */
const advice = {
  link_lost: ["The device does not answer.", "Check the cable and the power. The Python engine keeps trying; you can also disconnect."],
  acquisition_stopped: ["The session stopped by itself.", "Look at the health evidence, then connect again. Studio does not reconnect by itself."],
  cancelled: ["You cancelled the command.", "Nothing more to do."],
  cleanup_incomplete: ["The session did not end cleanly in time.", "Restart Studio before you use the device again."],
  experiment_run_failed: ["The comparison stopped early.", "Open its runs: the error of each run is listed."],
  invalid_configuration: ["The settings do not fit together.", "The native engine has no compat profile. Check rate and port."],
  invalid_recording_options: ["The recording settings do not fit together.", "A batch size only fits the batch and adaptive policies."],
  native_engine_unavailable: ["The native engine is not installed here.", "Choose the Python engine, or build the native libraries."],
  no_recording: ["No recording is running.", "Start one first."],
  port_not_listed: ["The port is not one that this server found.", "Plug the device in and open the connection form again."],
  recording_active: ["A recording is running.", "Stop it first."],
  recording_failed: ["The writer reported an error.", "Verify the file before you use it, and check the free space."],
  recording_unavailable: ["This server has no capture directory.", "Start Studio with --capture-root."],
  request_budget_reopen_session: ["This page sent 256 commands, the limit of one sign-in.", "Lock Studio and sign in again."],
  runtime_busy: ["Another command is still running.", "Wait for it, or cancel it."],
  session_already_open: ["A session is open already.", "Disconnect first."],
  session_not_open: ["No session is open.", "Connect first."],
  session_owned_elsewhere: ["Another program owns this session.", "Control it there. Studio only shows it."],
  snapshot_failed: ["A snapshot could not be taken.", "If this repeats, disconnect and connect again."],
  timeout: ["No answer in time.", "Look at the present state before you repeat the command."],
  transport_open_error: ["The device could not be opened.", "Check the cable, the port and the permissions."],
};
export function explain(code) {
  const [problem, help] = advice[code] ?? [null, "Look at the event log and the findings."];
  return {problem: problem ? `${problem} (${text(code)})` : text(code), help};
}
