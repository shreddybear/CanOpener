const $ = (id) => document.getElementById(id);
const fmtMoney = (v) => v == null ? "" : new Intl.NumberFormat("en-CA", { maximumFractionDigits: 0 }).format(Math.round(v));
const fmtDate = (v) => v ? String(v).slice(0, 10) : "";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// humanize a raw field key by rule, not a list: separators to spaces,
// sentence case ("reporting_period" -> "Reporting period")
const humanizeKey = (k) => {
  const s = String(k).replace(/[_-]+/g, " ").trim();
  if (!s) return "";
  return s.split(/\s+/).map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() : w.toLowerCase())).join(" ");
};
// a number (or numeric string) in a field that is not a plain counter
// reads as currency; counters (pages, votes, *_number, …) pass through
const NONMONEY_KEY = /^(pages?|months?|votes?|naics|rate$|units$|\w+numbers?|\w*count$|\w*index$|\w*year$|fy$|parliament$|session$|sittings?$|\w*readings?|\w*codes?|\w*ids?)$/i;
const moneyShow = (key, v) => {
  if (typeof v === "boolean" || v == null || v === "") return null;
  const s = String(v).replace(/[$,\s%]/g, "");
  if (!/^-?\d+(\.\d+)?$/.test(s)) return null;
  if (NONMONEY_KEY.test(String(key).replace(/[\s_-]+/g, ""))) return null;
  return "$" + Number(s).toLocaleString("en-CA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};
// the fold's comparison flags are not shown as sentences while their
// wording is undecided; the two figures they compare keep their labels
const HIDDEN_FLAG = new Set(["department_figures_disagree", "possible_keying_error"]);
// one [label, value] pair per extra field; null = the field never shows
const extraItem = (k, v) => {
  if (k === "amendment_history" || k === "content" || HIDDEN_FLAG.has(k)) return null;
  if (typeof v === "boolean") {
    if (!v) return null;
    return [humanizeKey(k), "yes"];
  }
  if (k === "amendment_chain_rows") {
    const n = Number(v);
    if (!(n > 1)) return null;
    return [null, "Reported as " + n + " rows in the official file, folded into this one record"];
  }
  if (v == null || v === "" || (Array.isArray(v) && !v.length)) return null;
  let val;
  if (Array.isArray(v)) val = v.join(", ");
  else if (v && typeof v === "object") val = Object.entries(v).map(([a, b]) => a + ": " + b).join("; ");
  else { const m = moneyShow(k, v); val = m != null ? m : v; }
  return [humanizeKey(k), val];
};
// what the provenance Fetch line says about where this record came from
const fetchNote = (r) => {
  if (r.install_method === "prebuilt") {
    const d = r.capture_date ? String(r.capture_date).slice(0, 10) : "an unknown date";
    return "built from the official file on " + d + "; installed from release " + (r.data_tag || "the bundled data release");
  }
  return {
    bulk_live: "fetched live from the official host",
    bulk_archived: "archived copy of the official file",
    on_demand: "fetched live from the official host",
    user_supplied: "file provided by the user",
  }[r.fetch_method] || r.fetch_method || "—";
};

/* ---------- console ---------- */
const CLOG_MAX = 300;
let clogLines = [];

function clog(msg, level = "info") {
  const t = new Date().toLocaleTimeString("en-CA", { hour12: false });
  clogLines.push({ t, msg, level });
  if (clogLines.length > CLOG_MAX) clogLines = clogLines.slice(-CLOG_MAX);
  if (!$("console").classList.contains("hidden")) {
    const body = $("c-body");
    const div = document.createElement("div");
    div.className = "ln " + level;
    div.innerHTML = `<span class="t">${t}</span>${esc(msg)}`;
    body.appendChild(div);
    while (body.children.length > CLOG_MAX) body.removeChild(body.firstChild);
    body.scrollTop = body.scrollHeight;
  }
  $("c-count").textContent = clogLines.length + " events";
}

function renderConsole() {
  const body = $("c-body");
  body.innerHTML = clogLines.map((l) => `<div class="ln ${l.level}"><span class="t">${l.t}</span>${esc(l.msg)}</div>`).join("");
  body.scrollTop = body.scrollHeight;
  $("c-count").textContent = clogLines.length + " events";
}

function setConsole(open) {
  $("console").classList.toggle("hidden", !open);
  $("c-fab").classList.toggle("hidden", open);
  // the record panel (and anything else pinned to the right edge) reads
  // this to make room for the Console
  document.body.classList.toggle("console-open", open);
  if (open) renderConsole();
}

$("btn-console").addEventListener("click", () => setConsole($("console").classList.contains("hidden")));

// the console sits on the right edge; start it just below the header so the
// header's action buttons (theme / Console / Stop) stay reachable while it's open
(function () {
  const h = document.querySelector("header");
  const c = $("console");
  const place = () => { c.style.top = h.offsetHeight + "px"; };
  place();
  window.addEventListener("resize", place);
})();

// Progress bars (top of the console panel): a bar appears when work starts,
// fills as it runs, holds full for a beat when it finishes, then fades out.
// indeterminate (the sliding bar) for work with no real progress — a single
// DB query; determinate for work that reports (portals done X of N, install %).
function pbar(label) {
  const host = $("a-bars");
  const el = document.createElement("div");
  el.className = "pbar";
  el.innerHTML = `<div class="pl"><span class="pt">${esc(label)}</span><span class="ps dim"></span></div>
    <div class="ptrack"><div class="pfill ind"></div></div>`;
  host.appendChild(el);
  const t0 = performance.now();
  return {
    set(pct, note) {
      el.querySelector(".pfill").classList.remove("ind");
      el.querySelector(".pfill").style.width = Math.max(0, Math.min(100, pct)) + "%";
      if (note) el.querySelector(".ps").textContent = note;
    },
    note(n) { el.querySelector(".ps").textContent = n; },
    done(label) {
      const secs = Math.round((performance.now() - t0) / 100) / 10;
      const f = el.querySelector(".pfill");
      f.classList.remove("ind");
      f.style.width = "100%";
      el.querySelector(".ps").textContent = label || secs.toFixed(1) + "s";
      el.classList.add("done");
      setTimeout(() => { el.classList.add("fade"); setTimeout(() => el.remove(), 700); }, 2500);
    },
    kill() { el.remove(); },
  };
}

// graceful stop: the packaged app has no console, so this is the clean way
// to shut the server down (and, in the desktop window, to close the app)
async function doStop() {
  // An in-app confirm, not the browser's confirm(): in the desktop window
  // the native dialog carries the raw URL as its title, and the average
  // user doesn't care about the word "server" — they care about the app.
  const inWindow = !!window.pywebview;
  const ok = await new Promise((resolve) => {
    modal(
      `<div style="font-size:15px;font-weight:600;">Quit CanOpener?</div>
       <div style="margin:10px 0 18px;color:var(--dim);font-size:13px;line-height:1.5;">
         ${inWindow
           ? "This closes the app. Your data is saved."
           : "This stops CanOpener on this computer. You can close this tab afterwards."}
       </div>
       <div style="display:flex;gap:10px;justify-content:flex-end;">
         <button id="stop-no">Cancel</button>
         <button id="stop-yes" class="primary">Quit</button>
       </div>`
    );
    $("stop-no").addEventListener("click", () => { closeModal(); resolve(false); });
    $("stop-yes").addEventListener("click", () => { closeModal(); resolve(true); });
  });
  if (!ok) return;
  // say what is happening while it takes: the server closes the database
  // (flushing everything to disk) before it answers — in the desktop
  // window that screen stays on until the window is destroyed, so it is
  // the last thing the user sees
  clog(inWindow ? "saving your data — closing the app" : "saving your data — stopping CanOpener", "ok");
  document.body.innerHTML =
    "<div style='font-family: system-ui, sans-serif; display: flex; height: 100vh; align-items: center; justify-content: center; background: #101722; color: #dde6f1;'>" +
    "<div style='text-align: center;'><div style='font-size: 16px; font-weight: 600;'>Saving your data…</div>" +
    "<div style='margin-top: 12px; font-size: 13px; color: #97a4b8;'>this only takes a moment</div></div></div>";
  const farewell =
    "<div style='font-family: system-ui, sans-serif; display: flex; height: 100vh; align-items: center; justify-content: center; background: #101722; color: #dde6f1;'>" +
    "<div style='font-size: 15px;'>CanOpener has stopped. You can close this tab.</div></div>";
  try {
    await api("/api/shutdown", { method: "POST", body: { mode: inWindow ? "window" : "browser" } });
    if (!inWindow) document.body.innerHTML = farewell;
    // desktop window: the server destroys it once the database has closed —
    // nothing left to show in between
  } catch (e) {
    // the server stops itself, which can cut this very request short — the
    // database is saved either way, so a cut request still means "stopped"
    clog("stop request ended: " + e.message, "ok");
    if (!inWindow) document.body.innerHTML = farewell;
  }
  setTimeout(() => {
    if (inWindow) window.close();  // fallback: the window should be gone already
  }, 400);
}
$("btn-stop").addEventListener("click", doStop);
$("c-fab").addEventListener("click", () => setConsole(true));
$("c-close").addEventListener("click", () => setConsole(false));
$("c-clear").addEventListener("click", () => { clogLines = []; $("c-body").innerHTML = ""; $("c-count").textContent = ""; });

let SOURCES = [];
let GROUPS = [];
let QUEUED = [];
let SEL_SOURCES = new Set();
let cur = { dsl: {}, totals: null, rows: [] };
let LOCAL_RECORDS = 0;

async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    let msg = r.status;
    try { msg = (await r.json()).error || msg; } catch {}
    throw new Error(msg);
  }
  return r.json();
}

function toast(msg, level, opts) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("ok", "err", "has-action");
  if (level === "ok") t.classList.add("ok");
  if (level === "err") t.classList.add("err");
  if (opts && opts.action) {
    const b = document.createElement("button");
    b.textContent = opts.action.label;
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      t.classList.remove("show");
      clearTimeout(t._h);
      opts.action.fn();
    });
    t.appendChild(b);
    t.classList.add("has-action");
  }
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), opts && opts.timeout ? opts.timeout : (opts && opts.action ? 6000 : 2600));
}

function modal(html) {
  $("modal-box").innerHTML = html;
  $("modal").classList.remove("hidden");
}
function closeModal() { $("modal").classList.add("hidden"); }
$("modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

/* ---------- tabs ---------- */
$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]");
  if (!b) return;
  document.querySelectorAll("#tabs button").forEach((x) => x.classList.remove("active"));
  b.classList.add("active");
  document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
  $("tab-" + b.dataset.tab).classList.add("active");
  if (b.dataset.tab === "retention") { loadPolicies(); loadPreview(); }
  if (b.dataset.tab === "groups") { loadGroups(); loadSuggestions(); }
  if (b.dataset.tab === "saved") loadSaved();
  if (b.dataset.tab === "watch") loadWatch();
  if (b.dataset.tab === "xref" && !XREF_LOADED) loadXRef();
  if (b.dataset.tab === "entities") loadMerges();
  if (b.dataset.tab === "sources") loadSources();
});

/* ---------- sources ---------- */
function srcLabel(s) { return s.display_name.split("—")[0].trim(); }

function renderSourceFlyout() {
  const fly = $("f-source-fly");
  fly.innerHTML = SOURCES.map((s) =>
    `<label style="display:flex;gap:8px;margin:4px 0"><input type="checkbox" class="check srcchk" value="${esc(s.source_id)}" ${SEL_SOURCES.has(s.source_id) ? "checked" : ""}>
    <span>${esc(srcLabel(s))}${s.live ? ' <span class="badge" style="color:var(--warn)">live</span>' : ""} <span class="dim">(${(s.live_count ?? 0).toLocaleString()})</span></span></label>`
  ).join("") + `<div class="row" style="margin-top:8px">
    <button id="src-all" style="font-size:12px">All</button>
    <button id="src-none" style="font-size:12px">None</button>
    <button id="src-save" style="font-size:12px">Save this set</button>
  </div>`;
  fly.querySelectorAll(".srcchk").forEach((c) => c.addEventListener("change", () => {
    if (c.checked) SEL_SOURCES.add(c.value); else SEL_SOURCES.delete(c.value);
    updateSrcBtn();
  }));
  $("src-all").onclick = () => { SEL_SOURCES = new Set(SOURCES.map((s) => s.source_id)); renderSourceFlyout(); updateSrcBtn(); };
  $("src-none").onclick = () => { SEL_SOURCES.clear(); renderSourceFlyout(); updateSrcBtn(); };
  $("src-save").onclick = async () => {
    if (!SEL_SOURCES.size || SEL_SOURCES.size === SOURCES.length) { toast("Select a subset of sources first"); return; }
    const name = prompt("Name this source set (appears in Saved):");
    if (!name) return;
    try {
      await api("/api/saved_searches", { method: "POST", body: { name: name + " (source set)", dsl: { source: [...SEL_SOURCES].join(",") } } });
      toast("Source set saved — find it in the Saved tab");
    } catch (e) { toast("Save failed: " + e.message); }
  };
}

