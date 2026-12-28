// The record table draws only the rows that can be seen. The list behind it has a fixed limit.
import {$, element, text} from "/studio-common.js";

const HEIGHT = 26, SPARE = 6, LIMIT = 2000;
const COLUMNS = [["Number", "number"], ["Symbol", "symbol"], ["Movement %", "movement_pct"], ["Latency µs", "latency_us"],
  ["Boot", "boot_id"], ["Sequence", "sequence"], ["Request", "request_id"], ["Source", "source_kind"]];
let list = [], shown = [], frozen = null, chosen = null, unread = 0, onChoose = () => {};

const host = () => $("record-table");

export function setup(callback) {
  onChoose = callback;
  host().setAttribute("role", "grid");
  host().addEventListener("scroll", () => {
    const node = host();
    if (node.scrollHeight - node.scrollTop - node.clientHeight > 2 * HEIGHT) $("record-follow").checked = false;
    draw();
  });
  host().addEventListener("click", event => {
    const number = event.target.closest("tr[data-number]")?.dataset.number;
    if (number) choose(Number(number));
  });
  host().addEventListener("keydown", event => {
    const step = {ArrowUp: -1, ArrowDown: 1, PageUp: -10, PageDown: 10, Home: -Infinity, End: Infinity}[event.key];
    if (!step || !shown.length) return;
    event.preventDefault();
    let at = chosen === null ? -1 : shown.findIndex(item => item.number >= chosen), next = shown.length - 1;
    if (at >= 0 || step === -Infinity) {
      if (step > 0 && shown[at].number !== chosen) at -= 1;  // The chosen record has left the list: go on from its place.
      next = Math.min(next, Math.max(0, at + step));
    }
    $("record-follow").checked = next === shown.length - 1;
    const node = host(), y = next * HEIGHT;
    if (y < node.scrollTop) node.scrollTop = y;
    else if (y + 2 * HEIGHT > node.scrollTop + node.clientHeight) node.scrollTop = y + 2 * HEIGHT - node.clientHeight;
    choose(shown[next].number);
  });
  $("record-filter").addEventListener("input", () => refresh());
  $("record-follow").addEventListener("change", () => refresh());
}

function choose(number) {
  chosen = number;
  onChoose(shown.find(item => item.number === number) ?? null);
  draw();
}

export function add(records, skipped = 0) {
  unread = skipped;
  if (!records.length) return;
  list = list.concat(records);
  const surplus = Math.max(0, list.length - LIMIT);
  if (surplus) list = list.slice(surplus);
  if (frozen === null) refresh(surplus);
}

export function clear() {
  list = [];
  shown = [];
  frozen = null;
  chosen = null;
  unread = 0;
  $("record-filter").value = "";
  $("record-follow").checked = true;
  draw();
}

export function freeze(paused) {
  frozen = paused ? list : null;
  refresh();
}

export const visible = () => shown;

export function refresh(removed = 0) {
  const query = $("record-filter").value.trim().toLowerCase();
  const source = frozen ?? list;
  shown = query ? source.filter(item => COLUMNS.some(([, key]) => text(item[key]).toLowerCase().includes(query))) : source;
  $("record-note").textContent = `${shown.length.toLocaleString("en")} of ${source.length.toLocaleString("en")} records kept by this page (limit ${LIMIT.toLocaleString("en")}).${unread ? ` ${unread.toLocaleString("en")} more passed while this table was closed.` : ""}${frozen ? " Display paused." : ""}`;
  const node = host();
  if (removed && !query && !$("record-follow").checked) node.scrollTop = Math.max(0, node.scrollTop - removed * HEIGHT);
  draw();
  if ($("record-follow").checked && !frozen) {
    node.scrollTop = node.scrollHeight;
    draw();
  }
}

export function draw() {
  const node = host();
  if (!node.clientHeight) return;
  const first = Math.max(0, Math.min(shown.length - 1, Math.floor(node.scrollTop / HEIGHT)) - SPARE);
  const last = Math.min(shown.length, first + Math.ceil(node.clientHeight / HEIGHT) + 2 * SPARE);
  let body = node.querySelector("tbody");
  if (!body) {
    const table = element("table"), head = element("thead"), row = element("tr");
    body = element("tbody");
    table.setAttribute("role", "presentation");
    row.append(...COLUMNS.map(([name]) => { const cell = element("th", name); cell.scope = "col"; cell.setAttribute("role", "columnheader"); return cell; }));
    row.setAttribute("role", "row");
    head.append(row);
    table.append(head, body);
    node.append(table);
  }
  const space = rows => {
    const row = element("tr", undefined, "space"), cell = element("td");
    cell.colSpan = COLUMNS.length;
    cell.style.height = `${rows * HEIGHT}px`;
    row.setAttribute("aria-hidden", "true");
    row.append(cell);
    return row;
  };
  const nodes = shown.slice(first, last).map((item, index) => {
    const row = element("tr");
    row.dataset.number = item.number;
    row.id = `record-${item.number}`;
    row.setAttribute("role", "row");
    row.setAttribute("aria-rowindex", first + index + 2);
    row.setAttribute("aria-selected", item.number === chosen);
    row.append(...COLUMNS.map(([, key]) => { const cell = element("td", item[key]); cell.setAttribute("role", "gridcell"); return cell; }));
    return row;
  });
  body.replaceChildren(space(first), ...nodes, space(shown.length - last));
  node.setAttribute("aria-rowcount", shown.length + 1);
  if (nodes.some(row => row.id === `record-${chosen}`)) node.setAttribute("aria-activedescendant", `record-${chosen}`);
  else node.removeAttribute("aria-activedescendant");
}
