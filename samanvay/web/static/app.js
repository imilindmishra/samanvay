// SAMANVAY web UI: shell (breadcrumb, project navigation), shared helpers, and every screen except the review
// screen (review.js). Plain JavaScript, no build step, no external requests. Rules: docs/ui_spec.md.
"use strict";
const LABEL = "Machine-generated: pending officer review";
const SEV = { Critical: "critical", Major: "major", Minor: "minor", Advisory: "advisory" };
const FAMILY = {
  BOQ: "Estimate", STRUCTURE: "Structures", CHAINAGE: "Chainage and stretches", "CROSS-PARAM": "Figures across documents",
  COMPLETENESS: "Completeness", COVERAGE: "Pages not read", DIMENSION: "Dimensions", EDITION: "Code edition", GEOMETRY: "Geometry",
};
const VERDICT = { ACCEPT: "Accepted", MODIFY: "Modified", REJECT: "Rejected", NOTE: "Note", REOPEN: "Decision undone" };
let me = null;
let NAMES = {}; // document type code -> officer-facing name, from the run's meta

// ---------- helpers ----------
const $ = (sel) => document.querySelector(sel);
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
  }
  for (const k of kids.flat()) e.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return e;
}
const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : "");
const docName = (role) => (role ? cap(NAMES[role] || role.replace(/_/g, " ").toLowerCase()) : "Document");
const famName = (f) => FAMILY[f] || cap((f || "").replace(/[-_]/g, " ").toLowerCase());
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
function when(ts) {
  const d = new Date(ts);
  return isNaN(d) ? ts || "" : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
function km(m) {
  if (m === null || m === undefined) return "";
  return "km " + Math.floor(m / 1000) + "+" + String(Math.round(m % 1000)).padStart(3, "0");
}
function toast(msg, actionLabel, onAction) {
  const t = $("#toast");
  const kids = [el("span", {}, msg)];
  if (actionLabel) {
    const b = el("button", { class: "btn-link", type: "button" }, actionLabel);
    b.addEventListener("click", () => { t.hidden = true; onAction(); });
    kids.push(b);
  }
  t.replaceChildren(...kids); t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { t.hidden = true; }, actionLabel ? 8000 : 4000);
}
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (me && opts.method && opts.method !== "GET") headers["X-CSRF-Token"] = me.csrf;
  const r = await fetch(path, { credentials: "same-origin", ...opts, headers });
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (r.status === 401 && me && path !== "/api/login" && path !== "/api/me") sessionEnded();
  if (!r.ok) throw Object.assign(new Error(body?.detail || r.statusText), { status: r.status });
  return body;
}
function sessionEnded() {
  me = null; refreshHeader();
  sessionStorage.setItem("samanvay.back", location.hash);
  location.hash = "#/login?ended=1";
}
function show(...nodes) { $("#main").replaceChildren(...nodes); }
function title(text) { document.title = (text ? text + " · " : "") + "SAMANVAY"; }
function stateBox(kind, text, ...extra) {
  return el("div", { class: kind === "error" ? "state state-error" : "state" },
    kind === "loading" ? el("span", { class: "spinner", "aria-hidden": "true" }) : "", " ", text, extra.length ? el("div", {}, extra) : "");
}
function sevBadge(s, status) {
  if (status === "NOT_VERIFIABLE") return el("span", { class: "sev sev-nv" }, "Not verifiable");
  return el("span", { class: "sev sev-" + (SEV[s] || "nv") }, s || "—");
}
function pageHead(heading, summary, ...actions) {
  return el("div", { class: "page-head" }, el("h1", {}, heading), summary ? el("p", { class: "summary" }, summary) : "", el("span", { class: "spacer" }), actions);
}
// One table helper for every screen. cols: ["Name", {t: "Pages", n: true}], rows: arrays of text or nodes.
function dataTable(cols, rows, cls) {
  const c = cols.map((x) => (typeof x === "string" ? { t: x } : x));
  return el("div", { class: "table-scroll" }, el("table", { class: "data" + (cls ? " " + cls : "") },
    el("thead", {}, el("tr", {}, c.map((x) => el("th", { scope: "col", class: x.n ? "n" : "" }, x.t)))),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((v, i) => (v instanceof HTMLTableCellElement ? v : el("td", { class: c[i] && c[i].n ? "n" : "" }, v ?? ""))))))));
}
function dialog(heading, fields, onOk, okLabel) {
  const err = el("p", { class: "state-error small", role: "alert", hidden: "" });
  const ok = el("button", { class: "btn btn-primary", type: "submit" }, okLabel || "Record");
  const cancel = el("button", { class: "btn", type: "button" }, onOk ? "Cancel" : "Close");
  const form = el("form", { method: "dialog" }, el("h2", {}, heading), ...fields, err, el("div", { class: "actions" }, onOk ? ok : "", cancel));
  const dlg = el("dialog", { class: "panel dialog", "aria-label": heading }, form);
  cancel.addEventListener("click", () => dlg.close());
  dlg.addEventListener("close", () => dlg.remove());
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const msg = onOk ? onOk() : null;
    if (msg) { err.textContent = msg; err.hidden = false; } else dlg.close();
  });
  document.body.append(dlg);
  dlg.showModal();
  return dlg;
}