function updateSrcBtn() {
  $("f-source-btn").textContent = SEL_SOURCES.size === 0 || SEL_SOURCES.size === SOURCES.length
    ? "Sources: All"
    : "Sources: " + [...SEL_SOURCES].join(", ");
}

$("f-source-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  $("f-source-fly").classList.toggle("hidden");
});
document.addEventListener("click", (e) => {
  if (!e.target.closest(".srcpick")) $("f-source-fly").classList.add("hidden");
});
$("btn-help").addEventListener("click", () => $("search-help").classList.toggle("hidden"));

// the auto-live label tells the truth: when every portal source already has
// local data there is nothing live to fetch, and it says so instead of
// silently doing nothing
function updateAutoLiveNote() {
  const el = $("autolive-note");
  const lb = $("autolive-label");
  if (!el || !SOURCES.length) return;
  const targets = SOURCES.filter((s) => s.live && (s.live_count ?? 0) === 0);
  el.textContent = targets.length ? "auto-live" : "auto-live — all portal sources already local";
  if (lb) lb.title = targets.length
    ? "Searches also query the official portal, live, for the sources with no local data"
    : "Every source with a live portal already has local data, so searches run locally. This note updates when local data changes.";
}

async function loadSources() {
  const data = await api("/api/sources");
  SOURCES = data.sources;
  QUEUED = data.queued || [];
  renderSourceFlyout();
  updateSrcBtn();
  updateAutoLiveNote();
  const tbody = document.querySelector("#src-table tbody");
  tbody.innerHTML = SOURCES.map((s) => `
    <tr class="clickable" data-src="${esc(s.source_id)}">
      <td><b>${esc(s.display_name)}</b></td>
      <td><span class="badge">class ${esc(s.source_class)}</span>${s.live ? ' <span class="badge" style="color:var(--warn)">live search</span>' : ""}</td>
      <td class="amt">${(s.live_count ?? 0).toLocaleString()}${s.live_cached ? ` <span class="dim">(+${s.live_cached} live)</span>` : ""}</td>
      <td class="mono dim">${fmtDate(s.min_date)} → ${fmtDate(s.max_date)}</td>
      <td class="dim">${fmtDate(s.last_ingest_at)}</td>
      <td class="dim">details →</td>
    </tr>`).join("");
  tbody.querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => showSrcDetail(tr.dataset.src)));
  $("src-queued-h").style.display = QUEUED.length ? "" : "none";
  $("src-queued").innerHTML = QUEUED.map((q) => `
    <div class="panel" style="margin-top:8px">
      <div><b>${esc(q.name)}</b> <span class="badge">class ${esc(q.class)}</span></div>
      <div class="dim" style="margin-top:4px;font-size:12.5px">${esc(q.status)}</div>
    </div>`).join("");
  const old = $("src-nodata");
  if (old) old.remove();
  if (LOCAL_RECORDS === 0) {
    const hint = document.createElement("div");
    hint.id = "src-nodata";
    hint.className = "panel";
    hint.style.margin = "0 0 12px";
    hint.innerHTML = `<b>No local data yet.</b>
      <span class="dim">Searches go live to the official portals, but local data makes them instant and unlimited. Get the full dataset or pick your sources —</span>
      <button class="primary" style="margin-left:8px" id="src-nodata-go">Set up data</button>`;
    $("tab-sources").prepend(hint);
    $("src-nodata-go").addEventListener("click", () => showData().catch((e) => toast(e.message)));
  }
}

function showSrcDetail(id) {
  const s = SOURCES.find((x) => x.source_id === id);
  if (!s) return;
  $("src-detail").innerHTML = `
    <div class="panel">
      <div><b>${esc(s.display_name)}</b> &nbsp; <span class="badge">class ${esc(s.source_class)}</span></div>
      <div class="kv" style="margin-top:12px">
        <span class="k">Records local</span><span class="v mono">${(s.live_count ?? 0).toLocaleString()}</span>
        <span class="k">Coverage</span><span class="v mono">${fmtDate(s.min_date)} → ${fmtDate(s.max_date)}${(s.out_of_range || 0) > 0 ? ` <span class="dim">(+${s.out_of_range.toLocaleString()} outside, as published)</span>` : ""}</span>
        <span class="k">Last ingest</span><span class="v mono">${fmtDate(s.last_ingest_at)}</span>
        <span class="k">License</span><span class="v">${esc(s.license || "—")}</span>
        <span class="k">Provenance</span><span class="v">${esc(s.fetch_note || "—")}</span>
        <span class="k">Live URL</span><span class="v mono">${s.live_url ? `<a href="${esc(s.live_url)}" target="_blank" rel="noopener">${esc(s.live_url)}</a>` : "—"}</span>
        ${s.mirror_url ? `<span class="k">Mirror used</span><span class="v mono"><a href="${esc(s.mirror_url)}" target="_blank" rel="noopener">${esc(s.mirror_url)}</a></span>` : ""}
      </div>
      ${s.updatable ? `
      <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line)">
        <button class="btn" id="src-update-btn">Update from the latest official file</button>
        <span class="dim" style="margin-left:10px;font-size:12.5px">
          fetches the newest official export and appends only new records (a few minutes)
        </span>
        <div id="src-update-status" class="dim" style="margin-top:8px;font-size:12.5px"></div>
      </div>` : ""}
    </div>`;
  const ub = $("src-update-btn");
  if (ub) ub.addEventListener("click", async () => {
    const st = $("src-update-status");
    ub.disabled = true;
    const bar = pbar("Update — " + s.source_id);
    st.textContent = "Fetching the latest official file — this can take a few minutes…";
    clog(`update ${s.source_id}: started`, "info");
    try {
      const r = await api("/api/update/" + s.source_id, { method: "POST" });
      st.textContent = `Done: +${(r.new_records ?? 0).toLocaleString()} new records ` +
        `(snapshot ${fmtDate(r.snapshot_at)}, via ${r.via === "live" ? "live host" : "archived official copy"})`;
      clog(`update ${s.source_id}: +${r.new_records} new records`, "ok");
      bar.done("+" + (r.new_records ?? 0).toLocaleString() + " new record(s)");
      loadSources();
    } catch (e) {
      st.textContent = "Update failed: " + e.message;
      clog(`update ${s.source_id}: failed (${e.message})`, "err");
      bar.done("failed");
    }
    ub.disabled = false;
  });
}

/* ---------- search ---------- */
function currentDsl() {
  const get = (id) => $(id).value.trim();
  const dsl = {
    q: get("f-q") || null,
    entity: get("f-entity") || null,
    source: SEL_SOURCES.size ? [...SEL_SOURCES].join(",") : null,
    ref: get("f-ref") || null,
    order: get("f-order") || null,
    date_from: get("f-from") || null,
    date_to: get("f-to") || null,
    min_amount: get("f-min") ? +get("f-min") : null,
    max_amount: get("f-max") ? +get("f-max") : null,
    group: get("f-group") || null,
    party: get("f-party") || null,
    speaker: get("f-speaker") || null,
  };
  return dsl;
}

let SEARCH_BUSY = false;
let LAST_DSL = null;

// force: true for deliberate clicks/Enter, false for auto-triggers (filter
// field changes) — auto-triggers skip re-running the exact same search
// (e.g. Enter in the keyword box, then clicking away)
async function doSearch(force, label) {
  const dsl = currentDsl();
  const sig = JSON.stringify(dsl);
  if (force === false && sig === LAST_DSL) return;
  // one search at a time: overlapping searches would fight over the results
  // panel and the progress bar, and the extra work buys nothing
  if (SEARCH_BUSY) { toast("Search is still running — one at a time"); return; }
  SEARCH_BUSY = true;
  const btn = $("btn-search");
  if (btn) { btn.disabled = true; btn.textContent = "Searching…"; }
  const what = label || (dsl.entity ? `entity "${dsl.entity}"` : dsl.q ? `"${dsl.q}"` : "(filters only)");
  const bar = pbar("Search — " + what);
  let finished = false;
  const finish = (lbl) => { finished = true; bar.done(lbl); };
  try {
    const qs = new URLSearchParams(Object.fromEntries(Object.entries(dsl).filter(([, v]) => v != null && v !== "")));
    qs.set("limit", "100");
    const t0 = performance.now();
    let res;
    try {
      res = await api("/api/search?" + qs);
    } catch (e) {
      clog("local search failed: " + e.message, "err");
      throw e;
    }
    const localMs = Math.round(performance.now() - t0);
    const srcNote = SEL_SOURCES.size && SEL_SOURCES.size < SOURCES.length ? ` · ${SEL_SOURCES.size} source(s)` : "";
    clog(`local search: ${what}${srcNote} — ${res.totals ? res.totals.records.toLocaleString() : res.rows.length} record(s) in ${localMs} ms`, "ok");
    cur = { dsl, ...res };
    const orderLabel = { date_desc: "newest first", date_asc: "oldest first", amount_desc: "largest amount first", amount_asc: "smallest amount first" }[dsl.order || "date_desc"];
    $("totals").innerHTML = res.totals
      ? `<b>${res.totals.records.toLocaleString()}</b> record${res.totals.records === 1 ? "" : "s"} (local) · amount <b>$${fmtMoney(res.totals.amount)}</b> · showing ${res.rows.length} (${orderLabel})`
      : (res.rows.length ? `<b>${res.rows.length}</b> records` : "No matches — try the <b>other</b> field (keyword finds mentions, entity finds involved people/orgs), broaden the dates, or check the Sources tab for what's actually in your local data.");
    renderRows(res.rows);

    // one search covers everything: sources set to Live (live-capable, no local
    // data) are queried at their official portal in parallel, for the same
    // selection — the Sources picker drives both local and live
    const liveTargets = SOURCES.filter((s) =>
      s.live && (s.live_count ?? 0) === 0 &&
      (!SEL_SOURCES.size || SEL_SOURCES.has(s.source_id)));
    if ($("f-autolive").checked && (dsl.q || dsl.entity) && liveTargets.length) {
      bar.set(50, "local done · " + localMs + " ms");
      clog(`live: querying ${liveTargets.length} official portal(s) in parallel — ${liveTargets.map((m) => m.source_id).join(", ")}`, "warn");
      const t1 = performance.now();
      let liveDone = 0;
      const perSource = await Promise.all(liveTargets.map(async (s) => {
        try {
          const r = await api("/api/live/" + s.source_id, { method: "POST", body: { query: dsl.q || dsl.entity, consent: true } });
          clog(`live: ${s.source_id} — ${r.fetched} results, ${r.cached} newly cached (one-shot retention: 30 d unless kept)`, "ok");
          return r.rows;
        } catch (e) {
          clog(`live: ${s.source_id} failed: ${e.message}`, "err");
          return [];
        } finally {
          liveDone++;
          bar.set(50 + Math.round(50 * liveDone / liveTargets.length),
            "live portals " + liveDone + " of " + liveTargets.length);
        }
      }));
      const liveMs = Math.round(performance.now() - t1);
      clog(`live: portals done in ${liveMs} ms`, "ok");
      const extra = [];
      perSource.forEach((rows) => extra.push(...rows));
      if (extra.length) {
        const seen = new Set(cur.rows.map((r) => r.record_id));
        const merged = [...cur.rows, ...extra.filter((r) => !seen.has(r.record_id))];
        renderRows(merged);
        cur.rows = merged;
        $("totals").innerHTML += ` · <b>${extra.length}</b> from the live portal`;
      }
      finish(`${localMs} ms local + ${liveMs} ms live`);
    } else {
      if (!$("f-autolive").checked && (dsl.q || dsl.entity) && liveTargets.length) {
        $("totals").innerHTML += ` · ${liveTargets.length} live source(s) not searched — tick <b>auto-live</b> to query the official portal`;
      }
      finish(localMs + " ms");
    }
    // when this search ran — the search report records it in its header
    cur.runAt = new Date().toISOString();
    LAST_DSL = sig;
  } finally {
    SEARCH_BUSY = false;
    if (btn) { btn.disabled = false; btn.textContent = "Search"; }
    if (!finished) bar.kill();
  }
}

