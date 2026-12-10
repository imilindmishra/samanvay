// SAMANVAY web UI (T-28, T-53): landing, login, projects, upload, coverage, audit, re-check; the review screen is review.js (T-29). Vanilla JS, no external requests.
"use strict";
const LABEL = "Machine-generated: pending officer review";
const SEV = { Critical: "critical", Major: "major", Minor: "minor", Advisory: "advisory" };
let me = null;

const $ = (sel) => document.querySelector(sel);
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v);
  }
  for (const k of kids.flat()) e.append(k instanceof Node ? k : document.createTextNode(k ?? ""));
  return e;
}
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { t.hidden = true; }, 4000);
}
async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json" };
  if (me && opts.method && opts.method !== "GET") headers["X-CSRF-Token"] = me.csrf;
  const r = await fetch(path, { credentials: "same-origin", ...opts, headers });
  const body = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) throw Object.assign(new Error(body?.detail || r.statusText), { status: r.status });
  return body;
}
function show(...nodes) { const m = $("#main"); m.replaceChildren(...nodes); }
function stateBox(kind, text) {
  return el("div", { class: kind === "error" ? "state state-error" : "state" },
    kind === "loading" ? el("span", { class: "spinner", "aria-hidden": "true" }) : "", " ", text);
}
function sevBadge(s, status) {
  if (status === "NOT_VERIFIABLE") return el("span", { class: "sev sev-nv" }, "Not verifiable");
  return el("span", { class: "sev sev-" + (SEV[s] || "nv") }, s || "—");
}
async function runHeader(run) {
  $("#hdr-project").textContent = "Run " + run;
  try { const m = await api(`/api/runs/${run}/meta`); if (m.project) $("#hdr-project").textContent = `${m.project} · run ${run}`; } catch { /* keep the run number */ }
}
function km(m) {
  if (m === null || m === undefined) return "";
  return "km " + Math.floor(m / 1000) + "+" + String(m % 1000).padStart(3, "0");
}

async function refreshMe() {
  try { me = await api("/api/me"); } catch { me = null; }
  $("#hdr-user").textContent = me ? `${me.user} (${me.role})` : "";
  $("#hdr-login").hidden = !!me; $("#hdr-logout").hidden = !me;
}

function viewLogin() {
  $("#hdr-project").textContent = "";
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  const form = el("form", { class: "panel login", "aria-label": "Sign in" },
    el("h1", {}, "Sign in"),
    el("div", { class: "field" }, el("label", { for: "u" }, "Username"), el("input", { id: "u", type: "text", autocomplete: "username", required: "" })),
    el("div", { class: "field" }, el("label", { for: "p" }, "Password"), el("input", { id: "p", type: "password", autocomplete: "current-password", required: "" })),
    err, el("button", { class: "btn btn-primary", type: "submit" }, "Sign in"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      me = await api("/api/login", { method: "POST", body: JSON.stringify({ username: $("#u").value, password: $("#p").value }) });
      await refreshMe(); location.hash = "#/projects";
    } catch (e) {
      err.hidden = false;
      err.textContent = e.status === 429 ? "Too many attempts, wait a minute" : "Wrong username or password";
    }
  });
  show(form); $("#u").focus();
}

