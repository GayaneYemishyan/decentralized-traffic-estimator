"use strict";
// Everything from the server is untrusted text: we only ever use textContent / setAttribute with numbers.
const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const POLL_MS = 5000;
const VIEWS = ["observe", "live", "network", "proof"];
const STEPS = { observe: [0, 1], live: [2, 4], network: [3], proof: [5] };
let last = null;
let overview = [], labelById = {}, current = store("node") || "self";
function store(k, v) { try { if (v === undefined) return sessionStorage.getItem(k); sessionStorage.setItem(k, v); } catch { return null; } }
function labelOf(key) { const n = overview.find((x) => x.key === key); return n ? n.label : "This node"; }

function svg(tag, attrs, text) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
  if (text !== undefined) n.textContent = text;
  return n;
}
function html(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}
const pct = (x) => Math.round(x * 100) + "%";
const clamp01 = (x) => Math.max(0, Math.min(1, Number(x) || 0));
function ago(s) {
  if (s == null) return "never";
  if (s < 2) return "just now";
  if (s < 90) return Math.round(s) + " s ago";
  return Math.round(s / 60) + " min ago";
}
function levelOf(score) {
  if (score < 0.35) return ["free", "Flowing"];
  if (score < 0.70) return ["moderate", "Building up"];
  return ["congested", "Heavy"];
}
function sureOf(c) { return c >= 0.8 ? "High" : c >= 0.65 ? "Medium" : "Low"; }
function sourceLabel(src) {
  if (src === "replay" || src === "live") return "Real video";
  if (src === "synthetic") return "Simulated";
  return "No data yet";
}

// ---------------------------------------------------------------- routing
function show() {
  const v = VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "live";
  VIEWS.forEach((n) => { $("view-" + n).hidden = n !== v; });
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === v));
  document.querySelectorAll("#pipeline li").forEach((li, i) => li.classList.toggle("on", STEPS[v].includes(i)));
  if (v === "proof") verify();
}

// ---------------------------------------------------------------- Live
function renderLive(s) {
  const reg = s.regional || s.local;
  const badge = $("live-badge");
  badge.textContent = sourceLabel(s.node.source);

  const alert = $("alert");
  alert.hidden = !s.alert.active;
  alert.textContent = s.alert.active ? "Alert: heavy congestion detected. Automatic action recorded." : "";

  if (!reg) {
    $("level-word").textContent = "Waiting for data…";
    $("level-detail").textContent = "No traffic data yet. On Observe you can upload a video, or replay a recent one.";
    return;
  }
  const [cls, word] = levelOf(reg.congestion_score);
  const lw = $("level-word");
  lw.textContent = word + " · " + pct(reg.congestion_score);
  lw.className = "level " + cls;
  $("marker").style.left = "calc(" + pct(clamp01(reg.congestion_score)) + " - 2px)";
  const n = (s.regional && s.regional.contributing_peers.length) || 0;
  $("level-detail").textContent = n
    ? "Combined from this node and " + n + " neighbour" + (n > 1 ? "s" : "") + "."
    : "This node alone (no fresh neighbour data).";
  $("vehicles").textContent = s.vehicles == null ? "–" : String(s.vehicles);
  $("occ").textContent = s.occupancy == null ? "" : "Road area filled: " + pct(s.occupancy);
  $("veh-note").textContent = reg.state === "congested" && s.vehicles != null && s.vehicles <= 1
    ? "Few vehicles cross while the road is heavy: traffic is probably standing still." : "";
  $("sure").textContent = sureOf(reg.confidence);
  drawTrend(s.history, s.thresholds.enter_score);
  renderRegion(s); renderAlerts(s);
}
const fmtTime = (iso) => { const d = new Date(iso); return isNaN(d) ? "" : d.toLocaleTimeString(); };
function renderAlerts(s) {
  const ul = $("alert-list"); ul.replaceChildren();
  const acts = (s.actions || []).slice().reverse();
  if (!acts.length) { ul.append(html("li", "muted", "No alerts so far.")); return; }
  acts.forEach((a) => {
    const raised = a.kind === "congestion_alert", li = html("li");
    li.append(html("span", "chip " + (raised ? "bad" : "on"), raised ? "Alert raised" : "Alert cleared"),
      html("span", "muted", fmtTime(a.at) + " · level " + pct(a.score)));
    ul.append(li);
  });
}
function renderRegion(s) {
  const box = $("region"); box.replaceChildren();
  if (!s.regional) { $("region-note").textContent = "Waiting for data…"; return; }
  const used = new Set(s.regional.contributing_peers || []);
  const rows = overview.filter((n) => n.reachable && n.local_score != null)
    .map((n) => ({ label: n.label, v: n.local_score, unused: !(n.key === current || used.has(n.id)) }));
  rows.push({ label: "Region", v: s.regional.congestion_score, region: true });
  rows.forEach((r) => {
    const row = html("div", "bar-row"), track = html("div", "bar-track");
    const fill = html("div", "bar-fill" + (r.region ? " region" : "") + (r.unused ? " unused" : ""));
    fill.style.width = pct(clamp01(r.v)); track.append(fill);
    row.append(html("span", "bar-label", r.label), track, html("span", "bar-val", pct(r.v)));
    box.append(row);
  });
  $("region-note").textContent = "The region blends this node with the neighbours it heard in the last "
    + (s.peer_max_age_s || 30) + " s, weighting each by how sure it is.";
}
function drawTrend(h, thr) {
  const g = $("trend"); g.replaceChildren();
  const W = 600, H = 200, L = 36, B = 22, T = 8, R = 8;
  const x = (i) => L + (h.length < 2 ? 0 : (i / (h.length - 1)) * (W - L - R));
  const y = (v) => T + (1 - clamp01(v)) * (H - T - B);
  [0, 0.5, 1].forEach((v) => {
    g.appendChild(svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "#e4dfd5" }));
    g.appendChild(svg("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end", "font-size": 11, fill: "#666b70" }, pct(v)));
  });
  g.appendChild(svg("line", { x1: L, x2: W - R, y1: y(thr), y2: y(thr), stroke: "#b4443c", "stroke-dasharray": "5 4", opacity: .6 }));
  if (h.length < 2) { g.appendChild(svg("text", { x: W / 2, y: H / 2, "text-anchor": "middle", fill: "#666b70" }, "Collecting data…")); return; }
  const line = (key, color, w) => g.appendChild(svg("polyline", {
    fill: "none", stroke: color, "stroke-width": w, "stroke-linejoin": "round",
    points: h.map((p, i) => x(i).toFixed(1) + "," + y(p[key]).toFixed(1)).join(" ") }));
  line("local", "#8a9a98", 2); line("regional", "#1f5f5b", 3);
  const span = Math.round((h[h.length - 1].t - h[0].t));
  g.appendChild(svg("text", { x: W - R, y: H - 5, "text-anchor": "end", "font-size": 11, fill: "#666b70" }, "last " + (span < 90 ? span + " s" : Math.round(span / 60) + " min")));
}