// ---------- shell ----------
function refreshHeader() {
  $("#hdr-user").textContent = me ? `${me.user} (${me.role})` : "";
  $("#hdr-login").hidden = !!me; $("#hdr-logout").hidden = !me;
}
async function refreshMe() {
  try { me = await api("/api/me"); } catch { me = null; }
  refreshHeader();
}
function crumbs(...parts) { // [text, href?]
  const out = [];
  parts.filter(Boolean).forEach(([text, href], i) => {
    if (i) out.push(el("span", { class: "sep", "aria-hidden": "true" }, "›"));
    out.push(href ? el("a", { href }, text) : el("span", { "aria-current": "page" }, text));
  });
  $("#hdr-project").replaceChildren(...out);
}
// What a project screen needs to draw the navigation, from a run id or a project id.
async function projectCtx({ run, pid }) {
  const cx = { run, pid, name: "", demo: false, counts: null };
  if (run) {
    try {
      const m = await api(`/api/runs/${run}/meta`);
      cx.name = m.project || ""; cx.pid = m.project_id || pid; cx.counts = m.counts || null; cx.demo = m.visibility === "public-demo";
      if (m.names) NAMES = m.names;
    } catch { /* fall through to the project list */ }
  }
  if (!cx.pid || !cx.run || !cx.name) {
    try {
      const p = (await api("/api/projects")).find((x) => (cx.pid ? x.id === cx.pid : String(x.latest_run) === String(run)));
      if (p) { cx.pid = p.id; cx.name = cx.name || p.name; cx.run = cx.run || p.latest_run; cx.demo = p.visibility === "public-demo"; }
    } catch { /* the navigation then shows what it can */ }
  }
  return cx;
}
function subnav(cx, current, pageName) {
  crumbs(["Projects", "#/projects"], [cx.name || "Project", cx.run ? `#/findings/${cx.run}` : null], cx.run && current !== "upload" ? ["Run " + cx.run] : [pageName]);
  title(`${pageName} · ${cx.name || "Project"}`);
  const link = (key, text, href) => (href ? el("a", { class: "subnav-link", href, ...(key === current ? { "aria-current": "page" } : {}) }, text) : "");
  const actions = [];
  if (me && !cx.demo && me.role !== "viewer" && cx.pid) actions.push(el("a", { class: "btn", href: `#/upload/${cx.pid}`, ...(current === "upload" ? { "aria-current": "page" } : {}) }, "Upload"));
  if (cx.run) {
    const b = el("button", { class: "btn btn-primary", type: "button" }, "Export");
    b.addEventListener("click", () => openExports(cx.run));
    actions.push(b);
  }
  return el("nav", { class: "subnav", "aria-label": "Project" },
    link("findings", "Findings", cx.run && `#/findings/${cx.run}`), link("matrix", "Agreement", cx.run && `#/matrix/${cx.run}`),
    link("coverage", "Coverage", cx.run && `#/coverage/${cx.run}`), link("recheck", "Re-check", cx.pid && `#/recheck/${cx.pid}`),
    link("audit", "Audit log", me && cx.pid && `#/audit/${cx.pid}`), el("span", { class: "spacer" }), actions);
}
async function openExports(run) {
  const kinds = [["xlsx", "Observation register (Excel)"], ["docx", "Observation letter (Word)"], ["pdf", "Committee summary (PDF)"],
    ["csv", "Coverage (CSV)"], ["zip", "Evidence pack (ZIP)"], ["html", "Self-contained report (HTML)"]];
  const summary = el("p", { class: "small" }, "Counting decisions…");
  const radio = (value, text, checked) => el("label", { class: "check" }, el("input", { type: "radio", name: "ex-kind", value, ...(checked ? { checked: "" } : {}) }), text);
  const draft = radio("0", "Draft: every finding, with its current decision", true), final = radio("1", "Final: accepted and modified findings only");
  const links = el("ul", {});
  const fill = () => links.replaceChildren(...kinds.map(([f, t]) =>
    el("li", {}, el("a", { href: `/api/runs/${run}/export/${f}${final.querySelector("input").checked ? "?final=1" : ""}`, download: "" }, "Download " + t.charAt(0).toLowerCase() + t.slice(1)))));
  draft.addEventListener("change", fill); final.addEventListener("change", fill); fill();
  dialog("Export", [summary, draft, final, links, el("p", { class: "small muted" }, "Every export carries “" + LABEL + "” and the latest officer decisions.")]);
  try {
    const rows = (await api("/api/findings?run=" + run)).filter((f) => f.status === "FINDING");
    const n = (v) => rows.filter((f) => f.review_verdict === v).length;
    const acc = n("ACCEPT"), mod = n("MODIFY"), rej = n("REJECT");
    summary.textContent = `${plural(rows.length, "finding")}: ${acc} accepted, ${mod} modified, ${rej} rejected, ${rows.length - acc - mod - rej} pending. `
      + (acc + mod ? `The final export will hold ${acc + mod}.` : "Nothing is accepted yet, so the final export would be empty.");
  } catch { summary.textContent = "Could not count the decisions."; }
}