async function viewProjects() {
  $("#hdr-project").textContent = "";
  show(stateBox("loading", "Loading projects…"));
  let rows;
  try { rows = await api("/api/projects"); } catch (e) { return show(stateBox("error", "Could not load projects (" + e.status + ")")); }
  const canCreate = me && (me.role === "admin" || me.role === "officer");
  const create = canCreate ? newProjectForm() : "";
  if (!rows.length) return show(el("div", { class: "page" }, el("h1", {}, "Projects"), create,
    stateBox("empty", me ? "No projects yet. Create one above, then upload the DPR package." : "No public demo projects. Sign in to see your projects.")));
  const link = (href, text) => el("a", { href }, text);
  const body = rows.map((p) => {
    const demo = p.visibility === "public-demo";
    return el("tr", {},
      el("td", {}, p.latest_run ? link(`#/findings/${p.latest_run}`, p.name) : p.name),
      el("td", {}, demo ? "Public demo (read-only)" : "Private"),
      el("td", {}, p.latest_run ? "Run " + p.latest_run : "No run yet"),
      el("td", { class: "row-links" },
        p.latest_run ? link(`#/coverage/${p.latest_run}`, "Coverage") : "",
        p.latest_run ? link(`#/recheck/${p.id}`, "Re-check") : "",
        me ? link(`#/audit/${p.id}`, "Audit log") : "",
        me && !demo && me.role !== "viewer" ? link(`#/upload/${p.id}`, "Upload") : ""));
  });
  show(el("div", { class: "page" }, el("h1", {}, "Projects"), create,
    el("table", { class: "data" }, el("thead", {}, el("tr", {}, el("th", {}, "Project"), el("th", {}, "Visibility"), el("th", {}, "Latest run"), el("th", {}, "Open"))), el("tbody", {}, body))));
}

function newProjectForm() {
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  const f = el("form", { class: "toolbar", "aria-label": "New project" },
    el("div", { class: "field grow" }, el("label", { for: "np" }, "New project"), el("input", { id: "np", type: "text", maxlength: "80", placeholder: "e.g. NH-xx Package 2, km 12–48", required: "" })),
    el("button", { class: "btn btn-primary", type: "submit" }, "Create and upload"), err);
  f.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const r = await api("/api/projects", { method: "POST", body: JSON.stringify({ name: $("#np").value }) }); location.hash = `#/upload/${r.id}`; }
    catch (e) { err.hidden = false; err.textContent = "Could not create the project (" + (e.message || e.status) + ")"; }
  });
  return f;
}

function viewLanding() {
  $("#hdr-project").textContent = "";
  const open = el("button", { class: "btn btn-primary", type: "button" }, "Open the demo project");
  const err = el("p", { class: "state-error", role: "alert", hidden: "" });
  open.addEventListener("click", async () => {
    try {
      const demo = (await api("/api/projects")).filter((p) => p.visibility === "public-demo" && p.latest_run);
      if (!demo.length) throw new Error("no demo project");
      const pick = demo.find((p) => /NH-52/i.test(p.name)) || demo[0];
      location.hash = `#/findings/${pick.latest_run}`;
    } catch { err.hidden = false; err.textContent = "The demo project is not ready yet. Try again in a minute."; }
  });
  show(el("div", { class: "page landing" },
    el("h1", { class: "headline" }, "Does the DPR agree with itself?"),
    el("p", { class: "lead" }, "SAMANVAY reads a highway DPR package — schedules, cross-sections, plan & profile, estimate, reports, KMZ — and lists every place where the documents disagree with each other or with the IRC/MoRTH clauses, with the page or cell on both sides. Every finding waits for an officer's decision."),
    el("h2", {}, "Try it in 60 seconds"),
    el("ol", { class: "steps" },
      el("li", {}, "Open the demo project: public tender packages and a synthetic package, already processed."),
      el("li", {}, "Pick the first finding: both documents are shown side by side, with the clause it relies on."),
      el("li", {}, "Accept or reject it (sign in as a judge to record decisions), then open Exports for the observation register and letter.")),
    el("p", {}, open, " ", me ? el("a", { href: "#/projects" }, "All projects") : el("a", { href: "#/login" }, "Sign in")), err,
    el("p", { class: "muted small" }, "Read-only demo. SAMANVAY makes no cloud calls and uses no cloud AI.")));
}

