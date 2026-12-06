"use strict";
// Observe screen: upload -> analysis progress -> video with a canvas overlay drawn from the stored detections.
(function () {
  const $ = (id) => document.getElementById(id);
  const ID = /^[0-9a-f]{12}$/;
  const COLORS = { car: "#2b6f9e", motorcycle: "#c28a1c", bus: "#4a8a5a", truck: "#b4543c" };
  let info = null, model = null, pollTimer = null, started = false;

  const msg = (t) => { $("obs-msg").textContent = t; };
  const bar = (v) => { const b = $("obs-bar"); b.hidden = v == null; if (v != null) b.value = v; };
  const jget = async (u) => { const r = await fetch(u, { cache: "no-store" }); if (!r.ok) throw new Error(r.status); return r.json(); };

  async function start() {
    if (started || location.hash !== "#observe") return;
    started = true;
    try { info = await jget("/api/observe"); } catch { $("obs-off").hidden = false; return; }
    $("obs-upload").hidden = false;
    $("limits").textContent = "MP4, up to " + info.max_seconds + " seconds and " + info.max_mb + " MB";
    if (!info.upload) { $("drop").hidden = true; msg("Uploads are switched off. You can still open the videos below."); }
    await refreshJobs(true);
  }

  // ------------------------------------------------------------ upload and analysis
  function pickFile(f) {
    if (!f || !info || !info.upload) return;
    if (!/\.mp4$/i.test(f.name) && f.type !== "video/mp4") return msg("Please choose an MP4 video.");
    if (f.size > info.max_mb * 1048576) return msg("That file is larger than " + info.max_mb + " MB.");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload");
    xhr.setRequestHeader("Content-Type", "video/mp4");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) { bar(e.loaded / e.total * 100); msg("Uploading… " + Math.round(e.loaded / e.total * 100) + "%"); } };
    xhr.onerror = () => { bar(null); msg("Upload failed. Is the node running?"); };
    xhr.onload = () => {
      let body = {}; try { body = JSON.parse(xhr.responseText); } catch { /* keep {} */ }
      if (xhr.status === 200 && ID.test(body.id)) return follow(body.id);
      bar(null); msg(body.error || "Upload failed.");
    };
    msg("Uploading…"); bar(0); xhr.send(f);
  }

  function follow(id) {
    clearTimeout(pollTimer);
    const tick = async () => {
      let j; try { j = await jget("/api/jobs/" + id); } catch { pollTimer = setTimeout(tick, 2000); return; }
      if (j.state === "done") { bar(null); msg("Analysis finished."); await refreshJobs(); return open(id); }
      if (j.state === "error") { bar(null); msg(j.error || "The analysis failed."); return refreshJobs(); }
      if (j.state === "running" && j.total > 0) { bar(j.frame / j.total * 100); msg("Analyzing frame " + j.frame + " of " + j.total + "…"); }
      else { bar(null); msg(j.state === "queued" ? "Waiting for the analyzer…" : "Receiving the video…"); }
      pollTimer = setTimeout(tick, 1500);
    };
    tick();
  }

  async function refreshJobs(resume) {
    let jobs = []; try { jobs = (await jget("/api/jobs")).jobs; } catch { return; }
    const ul = $("obs-jobs"); ul.replaceChildren();
    if (!jobs.length) { const li = document.createElement("li"); li.className = "muted"; li.textContent = "No videos yet."; ul.append(li); }
    jobs.forEach((j) => {
      if (!ID.test(j.id)) return;
      const li = document.createElement("li"), left = document.createElement("span"), right = document.createElement("span");
      const when = j.created ? new Date(j.created).toLocaleString() : j.id;
      if (j.state === "done") {
        const b = document.createElement("button"); b.type = "button"; b.className = "job-btn"; b.textContent = "Video from " + when;
        b.addEventListener("click", () => open(j.id)); left.append(b);
      } else left.textContent = "Video from " + when;
      right.className = "muted"; right.textContent = { done: "ready", error: j.error || "failed", running: "analyzing…", queued: "waiting…", uploading: "uploading…" }[j.state] || j.state;
      li.append(left, right); ul.append(li);
      if (resume && ["running", "queued", "uploading"].includes(j.state)) follow(j.id);
    });
  }

  // ------------------------------------------------------------ player and overlay
  async function open(id) {
    let d; try { d = await jget("/api/jobs/" + id + "/detections"); } catch { return msg("Could not load the analysis."); }
    model = build(d);
    const v = $("vid"); v.src = "/media/" + id + ".mp4"; v.load();
    $("obs-player").hidden = false;
    const list = $("c-list"); list.replaceChildren();
    d.classes.forEach((c) => {
      const li = document.createElement("li"), dot = document.createElement("span"), t = document.createElement("span");
      dot.className = "dot"; dot.style.background = COLORS[c]; t.id = "c-" + c; t.textContent = c + " 0";
      li.append(dot, t); list.append(li);
    });
    v.onerror = () => msg("Your browser could not play this video (it needs H.264 MP4). The counts still work.");
    $("obs-player").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function build(d) {
    const n = d.frames.length, cum = new Array(n), lastCross = new Array(n);
    const run = new Array(d.classes.length).fill(0); let lc = -1;
    d.frames.forEach((f, i) => {
      f[2].forEach((tid) => { const veh = f[1].find((x) => x[0] === tid); if (veh) run[veh[1]]++; });
      if (f[2].length) lc = i;
      cum[i] = run.slice(); lastCross[i] = lc;
    });
    return { d, cum, lastCross };
  }
  const frameAt = (t) => {            // last frame at or before time t (binary search)
    const f = model.d.frames; let lo = 0, hi = f.length - 1, r = -1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (f[m][0] <= t) { r = m; lo = m + 1; } else hi = m - 1; }
    return r;
  };

  let lastKey = "";
  function draw() {
    requestAnimationFrame(draw);
    if (!model || $("obs-player").hidden) return;
    const v = $("vid"), cv = $("ov"), d = model.d;
    const w = cv.clientWidth, h = cv.clientHeight, dpr = window.devicePixelRatio || 1;
    const i = frameAt(v.currentTime || 0);
    const opts = ["t-box", "t-trail", "t-id", "t-road"].map((k) => $(k).checked ? 1 : 0).join("");
    const key = [i, w, h, opts, i >= 0 && model.lastCross[i] >= 0 && v.currentTime - d.frames[model.lastCross[i]][0] < 0.5 ? 1 : 0].join("|");
    if (key === lastKey) return; lastKey = key;
    if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
    const X = (x) => x * w, Y = (y) => y * h;

    if ($("t-road").checked) {
      g.beginPath(); d.roi.forEach((p, k) => (k ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1])))); g.closePath();
      g.fillStyle = "rgba(31,95,91,0.14)"; g.fill(); g.setLineDash([6, 5]); g.strokeStyle = "rgba(255,255,255,0.7)"; g.lineWidth = 1.5; g.stroke(); g.setLineDash([]);
    }
    const flash = i >= 0 && model.lastCross[i] >= 0 && v.currentTime - d.frames[model.lastCross[i]][0] < 0.5;
    g.beginPath(); g.moveTo(X(d.line.start[0]), Y(d.line.start[1])); g.lineTo(X(d.line.end[0]), Y(d.line.end[1]));
    g.strokeStyle = flash ? "#3ecf7a" : "#e8a21a"; g.lineWidth = flash ? 5 : 2.5; g.stroke();
    if (i < 0) return;

    if ($("t-trail").checked) {
      const tr = new Map();
      for (let k = Math.max(0, i - 25); k <= i; k++) d.frames[k][1].forEach((x) => {
        if (!tr.has(x[0])) tr.set(x[0], { c: x[1], p: [] });
        tr.get(x[0]).p.push([(x[2] + x[4]) / 2, (x[3] + x[5]) / 2]);
      });
      tr.forEach((t) => { if (t.p.length < 2) return; g.beginPath(); t.p.forEach((p, k) => (k ? g.lineTo(X(p[0]), Y(p[1])) : g.moveTo(X(p[0]), Y(p[1]))));
        g.strokeStyle = COLORS[d.classes[t.c]]; g.globalAlpha = 0.75; g.lineWidth = 2; g.stroke(); g.globalAlpha = 1; });
    }
    g.font = "600 12px system-ui, sans-serif"; g.textBaseline = "middle";
    d.frames[i][1].forEach((x) => {
      const name = d.classes[x[1]], col = COLORS[name], x1 = X(x[2]), y1 = Y(x[3]), x2 = X(x[4]), y2 = Y(x[5]);
      if ($("t-box").checked) {
        g.strokeStyle = col; g.lineWidth = 2; g.strokeRect(x1, y1, x2 - x1, y2 - y1);
        const label = name + ($("t-id").checked ? " #" + x[0] : ""), tw = g.measureText(label).width + 8;
        g.fillStyle = col; g.fillRect(x1, Math.max(0, y1 - 16), tw, 16); g.fillStyle = "#fff"; g.fillText(label, x1 + 4, Math.max(8, y1 - 8));
      }
      g.beginPath(); g.arc((x1 + x2) / 2, (y1 + y2) / 2, 5, 0, 6.2832); g.fillStyle = col; g.fill(); g.strokeStyle = "#fff"; g.lineWidth = 1.5; g.stroke();
    });
    const c = model.cum[i]; $("c-total").textContent = String(c.reduce((a, b) => a + b, 0));
    d.classes.forEach((n, k) => { const el = $("c-" + n); if (el) el.textContent = n + " " + c[k]; });
  }

  // ------------------------------------------------------------ wiring
  const drop = $("drop");
  $("file").addEventListener("change", (e) => { pickFile(e.target.files[0]); e.target.value = ""; });
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("file").click(); } });
  ["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((n) => drop.addEventListener(n, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => pickFile(e.dataTransfer.files[0]));
  window.addEventListener("hashchange", start);
  start(); requestAnimationFrame(draw);
})();