// ---------- sign in ----------
function viewLogin(query) {
  crumbs(["Sign in"]); title("Sign in");
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  const form = el("form", { class: "panel login", "aria-label": "Sign in" },
    el("h1", {}, "Sign in"),
    query.get("ended") ? el("p", { class: "small" }, "Your session ended. Sign in again to carry on where you were.") : "",
    el("div", { class: "field" }, el("label", { for: "u" }, "Username"), el("input", { id: "u", type: "text", autocomplete: "username", required: "" })),
    el("div", { class: "field" }, el("label", { for: "p" }, "Password"), el("input", { id: "p", type: "password", autocomplete: "current-password", required: "" })),
    err, el("button", { class: "btn btn-primary", type: "submit" }, "Sign in"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      me = await api("/api/login", { method: "POST", body: JSON.stringify({ username: $("#u").value, password: $("#p").value }) });
      await refreshMe();
      const back = sessionStorage.getItem("samanvay.back"); sessionStorage.removeItem("samanvay.back");
      location.hash = back && !back.startsWith("#/login") ? back : "#/projects";
    } catch (e) {
      err.hidden = false;
      err.textContent = e.status === 429 ? "Too many attempts. Wait a minute, then try again." : "Wrong username or password.";
    }
  });
  show(form); $("#u").focus();
}