$("btn-search").addEventListener("click", () => doSearch(true).catch((e) => toast("Search failed: " + e.message)));

// the search report: the sheet's format applied to a whole search. Up to 1,000
// results; above that it asks for a narrower search instead of generating.
async function produceReport() {
  if (!cur || !cur.rows || !cur.rows.length) { toast("Nothing to report — run a search first."); return; }
  const localTotal = (cur.totals && cur.totals.records) || cur.rows.length;
  const liveCount = cur.rows.filter((r) => String(r.record_id || "").startsWith("live-")).length;
  const totalKnown = localTotal + liveCount;
  if (totalKnown > 1000) {
    toast(`This search has ${totalKnown.toLocaleString()} results — the report covers at most 1,000. Narrow the search first (dates, sources, amounts, or a group).`);
    return;
  }
  const dsl = cur.dsl;
  const what = dsl.entity ? `entity "${dsl.entity}"` : dsl.q ? `"${dsl.q}"` : "(filters only)";
  const bar = pbar("Report — " + what);
  try {
    // re-fetch up to 1,000 rows so the report lists every result, not just
    // the first page the results table shows
    const qs = new URLSearchParams(Object.fromEntries(Object.entries(dsl).filter(([, v]) => v != null && v !== "")));
    qs.set("limit", String(Math.min(1000, Math.max(localTotal, 1))));
    const res = await api("/api/search?" + qs);
    let rows = res.rows;
    // live rows for the same selection, exactly as a live search would add them
    const liveTargets = SOURCES.filter((s) =>
      s.live && (s.live_count ?? 0) === 0 &&
      (!SEL_SOURCES.size || SEL_SOURCES.has(s.source_id)));
    if ($("f-autolive").checked && (dsl.q || dsl.entity) && liveTargets.length) {
      const perSource = await Promise.all(liveTargets.map(async (s) => {
        try {
          const r = await api("/api/live/" + s.source_id, { method: "POST", body: { query: dsl.q || dsl.entity, consent: true } });
          return r.rows;
        } catch (e) { return []; }
      }));
      const seen = new Set(rows.map((r) => r.record_id));
      rows = [...rows, ...perSource.flat().filter((r) => !seen.has(r.record_id))];
    }
    const meta = searchReportMeta(dsl, rows, cur.runAt || new Date().toISOString(), localTotal + liveCount);
    if (rows.length > 1000) rows = rows.slice(0, 1000);
    Report.openSearch(meta, rows);
    bar.done(rows.length + " result(s)");
  } catch (e) {
    bar.kill();
    throw e;
  }
}

// header facts for the sheet: the search terms, every filter in use, when it
// ran, and the data release the local rows came from
function searchReportMeta(dsl, rows, runAtISO, total) {
  const mo = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const run = new Date(runAtISO);
  const runAt = `${mo[run.getMonth()]} ${run.getDate()}, ${run.getFullYear()}, ${String(run.getHours()).padStart(2, "0")}:${String(run.getMinutes()).padStart(2, "0")}`;
  const title = dsl.q && dsl.entity ? `"${dsl.q}" + entity "${dsl.entity}"`
    : dsl.q ? `"${dsl.q}"` : dsl.entity ? `entity "${dsl.entity}"` : "filters only";
  const filters = [];
  if (dsl.source) filters.push(["SOURCES", dsl.source.split(",").join(", ")]);
  if (dsl.ref) filters.push(["REFERENCE NO.", dsl.ref]);
  if (dsl.date_from || dsl.date_to) filters.push(["DATE RANGE", `${dsl.date_from || "…"} to ${dsl.date_to || "…"}`]);
  if (dsl.min_amount != null || dsl.max_amount != null) filters.push(["AMOUNT", `${dsl.min_amount != null ? "≥ $" + fmtMoney(dsl.min_amount) : ""}${dsl.min_amount != null && dsl.max_amount != null ? " – " : ""}${dsl.max_amount != null ? "≤ $" + fmtMoney(dsl.max_amount) : ""}`]);
  if (dsl.party) filters.push(["PARTY", dsl.party]);
  if (dsl.speaker) filters.push(["SPEAKER", dsl.speaker]);
  if (dsl.group) filters.push(["GROUP", dsl.group]);
  if (dsl.order) filters.push(["ORDER", { date_desc: "newest first", date_asc: "oldest first", amount_desc: "largest amount first", amount_asc: "smallest amount first" }[dsl.order] || dsl.order]);
  const sub = filters.length
    ? filters.map((f) => `${f[0]} ${f[1]}`).join("  ·  ")
    : "no filters — the whole local set";
  const dataTag = rows.find((r) => r.data_tag) ? rows.find((r) => r.data_tag).data_tag : null;
  const localN = rows.length - rows.filter((r) => r.live).length;
  const liveN = rows.length - localN;
  const prov = [];
  prov.push(["DATA RELEASE", dataTag ? dataTag : "the local data does not record a release (installed from the official files)"]);
  prov.push(["LOCAL RECORDS", String(localN)]);
  if (liveN) prov.push(["LIVE PORTAL", String(liveN) + " (from the official portal — live data, kept locally; not part of the data release)"]);
  prov.push(["GENERATED", runAt]);
  const out = rows.slice(0, 1000).map((r) => ({
    date: r.record_date || "",
    source: r.source_id,
    ref: r.source_ref || "",
    title: r.title || "",
    amount: r.amount != null ? r.amount : null,
    live: String(r.record_id || "").startsWith("live-"),
  }));
  return { title, subtitle: sub, runAt, stampDate: run.toISOString().slice(0, 10), filters, prov, total, rows: out };
}

$("btn-report").addEventListener("click", () => produceReport().catch((e) => toast("Report failed: " + e.message)));

function entCell(ents) {
  if (!ents) return "";
  return ents.split(", ").map((e) => {
    const i = e.lastIndexOf(" [");
    const nm = i > 0 ? e.slice(0, i) : e;
    const role = i > 0 ? e.slice(i + 2, -1) : "";
    return `<span class="entlink" data-ent="${esc(nm)}">${esc(nm)}${role ? ` <span class="dim">[${esc(role)}]</span>` : ""}</span>`;
  }).join(" ");
}

function contractBase(ref) {
  if (!ref) return "";
  const am = String(ref).match(/^(.*\/)\d+\//);
  return am ? am[1].slice(0, -1) : String(ref);
}

function renderRows(rows) {
  const tbody = document.querySelector("#results tbody");
  // group consecutive contract rows by base contract to clump amendments
  const clumps = new Map();
  rows.forEach((r) => {
    if (r.source_id === "contracts" && r.source_ref) {
      const base = contractBase(r.source_ref);
      clumps.set(base, (clumps.get(base) || 0) + 1);
    }
  });
  const html = [];
  let lastBase = null;
  for (const r of rows) {
    const base = r.source_id === "contracts" && r.source_ref ? contractBase(r.source_ref) : null;
    if (base && clumps.get(base) > 1 && base !== lastBase) {
      lastBase = base;
      html.push(
        `<tr class="clump-head"><td colspan="5">
          <span class="badge" style="background:var(--panel2);color:var(--txt)">CONTRACT ${esc(base)}</span>
          <span class="dim" style="font-size:12px;margin-left:8px">${clumps.get(base)} linked records (amendments) — total <b>$${fmtMoney(rows.filter((x) => x.source_id === "contracts" && contractBase(x.source_ref) === base).reduce((s, x) => s + (x.amount || 0), 0))}</b></span>
        </td></tr>`
      );
    } else {
      lastBase = base;
    }
    html.push(`
    <tr class="clickable${base && clumps.get(base) > 1 ? " clump-row" : ""}" data-id="${esc(r.record_id)}">
      <td class="mono dim">${fmtDate(r.record_date)}</td>
      <td>${r.fetch_method === "on_demand" ? '<span class="badge" style="color:var(--warn)">LIVE</span> ' : ""}${r.amount >= 1000000 ? '<span class="badge" style="color:var(--ok)">HIGH VALUE</span> ' : ""}<span class="badge src-${esc(r.source_id)}">${esc(r.source_id)}</span> ${r.source_ref ? `<span class="mono dim" style="font-size:11px">${esc(r.source_ref)}</span>` : ""}</td>
      <td class="amt">${r.amount != null ? "$" + fmtMoney(r.amount) : ""}</td>
      <td>${esc(r.title)}</td>
      <td class="ent">${entCell(r.entities)}</td>
    </tr>`);
  }
  tbody.innerHTML = html.join("");
  tbody.querySelectorAll("tr.clickable").forEach((tr) => tr.addEventListener("click", () => openRecord(tr.dataset.id)));
  bindEntLinks(tbody);
}

function bindEntLinks(root) {
  root.querySelectorAll(".entlink").forEach((el) => {
    el.style.cursor = "pointer";
    el.style.textDecoration = "underline dotted";
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      openDossier(el.dataset.ent);
    });
  });
}
// every filter change re-runs the search (deduped — same search never runs twice)
["f-q", "f-entity", "f-from", "f-to", "f-min", "f-max", "f-group", "f-order", "f-party", "f-ref", "f-speaker"]
  .forEach((id) => $(id).addEventListener("change", () => doSearch(false)));
["f-q", "f-entity", "f-ref", "f-speaker"].forEach((id) =>
  $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(true); }));

$("btn-csv").addEventListener("click", () => {
  const dsl = currentDsl();
  const qs = new URLSearchParams(Object.fromEntries(Object.entries(dsl).filter(([, v]) => v != null && v !== "")));
  qs.set("limit", "50000");
  window.open("/api/export?" + qs, "_blank");
  toast("Export started (up to 50,000 rows)");
});

$("btn-save").addEventListener("click", () => {
  const name = prompt("Name this search:", "My search");
  if (!name) return;
  api("/api/saved_searches", { method: "POST", body: { name, dsl: currentDsl() } })
    .then(() => { toast("Saved"); loadSaved(); });
});

$("btn-preset").addEventListener("click", async () => {
  const dsl = currentDsl();
  const ents = cur.rows?.[0]?.entities ? cur.rows[0].entities.split(",").slice(0, 6) : [];
  const sugg = await api("/api/presets/suggest", { method: "POST", body: { dsl, entities: ents } });
  modal(`<h3 style="margin-top:0">Suggested groups</h3>
    ${sugg.map((s, i) => `<div class="row"><label><input type="radio" name="pg" value="${i}"> <b>${esc(s.name)}</b></label></div>`).join("")}
    <div class="row" style="margin-top:14px"><button class="primary" id="pg-go">Create group</button><button id="pg-no">Cancel</button></div>`);
  $("pg-go").onclick = async () => {
    const i = +document.querySelector("input[name=pg]:checked").value;
    const s = sugg[i];
    closeModal();
    const r = await api("/api/groups", { method: "POST", body: { name: s.name, dsl: s.dsl, is_preset: true } });
    toast(`Group created — ${r.members.toLocaleString()} members`);
    loadGroups();
  };
  $("pg-no").onclick = closeModal;
});