// ---------------------------------------------------------------- Network
function renderNetwork(s) {
  const nodes = [{ name: labelOf(current), short: s.node.short, self: true, online: true, heard: null, score: (s.local || {}).congestion_score },
    ...s.peers.map((p, i) => ({ name: labelById[p.id] || "Unknown node", short: p.short, online: p.online, heard: p.last_heard_s, score: p.score }))];
  $("net-empty").hidden = s.peers.length > 0;
  const g = $("net"); g.replaceChildren();
  const cx = 300, cy = 135, r = 95, pos = nodes.map((_, i) => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / nodes.length;
    return nodes.length === 1 ? [cx, cy] : [cx + r * 1.6 * Math.cos(a), cy + r * Math.sin(a)];
  });
  nodes.forEach((n, i) => nodes.forEach((m, j) => {
    if (j <= i) return;
    const live = n.online && m.online;
    g.appendChild(svg("line", { x1: pos[i][0], y1: pos[i][1], x2: pos[j][0], y2: pos[j][1],
      stroke: live ? "#1f5f5b" : "#d6d1c6", "stroke-width": live ? 2.5 : 1.5, "stroke-dasharray": live ? "" : "4 4" }));
  }));
  const calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!calm) nodes.forEach((n, i) => {      // a dot travels from each neighbour we heard recently to this node
    if (i === 0 || !n.online || n.heard == null || n.heard > 7) return;
    const dot = svg("circle", { r: 5, fill: "#1f5f5b" });
    dot.appendChild(svg("animateMotion", { dur: "1.3s", repeatCount: "indefinite",
      path: "M" + pos[i][0] + " " + pos[i][1] + " L" + pos[0][0] + " " + pos[0][1] }));
    g.appendChild(dot);
  });
  nodes.forEach((n, i) => {
    const [px, py] = pos[i];
    g.appendChild(svg("circle", { cx: px, cy: py, r: 30, fill: n.online ? "#e3efed" : "#eceae5", stroke: n.online ? "#1f5f5b" : "#b9b4a8", "stroke-width": 2 }));
    g.appendChild(svg("text", { x: px, y: py + 4, "text-anchor": "middle", "font-size": 13, "font-weight": 600, fill: "#2b2f33" }, n.name));
    g.appendChild(svg("text", { x: px, y: py + 50, "text-anchor": "middle", "font-size": 12, fill: "#666b70" }, n.online ? "online" : "offline"));
  });
  const ul = $("peer-list"); ul.replaceChildren();
  nodes.forEach((n) => {
    const li = html("li");
    const left = html("span"); left.append(html("strong", "", n.name + " "), html("span", "muted", "…" + n.short));
    const right = html("span");
    right.append(html("span", "chip " + (n.online ? "on" : "off"), n.online ? "Online" : "Offline"),
      html("span", "muted", n.self ? " · this node" : " · last heard " + ago(n.heard)
        + (n.score == null ? "" : " · level " + pct(n.score))));
    li.append(left, right); ul.appendChild(li);
  });
}