// ---------- projects ----------
async function viewProjects() {
  crumbs(["Projects"]); title("Projects");
  show(stateBox("loading", "Loading projects…"));
  let rows;
  try { rows = await api("/api/projects"); } catch (e) { return show(stateBox("error", `Could not load the projects (error ${e.status}). Reload the page.`)); }
  const canCreate = me && (me.role === "admin" || me.role === "officer");
  const create = canCreate ? newProjectForm() : "";
  if (!rows.length) return show(el("div", { class: "page" }, pageHead("Projects"), create,
    stateBox("empty", me ? "No projects yet. Name one above, then upload the DPR package." : "No public demo projects. Sign in to see your projects.")));
  const link = (href, text) => el("a", { href }, text);
  const body = rows.map((p) => {
    const demo = p.visibility === "public-demo", job = p.active_job;
    const status = job ? link(`#/upload/${p.id}`, `Checking: ${job.docs_done ?? 0} of ${job.docs_total ?? "?"} documents`)
      : p.latest_run ? "Checked · run " + p.latest_run : "No package uploaded yet";
    return [p.latest_run ? link(`#/findings/${p.latest_run}`, p.name) : p.name, demo ? "Public demo, read-only" : "Private", status,
      el("td", { class: "row-links" },
        p.latest_run ? link(`#/findings/${p.latest_run}`, "Findings") : "",
        p.latest_run ? link(`#/matrix/${p.latest_run}`, "Agreement") : "",
        me && !demo && me.role !== "viewer" ? link(`#/upload/${p.id}`, p.latest_run ? "Upload a resubmission" : "Upload") : "")];
  });
  show(el("div", { class: "page" }, pageHead("Projects", plural(rows.length, "project")), create, dataTable(["Project", "Access", "Status", "Open"], body)));
}
function newProjectForm() {
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  const f = el("form", { class: "toolbar", "aria-label": "New project" },
    el("div", { class: "field grow" }, el("label", { for: "np" }, "New project name"), el("input", { id: "np", type: "text", maxlength: "80", placeholder: "For example: NH-xx Package 2, km 12 to 48", required: "" })),
    el("button", { class: "btn btn-primary", type: "submit" }, "Create project"), err);
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const r = await api("/api/projects", { method: "POST", body: JSON.stringify({ name: $("#np").value }) }); location.hash = `#/upload/${r.id}`; }
    catch (e) { err.hidden = false; err.textContent = `The project was not created: ${e.message || "error " + e.status}.`; }
  });
  return f;
}

// ---------- landing ----------
function viewLanding() {
  crumbs(); title("");
  const open = el("button", { class: "btn btn-primary", type: "button" }, "Open the demo project");
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  open.addEventListener("click", async () => {
    try {
      const demo = (await api("/api/projects")).filter((p) => p.visibility === "public-demo" && p.latest_run);
      if (!demo.length) throw new Error("no demo project");
      const pick = demo.find((p) => /NH-52/i.test(p.name)) || demo[0];
      location.hash = `#/findings/${pick.latest_run}`;
    } catch { err.hidden = false; err.textContent = "The demo project is still being prepared. Try again in a minute."; }
  });
  show(el("div", { class: "page landing" },
    el("h1", { class: "headline" }, "Does the DPR agree with itself?"),
    el("p", { class: "lead" }, "SAMANVAY reads a highway DPR package (schedules, cross-sections, plan and profile, estimate, reports, KMZ) and lists every place where the documents disagree with each other or with the IRC and MoRTH clauses, with the page or cell on both sides. Every finding waits for an officer's decision."),
    el("h2", {}, "See it in a minute"),
    el("ol", { class: "steps" },
      el("li", {}, "Open the demo project. It is already checked and anyone can read it."),
      el("li", {}, "Pick a finding. Both documents are shown side by side, with the clause it relies on."),
      el("li", {}, "Sign in to accept, modify or reject findings, then export the observation register and letter.")),
    el("p", {}, open, " ", me ? el("a", { href: "#/projects" }, "All projects") : el("a", { href: "#/login" }, "Sign in")), err,
    el("p", { class: "muted small" }, "SAMANVAY makes no cloud calls and uses no cloud AI.")));
}