function viewUpload(pid) {
  $("#hdr-project").textContent = "Upload";
  const input = el("input", { id: "files", class: "sr-only", type: "file", multiple: "", accept: ".pdf,.xlsx,.xls,.pptx,.kmz,.kml,.zip" });
  const drop = el("label", { class: "dropzone", for: "files" }, el("strong", {}, "Drop the DPR package here"), el("span", { class: "muted" }, "or choose files: PDF, XLSX, PPTX, KMZ/KML, or one ZIP of the package (up to 1.5 GB)"));
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: "" }, "Upload and check");
  const status = el("div", { "aria-live": "polite" }, stateBox("empty", "No files chosen yet."));
  let files = [];
  const pick = (list) => { files = [...list]; go.disabled = !files.length; status.replaceChildren(stateBox("empty", files.length + " file(s) chosen: " + files.map((f) => f.name).join(", "))); };
  input.addEventListener("change", () => pick(input.files));
  drop.addEventListener("dragover", (ev) => { ev.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (ev) => { ev.preventDefault(); drop.classList.remove("over"); pick(ev.dataTransfer.files); });
  go.addEventListener("click", async () => {
    go.disabled = true; status.replaceChildren(stateBox("loading", "Uploading…"));
    const fd = new FormData(); files.forEach((f) => fd.append("files", f, f.name));
    const r = await fetch(`/api/projects/${pid}/upload`, { method: "POST", body: fd, credentials: "same-origin", headers: { "X-CSRF-Token": me ? me.csrf : "" } });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) { go.disabled = false; return status.replaceChildren(stateBox("error", "Upload refused: " + (body.detail || r.status))); }
    watchJob(body.job_id, status);
  });
  show(el("div", { class: "page" }, el("h1", {}, "Upload a DPR package"), el("p", {}, el("a", { href: "#/projects" }, "Back to projects")), drop, input, el("p", {}, go), status));
}

async function watchJob(id, box) {
  let j;
  try { j = await api("/api/jobs/" + id); } catch (e) { return box.replaceChildren(stateBox("error", "Could not read the job (" + e.status + ")")); }
  const rows = j.documents.map((d) => [el("span", {}, d.rel_path + (d.role ? " — " + d.role : "")), el("span", { class: "muted" }, d.note ? "not read: " + d.note : (d.done ? "read" : "waiting")),
    el("progress", { max: "1", value: String(d.done ? 1 : 0), "aria-label": d.rel_path })]).flat();
  const head = el("p", {}, `Job ${j.id}: ${j.status} — ${j.stage || ""} (${j.docs_done}/${j.docs_total} documents)`,
    j.ttff_s ? ` · first findings after ${j.ttff_s} s` : "", j.total_s ? ` · done in ${j.total_s} s` : "");
  const open = j.run_id && (j.ttff_s || j.status === "done") ? el("a", { class: "btn btn-primary", href: `#/findings/${j.run_id}` }, "Open findings") : "";
  box.replaceChildren(head, el("progress", { max: "1", value: String(j.progress || 0), "aria-label": "Overall progress" }), el("div", { class: "progress" }, rows), el("p", {}, open),
    j.status === "failed" ? stateBox("error", "The check failed: " + (j.error || "see the server log")) : "");
  if (j.status === "queued" || j.status === "running") setTimeout(() => watchJob(id, box), 1500);
}

async function viewAudit(pid) {
  $("#hdr-project").textContent = "Audit log";
  show(stateBox("loading", "Loading the audit log…"));
  let a;
  try { a = await api(`/api/projects/${pid}/audit`); } catch (e) { return show(stateBox("error", "Could not load the audit log (" + e.status + ")")); }
  const chain = el("p", { class: a.chain_ok ? "chain ok" : "chain bad" }, a.chain_ok ? `Chain verified: ok (${a.chain_rows} decisions)` : "Chain verification FAILED: a decision was changed or removed");
  const table = a.rows.length ? el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ["Time", "Officer", "Finding", "Decision", "Reason", "Hash"].map((h) => el("th", {}, h)))),
    el("tbody", {}, a.rows.map((r) => el("tr", {}, el("td", {}, r.ts), el("td", {}, r.officer), el("td", {}, r.obs), el("td", {}, r.verdict + (r.new_severity ? " → " + r.new_severity : "")),
      el("td", {}, r.reason || ""), el("td", { class: "mono" }, (r.hash || "").slice(0, 12))))))
    : stateBox("empty", "No decisions yet. Accept, reject or modify findings on the review screen; each decision appears here.");
  show(el("div", { class: "page" }, el("h1", {}, "Audit log"), el("p", {}, el("a", { href: "#/projects" }, "Back to projects")),
    a.sandbox ? el("p", { class: "muted" }, "Your sandbox decisions (viewers' practice decisions are not part of the officer audit log).") : chain, table));
}

