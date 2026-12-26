// Plots on a canvas: a line over time, a histogram and the stages of a record. One axis each.
import {$, duration, element, fixed, known, token} from "/studio-common.js";

const drawn = new Map();  // Host id -> what is needed to draw it again and to answer the cursor.

function surface(id, label) {
  const host = $(id);
  let canvas = host.querySelector("canvas");
  if (!canvas) {
    canvas = element("canvas");
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "img");
    const readout = element("output");
    readout.hidden = true;
    host.append(canvas, readout);
    canvas.addEventListener("pointermove", event => cursor(id, event.clientX - canvas.getBoundingClientRect().left));
    canvas.addEventListener("pointerleave", () => cursor(id, null));
    canvas.addEventListener("blur", () => cursor(id, null));
    canvas.addEventListener("keydown", event => {
      const step = {ArrowLeft: -1, ArrowRight: 1}[event.key];
      const plot = drawn.get(id);
      if (!step || !plot?.marks.length) return;
      event.preventDefault();
      const at = plot.at === null ? plot.marks.length - 1 : Math.min(plot.marks.length - 1, Math.max(0, plot.at + step));
      cursor(id, plot.marks[at].x);
    });
  }
  canvas.setAttribute("aria-label", label);
  const box = canvas.getBoundingClientRect();
  if (!box.width || !box.height) return null;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(box.width * ratio);
  canvas.height = Math.round(box.height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = `10px ${token("--pb-mono")}`;
  return {ctx, w: box.width, h: box.height, grid: token("--pb-chart-grid"), ink: token("--pb-chart-axis"),
    colours: [token("--st-series-1"), token("--st-series-2"), token("--st-series-3")], back: token("--pb-surface")};
}

function cursor(id, x) {
  const plot = drawn.get(id), readout = $(id).querySelector("output");
  if (!plot) return;
  plot.at = null;
  if (x !== null && plot.marks.length) {
    plot.marks.forEach((mark, index) => {
      if (plot.at === null || Math.abs(mark.x - x) < Math.abs(plot.marks[plot.at].x - x)) plot.at = index;
    });
  }
  readout.hidden = plot.at === null;
  if (plot.at === null) return;
  const mark = plot.marks[plot.at];
  readout.textContent = mark.text;
  const half = readout.offsetWidth / 2;
  readout.style.left = `${Math.min(plot.width - half, Math.max(half, mark.x))}px`;
}

function keep(id, marks, width) {
  const at = drawn.get(id)?.at ?? null;
  drawn.set(id, {marks, width, at: null});
  if (at !== null && marks.length) cursor(id, marks[Math.min(at, marks.length - 1)].x);
  else $(id).querySelector("output").hidden = true;
}

const empty = (view, message) => {
  view.ctx.fillStyle = view.ink;
  view.ctx.textAlign = "center";
  view.ctx.fillText(message, view.w / 2, view.h / 2);
};

function ceiling(value) {
  if (!(value > 0)) return 1;
  const size = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 2.5, 5, 10].map(step => step * size).find(step => step >= value * (1 - 1e-9));
}

function dot(view, x, y, colour, ring) {
  view.ctx.beginPath();
  view.ctx.arc(x, y, ring ? 4 : 3.5, 0, Math.PI * 2);
  view.ctx.fillStyle = ring ? view.back : colour;
  view.ctx.fill();
  view.ctx.strokeStyle = colour;
  view.ctx.lineWidth = 2;
  view.ctx.stroke();
}

/**
 * Lines over time. points: [{at (ms), key}], series: [{name, get}]. A missing value, a new
 * session or a pause of more than three periods breaks the line; nothing is filled in.
 */
export function linePlot(id, {name, points, series, seconds, period, back = 0, end, signed = false, digits = 1}) {
  const last = points.length ? points[points.length - 1] : null;
  const latest = last ? series.map(item => `${item.name} ${fixed(item.get(last), digits)}`).join(", ") : "no observations";
  const view = surface(id, `${name}. Latest: ${latest}. Left and right arrow keys read the values.`);
  const value = $(`${id}-value`);
  if (value) value.textContent = last ? series.map(item => fixed(item.get(last), digits)).join(" / ") : "Unavailable";
  if (series.length > 1 && !$(id).nextElementSibling?.classList.contains("legend")) {
    const legend = element("ul", undefined, "legend");
    legend.append(...series.map(item => element("li", item.name)));
    $(id).after(legend);
  }
  if (!view) return;
  const {ctx, w, h} = view, left = 46, right = w - 8, top = 10, bottom = h - 20;
  const values = points.flatMap(point => series.map(item => item.get(point)).filter(known));
  const high = ceiling(Math.max(0, ...values.map(Math.abs))), low = signed && values.some(item => item < 0) ? -high : 0;
  const y = item => bottom - (bottom - top) * (item - low) / (high - low);
  const x = point => right - (right - left) * ((end ?? last.at) - point.at) / (seconds * 1000);
  for (let line = 0; line <= 4; line++) {
    const level = low + (high - low) * line / 4;
    ctx.strokeStyle = view.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, y(level));
    ctx.lineTo(right, y(level));
    ctx.stroke();
    ctx.fillStyle = view.ink;
    ctx.textAlign = "right";
    ctx.fillText(Number(level.toPrecision(3)).toLocaleString("en"), left - 6, y(level) + 3);
  }
  ctx.textAlign = "left";
  ctx.fillText(`${seconds + back} s ago`, left, h - 5);
  ctx.textAlign = "right";
  ctx.fillText(back ? `${back} s ago` : "latest", right, h - 5);
  if (!values.length) {
    empty(view, "No values yet");
    keep(id, [], w);
    return;
  }
  series.forEach((item, index) => {
    ctx.strokeStyle = view.colours[index];
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    let before = null;
    ctx.beginPath();
    for (const point of points) {
      const found = item.get(point);
      const joined = before && before.key === point.key && point.at - before.at <= 3 * period;
      if (!known(found)) { before = null; continue; }
      if (joined) ctx.lineTo(x(point), y(found));
      else { ctx.moveTo(x(point), y(found)); ctx.lineTo(x(point) + .01, y(found)); }
      before = point;
    }
    ctx.lineCap = "round";
    ctx.stroke();
    const end = item.get(last);
    if (known(end)) dot(view, x(last), y(end), view.colours[index]);
  });
  keep(id, points.map(point => ({x: x(point),
    text: [`${(((end ?? last.at) + back * 1000 - point.at) / 1000).toFixed(0)} s before the latest`,
      ...series.map(item => `${item.name}: ${fixed(item.get(point), digits)}`)].join("\n")})), w);
}