// ---------- upload ----------
async function viewUpload(pid) {
  const cx = await projectCtx({ pid });
  const nav = subnav(cx, "upload", "Upload");
  const input = el("input", { id: "files", class: "sr-only", type: "file", multiple: "", accept: ".pdf,.xlsx,.xls,.pptx,.kmz,.kml,.zip" });
  const drop = el("label", { class: "dropzone", for: "files" }, el("strong", {}, "Drop the DPR package here"), el("span", { class: "muted" }, "or choose files: PDF, XLSX, PPTX, KMZ or KML, or one ZIP of the whole package (up to 1.5 GB)"));
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: "" }, "Upload and check");
  const cancel = el("button", { class: "btn", type: "button", hidden: "" }, "Cancel upload");
  const status = el("div", { "aria-live": "polite" }, stateBox("empty", "No files chosen yet."));
  let files = [], xhr = null;
  const mb = (b) => (b / 1048576).toFixed(b < 10485760 ? 1 : 0) + " MB";
  const pick = (list) => {
    files = [...list]; go.disabled = !files.length;
    status.replaceChildren(stateBox("empty", files.length ? `${plural(files.length, "file")} chosen (${mb(files.reduce((s, f) => s + f.size, 0))}): ${files.map((f) => f.name).join(", ")}` : "No files chosen yet."));
  };
  const failed = (text) => { go.disabled = !files.length; cancel.hidden = true; status.replaceChildren(stateBox("error", text)); };
  input.addEventListener("change", () => pick(input.files));
  drop.addEventListener("dragover", (ev) => { ev.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (ev) => { ev.preventDefault(); drop.classList.remove("over"); pick(ev.dataTransfer.files); });
  cancel.addEventListener("click", () => xhr && xhr.abort());
  go.addEventListener("click", () => {
    go.disabled = true; cancel.hidden = false;
    const bar = el("progress", { max: "1", value: "0", "aria-label": "Upload progress" }), text = el("p", {}, "Uploading…");
    status.replaceChildren(text, bar);
    const fd = new FormData(); files.forEach((f) => fd.append("files", f, f.name));
    xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/projects/${pid}/upload`);
    xhr.setRequestHeader("X-CSRF-Token", me ? me.csrf : "");
    xhr.upload.addEventListener("progress", (ev) => {
      if (!ev.lengthComputable) return;
      bar.value = ev.loaded / ev.total;
      text.textContent = ev.loaded < ev.total ? `Uploading: ${Math.round((100 * ev.loaded) / ev.total)}% (${mb(ev.loaded)} of ${mb(ev.total)})` : "Upload complete. Starting the check…";
    });
    xhr.addEventListener("load", () => {
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status === 401) return sessionEnded();
      if (xhr.status < 200 || xhr.status >= 300) return failed(`The upload was refused: ${body.detail || "error " + xhr.status}. Fix the files and upload again.`);
      cancel.hidden = true; watchJob(body.job_id, status);
    });
    xhr.addEventListener("error", () => failed("The upload stopped: the connection dropped. Check the network, then upload again."));
    xhr.addEventListener("abort", () => failed("Upload cancelled. Nothing was checked."));
    xhr.send(fd);
  });
  show(nav, el("div", { class: "page" }, pageHead("Upload a DPR package", cx.name), drop, input, el("p", {}, go, " ", cancel), status));
  try { // a check that is already running: show it instead of an empty form
    const job = (await api(`/api/projects/${pid}/jobs`)).find((j) => j.status === "queued" || j.status === "running");
    if (job && status.isConnected) watchJob(job.id, status);
  } catch { /* the form still works */ }
}
async function watchJob(id, box) {
  if (!box.isConnected) return; // the user left the screen; the check carries on and Projects links back to it
  let j;
  try { j = await api("/api/jobs/" + id); } catch (e) { return box.replaceChildren(stateBox("error", `Could not read the check's progress (error ${e.status}). Reload the page.`)); }
  const rows = j.documents.map((d) => [el("span", {}, d.rel_path + (d.role ? " (" + docName(d.role) + ")" : "")), el("span", { class: "muted" }, d.note ? "Not read: " + d.note : (d.done ? "Read" : "Waiting")),
    el("progress", { max: "1", value: String(d.done ? 1 : 0), "aria-label": d.rel_path })]).flat();
  const state = { queued: "Waiting to start", running: "Checking", done: "Check complete", failed: "Check failed" }[j.status] || j.status;
  const head = el("p", {}, `${state}: ${j.docs_done} of ${j.docs_total} documents read`,
    j.ttff_s ? `. First findings after ${j.ttff_s} s` : "", j.total_s ? `. Finished in ${j.total_s} s` : "", ".");
  const open = j.run_id && (j.ttff_s || j.status === "done") ? el("a", { class: "btn btn-primary", href: `#/findings/${j.run_id}` }, j.status === "done" ? "Open findings" : "Open the first findings") : "";
  box.replaceChildren(head, el("progress", { max: "1", value: String(j.progress || 0), "aria-label": "Overall progress" }), el("div", { class: "progress" }, rows), el("p", {}, open),
    j.status === "failed" ? stateBox("error", "The check failed: " + (j.error || "see the server log") + ". Upload the package again.") : "");
  if (j.status === "queued" || j.status === "running") setTimeout(() => watchJob(id, box), 1500);
}

// ---------- audit log ----------
async function viewAudit(pid) {
  const cx = await projectCtx({ pid });
  const nav = subnav(cx, "audit", "Audit log");
  show(nav, stateBox("loading", "Loading the audit log…"));
  let a;
  try { a = await api(`/api/projects/${pid}/audit`); } catch (e) { return show(nav, stateBox("error", `Could not load the audit log (error ${e.status}). Reload the page.`)); }
  const chain = el("p", { class: a.chain_ok ? "chain ok" : "chain bad" }, a.chain_ok ? `Record verified: none of the ${plural(a.chain_rows, "decision")} was changed or removed.` : "Record check FAILED: a decision was changed or removed.");
  const table = a.rows.length ? dataTable(["Time", "Officer", "Finding", "Decision", "Reason", "Record hash"],
    a.rows.map((r) => [when(r.ts), r.officer, r.obs, (VERDICT[r.verdict] || r.verdict) + (r.new_severity ? ", severity now " + r.new_severity : ""), r.reason || "", el("span", { class: "mono" }, (r.hash || "").slice(0, 12))]))
    : stateBox("empty", "No decisions yet. Accept, modify or reject findings on the Findings screen; each decision is recorded here.");
  show(nav, el("div", { class: "page" }, pageHead("Audit log", cx.name),
    a.sandbox ? el("p", { class: "muted" }, "These are your practice decisions. They are kept apart from the officers' audit log.") : chain, table));
}

// ---------- re-check ----------
async function viewRecheck(pid) {
  const cx = await projectCtx({ pid });
  const nav = subnav(cx, "recheck", "Re-check");
  show(nav, stateBox("loading", "Loading runs…"));
  let runs;
  try { runs = await api("/api/runs?project=" + encodeURIComponent(pid)); } catch (e) { return show(nav, stateBox("error", `Could not load the runs (error ${e.status}). Reload the page.`)); }
  const head = pageHead("Re-check a resubmission", cx.name);
  if (runs.length < 2) return show(nav, el("div", { class: "page" }, head,
    stateBox("empty", "Only one package has been checked so far. Upload the consultant's revised package to this project; this screen then shows which observations were resolved, are still open, or are new.",
      me && !cx.demo && me.role !== "viewer" ? el("a", { class: "btn", href: `#/upload/${pid}` }, "Upload a resubmission") : "")));
  const opt = (r) => el("option", { value: String(r.id) }, `Run ${r.id}, ${when(r.started)}`);
  const nw = el("select", { id: "new" }, runs.map(opt)), old = el("select", { id: "old" }, runs.map(opt));
  old.value = String(runs[1].id);
  const out = el("div", { "aria-live": "polite" });
  const go = async () => {
    out.replaceChildren(stateBox("loading", "Comparing…"));
    try {
      const d = await api(`/api/runs/${nw.value}/diff/${old.value}`);
      const names = { still_open: "Still open", resolved: "Resolved", not_rechecked: "Not re-checked", new: "New" };
      const sec = (k) => el("section", {}, el("h2", {}, `${names[k]} (${d.counts[k] ?? d[k].length})`),
        d[k].length ? dataTable(["Severity", "Observation", "Note"], d[k].map((x) => { const f = x.new || x.old; return [sevBadge(f.severity), f.message, x.missing_roles && x.missing_roles.length ? "Missing in the resubmission: " + x.missing_roles.map(docName).join(", ") : ""]; }))
          : stateBox("empty", "None."));
      out.replaceChildren(...["still_open", "resolved", "not_rechecked", "new"].map(sec));
    } catch (e) { out.replaceChildren(stateBox("error", `Could not compare the runs: ${e.message || "error " + e.status}.`)); }
  };
  const btn = el("button", { class: "btn btn-primary", type: "button" }, "Compare"); btn.addEventListener("click", go);
  show(nav, el("div", { class: "page" }, head,
    el("div", { class: "toolbar" }, el("div", { class: "field" }, el("label", { for: "old" }, "Previous run"), old), el("div", { class: "field" }, el("label", { for: "new" }, "New run"), nw), btn), out));
  go();
}

// ---------- coverage ----------
async function viewCoverage(run) {
  const cx = await projectCtx({ run });
  const nav = subnav(cx, "coverage", "Coverage");
  show(nav, stateBox("loading", "Loading coverage…"));
  let cov;
  try { cov = await api("/api/coverage?run=" + run); } catch (e) { return show(nav, stateBox("error", `Could not load coverage (error ${e.status}). Reload the page.`)); }
  const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "—");
  const pdf = cov.documents.filter((d) => d.kind === "pdf");
  const pages = pdf.reduce((s, d) => s + (d.pages || 0), 0), read = pdf.reduce((s, d) => s + (d.pages_read || 0), 0), text = pdf.reduce((s, d) => s + (d.text_pages || 0), 0);
  const summary = cov.documents.length ? `${plural(cov.documents.length, "document")}. PDF pages: ${read} of ${pages} read, ${read - text} without a text layer.` : "";
  const docs = cov.documents.length ? dataTable(["Document", "File", { t: "Pages", n: true }, { t: "Pages read", n: true }, { t: "With text layer", n: true }, { t: "Tables and values read", n: true }],
    cov.documents.map((d) => [d.name ? cap(d.name) : docName(d.role), d.rel_path, d.pages ?? "", d.kind === "pdf" ? d.pages_read : "—", d.kind === "pdf" ? pct(d.text_pages || 0, d.pages_read) : "—", d.extracts]))
    : stateBox("empty", "No documents in this run.");
  const rules = cov.rules.length ? dataTable(["Check", { t: "Examined", n: true }, { t: "Findings", n: true }, { t: "Passes", n: true }, { t: "Not verifiable", n: true }],
    cov.rules.map((r) => [el("span", {}, r.title || r.rule_id, " ", el("span", { class: "muted small" }, r.rule_id)), r.examined, r.findings, r.passes, r.not_verifiable]))
    : stateBox("empty", "No checks were recorded for this run.");
  show(nav, el("div", { class: "page" }, pageHead("Coverage", summary), el("h2", {}, "What was read"), docs, el("h2", {}, "What was checked"), rules));
}

// ---------- agreement matrix ----------
async function viewMatrix(run) {
  const cx = await projectCtx({ run });
  const nav = subnav(cx, "matrix", "Agreement");
  show(nav, stateBox("loading", "Loading the agreement matrix…"));
  let m;
  try { m = await api(`/api/runs/${run}/matrix`); } catch (e) { return show(nav, stateBox("error", `Could not load the matrix (error ${e.status}). Reload the page.`)); }
  if (m.names) NAMES = m.names;
  const params = Object.values(m.params), order = Object.keys(m.names);
  const rank = (r) => (order.includes(r) ? order.indexOf(r) : order.length);
  const roles = [...new Set(params.flatMap((p) => Object.keys(p.documents)))].sort((a, b) => rank(a) - rank(b));
  const WORD = { ref: "Reference", agrees: "Agrees", differs: "Differs", nv: "Not verifiable" };
  let differs = 0;
  const cell = (p, role) => {
    const vals = p.documents[role];
    if (!vals) return el("td", { class: "mx-none" }, "—");
    const o = p.outcome[role];
    const st = o ? (o.status === "FINDING" ? "differs" : o.status === "PASS" ? "agrees" : "nv") : "ref";
    if (st === "differs") differs++;
    const txt = [...new Set(vals.map((v) => v.value + (v.unit ? " " + v.unit : "")))].join(", ");
    const where = [...new Set(vals.map((v) => v.where))].slice(0, 6).join(", ");
    const kids = [el("span", { class: "mx-state" }, WORD[st]), el("span", { class: "mx-val" }, txt), el("span", { class: "mx-where" }, where)];
    if (st === "differs") kids.push(el("a", { href: `#/findings/${run}?f=${o.finding_id}`, title: o.message }, "Open the finding"));
    return el("td", { class: "mx-" + st }, kids);
  };
  const body = params.map((p) => el("tr", {}, el("th", { scope: "row" }, cap(p.label)), roles.map((r) => cell(p, r))));
  const table = params.length ? el("div", { class: "table-scroll" }, el("table", { class: "data matrix" },
    el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Parameter"), roles.map((r) => el("th", { scope: "col" }, docName(r))))), el("tbody", {}, body)))
    : stateBox("empty", "No parameter is stated in two documents, so there is nothing to compare.");
  show(nav, el("div", { class: "page" }, pageHead("Agreement matrix", params.length ? `${plural(params.length, "parameter")} compared across ${plural(roles.length, "document")}; ${plural(differs, "cell")} differ.` : ""),
    el("p", { class: "legend small" }, el("span", { class: "mx-ref" }, "Reference"), el("span", { class: "mx-agrees" }, "Agrees"),
      el("span", { class: "mx-differs" }, "Differs"), el("span", { class: "mx-nv" }, "Not verifiable"), LABEL), table));
}

// ---------- routes ----------
async function route() {
  const [path, qs] = location.hash.split("?");
  const [, view, arg] = path.split("/");
  const query = new URLSearchParams(qs || "");
  $("#toast").hidden = true;
  if (view === "logout") {
    try { await api("/api/logout", { method: "POST" }); } catch { /* already signed out */ }
    me = null; refreshHeader(); toast("Signed out"); location.hash = "#/projects"; return;
  }
  if (route.path !== path) { route.path = path; $("#main").focus({ preventScroll: true }); }
  if (view === "login") return viewLogin(query);
  if (view === "findings" && /^\d+$/.test(arg)) return window.viewReview(arg, query); // review.js
  if (view === "coverage" && /^\d+$/.test(arg)) return viewCoverage(arg);
  if (view === "matrix" && /^\d+$/.test(arg)) return viewMatrix(arg);
  if (view === "upload" && arg) return viewUpload(arg);
  if (view === "audit" && arg) return viewAudit(arg);
  if (view === "recheck" && arg) return viewRecheck(arg);
  if (view === "projects" || me) return viewProjects();
  return viewLanding();
}

window.addEventListener("hashchange", route);
refreshMe().then(route);
