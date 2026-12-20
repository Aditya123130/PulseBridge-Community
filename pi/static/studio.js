"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const api = "/api/studio/v1/";
  let operator = "", session = "", snapshot = null, view = "Overview", offset = 0;
  let timer = null, active = null, busy = false, stopped = false, lastFetch = 0, stale = false;
  let history = [], historyIdentity = "", lastTimestamp = null;
  const description = {
    Overview: "A coherent view of acquisition and owned experiments.",
    Acquisition: "Actual generation identity, connection evidence and protocol counters.",
    Observability: "Bounded host measurements, sample handoff and structured events.",
    Performance: "Backed latency, throughput and engine figures, each labelled live, stale or unavailable.",
    Captures: "Inspect configured local sources without changing original evidence.",
    Replay: "Control an owned, validated decoded replay on its logical clock.",
    Faults: "Configure supported, deterministic decoded fault experiments.",
    Diagnostics: "Trace observed conditions to rule identity and bounded evidence.",
    Evidence: "Preserve the distinction between original sources and derived outputs.",
    Experiments: "Inspect owned lifecycle, campaign identity and independent populations.",
    Configuration: "Actual capabilities, resource limits and documented boundaries."
  };
  const text = value => value === null || value === undefined ? "Unavailable" : typeof value === "object" ? JSON.stringify(value) : String(value);
  const write = (id, value) => { $(id).textContent = text(value); };
  const pretty = value => value == null ? "Unavailable" : JSON.stringify(value, null, 2);
  // Presentation tones only; every state is also written as text.
  const toneFor = {
    connection: {Connected:"success", Loading:"active", Stale:"warning", Locked:"neutral"},
    experiment: {created:"neutral", preparing:"active", ready:"neutral", running:"active", paused:"neutral", exhausted:"neutral", completed:"success", cancelled:"warning", failed:"error", closed:"neutral"},
    capture: {complete_verified:"success", verified:"success", incomplete:"warning", invalid:"error"}
  };
  const severityTone = value => /crit|error|fail|fatal/i.test(value) ? "error" : /warn/i.test(value) ? "warning" : "neutral";
  function connection(value) {
    write("connection-status", value);
    const tone = Object.entries(toneFor.connection).find(([prefix]) => value.startsWith(prefix));
    $("connection-status").dataset.tone = tone ? tone[1] : "warning";
  }
  const token = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  let chartPlot = null;
  function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = text(value);
    if (className) node.className = className;
    return node;
  }
  function pairs(id, value) {
    const entries = value && typeof value === "object" ? Object.entries(value).slice(0, 40) : [["Observation", null]];
    const nodes = [];
    entries.forEach(([key, item]) => nodes.push(element("dt", key.replaceAll("_", " ")), element("dd", item)));
    $(id).replaceChildren(...nodes);
  }
  // M13: every performance figure is labelled; unknown is never drawn as zero.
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
  function renderPerformance(data, failed) {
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
    write("software-qualification", version ? `${version}${development ? " development" : ""} · not qualified by this interface` : "Version unavailable");
    write("software-release", !version ? "The server did not report its version." : development
      ? `PulseBridge Community ${version} is an unreleased development build. It has not passed software qualification.`
      : `PulseBridge Community ${version}. Release and qualification status are not reported by this interface.`);
    write("software-footer", version ? `local ${version} ${development ? "development build" : "build"}` : "version unavailable");
  }
  function selectedView(name) {
    view = name;
    write("view-title", name); write("view-description", description[name]); write("crumb", name);
    document.querySelectorAll("[data-panel]").forEach(node => { node.hidden = node.dataset.panel !== name; });
    document.querySelectorAll("nav button").forEach(node => {
      if (node.dataset.view === name) node.setAttribute("aria-current", "page");
      else node.removeAttribute("aria-current");
    });
    $("research-workspace").hidden = !["Experiments", "Evidence"].includes(name);
    $("capture-workspace").hidden = !["Captures", "Replay", "Faults"].includes(name);
    $("experiment-workspace").hidden = !["Replay", "Faults", "Experiments"].includes(name);
    if (name === "Overview") drawChart();
  }
  function renderCatalog(captures) {
    const selected = $("capture-select").value;
    const signature = JSON.stringify(captures);
    if ($("capture-select").dataset.signature === signature) return;
    $("capture-select").dataset.signature = signature;
    const options = captures.slice(0, 16).map(item => {
      const node = element("option", item.name); node.value = item.id; return node;
    });
    if (!options.length) { const node = element("option", "No captures available"); node.value = ""; options.push(node); }
    $("capture-select").replaceChildren(...options);
    if (captures.some(item => item.id === selected)) $("capture-select").value = selected;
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
    $("findings-previous").disabled = busy || stale || offset === 0;
    $("findings-next").disabled = busy || stale || offset + 8 >= data.retained;
    write("diagnostic-summary", `${data.retained} retained findings · ${data.evicted} evicted. Open Diagnostics for actual severity, lifecycle and evidence.`);
  }
  function updateSeverityOptions(findings) {
    const select = $("finding-severity"), previous = select.value;
    const values = [...new Set(findings.map(finding => text(finding.severity)))].sort();
    if (previous && !values.includes(previous)) values.push(previous);
    const signature = JSON.stringify(values);
    if (select.dataset.signature === signature) return;
    select.dataset.signature = signature;
    const all = element("option", "All severities"); all.value = "";
    select.replaceChildren(all, ...values.map(value => { const node = element("option", value); node.value = value; return node; }));
    select.value = previous;
  }
  function filterFindings() {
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
    catch { write("command-status", "Clipboard unavailable in this browser context; select the evidence text instead."); }
    button.focus({preventScroll:true});
  }
  function renderOutputs(outputs) {
    const nodes = outputs.slice(-16).map(output => {
      const node = element("article", undefined, output.derived ? "output derived" : "output");
      node.append(element("h3", `${output.derived ? "DERIVED EXPERIMENT" : "ORIGINAL DECODED REPLAY"} · output ${text(output.output_sequence)} / source ${text(output.original_sequence)}`));
      node.append(element("p", output.truncated ? "Projection truncated · consult original configured source for full evidence." : "Bounded output projection."));
      node.append(element("pre", pretty(output))); return node;
    });
    $("outputs").replaceChildren(...(nodes.length ? nodes : [element("p", "No outputs read yet. Use Read outputs in Replay.")]));
  }
  function drawChart() {
    const canvas = $("rate-chart"), rect = canvas.getBoundingClientRect();
    if (!rect.width) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * ratio); canvas.height = Math.round(rect.height * ratio);
    const ctx = canvas.getContext("2d"); ctx.scale(ratio, ratio);
    const grid = token("--pb-chart-grid"), axis = token("--pb-chart-axis"), line = token("--pb-chart-1");
    const w = rect.width, h = rect.height, left = 48, top = 14, bottom = h - 24;
    const maximum = Math.max(1, ...history.map(point => point.rate)) * 1.1;
    ctx.font = `10px ${token("--pb-mono")}`;
    for (let i = 0; i < 4; i++) {
      const y = top + (bottom - top) * i / 3;
      ctx.strokeStyle = grid; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(w - 10, y); ctx.stroke();
      ctx.fillStyle = axis; ctx.textAlign = "right"; ctx.fillText((maximum * (1 - i / 3)).toFixed(0) + "/s", left - 6, y + 3);
    }
    ctx.textAlign = "left"; chartPlot = null;
    if (!history.length) { ctx.fillStyle = axis; ctx.fillText("No supported rate observations", left + 10, top + 40); $("rate-readout").hidden = true; return; }
    const first = history[0].at, span = Math.max(1, history[history.length - 1].at - first);
    const xy = point => [left + (w - left - 12) * (point.at - first) / span, bottom - (bottom - top) * point.rate / maximum];
    const segments = [];
    history.forEach((point, index) => { if (!index || point.at - history[index - 1].at > 4000) segments.push([point]); else segments[segments.length - 1].push(point); });
    for (const segment of segments) {
      if (segment.length < 2) continue;
      const fill = ctx.createLinearGradient(0, top, 0, bottom); fill.addColorStop(0, line + "30"); fill.addColorStop(1, line + "00");
      ctx.beginPath(); ctx.moveTo(xy(segment[0])[0], bottom); segment.forEach(point => ctx.lineTo(...xy(point))); ctx.lineTo(xy(segment[segment.length - 1])[0], bottom); ctx.closePath(); ctx.fillStyle = fill; ctx.fill();
    }
    ctx.strokeStyle = line; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.beginPath();
    segments.forEach(segment => segment.forEach((point, index) => { const [x,y] = xy(point); if (!index) ctx.moveTo(x,y); else ctx.lineTo(x,y); })); ctx.stroke();
    const [x,y] = xy(history[history.length - 1]); ctx.fillStyle = line; ctx.beginPath(); ctx.arc(x,y,3,0,Math.PI*2); ctx.fill();
    ctx.fillStyle = axis; ctx.fillText(new Date(first).toLocaleTimeString(), left, h - 6); ctx.textAlign = "right"; ctx.fillText(new Date(history[history.length - 1].at).toLocaleTimeString(), w - 10, h - 6);
    chartPlot = {xy, width:w};
  }
  function chartHover(event) {
    const readout = $("rate-readout");
    if (!chartPlot || !history.length) { readout.hidden = true; return; }
    const px = event.clientX - $("rate-chart").getBoundingClientRect().left;
    let nearest = history[0];
    for (const point of history) if (Math.abs(chartPlot.xy(point)[0] - px) < Math.abs(chartPlot.xy(nearest)[0] - px)) nearest = point;
    readout.textContent = `${new Date(nearest.at).toLocaleTimeString()} · ${nearest.rate.toFixed(1)} records/s (fetch time)`;
    readout.style.left = Math.min(Math.max(chartPlot.xy(nearest)[0], 110), chartPlot.width - 110) + "px";
    readout.hidden = false;
  }
  function renderResearch(research) {
    const results = Array.isArray(research?.results) ? research.results.slice(0, 4) : [];
    for (const id of ["research-left", "research-right"]) {
      const select = $(id), previous = select.value;
      const signature = JSON.stringify(results);
      if (select.dataset.signature !== signature) {
        const empty = element("option", "No result selected"); empty.value = "";
        const nodes = results.map(item => {
          const node = element("option", `${item.kind} / ${item.model ?? "baseline"} / ${item.complete ? "complete" : "incomplete"} / delivered ${text(item.delivered)} / observed ${text(item.observed)} / ${item.result_id}`);
          node.value = item.result_id; return node;
        });
        select.replaceChildren(empty, ...nodes); select.dataset.signature = signature;
        if (results.some(item => item.result_id === previous)) select.value = previous;
      }
    }
    write("research-summary", `${results.length} / 4 retained results · ${text(research?.evicted ?? 0)} evicted · error ${text(research?.error ?? "none")}`);
    write("research-comparison", research?.comparison ? pretty(research.comparison) : "No comparison requested.");
  }
  function selectedResults() {
    const ids = [$("research-left").value, $("research-right").value].filter(Boolean);
    const retained = snapshot?.research?.results ?? [];
    if (!ids.length || new Set(ids).size !== ids.length || !ids.every(id => retained.some(item => item.result_id === id))) throw new Error("Select one or two distinct retained results.");
    return ids;
  }
  async function downloadArtifact(artifact, format) {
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
    if (stopped || !session) throw new Error("stale_result");
    const url = URL.createObjectURL(new Blob([bytes], {type:"application/json"}));
    const anchor = element("a"); anchor.href = url; anchor.download = filename; anchor.hidden = true;
    try { document.body.append(anchor); anchor.click(); }
    finally { anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
    write("research-export-status", `${filename}: prepared; browser download requested (${artifact.bytes} bytes). Filesystem durability is not confirmed.`);
  }
  function controls() {
    const status = snapshot?.experiment?.status;
    const state = status?.state;
    const executable = ["ready", "paused", "running"].includes(state);
    const unavailable = busy || stale || !session;
    const researchUnavailable = unavailable || Boolean(snapshot?.browser?.closing) || Boolean(snapshot?.experiment?.pending) || state === "preparing" || status?.shutdown_error === "cleanup_timeout";
    const left = $("research-left").value, right = $("research-right").value;
    for (const id of ["research-left", "research-right", "research-format"]) $(id).disabled = researchUnavailable;
    $("research-compare").disabled = researchUnavailable || !left || !right || left === right;
    $("research-export").disabled = researchUnavailable || (!left && !right) || (Boolean(left) && left === right);
    $("inspect").disabled = unavailable || !$("capture-select").value;
    for (const id of ["prepare-replay", "fault-form"]) {
      const node = id === "fault-form" ? $(id).querySelector("button") : $(id);
      node.disabled = unavailable || !$("capture-select").value || Boolean(snapshot?.experiment);
    }
    document.querySelectorAll("[data-action]").forEach(node => {
      const action = node.dataset.action;
      const allowed = {start:state === "ready",step:["ready","paused"].includes(state),advance:["ready","paused"].includes(state),pause:state === "running",resume:state === "paused",read:(status?.pending || 0) > 0,cancel:executable || state === "preparing" || state === "exhausted",close:Boolean(status)};
      node.disabled = unavailable || !allowed[action];
    });
    $("logout").disabled = !session || busy;
  }
  function render(data) {
    if (!data || data.schema_version !== 1 || !data.browser || !Array.isArray(data.captures) || !Array.isArray(data.outputs) || !data.diagnostics || !Array.isArray(data.diagnostics.findings)) throw new Error("invalid_response");
    snapshot = data; lastFetch = Date.now(); stale = false;
    const acquisition = data.acquisition;
    write("browser-id", `Browser owner ${data.browser.id}`);
    connection("Connected · authenticated local session");
    $("freshness").classList.remove("stale");
    write("freshness", `Latest fetch ${new Date(lastFetch).toLocaleTimeString()} · acquisition observation age ${text(data.observation_age_ns)} ns · unavailable values remain unknown.`);
    write("lifecycle", acquisition?.lifecycle);
    write("source-kind", acquisition ? `${acquisition.source_kind}${acquisition.source_kind === "software_fixture" ? " · SIMULATED" : ""}` : "Source unavailable");
    write("delivered", acquisition?.metrics?.delivered);
    write("queue-overview", acquisition ? `${text(acquisition.queue?.occupancy)} / ${text(acquisition.queue?.capacity)}` : "Unavailable");
    const occupancy = acquisition?.queue?.occupancy, capacity = acquisition?.queue?.capacity;
    const fraction = Number.isFinite(occupancy) && Number.isFinite(capacity) && capacity > 0 ? Math.min(1, Math.max(0, occupancy / capacity)) : 0;
    $("queue-meter").style.width = `${(fraction * 100).toFixed(1)}%`;
    $("queue-meter").dataset.tone = fraction >= 0.9 ? "warning" : "";
    write("experiment-overview", data.experiment ? `${data.experiment.kind} · ${data.experiment.status.state}` : "None");
    const identities = acquisition ? {session_id:acquisition.session_id,generation:acquisition.generation,source_kind:acquisition.source_kind,health:acquisition.health} : null;
    pairs("overview-identities", identities);
    pairs("acquisition-identity", acquisition ? {...identities,lifecycle:acquisition.lifecycle,timestamp_ns:acquisition.timestamp_ns} : null);
    pairs("protocol-counters", acquisition?.counters);
    pairs("queue-details", acquisition?.queue);
    write("health-evidence", pretty(acquisition?.health_evidence));
    write("rates", pretty({lifetime:acquisition?.rates ?? null,rolling:acquisition?.rolling_rates ?? null}));
    const timingRows = Object.entries(acquisition?.timings || {}).slice(0, 8).map(([name, timing]) => {
      const tr = element("tr");
      [name,timing.count,timing.p50_ns,timing.p95_ns,timing.p99_ns,timing.lifetime_count].forEach(value => tr.append(element("td",value)));
      return tr;
    });
    if (!timingRows.length) { const tr = element("tr"), td = element("td", "No timing observations available."); td.colSpan = 6; tr.append(td); timingRows.push(tr); }
    $("timing-rows").replaceChildren(...timingRows);
    write("events", pretty(data.events));
    renderPerformance(data, false); renderSoftware(data.software);
    renderCatalog(data.captures);
    if (data.capture_inspection) {
      const state = typeof data.capture_inspection.state === "string" ? data.capture_inspection.state : null;
      const nodes = [element("pre", pretty(data.capture_inspection))];
      if (state) {
        const row = element("div", undefined, "capture-state"), badge = element("span", state, "pill");
        badge.dataset.tone = toneFor.capture[state] ?? "neutral"; row.append(element("span", "Strict verification result", "subtle"), badge); nodes.unshift(row);
      }
      $("capture-result").replaceChildren(...nodes);
    }
    write("experiment-state", data.experiment?.status?.state ?? "None");
    $("experiment-state").dataset.tone = toneFor.experiment[data.experiment?.status?.state] ?? "neutral";
    write("experiment-details", data.experiment ? pretty(data.experiment.status) : "No experiment prepared.");
    write("campaign-details", data.experiment ? pretty({kind:data.experiment.kind,id:data.experiment.id,campaign:data.experiment.campaign}) : "No campaign configuration.");
    renderFindings(data.diagnostics); renderOutputs(data.outputs); renderResearch(data.research);
    write("configuration", pretty({capabilities:data.capabilities,limits:data.limits,limitations:data.limitations,acquisition_availability:acquisition?.availability,acquisition_limitations:acquisition?.limitations,acquisition_error:data.acquisition_error}));
    const identity = acquisition ? `${acquisition.session_id}:${acquisition.generation}` : "";
    if (identity !== historyIdentity) { history = []; historyIdentity = identity; lastTimestamp = null; }
    const rate = acquisition?.rolling_rates?.samples_accepted?.per_second;
    if (acquisition && acquisition.timestamp_ns !== lastTimestamp && typeof rate === "number" && Number.isFinite(rate) && Math.abs(rate) <= Number.MAX_SAFE_INTEGER) {
      history.push({rate,at:lastFetch}); history = history.slice(-60); lastTimestamp = acquisition.timestamp_ns;
    }
    write("rate-latest", history.length ? history[history.length - 1].rate.toFixed(1) : "Unavailable");
    write("chart-note", `${history.length} / 60 retained observations · rolling accepted sample rate · gaps are not interpolated`);
    controls(); if (view === "Overview") drawChart();
  }
  function failure(code) {
    stale = true;
    connection(snapshot ? "Stale · backend unavailable" : "Loading failed · no observations");
    $("freshness").classList.add("stale");
    if (snapshot) renderPerformance(snapshot, true);
    write("freshness", `${snapshot ? `Last observations retained from ${new Date(lastFetch).toLocaleTimeString()}.` : "No observations received."} Request failed (${code}).`);
    controls();
  }
  async function request(path, body) {
    if (active) throw new Error("request_busy");
    const controller = new AbortController();
    let settle;
    const done = new Promise(resolve => { settle = resolve; });
    active = {controller,done};
    const deadline = setTimeout(() => controller.abort(), 6000);
    try {
      const headers = {Authorization:`Bearer ${operator}`};
      if (session) headers["X-Studio-Session"] = session;
      if (body !== undefined) headers["Content-Type"] = "application/json";
      const response = await fetch(api + path, {method:body === undefined ? "GET" : "POST",headers,body:body === undefined ? undefined : JSON.stringify(body),cache:"no-store",credentials:"omit",redirect:"error",signal:controller.signal});
      const raw = await response.text();
      if (raw.length > 131072) throw new Error("response_limit");
      let envelope;
      try { envelope = JSON.parse(raw); } catch { throw new Error("invalid_response"); }
      if (!envelope || envelope.schema_version !== 1 || typeof envelope.ok !== "boolean") throw new Error("invalid_response");
      if (!response.ok || !envelope.ok) {
        const code = envelope.error?.code;
        throw new Error(typeof code === "string" && /^[a-z0-9_]{1,80}$/i.test(code) ? code : "request_failed");
      }
      return envelope.data;
    } finally { clearTimeout(deadline); active = null; settle(); }
  }
  function schedule() {
    clearTimeout(timer);
    if (session && !stopped && !busy) timer = setTimeout(poll, 1000);
  }
  async function poll() {
    if (!session || busy || stopped || active) return;
    try { render(await request(`status?offset=${offset}`)); }
    catch (error) { if (!stopped) failure(error.name === "AbortError" ? "timeout" : error.message); }
    finally { schedule(); }
  }
  async function pausePoll() {
    clearTimeout(timer);
    if (active) { active.controller.abort(); await active.done; }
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
  async function command(action, argumentsFactory = () => ({})) {
    if (busy || !session || (stale && action !== "logout")) return;
    busy = true; controls();
    const commandSession = session, commandOwner = snapshot?.browser?.id;
    let argumentsValue;
    try { argumentsValue = argumentsFactory(); if (["start","step","advance","pause","resume","read","cancel","close"].includes(action)) { if (!snapshot?.experiment?.id) throw new Error("No experiment owner is available."); argumentsValue.experiment_id = snapshot.experiment.id; } }
    catch (error) { write("command-status", error.message); busy = false; controls(); return; }
    await pausePoll();
    write("command-status", `Sending ${action}…`);
    try {
      const data = await request("action", {request_id:crypto.randomUUID(),action,arguments:argumentsValue});
      write("command-status", data?.pending ? `${action}: pending; backend retains ownership.` : `${action}: backend acknowledged. Refreshing actual state.`);
      if (action === "logout") { lock(); return; }
      render(await request(`status?offset=${offset}`));
      if (action === "export_result") {
        if (stopped || !session || session !== commandSession || snapshot?.browser?.id !== commandOwner || snapshot?.browser?.closing ||
            !argumentsValue.result_ids.every(id => snapshot?.research?.results?.some(item => item.result_id === id))) throw new Error("stale_result");
        await downloadArtifact(data?.artifact, argumentsValue.format);
      }
    } catch (error) { if (action === "export_result") write("research-export-status", `Export failed (${error.name === "AbortError" ? "timeout" : error.message}). No download requested.`); if (action === "logout") { lock(); write("auth-message", "Page locked. Server cleanup follows its finite lease if logout could not be confirmed."); } else { write("command-status", `${action} failed (${error.name === "AbortError" ? "timeout; outcome unknown, inspect current state" : error.message}).`); failure(error.name === "AbortError" ? "timeout" : error.message); } }
    finally { busy = false; controls(); schedule(); }
  }
  function lock() {
    operator = ""; session = ""; snapshot = null; history = []; historyIdentity = "";
    clearTimeout(timer); $("auth-panel").hidden = false; $("studio-content").hidden = true;
    connection("Locked · authentication required"); write("browser-id", "No browser owner");
    write("rate-latest", "—"); $("rate-readout").hidden = true;
    $("logout").disabled = true; $("operator-token").value = "";
  }
  $("auth-form").addEventListener("submit", async event => {
    event.preventDefault(); if (active || busy) return;
    operator = $("operator-token").value; $("operator-token").value = "";
    $("auth-form").querySelector("button").disabled = true; write("auth-message", "Opening authenticated session…");
    try {
      const data = await request("session", {});
      if (!data || typeof data.session_token !== "string") throw new Error("invalid_response");
      session = data.session_token; stopped = false;
      $("auth-panel").hidden = true; $("studio-content").hidden = false; write("auth-message", "");
      connection("Loading authenticated observations…");
      await poll();
    } catch { operator = ""; session = ""; write("auth-message", "Authentication failed. Check the operator token and local server."); }
    finally { $("auth-form").querySelector("button").disabled = false; }
  });
  document.querySelectorAll("nav button").forEach(node => {
    node.querySelector("span").setAttribute("aria-hidden", "true");
    node.addEventListener("click", () => selectedView(node.dataset.view));
  });
  for (const id of ["research-left", "research-right", "research-format"]) $(id).addEventListener("change", controls);
  $("research-compare").addEventListener("click", () => command("compare", () => {
    const ids = selectedResults(); if (ids.length !== 2) throw new Error("Select two retained results.");
    return {left_id:ids[0],right_id:ids[1]};
  }));
  $("research-export").addEventListener("click", () => command("export_result", () => ({result_ids:selectedResults(),format:$("research-format").value})));
  $("inspect").addEventListener("click", () => command("inspect", () => ({capture_id:$("capture-select").value})));
  $("prepare-replay").addEventListener("click", () => command("prepare", () => ({capture_id:$("capture-select").value,campaign:null})));
  $("fault-model").addEventListener("change", () => {
    $("fault-copies").disabled = $("fault-model").value !== "duplicate";
    $("fault-delta").disabled = $("fault-model").value !== "alter";
  });
  $("fault-form").addEventListener("submit", event => {
    event.preventDefault();
    command("prepare", () => {
      const model = $("fault-model").value;
      const campaign = {model,seed:decimal("fault-seed"),probability_ppm:integer("fault-probability",0,1000000),max_outputs:integer("fault-outputs",1,50000)};
      if (model === "duplicate") campaign.extra_copies = integer("fault-copies",1,4);
      if (model === "alter") campaign.movement_delta = decimal("fault-delta",true);
      return {capture_id:$("capture-select").value,campaign};
    });
  });
  document.querySelectorAll("[data-action]").forEach(node => node.addEventListener("click", () => command(node.dataset.action, () => node.dataset.action === "advance" ? {logical_ns:decimal("logical-time")} : {})));
  $("logout").addEventListener("click", () => command("logout"));
  $("capture-select").addEventListener("change", controls);
  $("findings-previous").addEventListener("click", async () => { offset = Math.max(0,offset-8); await pausePoll(); await poll(); });
  $("findings-next").addEventListener("click", async () => { offset = Math.min(1024,offset+8); await pausePoll(); await poll(); });
  $("finding-severity").addEventListener("change", filterFindings);
  $("finding-search").addEventListener("input", filterFindings);
  $("rate-chart").addEventListener("pointermove", chartHover);
  $("rate-chart").addEventListener("pointerleave", () => { $("rate-readout").hidden = true; });
  window.addEventListener("resize", drawChart);
  window.addEventListener("pagehide", () => { stopped = true; clearTimeout(timer); if (active) active.controller.abort(); operator = ""; session = ""; });
  window.addEventListener("pageshow", event => { if (event.persisted) lock(); });
  selectedView("Overview");
})();