/** Mean and upper limit of the 99th percentile of each stage, on one logarithmic time axis. */
export function stagePlot(id, stages) {
  const usable = stages.filter(stage => known(stage.mean) && stage.mean > 0);
  const view = surface(id, `Stage times: ${usable.map(stage => `${stage.name}, mean ${duration(stage.mean)}`).join("; ") || "no values"}. The table below has all values.`);
  if (!view) return;
  const {ctx, w, h} = view, left = Math.min(150, w * .38), right = w - 16, top = 6, bottom = h - 20;
  if (!usable.length) {
    empty(view, "No stage times yet");
    keep(id, [], w);
    return;
  }
  const all = usable.flatMap(stage => [stage.mean, stage.p99].filter(item => known(item) && item > 0));
  const low = Math.floor(Math.log10(Math.min(...all))), high = Math.max(low + 1, Math.ceil(Math.log10(Math.max(...all))));
  const x = value => left + (right - left) * (Math.log10(value) - low) / (high - low);
  const room = (right - left) / (high - low), every = Math.ceil(46 / room);
  for (let power = low; power <= high; power++) {
    ctx.strokeStyle = view.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x(10 ** power), top);
    ctx.lineTo(x(10 ** power), bottom);
    ctx.stroke();
    if ((power - low) % every) continue;
    ctx.fillStyle = view.ink;
    ctx.textAlign = "center";
    ctx.fillText(duration(10 ** power), x(10 ** power), h - 5);
  }
  const step = (bottom - top) / usable.length;
  const marks = [];
  usable.forEach((stage, index) => {
    const y = top + step * (index + .5);
    ctx.fillStyle = view.ink;
    ctx.textAlign = "right";
    ctx.fillText(stage.name, left - 12, y + 3, left - 14);
    if (known(stage.p99)) {
      ctx.strokeStyle = view.colours[0];
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x(stage.mean), y);
      ctx.lineTo(x(stage.p99), y);
      ctx.stroke();
      dot(view, x(stage.p99), y, view.colours[0], true);
    }
    dot(view, x(stage.mean), y, view.colours[0]);
    marks.push({x: x(stage.mean), text: `${stage.name}\nmean ${duration(stage.mean)}\np99 at most ${duration(stage.p99)}`});
  });
  keep(id, marks, w);
}

/** Buckets of a duration histogram: bucket b holds 2^(b-1) up to 2^b - 1 nanoseconds. */
export function histogram(id, name, buckets) {
  const total = (buckets ?? []).reduce((sum, [, number]) => sum + number, 0);
  const view = surface(id, `Histogram, ${name}: ${total} records. Left and right arrow keys read the buckets.`);
  if (!view) return;
  const {ctx, w, h} = view, left = 46, right = w - 8, top = 14, bottom = h - 20;
  if (!total) {
    empty(view, "No recording to measure yet");
    keep(id, [], w);
    return;
  }
  const first = buckets[0][0], last = buckets[buckets.length - 1][0], wide = (right - left) / (last - first + 1);
  const most = Math.max(...buckets.map(([, number]) => number)), high = ceiling(most / total * 100);
  for (const level of [0, high / 2, high]) {
    const y = bottom - (bottom - top) * level / high;
    ctx.strokeStyle = view.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, y);
    ctx.lineTo(right, y);
    ctx.stroke();
    ctx.fillStyle = view.ink;
    ctx.textAlign = "right";
    ctx.fillText(`${Number(level.toPrecision(3))} %`, left - 6, y + 3);
  }
  const every = Math.ceil(52 / wide), marks = [];
  for (const [bit, number] of buckets) {
    const x = left + wide * (bit - first), tall = Math.max(1, (bottom - top) * number / total * 100 / high);
    const thick = Math.min(24, wide - 2);
    ctx.fillStyle = view.colours[0];
    ctx.beginPath();
    ctx.roundRect(x + (wide - thick) / 2, bottom - tall, thick, tall, [Math.min(4, tall), Math.min(4, tall), 0, 0]);
    ctx.fill();
    marks.push({x: x + wide / 2, text: `below ${duration(2 ** bit)}\n${number.toLocaleString("en")} records\n${(number / total * 100).toFixed(2)} %`});
  }
  ctx.fillStyle = view.ink;
  ctx.textAlign = "center";
  for (let bit = first; bit <= last; bit += every) ctx.fillText(`<${duration(2 ** bit)}`, left + wide * (bit - first + .5), h - 5);
  keep(id, marks, w);
}

export function forget() {
  for (const id of drawn.keys()) $(id).replaceChildren();
  drawn.clear();
}