async function viewRecheck(pid) {
  $("#hdr-project").textContent = "Re-check";
  show(stateBox("loading", "Loading runs…"));
  let runs;
  try { runs = await api("/api/runs?project=" + encodeURIComponent(pid)); } catch (e) { return show(stateBox("error", "Could not load runs (" + e.status + ")")); }
  const back = el("p", {}, el("a", { href: "#/projects" }, "Back to projects"));
  if (runs.length < 2) return show(el("div", { class: "page" }, el("h1", {}, "Re-check a resubmission"), back,
    stateBox("empty", "Only one run so far. Upload the consultant's revised package to this project; the re-check then shows which observations were resolved, are still open or are new.")));
  const opt = (r) => el("option", { value: String(r.id) }, `Run ${r.id} — ${r.started || ""}`);
  const nw = el("select", { id: "new" }, runs.map(opt)), old = el("select", { id: "old" }, runs.map(opt));
  old.value = String(runs[1].id);
  const out = el("div", { "aria-live": "polite" });
  const go = async () => {
    out.replaceChildren(stateBox("loading", "Comparing…"));
    try {
      const d = await api(`/api/runs/${nw.value}/diff/${old.value}`);
      const names = { still_open: "Still open", resolved: "Resolved", not_rechecked: "Not re-checked", new: "New" };
      const sec = (k) => el("section", {}, el("h2", {}, `${names[k]} (${d.counts[k] ?? d[k].length})`),
        d[k].length ? el("table", { class: "data" }, el("tbody", {}, d[k].map((x) => { const f = x.new || x.old; return el("tr", {}, el("td", {}, sevBadge(f.severity)), el("td", {}, f.message),
          el("td", {}, x.missing_roles && x.missing_roles.length ? "missing: " + x.missing_roles.join(", ") : "")); })))
          : stateBox("empty", "None."));
      out.replaceChildren(...["still_open", "resolved", "not_rechecked", "new"].map(sec));
    } catch (e) { out.replaceChildren(stateBox("error", "Could not compare the runs (" + (e.message || e.status) + ")")); }
  };
  const btn = el("button", { class: "btn btn-primary", type: "button" }, "Compare"); btn.addEventListener("click", go);
  show(el("div", { class: "page" }, el("h1", {}, "Re-check a resubmission"), back,
    el("div", { class: "toolbar" }, el("div", { class: "field" }, el("label", { for: "old" }, "Previous run"), old), el("div", { class: "field" }, el("label", { for: "new" }, "New run"), nw), btn), out));
  go();
}