/* ---------- record drawer ---------- */
async function openRecord(id) {
  const r = await api("/api/record/" + id);
  const hist = Array.isArray(r.extra?.amendment_history) ? r.extra.amendment_history : null;
  const extra = Object.entries(r.extra || {})
    .map(([k, v]) => extraItem(k, v))
    .filter((it) => it != null)
    .map(([k, v]) => k
      ? `<span class="k">${esc(k)}</span><span class="v">${esc(v)}</span>`
      : `<span class="v kv-wide">${esc(v)}</span>`).join("");
  const histHtml = hist ? `<h3>Amendment history</h3><div class="kv">${hist.map(h =>
    `<span class="k">${esc(String(h.amendment_number) === "0" || h.amendment_number == null ? "Original" : "Amendment " + h.amendment_number)}</span>
      <span class="v mono">${esc(h.amendment_date || h.agreement_start_date || "—")}${h.agreement_value != null ? ` · $${fmtMoney(h.agreement_value)}` : ""}${h.contract_amount != null ? ` · $${fmtMoney(h.contract_amount)}` : ""}${h.agreement_end_date ? ` · ends ${esc(h.agreement_end_date)}` : ""}</span>`
  ).join("")}</div>` : "";
  $("drawer").innerHTML = `
    <button class="close" id="dr-close">✕</button>
    <div style="margin-bottom:6px"><span class="badge src-${esc(r.source_id)}">${esc(r.source_id)}</span>
      ${r.fetch_method === "on_demand" ? '<span class="badge" style="color:var(--warn)">LIVE fetch</span>' : ""}
      ${r.purged ? '<span class="badge" style="color:var(--bad)">marked for deletion</span>' : ""}
      ${r.keep_flag ? '<span class="badge" style="color:var(--ok)">kept</span>' : ""}</div>
    <h2 style="margin:10px 0 4px;font-size:16px">${esc(r.title)}</h2>
    ${r.narrative?.lead ? `<p style="margin:2px 0 8px;font-size:13px;line-height:1.45;color:var(--ink2)">${esc(r.narrative.lead)}</p>` : ""}
    <div class="kv">
      <span class="k">Date</span><span class="v mono">${fmtDate(r.record_date) || "—"}</span>
      ${r.amount != null ? `<span class="k">Amount</span><span class="v mono">$${fmtMoney(r.amount)} ${esc(r.currency || "")}</span>` : ""}
      <span class="k">Source ref</span><span class="v mono">${esc(r.source_ref || "—")}</span>
    </div>
    ${histHtml}
    ${r.mentions?.length ? `<h3>Entities</h3><div>${r.mentions.map((m) =>
      `<span class="badge entlink" data-ent="${esc(m.entity_raw)}" style="margin:2px 4px 2px 0">${esc(m.entity_raw)} <span class="dim">[${esc(m.role || m.entity_type)}]</span></span>`).join("")}</div>` : ""}
    ${extra ? `<h3>Details</h3><div class="kv">${extra}</div>` : ""}
    <div class="row" style="margin-top:12px">
      <button id="dr-report" class="primary">Produce the report</button>
      <span class="dim" style="font-size:12px">highlight, re-layout, copy or export it as an image</span>
    </div>
    <h3>Provenance</h3>
    <div class="kv">
      <span class="k">Fetch</span><span class="v">${esc(fetchNote(r))}</span>
      <span class="k">Captured</span><span class="v mono">${esc(r.capture_date || "")}</span>
      ${r.snapshot_at ? `<span class="k">Snapshot</span><span class="v mono">${esc(r.snapshot_at)}</span>` : ""}
      <span class="k">Source URL</span><span class="v">${r.source_url ? `<a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.source_url)}</a>` : "—"}</span>
      ${r.mirror_url ? `<span class="k">Mirror</span><span class="v mono"><a href="${esc(r.mirror_url)}" target="_blank" rel="noopener">${esc(r.mirror_url)}</a></span>` : ""}
    </div>
    <div class="row">
      <button id="dr-keep" class="${r.keep_flag ? "" : "primary"}">${r.keep_flag ? "Remove keep flag" : "Flag: keep forever"}</button>
    </div>`;
  $("drawer").classList.remove("hidden");
  $("drawer").classList.remove("wide");
  bindEntLinks($("drawer"));
  $("dr-close").onclick = () => $("drawer").classList.add("hidden");
  if ($("dr-report")) $("dr-report").onclick = () => window.Report && window.Report.open(r);
  $("dr-keep").onclick = async () => {
    await api("/api/records/" + id + "/keep", { method: "POST", body: { keep: !r.keep_flag } });
    toast(r.keep_flag ? "Keep flag removed" : "Record will never be purged");
    openRecord(id);
  };
  return r;
}

/* ---------- entity dossier ---------- */
async function openDossier(nm) {
  let d;
  try {
    d = await api("/api/entity/" + encodeURIComponent(nm) + "?limit=500");
  } catch (e) {
    return toast("Entity not found: " + e.message);
  }
  const st = d.stats;
  $("drawer").classList.add("wide");
  $("drawer").innerHTML = `
    <button class="close" id="dr-close">✕</button>
    <div style="margin-bottom:4px"><span class="badge" style="font-size:12px">ENTITY DOSSIER</span>
      ${d.merges.filter((m) => !m.reverted_at).length ? ' <span class="badge" style="color:var(--ok)">merged (' + d.merges.filter((m) => !m.reverted_at).length + ')</span>' : ""}</div>
    <h2 style="margin:8px 0 2px;font-size:19px">${esc(d.name)}</h2>
    <div class="dim" style="font-size:12.5px">${esc(st.sources || "no sources yet")}</div>
    <div class="kv" style="margin-top:10px">
      <span class="k">Records</span><span class="v mono">${(st.records ?? 0).toLocaleString()}</span>
      <span class="k">Total amount</span><span class="v mono">$${fmtMoney(st.amount)}</span>
      <span class="k">Date range</span><span class="v mono">${fmtDate(st.from)} → ${fmtDate(st.to) || "—"}</span>
    </div>
    <div class="row">
      <button class="primary" id="dos-search">Search this entity</button>
      <button id="dos-preset">Suggest group</button>
    </div>
    ${d.variants?.length > 1 ? `<h3>Name variants (${d.variants.length})</h3><div>${d.variants.map((v) =>
      `<span class="badge entlink" data-ent="${esc(v.entity_raw)}" style="margin:2px 4px 2px 0">${esc(v.entity_raw)} <span class="dim">(${v.n.toLocaleString()})</span></span>`).join("")}</div>` : ""}
    ${d.merges?.length ? `<h3>Merges</h3><div>${d.merges.map((m) => `
      <div class="dim" style="font-size:12.5px;margin:4px 0">${esc(m.source_entity)} → ${esc(m.target_entity)}${m.reverted_at ? " (reverted)" : ""}
      ${m.reverted_at ? "" : ` <button class="danger" data-mid="${esc(m.merge_id)}" style="padding:2px 8px;font-size:11px">Ungroup</button>`}</div>`).join("")}</div>` : ""}
    ${d.cooccurring?.length ? `<h3>Appears with</h3><div>${d.cooccurring.map((c) =>
      `<span class="badge entlink" data-ent="${esc(c.entity_raw)}" style="margin:2px 4px 2px 0">${esc(c.entity_raw)} <span class="dim">(${c.n.toLocaleString()})</span></span>`).join("")}</div>` : ""}
    <div class="row" style="margin-top:12px">
      <button id="dos-skip" title="Step through every record where this name appears, one at a time">Skip through (${(st.records ?? 0).toLocaleString()} records)</button>
    </div>
    <div id="dos-skip-panel" class="hidden" style="margin-top:8px"></div>
    <h3>Records (${Math.min(st.records ?? 0, 500)} of ${(st.records ?? 0).toLocaleString()})</h3>
    <div class="tblwrap" style="max-height:340px;overflow-y:auto"><table class="grid"><tbody>
    ${d.records.map((r) => `<tr class="clickable" data-id="${esc(r.record_id)}">
      <td class="mono dim" style="white-space:nowrap">${fmtDate(r.record_date)}</td>
      <td><span class="badge src-${esc(r.source_id)}">${esc(r.source_id)}</span></td>
      <td class="amt">${r.amount != null ? "$" + fmtMoney(r.amount) : ""}</td>
      <td>${esc(r.title)}</td>
    </tr>`).join("")}
    </tbody></table></div>`;
  $("drawer").classList.remove("hidden");
  $("dr-close").onclick = () => $("drawer").classList.add("hidden");
  bindEntLinks($("drawer"));
  $("dos-search").onclick = () => {
    $("f-entity").value = d.name;
    $("f-q").value = "";
    SEL_SOURCES.clear(); updateSrcBtn();
    $("f-from").value = ""; $("f-to").value = ""; $("f-min").value = ""; $("f-max").value = "";
    document.querySelector('#tabs button[data-tab="search"]').click();
    doSearch();
  };
  $("dos-preset").onclick = async () => {
    const r = await api("/api/groups", { method: "POST", body: { name: `${d.name} — everything, all sources`, dsl: { entity: d.name }, is_preset: true } });
    toast(`Preset group created — ${r.members.toLocaleString()} members`);
    loadGroups();
  };
  document.querySelectorAll("#drawer button[data-mid]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/entities/unmerge", { method: "POST", body: { merge_id: b.dataset.mid } });
    openDossier(nm);
  }));
  $("drawer").querySelectorAll("tr.clickable").forEach((tr) => tr.addEventListener("click", () => openRecord(tr.dataset.id)));

  // name skip-through: step through every record where this name appears
  const recs = d.records || [];
  let skipPos = 0;
  const skipPanel = $("dos-skip-panel");
  function renderSkip() {
    if (!recs.length) {
      skipPanel.innerHTML = `<div class="dim" style="font-size:12.5px">No records to skip through.</div>`;
      return;
    }
    skipPos = Math.max(0, Math.min(skipPos, recs.length - 1));
    const r = recs[skipPos];
    skipPanel.innerHTML = `
      <div class="panel" style="padding:10px 12px">
        <div class="row" style="margin-bottom:6px">
          <button id="skip-prev" ${skipPos === 0 ? "disabled" : ""}>‹ Prev</button>
          <span class="mono dim" id="skip-pos">${skipPos + 1} / ${recs.length}${(st.records ?? 0) > recs.length ? " (first " + recs.length + " of " + (st.records ?? 0).toLocaleString() + ")" : ""}</span>
          <button id="skip-next" ${skipPos === recs.length - 1 ? "disabled" : ""}>Next ›</button>
          <button id="skip-open" class="primary" style="margin-left:auto">Open record</button>
        </div>
        <div class="mono dim" style="font-size:12px;white-space:nowrap">${fmtDate(r.record_date)} · <span class="badge src-${esc(r.source_id)}">${esc(r.source_id)}</span> ${r.amount != null ? "· $" + fmtMoney(r.amount) : ""}</div>
        <div style="margin-top:6px;font-size:13.5px">${esc(r.title)}</div>
      </div>`;
    $("skip-prev").onclick = () => { skipPos--; renderSkip(); };
    $("skip-next").onclick = () => { skipPos++; renderSkip(); };
    $("skip-open").onclick = () => openRecord(r.record_id);
  }
  $("dos-skip").onclick = () => {
    skipPanel.classList.toggle("hidden");
    if (!skipPanel.classList.contains("hidden")) renderSkip();
  };
}

/* ---------- groups ---------- */
let SUGG = [];

async function loadSuggestions() {
  SUGG = await api("/api/suggestions");
  $("sugg-list").innerHTML = SUGG.map((s, i) => `
    <div class="panel" style="margin-top:8px;padding:10px 14px">
      <div><span class="badge" style="color:${s.flag === "FLAG" ? "var(--warn)" : "var(--ok)"}">${s.flag}</span> ${esc(s.label)}</div>
      ${s.dsl ? `<div class="row" style="margin-top:6px;margin-bottom:0">
        <button data-sugg="${i}" class="primary" style="font-size:12px;padding:4px 10px">Create group</button>
        <button data-suggrun="${i}" style="font-size:12px;padding:4px 10px">Search it</button>
      </div>` : ""}
    </div>`).join("") || '<p class="dim" style="margin-top:8px">Nothing discovered yet — run some searches first.</p>';
  $("sugg-list").querySelectorAll("button[data-sugg]").forEach((b) => b.addEventListener("click", async () => {
    const s = SUGG[+b.dataset.sugg];
    const name = s.label.split("—")[0].split("appears")[0].split("records")[0].trim().slice(0, 60) || "Suggested group";
    const r = await api("/api/groups", { method: "POST", body: { name, dsl: s.dsl, is_preset: true } });
    clog(`group created: "${name}" — ${r.members.toLocaleString()} members`, "ok");
    toast(`Group created — ${r.members.toLocaleString()} members`);
    loadGroups();
  }));
  $("sugg-list").querySelectorAll("button[data-suggrun]").forEach((b) => b.addEventListener("click", () => {
    const s = SUGG[+b.dataset.suggrun];
    $("f-q").value = ""; $("f-entity").value = s.entity || "";
    SEL_SOURCES = new Set(s.dsl && s.dsl.source ? s.dsl.source.split(",") : []);
    updateSrcBtn(); renderSourceFlyout();
    $("f-from").value = s.dsl && s.dsl.date_from ? s.dsl.date_from : ""; $("f-to").value = "";
    $("f-min").value = s.dsl && s.dsl.min_amount ? s.dsl.min_amount : ""; $("f-max").value = "";
    document.querySelector('#tabs button[data-tab="search"]').click();
    doSearch();
  }));
}