// ---------------------------------------------------------------- Proof
let lastVerify = null;
function renderRecords(s) {
  const ol = $("records"); ol.replaceChildren();
  const rows = ((s.ledger && s.ledger.recent) || []).slice().reverse();
  if (!rows.length) { ol.append(html("li", "muted", "No records yet.")); return; }
  rows.forEach((r) => {
    const bad = lastVerify && !lastVerify.ok && r.seq === lastVerify.bad_seq;
    const li = html("li", bad ? "rec bad" : "rec");
    const what = r.kind === "action"
      ? "…" + r.node + (r.action === "congestion_alert" ? " raised an alert" : " cleared the alert") + " at " + pct(r.score)
      : "…" + r.node + " reported " + (LEVEL[r.state] || "?") + " (" + pct(r.score) + ", " + r.scope + ")";
    li.append(html("span", "rec-seq", "#" + r.seq), html("span", "rec-text", fmtTime(r.ts) + " · " + what),
      html("span", "rec-hash", r.prev + " → " + r.hash));
    ol.append(li);
  });
}
async function verify() {
  const btn = $("verify"); btn.disabled = true;
  try {
    const r = await (await fetch("/api/nodes/" + current + "/verify", { cache: "no-store" })).json();
    const ok = r.ok;
    lastVerify = r; if (last) renderRecords(last);
    $("proof-status").textContent = ok ? "✓ All records verified" : "✗ Tampering detected";
    $("proof-status").style.color = ok ? "var(--ok)" : "var(--bad)";
    $("proof-detail").textContent = ok
      ? r.entries_checked + " records checked. None has been changed, removed or reordered."
      : "Record number " + r.bad_seq + " does not match the chain. " + (r.error || "");
  } catch { $("proof-status").textContent = "Could not check"; }
  btn.disabled = false;
}
function renderTech(s) {
  const dl = $("tech"); dl.replaceChildren();
  const rows = [["Node ID", s.node.id], ["Ledger entries", s.ledger.entries], ["Head seq", s.ledger.head_seq],
    ["Head hash", s.ledger.head_hash], ["Trigger scope", s.thresholds.scope],
    ["Alert at", s.thresholds.enter_score + " (clear below " + s.thresholds.exit_score + ")"]];
  rows.forEach(([k, v]) => { dl.append(html("dt", "", k), html("dd", "", String(v))); });
}

// ---------------------------------------------------------------- nodes
const LEVEL = { free: "Flowing", moderate: "Building up", congested: "Heavy" };
function renderNodes() {
  labelById = {};
  overview.forEach((n) => { if (n.id) labelById[n.id] = n.label; });
  const box = $("nodes"); box.replaceChildren();
  overview.forEach((n) => {
    const b = html("button", "node-card" + (n.key === current ? " sel" : "") + (n.reachable ? "" : " down"));
    b.type = "button"; b.setAttribute("aria-pressed", n.key === current ? "true" : "false");
    b.append(html("strong", "", n.label),
      html("span", "node-line", n.reachable ? (LEVEL[n.state] || "No data yet") + (n.score == null ? "" : " · " + pct(n.score)) : "Not reachable"),
      html("span", "muted", n.reachable ? sourceLabel(n.source) + (n.alert ? " · Alert" : "") : "offline"));
    b.addEventListener("click", () => {
      current = n.key; store("node", current); lastVerify = null; renderNodes(); tick();
      if (location.hash === "#proof") verify();
    });
    box.append(b);
  });
}

// ---------------------------------------------------------------- loop
async function tick() {
  const pill = $("online");
  try {
    const res = await fetch("/api/overview", { cache: "no-store" });
    if (!res.ok) throw new Error(res.status);
    overview = (await res.json()).nodes;
    if (!overview.some((n) => n.key === current)) current = "self";
    const me = overview.find((n) => n.key === "self");
    $("obs-label").textContent = me.label;
    $("obs-source").textContent = sourceLabel(me.source).toLowerCase() + " traffic";
    renderNodes();
    pill.textContent = "System online"; pill.className = "pill on";
  } catch { pill.textContent = "Node not reachable"; pill.className = "pill off"; return; }

  const sel = overview.find((n) => n.key === current);
  if (!sel.reachable) { $("stamp").textContent = sel.label + " is not reachable right now. The other nodes keep working."; return; }
  try {
    const res = await fetch(current === "self" ? "/api/status" : "/api/nodes/" + current + "/status", { cache: "no-store" });
    if (!res.ok) throw new Error(res.status);
    last = await res.json();
    renderLive(last); renderNetwork(last); renderTech(last); renderRecords(last);
    const hot = last.peers.some((p) => p.online && p.last_heard_s < 7);   // the "Network" step of the strip pulses on traffic
    document.querySelectorAll("#pipeline li")[3].classList.toggle("pulse", hot);
    $("stamp").textContent = sel.label + " · updated " + new Date().toLocaleTimeString()
      + (last.age_s != null && last.age_s > 15 ? " · no new traffic data for " + Math.round(last.age_s) + " s" : "");
  } catch { $("stamp").textContent = sel.label + " could not be read."; }
}
window.addEventListener("hashchange", show);
$("verify").addEventListener("click", verify);
show(); tick(); setInterval(tick, POLL_MS);