async function viewCoverage(run) {
  runHeader(run);
  show(stateBox("loading", "Loading coverage…"));
  let cov;
  try { cov = await api("/api/coverage?run=" + run); } catch (e) { return show(stateBox("error", "Could not load coverage (" + e.status + ")")); }
  const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "—");
  const docs = cov.documents.length ? el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ["Document", "Role", "Pages", "Pages read", "Text layer", "Extracts"].map((h) => el("th", {}, h)))),
    el("tbody", {}, cov.documents.map((d) => el("tr", {}, el("td", {}, d.rel_path), el("td", {}, d.role || ""), el("td", {}, d.pages ?? ""),
      el("td", {}, d.kind === "pdf" ? d.pages_read : "—"), el("td", {}, pct(d.text_pages || 0, d.pages_read)), el("td", {}, d.extracts))))) : stateBox("empty", "No documents in this run");
  const rules = cov.rules.length ? el("table", { class: "data" },
    el("thead", {}, el("tr", {}, ["Rule", "Examined", "Findings", "Passes", "Not verifiable"].map((h) => el("th", {}, h)))),
    el("tbody", {}, cov.rules.map((r) => el("tr", {}, el("td", {}, r.rule_id), el("td", {}, r.examined), el("td", {}, r.findings), el("td", {}, r.passes), el("td", {}, r.not_verifiable))))) : stateBox("empty", "No rule statistics for this run");
  show(el("div", { class: "page" }, el("h1", {}, "Coverage"), el("p", {}, el("a", { href: `#/findings/${run}` }, "Back to findings")),
    el("h2", {}, "Documents"), docs, el("h2", {}, "Rules"), rules));
}

async function viewMatrix(run) {
  runHeader(run);
  show(stateBox("loading", "Loading agreement matrix…"));
  let m;
  try { m = await api(`/api/runs/${run}/matrix`); } catch (e) { return show(stateBox("error", "Could not load the matrix (" + e.status + ")")); }
  const params = Object.values(m.params), order = Object.keys(m.names);
  const rank = (r) => (order.includes(r) ? order.indexOf(r) : order.length);
  const roles = [...new Set(params.flatMap((p) => Object.keys(p.documents)))].sort((a, b) => rank(a) - rank(b));
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const cell = (p, role) => {
    const vals = p.documents[role];
    if (!vals) return el("td", { class: "mx-none" }, "—");
    const o = p.outcome[role];
    const st = o ? (o.status === "FINDING" ? "differs" : o.status === "PASS" ? "agrees" : "nv") : "ref";
    const txt = [...new Set(vals.map((v) => v.value + (v.unit ? " " + v.unit : "")))].join(", ");
    const where = [...new Set(vals.map((v) => v.where))].slice(0, 6).join(", ");
    const kids = [el("span", { class: "mx-val" }, txt), el("span", { class: "mx-where" }, where)];
    if (st === "differs") kids.push(el("a", { href: `/api/evidence/${o.finding_id}.png`, target: "_blank", rel: "noopener", title: o.message }, "Evidence"));
    return el("td", { class: "mx-" + st, title: st === "ref" ? "Reference document" : (o && o.message) || st }, kids);
  };
  const table = params.length ? el("table", { class: "data matrix" },
    el("thead", {}, el("tr", {}, el("th", {}, "Parameter"), roles.map((r) => el("th", {}, cap(m.names[r] || r))))),
    el("tbody", {}, params.map((p) => el("tr", {}, el("th", { scope: "row" }, cap(p.label)), roles.map((r) => cell(p, r)))))) :
    stateBox("empty", "No parameter is stated in two documents");
  show(el("div", { class: "page" }, el("h1", {}, "Agreement matrix"),
    el("p", {}, el("a", { href: `#/findings/${run}` }, "Back to findings")),
    el("p", { class: "legend" }, el("span", { class: "mx-ref" }, "Reference"), " ", el("span", { class: "mx-agrees" }, "Agrees"), " ",
      el("span", { class: "mx-differs" }, "Differs"), " ", el("span", { class: "mx-nv" }, "Not verifiable"), " — " + LABEL), table));
}

async function route() {
  const [, view, arg] = location.hash.split("/");
  if (view === "logout") {
    try { await api("/api/logout", { method: "POST" }); } catch { /* already signed out */ }
    me = null; await refreshMe(); toast("Signed out"); location.hash = "#/projects"; return;
  }
  if (view === "login") return viewLogin();
  if (view === "findings" && /^\d+$/.test(arg)) return window.viewReview(arg); // review.js (T-29)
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