async function loadGroups() {
  GROUPS = await api("/api/groups");
  $("f-group").innerHTML = '<option value="">All records</option>' + GROUPS.map((g) => `<option value="${esc(g.group_id)}">${esc(g.name)}</option>`).join("");
  document.querySelector("#grp-table tbody").innerHTML = GROUPS.map((g) => `
    <tr>
      <td><b>${esc(g.name)}</b>${g.is_preset ? ' <span class="badge" style="color:var(--warn)">preset</span>' : ""}</td>
      <td class="dim">${g.is_preset ? "suggested" : "manual"}</td>
      <td class="amt">${(g.members ?? 0).toLocaleString()}</td>
      <td class="dim">${fmtDate(g.created_at)}</td>
      <td class="row" style="margin:0">
        <button data-act="run" data-id="${esc(g.group_id)}">Search inside</button>
        <button data-act="del" data-id="${esc(g.group_id)}" class="danger">Delete</button>
      </td>
    </tr>`).join("");
  document.querySelectorAll("#grp-table button[data-act]").forEach((b) => b.addEventListener("click", async () => {
    if (b.dataset.act === "run") {
      const qs = new URLSearchParams({ limit: 100 });
      const res = await api(`/api/groups/${b.dataset.id}/search?` + qs);
      cur = { dsl: { group: b.dataset.id }, runAt: new Date().toISOString(), ...res };
      document.querySelectorAll("#tabs button").forEach((x) => x.classList.remove("active"));
      document.querySelector('#tabs button[data-tab="search"]').classList.add("active");
      document.querySelectorAll(".tab").forEach((x) => x.classList.remove("active"));
      $("tab-search").classList.add("active");
      $("f-group").value = b.dataset.id;
      $("totals").innerHTML = `<b>${res.totals.records.toLocaleString()}</b> records in this group · showing ${res.rows.length}`;
      const tbody = document.querySelector("#results tbody");
      tbody.innerHTML = res.rows.map((r) => `<tr class="clickable" data-id="${esc(r.record_id)}">
        <td class="mono dim">${fmtDate(r.record_date)}</td>
        <td><span class="badge src-${esc(r.source_id)}">${esc(r.source_id)}</span></td>
        <td class="amt">${r.amount != null ? "$" + fmtMoney(r.amount) : ""}</td>
        <td>${esc(r.title)}</td><td class="ent">${esc(r.entities || "")}</td></tr>`).join("");
      tbody.querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => openRecord(tr.dataset.id)));
    } else {
      if (!confirm("Delete this group (records themselves are kept)?")) return;
      await api("/api/groups/" + b.dataset.id, { method: "DELETE" });
      loadGroups();
    }
  }));
}

$("btn-grp-add").addEventListener("click", async () => {
  const name = $("grp-name").value.trim() || prompt("Group name:", "My group");
  if (!name) return;
  const r = await api("/api/groups", { method: "POST", body: { name, dsl: currentDsl(), is_preset: false } });
  clog(`group created: "${name}" — ${r.members.toLocaleString()} members`, "ok");
  $("grp-name").value = "";
  toast(`Group created — ${r.members.toLocaleString()} members`);
  loadGroups();
});

/* ---------- retention ---------- */
const RULE_TEXT = {
  keep_all: "keep everything",
  years_from_record: (v) => `delete records older than ${v} years (by record date)`,
  days_from_capture: (v) => `delete items captured more than ${v} days ago`,
  one_shot: "delete one-shot (on-demand) fetches after 1 day",
};

function policyText(p) {
  const base = p.scope === "global" ? "all records" :
    p.scope === "source" ? `source “${p.scope_ref}”` :
    p.scope === "group" ? `group ${p.scope_ref}` :
    p.scope === "entity" ? `entity “${p.scope_ref}”` : p.scope;
  const rule = typeof RULE_TEXT[p.rule] === "function" ? RULE_TEXT[p.rule](p.value) : RULE_TEXT[p.rule];
  return `${base} → ${rule}`;
}

async function loadPolicies() {
  const rows = await api("/api/policies");
  document.querySelector("#pol-table tbody").innerHTML = rows.map((p) => `
    <tr>
      <td>${esc(p.scope)}</td>
      <td class="mono">${esc(p.scope_ref || "—")}</td>
      <td>${esc(p.rule)}${p.value ? ` (${p.value})` : ""}</td>
      <td class="mono">${p.value ?? "—"}</td>
      <td><input type="checkbox" class="check" data-id="${esc(p.policy_id)}" ${p.armed ? "checked" : ""}></td>
      <td><button class="danger" data-del="${esc(p.policy_id)}">Delete</button></td>
    </tr>`).join("") || '<tr><td colspan="6" class="dim">No policies — default is keep-all.</td></tr>';
  document.querySelectorAll("#pol-table input.check").forEach((c) => c.addEventListener("change", async () => {
    await api(`/api/policies/${c.dataset.id}/armed`, { method: "POST", body: { armed: c.checked } });
    loadPreview();
  }));
  document.querySelectorAll("#pol-table button[data-del]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/policies/" + b.dataset.del, { method: "DELETE" });
    loadPolicies(); loadPreview();
  }));
}

async function loadPreview() {
  const p = await api("/api/retention/preview");
  const per = (p.per_policy || []).filter((x) => x.records > 0).map((x) =>
    `<div style="margin:4px 0;font-size:13px"><b>${esc(policyText(x))}</b> <span class="dim">— decides for ${(x.records).toLocaleString()} record(s)</span></div>`).join("");
  $("ret-preview").innerHTML = `
    <span class="lbl">Dry run — per record, the most specific armed policy decides</span>
    ${per ? `<div style="margin:6px 0">${per}</div>` : ""}
    <div class="big">${(p.records_to_remove ?? 0).toLocaleString()} records <span class="dim" style="font-size:14px">would be removed · $${fmtMoney(p.amount_affected)} affected</span></div>
    <div class="dim" style="margin-top:6px;font-size:12.5px">${(p.marks ?? 0).toLocaleString()} records currently marked (awaiting purge)</div>`;
}

$("btn-preview").addEventListener("click", () => loadPreview().catch((e) => toast(e.message)));
$("btn-mark").addEventListener("click", async () => {
  const p = await api("/api/retention/preview");
  if (!p.records_to_remove) { toast("Nothing to mark under the current policy"); return; }
  if (!confirm(`Mark ${p.records_to_remove.toLocaleString()} records for deletion? Nothing is deleted until you Purge (after the grace period).`)) return;
  const r = await api("/api/retention/mark", { method: "POST" });
  clog(`retention: marked ${r.marked.toLocaleString()} record(s) for deletion (grace ${r.grace_hours ?? 24} h)`, "warn");
  toast(`Marked — total marked: ${r.marked_total.toLocaleString()}`);
  loadPreview();
});
$("btn-unmark").addEventListener("click", async () => {
  if (!confirm("Clear all deletion marks?")) return;
  const r = await api("/api/retention/unmark", { method: "POST" });
  toast(`Marks cleared — remaining: ${r.remaining_marks.toLocaleString()}`);
  loadPreview();
});
$("btn-purge").addEventListener("click", async () => {
  const h = +($("grace-h").value || 0);
  if (!confirm(`Purge records marked more than ${h} h ago? This deletes them from the local database. Keep-flagged records are never touched.`)) return;
  const r = await api("/api/retention/purge", { method: "POST", body: { grace_seconds: h * 3600 } });
  clog(`retention: purged ${r.purged.toLocaleString()} record(s)`, "ok");
  toast(`Purge done — ${r.remaining_marks.toLocaleString()} marks still within grace`);
  loadPreview();
});

$("btn-pol-add").addEventListener("click", async () => {
  const scope = $("pol-scope").value;
  const rule = $("pol-rule").value;
  const body = {
    scope,
    scope_ref: $("pol-ref").value.trim() || (scope === "global" ? null : undefined),
    rule,
    value: $("pol-value").value ? +$("pol-value").value : null,
    armed: $("pol-armed").checked,
  };
  if (scope !== "global" && !body.scope_ref) { toast("Enter which " + scope + " this applies to"); return; }
  if ((rule === "years_from_record" || rule === "days_from_capture") && !body.value) { toast("Enter N for this rule"); return; }
  await api("/api/policies", { method: "POST", body });
  toast("Policy added");
  loadPolicies(); loadPreview();
});

/* ---------- entities ---------- */
$("btn-ent-find").addEventListener("click", async () => {
  const q = $("ent-q").value.trim();
  if (!q) return;
  const cands = await api("/api/entity_candidates?q=" + encodeURIComponent(q));
  const box = $("ent-cands");
  if (!cands.length) { box.innerHTML = '<p class="dim">No variants found.</p>'; return; }
  box.innerHTML = `<table class="grid"><thead><tr><th>Merge in</th><th>Name</th><th>Match</th><th>Records</th><th>Sources</th><th></th></tr></thead><tbody>
    ${cands.map((c, i) => `<tr>
      <td><input type="checkbox" class="check ent-cand" data-i="${i}" ${i > 0 ? "checked" : ""}></td>
      <td class="mono" data-cand="${i}">${esc(c.entity_raw)}</td>
      <td class="dim">${esc(c.match)}</td>
      <td class="amt">${c.n.toLocaleString()}</td>
      <td class="dim">${esc(c.sources || "")}</td>
      <td><button data-searchent="${esc(c.entity_raw)}">Search</button> <button data-openent="${esc(c.entity_raw)}">Dossier</button></td>
    </tr>`).join("")}
  </tbody></table>
  <div class="row">
    <span class="dim">Merge checked rows into</span>
    <select id="ent-target">${cands.map((c, i) => `<option value="${i}" ${i === 0 ? "selected" : ""}>${esc(c.entity_raw)} (${c.n})</option>`).join("")}</select>
    <button class="primary" id="ent-merge-go">Merge</button>
  </div>`;
  box.querySelectorAll("button[data-searchent]").forEach((b) => b.addEventListener("click", () => {
    $("f-entity").value = b.dataset.searchent;
    document.querySelector('#tabs button[data-tab="search"]').click();
    doSearch();
  }));
  box.querySelectorAll("button[data-openent]").forEach((b) => b.addEventListener("click", () => openDossier(b.dataset.openent)));
  $("ent-merge-go").addEventListener("click", async () => {
    const tgt = cands[+$("ent-target").value].entity_norm;
    const srcs = [...box.querySelectorAll(".ent-cand:checked")].map((c) => cands[+c.dataset.i].entity_norm).filter((n) => n !== tgt);
    if (!srcs.length) { toast("Nothing to merge"); return; }
    if (!confirm(`Merge ${srcs.length} variant(s) into “${tgt}”?\nEvery merge is recorded and can be ungrouped.`)) return;
    for (const s of srcs) await api("/api/entities/merge", { method: "POST", body: { source: s, target: tgt, reason: "manual (UI)" } });
    clog(`entities: merged ${srcs.length} name(s) into ${tgt}`, "ok");
    toast(`Merged ${srcs.length} variant(s) into ${tgt}`);
    loadMerges();
  });
});

async function loadMerges() {
  const rows = await api("/api/merges");
  document.querySelector("#merge-table tbody").innerHTML = rows.map((m) => `
    <tr>
      <td class="mono">${esc(m.target_entity)}</td>
      <td class="mono dim">${esc(m.source_entity)}</td>
      <td class="amt">${m.alias_hits}</td>
      <td class="amt">${m.target_hits}</td>
      <td class="dim">${esc(m.reason || "")}</td>
      <td class="dim">${fmtDate(m.created_at)}${m.reverted_at ? " (reverted)" : ""}</td>
      <td>${m.reverted_at ? "" : `<button class="danger" data-mid="${esc(m.merge_id)}">Ungroup</button>`}</td>
    </tr>`).join("") || '<tr><td colspan="7" class="dim">No merges yet.</td></tr>';
  document.querySelectorAll("#merge-table button[data-mid]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/entities/unmerge", { method: "POST", body: { merge_id: b.dataset.mid } });
    toast("Ungrouped — searches now treat them separately");
    loadMerges();
  }));
}

/* ---------- saved ---------- */
async function loadSaved() {
  const rows = await api("/api/saved_searches");
  document.querySelector("#saved-table tbody").innerHTML = rows.map((s) => `
    <tr>
      <td><b>${esc(s.name)}</b></td>
      <td class="mono dim">${esc(JSON.stringify(s.dsl))}</td>
      <td>${s.schedule && s.schedule !== "never" ? `<span class="badge" style="color:var(--ok)">${esc(s.schedule)}</span>` : '<span class="dim">—</span>'}</td>
      <td class="mono dim">${s.last_run_at ? fmtDate(s.last_run_at) + " " + String(s.last_run_at).slice(11, 16) : '—'}</td>
      <td class="dim">${fmtDate(s.created_at)}</td>
      <td class="row" style="margin:0">
        <button data-run="${esc(s.search_id)}">Run</button>
        <button class="danger" data-del="${esc(s.search_id)}">Delete</button>
      </td>
    </tr>`).join("") || '<tr><td colspan="6" class="dim">No saved searches yet.</td></tr>';
  document.querySelectorAll("#saved-table button[data-run]").forEach((b) => b.addEventListener("click", async () => {
    const all = await api("/api/saved_searches");
    const s = all.find((x) => x.search_id === b.dataset.run);
    const dsl = s.dsl;
    $("f-q").value = dsl.q || ""; $("f-entity").value = dsl.entity || "";
    SEL_SOURCES = new Set(dsl.source ? dsl.source.split(",") : []);
    updateSrcBtn(); renderSourceFlyout();
    $("f-from").value = dsl.date_from || ""; $("f-to").value = dsl.date_to || "";
    $("f-min").value = dsl.min_amount || ""; $("f-max").value = dsl.max_amount || ""; $("f-group").value = "";
    document.querySelector('#tabs button[data-tab="search"]').click();
    doSearch();
  }));
  document.querySelectorAll("#saved-table button[data-del]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/saved_searches/" + b.dataset.del, { method: "DELETE" });
    loadSaved();
  }));
}

$("btn-save-cur").addEventListener("click", async () => {
  const name = $("save-name").value.trim();
  if (!name) return;
  const schedule = $("save-schedule") ? $("save-schedule").value : "never";
  await api("/api/saved_searches", { method: "POST", body: { name, dsl: currentDsl(), schedule } });
  if (schedule !== "never") clog(`scheduled search saved: "${name}" (${schedule}) — will run in the background`, "ok");
  $("save-name").value = "";
  if ($("save-schedule")) $("save-schedule").value = "never";
  toast("Search saved" + (schedule !== "never" ? ` — ${schedule}` : ""));
  loadSaved();
});

/* ---------- watchlist ---------- */
async function loadWatch() {
  const d = await api("/api/watch");
  const watches = d.watches || [];
  const hits = d.hits || [];
  document.querySelector("#watch-table tbody").innerHTML = watches.map((w) => `
    <tr>
      <td><b>${esc(w.name)}</b>${w.notes ? `<div class="hint">${esc(w.notes)}</div>` : ""}</td>
      <td class="dim">${esc(w.watch_type)}</td>
      <td>${w.hits ? `<span class="badge" style="color:var(--ok)">${w.hits}</span>` : '<span class="dim">0</span>'}</td>
      <td class="dim">${w.last_hit ? fmtDate(w.last_hit) : '—'}</td>
      <td>${w.active ? '<span class="dim">on</span>' : '<span class="dim">off</span>'}</td>
      <td class="row" style="margin:0">
        <button data-wact="${esc(w.watch_id)}" data-wact-v="${w.active ? 0 : 1}">${w.active ? "Disable" : "Enable"}</button>
        <button class="danger" data-wdel="${esc(w.watch_id)}">Remove</button>
      </td>
    </tr>`).join("") || '<tr><td colspan="6" class="dim">No watches yet. Add a name, company, or keyword above.</td></tr>';
  document.querySelector("#watch-hits-table tbody").innerHTML = hits.map((h) => `
    <tr>
      <td><b>${esc(h.watch_name)}</b></td>
      <td>${esc(h.matched_entity)}</td>
      <td class="dim">${esc(h.source_id)}</td>
      <td class="dim">${h.record_date || '—'}</td>
      <td>${h.amount != null ? "$" + Number(h.amount).toLocaleString() : '—'}</td>
      <td><a href="#" data-open="${esc(h.record_id)}" title="${esc(h.title || '')}">${esc(h.title || '(untitled)')}</a></td>
      <td>${h.source_url ? `<a href="${esc(h.source_url)}" target="_blank" rel="noopener">source</a>` : '—'}</td>
    </tr>`).join("") || '<tr><td colspan="7" class="dim">No flags yet. Add a watch, then hit “Re-scan now”.</td></tr>';
  document.querySelectorAll("#watch-table button[data-wact]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/watch/" + b.dataset.wact + "/active", { method: "POST", body: { active: b.dataset.wactV === "1" } });
    loadWatch();
  }));
  document.querySelectorAll("#watch-table button[data-wdel]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/watch/" + b.dataset.wdel, { method: "DELETE" });
    loadWatch();
  }));
  document.querySelectorAll("#watch-hits-table a[data-open]").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault(); openRecord(a.dataset.open);
  }));
}

$("btn-watch-add").addEventListener("click", async () => {
  const name = $("watch-name").value.trim();
  if (!name) return;
  try {
    await api("/api/watch", { method: "POST", body: { name, type: $("watch-type").value, notes: $("watch-notes").value } });
    $("watch-name").value = ""; $("watch-notes").value = "";
    toast("Watching: " + name);
    loadWatch();
  } catch (e) { toast("Watch error: " + e.message, "err"); }
});

$("btn-watch-scan").addEventListener("click", async () => {
  const btn = $("btn-watch-scan"); btn.disabled = true; btn.textContent = "Scanning…";
  const bar = pbar("Watchlist scan");
  const t0 = performance.now();
  try {
    const r = await api("/api/watch/scan", { method: "POST", body: {} });
    bar.done(Math.round(performance.now() - t0) + " ms · " + (r.new_hits || 0) + " new flag(s)");
    toast(`Scan done — ${r.new_hits} new flags`);
    loadWatch();
  } catch (e) { toast("Scan error: " + e.message, "err"); bar.done("failed"); }
  finally { btn.disabled = false; btn.textContent = "Re-scan now"; }
});

/* ---------- cross-reference / anomalies ---------- */
/* B3: per-flag "hide this flag" control, stored on this device only */
const FLAG_KEY = "canopener.hidden_flags";
function hiddenFlags() {
  try { return new Set(JSON.parse(localStorage.getItem(FLAG_KEY) || "[]")); } catch (e) { return new Set(); }
}
function saveHiddenFlags(set) { localStorage.setItem(FLAG_KEY, JSON.stringify([...set])); }
function flagBtn(id) {
  return `<div class="flag-hide" data-flag-btn="${esc(id)}" title="Hide this flag on this device">hide</div>`;
}
function applyFlagHides() {
  const hid = hiddenFlags();
  const rows = document.querySelectorAll("#tab-xref [data-flag]");
  rows.forEach((el) => { el.hidden = hid.has(el.dataset.flag); });
  const n = hid.size ? [...rows].filter((el) => hid.has(el.dataset.flag)).length : 0;
  const note = $("xref-hidden-note");
  if (!note) return;
  note.innerHTML = n ? `${n} flag(s) hidden on this device. <span class="flag-hide" id="xref-show-all">show all</span>` : "";
  const sa = document.getElementById("xref-show-all");
  if (sa) sa.addEventListener("click", () => { localStorage.removeItem(FLAG_KEY); applyFlagHides(); });
}
document.querySelector("#tab-xref").addEventListener("click", (e) => {
  const b = e.target.closest("[data-flag-btn]");
  if (!b) return;
  const hid = hiddenFlags();
  const id = b.dataset.flagBtn;
  if (hid.has(id)) hid.delete(id); else hid.add(id);
  saveHiddenFlags(hid);
  applyFlagHides();
});

let XREF_LOADED = false;
async function loadXRef() {
  const status = $("xref-status"); status.textContent = "Loading…";
  try {
    const d = await api("/api/analysis?limit=40");
    XREF_LOADED = true;
    document.querySelector("#xref-table tbody").innerHTML = (d.lobbyist_donor_xref || []).map((r) => `
      <tr data-flag="${esc("xref|" + r.name)}"><td><b>${esc(r.name)}</b></td><td>$${Number(r.donor_total).toLocaleString()}</td><td>${r.donor_records}</td><td>${r.lobbying_records} ${flagBtn("xref|" + r.name)}</td></tr>`).join("") || '<tr><td colspan="4" class="dim">None.</td></tr>';
    document.querySelector("#dupdon-table tbody").innerHTML = (d.duplicate_donors || []).map((r) => `
      <tr data-flag="${esc("dup|" + r.postal + "|" + (r.party || ""))}"><td class="mono">${esc(r.postal)}</td><td class="dim">${esc(r.party)}</td><td>$${Number(r.amount).toLocaleString()}</td><td>${r.distinct_names}</td><td class="dim">${esc(r.donors)} ${flagBtn("dup|" + r.postal + "|" + (r.party || ""))}</td></tr>`).join("") || '<tr><td colspan="5" class="dim">None.</td></tr>';
    document.querySelector("#namevar-table tbody").innerHTML = (d.name_variant_donors || []).map((r) => `
      <tr data-flag="${esc("namevar|" + r.name)}"><td><b>${esc(r.name)}</b></td><td>${r.distinct_postals}</td><td class="mono dim">${esc(r.postals)}</td><td>${r.payments} ${flagBtn("namevar|" + r.name)}</td></tr>`).join("") || '<tr><td colspan="4" class="dim">None.</td></tr>';
    const an = d.anomalies || {};
    const potLabel = (r) => {
      if (r.pot === "combined") return "party + riding-level (one pot, 2004–2006)" + (r.party ? " — " + r.party : "");
      if (r.pot === "party") return "party" + (r.party ? " — " + r.party : "");
      if (r.pot === "district") return "riding-level" + (r.party ? " — " + r.party : "");
      if (r.pot === "independent") return "independent candidate" + (r.election ? " — " + r.election : "");
      if (r.pot === "leadership") return "leadership" + (r.contest ? " — " + r.contest : "");
      return r.pot || "—";
    };
    const donorCell = (r) => `<b>${esc(r.donor_raw || r.donor)}</b>${r.postal ? `<div class="dim mono">${esc(r.postal)}</div>` : ""}`;
    const recBlock = (r) => {
      const recs = r.records || [];
      if (!recs.length) return "";
      const list = recs.slice().reverse().map((x) => `${esc(x.date)} — $${Number(x.amount).toLocaleString()}`).join("<br>");
      const more = r.gifts > recs.length ? ` <span class="dim">(+${r.gifts - recs.length} more)</span>` : "";
      return `<details class="flag-records"><summary>source records (${recs.length} of ${r.gifts}) · limit used $${Number(r.cap).toLocaleString()}</summary><div class="fr-list">${list}${more}</div></details>`;
    };
    document.querySelector("#anom-over-table tbody").innerHTML = (an.possible_over_limit || []).map((r) => `
      <tr data-flag="${esc(r.flag_id)}"><td>${donorCell(r)}</td><td class="dim">${esc(potLabel(r))}</td><td class="dim">${esc(r.regime)} · ${esc(r.years)}</td>
        <td>$${Number(r.cap).toLocaleString()}</td><td>$${Number(r.counted).toLocaleString()}</td>
        <td style="color:var(--err)">$${Number(r.over_by).toLocaleString()}</td>
        <td class="dim">${esc((r.labels || []).join(" · "))}${recBlock(r)}${flagBtn(r.flag_id)}</td></tr>`).join("") || '<tr><td colspan="7" class="dim">None.</td></tr>';
    document.querySelector("#anom-org-table tbody").innerHTML = (an.organization_bans || []).map((r) => `
      <tr><td>${donorCell(r)}</td><td class="dim">${esc(r.election || r.party || "—")}</td><td class="dim">${esc(r.years || r.year || "—")}</td>
        <td>$${Number(r.total ?? r.amount).toLocaleString()}</td>
        <td class="dim">${esc((r.labels || []).join(" · "))}</td></tr>`).join("") || '<tr><td colspan="5" class="dim">None.</td></tr>';
    document.querySelector("#anom-undated-table tbody").innerHTML = (an.undated_over_max || []).map((r) => `
      <tr><td><b>${esc(r.donor_raw || r.donor)}</b></td><td class="dim mono">${esc(r.postal || "")}</td><td class="dim">${esc(r.party || "")}</td>
        <td>$${Number(r.amount).toLocaleString()}</td><td class="dim">${esc((r.labels || []).join(" · "))}</td></tr>`).join("") || '<tr><td colspan="5" class="dim">None.</td></tr>';
    document.querySelector("#anom-pat-table tbody").innerHTML = (an.identical_amount_patterns || []).map((r) => `
      <tr><td>$${Number(r.amount).toLocaleString()}</td><td>${r.distinct_donors}</td><td>${r.payments}</td></tr>`).join("") || '<tr><td colspan="3" class="dim">None.</td></tr>';
    const est = an.excluded_estate_pre2014 || {};
    $("xref-notes").textContent = (an.notes || "") + " Testamentary gifts excluded as exempt through 2014-12-18: " +
      (Number(est.rows || 0).toLocaleString()) + " gift(s), $" + (Number(est.total || 0).toLocaleString());
    applyFlagHides();
    status.textContent = "Loaded.";
  } catch (e) { status.textContent = "Error: " + e.message; }
}
$("btn-xref-load").addEventListener("click", () => { XREF_LOADED = false; loadXRef(); });

/* ---------- theme ---------- */
(function () {
  const sel = $("theme");
  if (!sel) return;
  sel.value = document.documentElement.dataset.theme || "canada";
  sel.addEventListener("change", () => {
    document.documentElement.dataset.theme = sel.value;
    localStorage.setItem("canopener.theme", sel.value);
    if (window.Report) window.Report.retheme();
  });
})();

/* ---------- deep link: ?report=<record_id> opens the record + its report ---------- */
(async function reportLink() {
  const rid = new URLSearchParams(location.search).get("report");
  if (!rid) return;
  try {
    const r = await openRecord(rid);
    if (r && window.Report) setTimeout(() => window.Report.open(r), 250);
  } catch (e) { toast("no record " + rid); }
})();

/* ---------- data screen (first run + permanent) ---------- */
let DM = null;
let DM_MODE = {};
let DM_TIMER = null;
let DM_WIRED = false;

const DM_COLOR = {
  grants: "#56d364", contracts: "#d2a8ff", contracts_pd: "#d2a8ff", spend: "#56d364",
  estimates: "#56d364", debt_charges: "#56d364", intl_loans: "#79c0ff",
  intl_obligations: "#79c0ff", intl_assistance: "#79c0ff", hansard: "#ffa657",
  committee_meetings: "#ffa657", committee_evidence: "#ffa657", bills: "#ffa657",
  travel: "#f778ba", briefing_notes: "#f778ba", crtc: "#a5b4c4", ati: "#a5b4c4",
  ogc_catalog: "#a5b4c4", statscan: "#a5b4c4", news: "#a5b4c4", lobbying_reg: "#79c0ff",
  lobbying_mcr: "#79c0ff", elections: "#ffa657", elections_results: "#ffa657", corp: "#a5b4c4",
};

// which install methods already have local data for a source
function dmHasData(s, m) {
  if (m === "prebuilt") return s.install_method === "prebuilt" && s.local_records > 0;
  if (m === "official") return s.install_method === "official" && s.local_records > 0;
  if (m === "live") return (s.live_records || 0) > 0;
  return false;
}

async function showData() {
  DM = await api("/api/data");
  DM_MODE = {};
  const hasLocal = (DM.sources || []).some((s) => s.local_records > 0);
  (DM.sources || []).forEach((s) => {
    // reflect current state: sources already local show as Prebuilt, the rest Live.
    DM_MODE[s.id] = s.local_records > 0 ? "prebuilt" : "live";
  });
  if (!hasLocal) {
    // first run, nothing local yet: default to the recommended preset
    const rec = (DM.presets || []).find((p) => p.star);
    if (rec) rec.sources.forEach((s) => (DM_MODE[s] = "prebuilt"));
  }
  dmWire();
  dmRender();
  $("onboard").classList.remove("hidden");
  await updFetch(); // the update block + the app banner
  // Re-attach to an install that is already running (the page was reloaded
  // mid-download): the job lives on the server, so resume the progress UI.
  try {
    const st = await api("/api/data/status");
    if (st.state === "running") {
      dmProgress();
    } else if (st.state === "error" && st.error) {
      $("dm-prog").classList.remove("hidden");
      $("dm-fill").style.width = "0%";
      $("dm-prog-msg").textContent = "Not started: " + st.error;
    }
  } catch {}
}

function dmWire() {
  if (DM_WIRED) return;
  DM_WIRED = true;
  $("dm-set-prebuilt").addEventListener("click", () => dmSetAll("prebuilt"));
  $("dm-set-official").addEventListener("click", () => dmSetAll("official"));
  $("dm-set-live").addEventListener("click", () => dmSetAll("live"));
  $("dm-filter").addEventListener("input", dmRender);
  $("dm-start").addEventListener("click", dmStart);
  $("dm-later").addEventListener("click", dmSkip);
  $("dm-keep").addEventListener("click", dmKeep);
  $("dm-check-updates").addEventListener("click", dmCheckUpdates);
  $("dm-upd-startup").addEventListener("change", async (e) => {
    try {
      await api("/api/updates/setting", { method: "POST", body: { check_at_startup: e.target.checked } });
      clog("check for updates at startup: " + (e.target.checked ? "on" : "off"), "info");
    } catch (err) { toast(err.message, "err"); e.target.checked = !e.target.checked; }
  });
  const bd = $("btn-data");
  if (bd) bd.addEventListener("click", () => showData().catch((e) => toast(e.message)));
}

dmWire();

function dmSetAll(mode) {
  (DM.sources || []).forEach((s) => {
    if (mode === "official" && !s.official) return; // no official fetch for this one — leave it
    DM_MODE[s.id] = mode;
  });
  dmRender();
}

function dmRender() {
  const srcs = DM.sources || [];
  const local = srcs.filter((s) => DM_MODE[s.id] !== "live").length;
  $("dm-c-local").textContent = local;
  $("dm-c-live").textContent = srcs.length - local;
  $("dm-c-total").textContent = srcs.length;

  const longSel = srcs.filter((s) => s.long && DM_MODE[s.id] === "official");
  const warn = $("dm-warn");
  if (longSel.length) {
    warn.className = "dm-warn";
    warn.innerHTML = `<b>Heads up:</b> ${longSel.map((s) => esc(s.name)).join(", ")} via Official take <b>hours to days</b>. It runs in the background, and starting again picks up where it stopped.`;
  } else {
    warn.className = "dm-warn hidden";
  }

  $("dm-presets").innerHTML = (DM.presets || []).map((p) => {
    const on = p.sources.every((s) => DM_MODE[s] === "prebuilt");
    const some = p.sources.some((s) => DM_MODE[s] === "prebuilt") && !on;
    return `<button class="dm-preset${on ? " on" : ""}" data-p="${p.id}" title="${some ? "some of these are Prebuilt" : ""}">
      <span class="p-name">${esc(p.name)}${p.star ? '<span class="p-sub">★ recommended</span>' : ""}</span>
      <span class="n">${p.sources.length}</span></button>`;
  }).join("");
  document.querySelectorAll(".dm-preset").forEach((b) =>
    b.addEventListener("click", () => {
      const p = (DM.presets || []).find((x) => x.id === b.dataset.p);
      if (!p) return;
      const on = !p.sources.every((s) => DM_MODE[s] === "prebuilt");
      p.sources.forEach((s) => (DM_MODE[s] = on ? "prebuilt" : "live"));
      dmRender();
    })
  );

  const q = ($("dm-filter").value || "").toLowerCase();
  $("dm-rows").innerHTML = srcs
    .filter((s) => !q || s.name.toLowerCase().includes(q) || s.id.includes(q))
    .map((s) => {
      const m = DM_MODE[s.id];
      const note = s.note + (s.live ? "" : " · no live portal");
      const localBit = s.local_records ? ` <span class="dm-local">· ${s.local_records.toLocaleString()} local</span>` : "";
      const updBit = s.update ? ` <span class="dm-upd-src" title="A newer data release has a fresh piece for this source — the update block above the table offers it">Update available (${esc(s.update.new_tag)})</span>` : "";
      const chip = (mm, label, extra) => {
        const have = dmHasData(s, mm);
        return `<button data-s="${s.id}" data-m="${mm}" class="${m === mm ? "on" : ""}${have ? " have" : ""}" ${extra || ""}>${have ? "✓ " : ""}${label}</button>`;
      };
      return `<tr>
        <td><span class="dm-dot" style="background:${DM_COLOR[s.id] || "#a5b4c4"}"></span><b>${esc(s.name)}</b>
          <div class="dm-note">${esc(note)}${localBit}${updBit}</div></td>
        <td><span class="dm-seg">
          ${chip("prebuilt", "Prebuilt")}
          ${chip("official", "Official", s.official ? "" : "disabled title='no official bulk fetch for this source'")}
          ${chip("live", "Live", s.live ? "" : "disabled title='no live portal'")}
        </span></td>
      </tr>`;
    })
    .join("");
  document.querySelectorAll(".dm-seg button:not(:disabled)").forEach((b) =>
    b.addEventListener("click", () => {
      DM_MODE[b.dataset.s] = b.dataset.m;
      dmRender();
    })
  );

  // the button says what will actually be downloaded: a source that is
  // already installed via its selected method is skipped, not re-fetched
  const wantPre = srcs.filter((s) => DM_MODE[s.id] === "prebuilt");
  const wantOff = srcs.filter((s) => DM_MODE[s.id] === "official");
  const newPre = wantPre.filter((s) => !dmHasData(s, "prebuilt")).length;
  const newOff = wantOff.filter((s) => !dmHasData(s, "official")).length;
  const newTotal = newPre + newOff;
  const already = wantPre.length + wantOff.length - newTotal;
  let label;
  if (newTotal > 0) label = `Start — ${newTotal} to download${already ? ` · ${already} installed` : ""}`;
  else if (wantPre.length + wantOff.length > 0) label = `Reinstall — all ${wantPre.length + wantOff.length} installed`;
  else label = "Start — live only";
  $("dm-start").textContent = label;
}

async function dmStart() {
  if (DM_TIMER) {
    toast("an install is already running in the background");
    return;
  }
  const modes = {};
  (DM.sources || []).forEach((s) => (modes[s.id] = DM_MODE[s.id]));
  // "Reinstall" is how you download again: when nothing is new, force it
  const download = (DM.sources || []).filter((s) => DM_MODE[s.id] === "prebuilt" || DM_MODE[s.id] === "official");
  const fresh = download.filter((s) => !dmHasData(s, DM_MODE[s.id])).length;
  let st;
  try {
    st = await api("/api/data/install", { method: "POST", body: { modes, force: fresh === 0 && download.length > 0 } });
  } catch (e) {
    toast("Data install failed to start: " + e.message);
    return;
  }
  if (!st) return;
  if (st.state === "error") {
    // the pre-flight reachability check refused to start — no job is running,
    // so show the reason persistently instead of polling a running job
    $("dm-prog").classList.remove("hidden");
    $("dm-fill").style.width = "0%";
    $("dm-prog-msg").textContent = "Not started: " + (st.error || "unknown error");
    clog("data install not started: " + (st.error || "unknown error"), "err");
    return;
  }
  if (st.jobs === 0 || st.total === 0) {
    if (st.skipped && st.skipped.length) {
      clog(`data: nothing to download — ${st.skipped.length} source(s) already installed`, "info");
      $("dm-prog").classList.remove("hidden");
      $("dm-fill").style.width = "0%";
      $("dm-prog-msg").textContent = `Nothing to download — ${st.skipped.length} source(s) already installed. Start says "Reinstall" when you want to fetch them again.`;
      return;
    }
    dmFinish();
    return;
  }
  dmProgress();
}

function dmSkip() {
  localStorage.setItem("canopener.onboarded", "1");
  $("onboard").classList.add("hidden");
  clog("data setup deferred — nothing changed; return any time from the Sources tab", "ok");
}

function dmKeep() {
  localStorage.setItem("canopener.onboarded", "1");
  $("onboard").classList.add("hidden");
  clog("left the data setup as is — no changes", "ok");
}

function dmFinish() {
  localStorage.setItem("canopener.onboarded", "1");
  $("onboard").classList.add("hidden");
  clog("started — live only (no bulk download)", "ok");
}

let DM_BAR = null;

function dmProgress() {
  $("dm-prog").classList.remove("hidden");
  $("dm-fill").style.width = "0%";
  $("dm-dl-fill").style.width = "0%";
  $("dm-ins-fill").style.width = "0%";
  $("dm-prog-msg").textContent = "Running in the background — the app keeps working.";
  $("dm-start").disabled = true;
  if (DM_BAR) DM_BAR.kill();
  DM_BAR = pbar("Data install");
  if (DM_TIMER) clearInterval(DM_TIMER);
  DM_TIMER = setInterval(dmPollProgress, 1500);
  dmPollProgress();
}

let DM_CLOG = { key: "", t: 0 };

function dmFmtEta(s) {
  if (s == null) return "";
  s = Math.max(0, Math.round(s));
  if (s < 60) return s + "s left";
  const m = Math.floor(s / 60);
  return (s % 60) ? m + "m " + (s % 60) + "s left" : m + "m left";
}

async function dmPollProgress() {
  let st;
  try { st = await api("/api/data/status"); }
  catch { return; }
  if (DM_BAR) {
    const bit = st.total ? (st.index + 1) + "/" + st.total + " · " : "";
    DM_BAR.set(st.percent || 0, bit + (st.percent || 0) + "%");
  }
  $("dm-fill").style.width = (st.percent || 0) + "%";
  // the two live lines — the download stage and the install stage, each
  // with its rate and the time it still has; the bar above is the sum.
  // The download line never goes blank mid-run: while the downloader waits
  // on the installer it says so, with the pieces already in hand
  const fmtRate = (b) => b >= 1073741824 ? (b / 1073741824).toFixed(1) + " GB/s" : (b / 1048576).toFixed(1) + " MB/s";
  const fmtBytes = (b) => b >= 1073741824 ? (b / 1073741824).toFixed(1) + " GB"
    : b >= 1048576 ? Math.round(b / 1048576) + " MB"
    : Math.max(1, Math.round(b / 1024)) + " KB";
  const dlLine = st.state === "running"
    ? (st.dl_state === "waiting"
        ? `Downloaded ${st.dl_done_n} of ${st.dl_of} — waiting for install`
        : (st.dl_source && st.dl_index > 0)
          ? `Downloading ${st.dl_source} ${st.dl_index} of ${st.dl_of}`
            + ((st.bytes_done || st.bytes_total)
                ? " · " + fmtBytes(st.bytes_done || 0) + " of " + fmtBytes(st.bytes_total)
                : "")
            + (st.dl_rate ? " · " + fmtRate(st.dl_rate) : "")
            + (dmFmtEta(st.dl_eta) ? " · " + dmFmtEta(st.dl_eta) : "")
          : "")
    : "";
  // the install line lives inside the current piece: the rows done of the
  // piece (clearing = old rows removed, loading = piece rows in), a rate
  // over the recent seconds, and the time left in this piece; the index
  // rebuild is a full-table build with no row count, so it shows its
  // elapsed time instead
  const rebuildingLine = (st.ins_source ? `Installing ${st.ins_source} ${st.ins_index} of ${st.ins_of} · ` : "Rebuilding")
    + "the entity indexes" + (st.rebuilding_seconds != null ? " · " + st.rebuilding_seconds + "s" : "");
  const insLine = st.state === "running"
    ? (st.ins_stage === "rebuilding"
        ? rebuildingLine
        : (st.ins_source && st.ins_index > 0)
          ? (st.ins_stage === "clearing" ? `Clearing ${st.ins_source} ${st.ins_index} of ${st.ins_of}`
                                         : `Installing ${st.ins_source} ${st.ins_index} of ${st.ins_of}`)
            + (st.ins_stage === "clearing"
                ? (st.ins_rows_done ? " · " + Math.round(st.ins_rows_done).toLocaleString() + " rows removed" : "")
                : (st.ins_rows_total
                    ? " · " + Math.round(st.ins_rows_done).toLocaleString() + " of " + st.ins_rows_total.toLocaleString() + " rows"
                    : (st.ins_rows_done ? " · " + Math.round(st.ins_rows_done).toLocaleString() + " rows" : "")))
            + (st.ins_rate ? " · " + Math.round(st.ins_rate).toLocaleString() + " rows/s" : "")
            + (dmFmtEta(st.ins_eta) ? " · " + dmFmtEta(st.ins_eta) : "")
          : "")
    : "";
  if (st.state === "running") {
    $("dm-stage").classList.remove("hidden");
    $("dm-dl-line").textContent = dlLine;
    $("dm-ins-line").textContent = insLine;
    // each stage row has its own bar, next to its line: the download bar
    // fills as the pieces' bytes come in, the install bar as the records
    // are in; a row is hidden while its stage has nothing to say, and a
    // bar is hidden when its stage has no known total (mixed runs)
    const dlf = st.bytes_total_all ? Math.min(1, st.bytes_done_all / st.bytes_total_all) : 0;
    const insf = st.rows_total_all ? Math.min(1, st.rows_done_all / st.rows_total_all) : 0;
    $("dm-dl-fill").style.width = Math.round(dlf * 100) + "%";
    $("dm-ins-fill").style.width = Math.round(insf * 100) + "%";
    $("dm-dl-bar").style.display = st.bytes_total_all ? "" : "none";
    $("dm-ins-bar").style.display = st.rows_total_all ? "" : "none";
    $("dm-dl-row").style.display = dlLine ? "flex" : "none";
    $("dm-ins-row").style.display = insLine ? "flex" : "none";
    $("dm-stall-line").textContent = st.stalled
      ? `still working on ${st.stall_source || "the data"}, last update ${st.stall_seconds}s ago`
      : "";
    // the message line keeps only what the two lines do not say
    const note = [];
    if (st.failed && st.failed.length) {
      note.push(`${st.failed.length} failed: ${st.failed.map((f) => f.id).join(", ")}`);
    }
    if (st.skipped && st.skipped.length) {
      note.push(`${st.skipped.length} skipped (already installed)`);
    }
    $("dm-prog-msg").textContent = note.join(" · ");
    // the same lines in the Console — when the work moves on, and on a
    // 10 s heartbeat, so a long single piece does not go silent
    const lines = [dlLine, insLine].filter(Boolean);
    if (lines.length) {
      const key = st.dl_source + st.dl_index + "|" + st.ins_source + st.ins_index + "|" + (st.stalled ? "stalled" : "");
      const now = Date.now();
      if (key !== DM_CLOG.key || now - DM_CLOG.t >= 10000) {
        clog("data install: " + lines.join("  ·  ") + (st.stalled ? "  ·  " + $("dm-stall-line").textContent : ""));
        DM_CLOG = { key, t: now };
      }
    }
  } else {
    $("dm-stage").classList.add("hidden");
  }
  if (st.state === "done") {
    clearInterval(DM_TIMER); DM_TIMER = null;
    $("dm-start").disabled = false;
    const failed = (st.failed || []).map((f) => f.id).join(", ");
    const skipped = (st.skipped || []).length;
    clog(`data install: ${(st.done || []).length} source(s) installed, ${(st.records || 0).toLocaleString()} records${skipped ? ` · ${skipped} skipped (already installed)` : ""}${failed ? " · failed: " + failed : ""}`, failed ? "warn" : "ok");
    localStorage.setItem("canopener.onboarded", "1");
    $("dm-prog-msg").textContent = `Done — ${(st.records || 0).toLocaleString()} records installed${skipped ? ` · ${skipped} skipped` : ""}${failed ? " · failed: " + failed : ""}`;
    if (DM_BAR) { DM_BAR.done((st.records || 0).toLocaleString() + " records"); DM_BAR = null; }
    setTimeout(() => location.reload(), 1200);
  } else if (st.state === "error") {
    clearInterval(DM_TIMER); DM_TIMER = null;
    $("dm-start").disabled = false;
    $("dm-prog-msg").textContent = "That didn't work: " + (st.error || "unknown error");
    if (DM_BAR) { DM_BAR.done("failed"); DM_BAR = null; }
  }
}

/* ---------- update check ---------- */
let UPD = null;

function updFormatTime(iso) {
  if (!iso) return "";
  try { return new Date(iso).toLocaleString(); } catch (e) { return iso; }
}

function updRenderBanner() {
  const b = $("upd-banner");
  if (UPD && UPD.app_update && UPD.latest_app_tag && UPD.app_release_url) {
    $("upd-banner-text").textContent = `A newer app release is published (CanOpener ${UPD.latest_app_tag}).`;
    $("upd-banner-link").href = UPD.app_release_url;
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

function updRenderData() {
  const el = $("dm-upd-body");
  const last = $("dm-upd-last");
  if (!el) return;
  if (!UPD) { if (last) last.textContent = ""; el.innerHTML = ""; return; }
  if (last) last.textContent = UPD.checked_at ? "Last checked " + updFormatTime(UPD.checked_at) : "Never checked";
  const bits = [];
  if (UPD.checking) {
    bits.push('<span class="dim">Checking for updates — one request to GitHub…</span>');
  } else if (!UPD.online) {
    bits.push('<span class="dim">Could not reach GitHub — the app keeps using the data set bundled with it.</span>');
  } else {
    if (UPD.data_update && (UPD.updates || []).length) {
      const n = UPD.updates.length;
      const tag = UPD.updates[0].new_tag;
      bits.push(`<div class="dm-upd-row"><b>Update available (${esc(tag)})</b> — ${n} prebuilt piece${n > 1 ? "s have" : " has"} changed.</div>`);
      bits.push(`<div class="dm-upd-row"><button class="primary" id="dm-upd-apply">Update prebuilt (${n})</button> <span class="dim">downloads only the changed pieces; everything else stays as it is</span></div>`);
    } else if (!UPD.app_update) {
      bits.push('<span class="dim">You\'re up to date.</span>');
    }
  }
  el.innerHTML = bits.join("");
  const btn = $("dm-upd-apply");
  if (btn) btn.addEventListener("click", dmUpdatesApply);
}

async function updFetch() {
  try { UPD = await api("/api/updates"); } catch (e) { UPD = null; }
  updRenderBanner();
  if (!$("onboard").classList.contains("hidden")) {
    // reflect the server-side setting on the checkbox
    try {
      const s = await api("/api/updates/setting");
      const cb = $("dm-upd-startup");
      if (cb && document.activeElement !== cb) cb.checked = !!s.check_at_startup;
    } catch (e) {}
    updRenderData();
  }
  return UPD;
}

async function dmCheckUpdates() {
  const btn = $("dm-check-updates");
  if (btn) { btn.disabled = true; btn.textContent = "Checking…"; }
  try { await api("/api/updates/check", { method: "POST", body: {} }); }
  catch (e) { toast(e.message, "err"); }
  // the check runs in the background: one GitHub request, then a manifest
  // fetch when a newer data release exists — poll until it lands
  for (let i = 0; i < 40; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    await updFetch();
    if (UPD && !UPD.checking) break;
  }
  if (btn) { btn.disabled = false; btn.textContent = "Check for updates"; }
  await updFetch();
}

async function dmUpdatesApply() {
  const btn = $("dm-upd-apply");
  if (btn) btn.disabled = true;
  let st;
  try {
    st = await api("/api/updates/apply", { method: "POST", body: {} });
  } catch (e) {
    toast("Could not start the update: " + e.message, "err");
    if (btn) btn.disabled = false;
    return;
  }
  if (st.state === "error") {
    $("dm-prog").classList.remove("hidden");
    $("dm-fill").style.width = "0%";
    $("dm-prog-msg").textContent = "Not started: " + (st.error || "unknown error");
    if (btn) btn.disabled = false;
    return;
  }
  clog(`data update started — ${st.total} piece(s) from the newer release`, "info");
  dmProgress(); // the regular install progress UI; the job shares its state
}

/* ---------- boot ---------- */
(async function boot() {
  let h = null;
  try {
    h = await api("/api/health");
    document.querySelector(".tag").textContent = `Canadian federal records — ${h.records.toLocaleString()} local · ${h.sources} sources`;
    clog(`connected — ${h.records.toLocaleString()} local records across ${h.sources} sources`, "ok");
  } catch (e) { document.querySelector(".tag").textContent = "connection error: " + e.message; clog("connection error: " + e.message, "err"); }
  if (h) LOCAL_RECORDS = h.records;
  if (h && h.records === 0 && !localStorage.getItem("canopener.onboarded")) {
    showData().catch((e) => clog("data screen failed: " + e.message, "err"));
  }
  // A download may be in flight even when records exist yet — surface it.
  try {
    const st = await api("/api/data/status");
    if (st.state === "running") clog(`data install in progress: ${st.source || ""} ${st.percent || 0}% — running in the background`, "info");
  } catch {}
  // the search first: results on screen as soon as possible — the source
  // list and groups load right behind it (S8)
  doSearch(false, "the newest records").catch(() => {});
  await loadSources().catch(() => {});
  await loadGroups().catch(() => {});
  // the startup update check (one request to GitHub) may still be running:
  // poll briefly so the "New version available" banner lands when it does
  const seen = await updFetch();
  if (seen && seen.checking) {
    for (let i = 0; i < 15; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      const st = await updFetch();
      if (st && !st.checking) break;
    }
  }
})();
