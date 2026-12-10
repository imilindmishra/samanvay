// SAMANVAY review screen: findings list with progress, chainage strip, finding summary with side-by-side evidence,
// and a decision bar that is always on screen. Uses the helpers in app.js. No inline styles or scripts in markup (CSP).
"use strict";
(function () {
  const SEVS = ["Critical", "Major", "Minor", "Advisory"];
  const REJECT_CODES = ["Wrong extraction", "Wrong rule", "Not applicable", "Duplicate", "Other"];
  const VERB = { ACCEPT: "accepted", MODIFY: "modified", REJECT: "rejected", NOTE: "noted" };
  const GROUP_MIN = 8; // a rule with this many non-Critical findings folds into one row; Critical findings never fold
  const compact = window.matchMedia("(max-width: 1023px)");
  let st = null;
  const sevOf = (f) => f.review_new_severity || f.severity;
  const isFinding = (f) => f.status === "FINDING";
  const isPending = (f) => isFinding(f) && !f.review_verdict;
  const canDecide = () => !!me;
  const keysOn = () => localStorage.getItem("samanvay.keys") !== "off";
  const kbd = (k) => (keysOn() ? [" ", el("kbd", {}, k)] : "");

  function statusText(f) {
    if (f.review_verdict === "ACCEPT") return ["Accepted by " + f.review_officer, "status-accepted"];
    if (f.review_verdict === "MODIFY") return ["Modified by " + f.review_officer, "status-accepted"];
    if (f.review_verdict === "REJECT") return ["Rejected: " + (f.review_reason || ""), "status-rejected"];
    if (f.status === "NOT_VERIFIABLE") return ["Could not be checked: " + (f.reason || f.message || ""), "muted"];
    return ["Pending officer review", "muted"];
  }
  function matches(f) {
    if (st.status === "nv") { if (f.status !== "NOT_VERIFIABLE") return false; }
    else {
      if (!isFinding(f) && st.status !== "all") return false;
      if (st.status === "pending" && !isPending(f) && !st.keep.has(f.id)) return false; // just-decided rows stay until the filter changes
      if (st.status === "decided" && !f.review_verdict) return false;
      if (isFinding(f) && !st.sev.has(sevOf(f))) return false;
    }
    if (st.family && f.family !== st.family) return false;
    if (st.range === "none" && f.key_chainage_m != null) return false;
    if (Array.isArray(st.range) && !(f.key_chainage_m != null && f.key_chainage_m >= st.range[0] && f.key_chainage_m < st.range[1])) return false;
    const q = st.q.toLowerCase();
    return !q || [f.obs, f.message, f.rule_title, f.rule_id, famName(f.family), km(f.key_chainage_m)].join(" ").toLowerCase().includes(q);
  }
  const filtered = () => st.rows.filter(matches);
  function syncUrl() {
    const p = new URLSearchParams();
    const f = st.shown[st.idx];
    if (f) p.set("f", f.id);
    if (st.status !== "pending") p.set("status", st.status);
    if (st.sev.size !== SEVS.length) p.set("sev", [...st.sev].join(","));
    if (st.family) p.set("family", st.family);
    if (st.q) p.set("q", st.q);
    if (st.range) p.set("km", st.range === "none" ? "none" : st.range.join("-"));
    const s = p.toString();
    history.replaceState(null, "", `#/findings/${st.run}${s ? "?" + s : ""}`);
  }

  // ---------- chainage strip ----------
  function renderStrip() {
    const pts = st.rows.filter((f) => isFinding(f) && f.key_chainage_m != null);
    const none = st.rows.filter((f) => isFinding(f) && f.key_chainage_m == null).length;
    if (!pts.length) { st.strip.hidden = true; return; }
    st.strip.hidden = false;
    const lo = Math.min(...pts.map((f) => f.key_chainage_m)), hi = Math.max(...pts.map((f) => f.key_chainage_m));
    const step = [500, 1000, 2000, 5000, 10000, 20000, 50000, 100000].find((s) => (hi - lo) / s <= 48) || 200000;
    const start = Math.floor(lo / step) * step, n = Math.floor((hi - start) / step) + 1;
    const bins = Array.from({ length: n }, () => []);
    for (const f of pts) bins[Math.floor((f.key_chainage_m - start) / step)].push(f);
    const most = Math.max(...bins.map((b) => b.length));
    const kmTxt = (m) => "km " + (m / 1000).toFixed(step < 1000 ? 1 : 0);
    const sameRange = (a, b) => Array.isArray(st.range) && st.range[0] === a && st.range[1] === b;
    const track = el("div", { class: "strip-track" }, bins.map((b, i) => {
      const a = start + i * step, z = a + step;
      if (!b.length) return el("span", { class: "strip-bin empty", "aria-hidden": "true" });
      const worst = SEVS.find((s) => b.some((f) => sevOf(f) === s));
      const mix = SEVS.map((s) => [s, b.filter((f) => sevOf(f) === s).length]).filter(([, c]) => c).map(([s, c]) => `${c} ${s}`).join(", ");
      const btn = el("button", { class: "strip-bin bin-" + SEV[worst], type: "button", "aria-pressed": String(sameRange(a, z)),
        "aria-label": `${kmTxt(a)} to ${kmTxt(z)}: ${plural(b.length, "finding")} (${mix})`, title: `${kmTxt(a)} to ${kmTxt(z)}: ${mix}` });
      btn.style.setProperty("--h", Math.max(20, Math.round((100 * b.length) / most)) + "%");
      btn.addEventListener("click", () => { st.range = sameRange(a, z) ? null : [a, z]; refilter(); });
      return btn;
    }));
    const noneBtn = none ? el("button", { class: "chip", type: "button", "aria-pressed": String(st.range === "none") }, `No chainage ${none}`) : "";
    if (noneBtn) noneBtn.addEventListener("click", () => { st.range = st.range === "none" ? null : "none"; refilter(); });
    const clear = st.range ? el("button", { class: "btn-link", type: "button" }, "Show the whole road") : "";
    if (clear) clear.addEventListener("click", () => { st.range = null; refilter(); });
    st.strip.replaceChildren(el("span", { class: "strip-end" }, kmTxt(start)), track, el("span", { class: "strip-end" }, kmTxt(start + n * step)), noneBtn, clear);
  }

  // ---------- list ----------
  const foldable = (f) => sevOf(f) !== "Critical";
  function grouped(all) {
    const n = {};
    for (const f of all) if (foldable(f)) n[f.rule_id] = (n[f.rule_id] || 0) + 1;
    const items = [], seen = new Set();
    for (const f of all) {
      if (!foldable(f) || n[f.rule_id] < GROUP_MIN) { items.push(f); continue; }
      if (seen.has(f.rule_id)) continue;
      seen.add(f.rule_id);
      const members = all.filter((g) => g.rule_id === f.rule_id && foldable(g));
      items.push({ group: f.rule_id, title: f.rule_title || f.rule_id, members });
      if (st.open.has(f.rule_id)) items.push(...members);
    }
    return items;
  }
  function groupRow(g) {
    const open = st.open.has(g.group);
    const mix = SEVS.map((s) => [s, g.members.filter((f) => isFinding(f) && sevOf(f) === s).length]).filter(([, c]) => c).map(([s, c]) => `${c} ${s}`).join(", ");
    const pending = g.members.filter(isPending).length;
    const b = el("button", { class: "group-row", type: "button", "aria-expanded": String(open) },
      el("strong", {}, (open ? "▾ " : "▸ ") + g.title),
      el("span", { class: "meta" }, [plural(g.members.length, "finding"), mix, pending ? `${pending} pending` : "all decided", "check " + g.group].filter(Boolean).join(" · ")));
    b.addEventListener("click", () => { open ? st.open.delete(g.group) : st.open.add(g.group); renderList(); });
    return el("li", { class: "group" }, b);
  }
  function renderCounter() {
    const all = st.rows.filter(isFinding), done = all.filter((f) => f.review_verdict).length;
    st.counter.replaceChildren(el("span", {}, all.length ? `${done} of ${all.length} decided` : "No findings in this run"),
      all.length ? el("progress", { max: String(all.length), value: String(done), "aria-label": "Findings decided" }) : "");
  }
  function renderList() {
    const all = filtered(), items = grouped(all);
    st.shown = items.filter((x) => !x.group);
    if (st.idx >= st.shown.length) st.idx = Math.max(0, st.shown.length - 1);
    const counts = {};
    for (const f of st.rows) if (isFinding(f)) counts[sevOf(f)] = (counts[sevOf(f)] || 0) + 1;
    st.chips.replaceChildren(...SEVS.map((s) => {
      const b = el("button", { class: "chip", type: "button", "aria-pressed": String(st.sev.has(s)) }, s + " " + (counts[s] || 0));
      b.addEventListener("click", () => { st.sev.has(s) ? st.sev.delete(s) : st.sev.add(s); refilter(); });
      return b;
    }));
    renderCounter();
    if (!items.length) {
      const allDone = st.status === "pending" && !st.q && !st.family && !st.range && st.sev.size === SEVS.length && st.rows.some(isFinding);
      const exp = el("button", { class: "btn btn-primary", type: "button" }, "Export the register");
      exp.addEventListener("click", () => openExports(st.run));
      st.list.replaceChildren(el("li", {}, allDone ? stateBox("empty", "Every finding is decided.", exp)
        : stateBox("empty", st.rows.length ? "No findings match these filters. Change the status, severity or stretch above." : "No findings in this run.")));
    } else {
      st.list.replaceChildren(...items.map((f) => {
        if (f.group) return groupRow(f);
        const i = st.shown.indexOf(f);
        const [txt, cls] = statusText(f);
        const main = el("button", { class: "row-main", type: "button", ...(i === st.idx ? { "aria-current": "true" } : {}) },
          sevBadge(sevOf(f), f.status),
          el("span", { class: "title" }, f.message || f.rule_title || f.rule_id),
          el("span", { class: "meta" }, [f.obs, km(f.key_chainage_m), famName(f.family)].filter(Boolean).join(" · ")),
          el("span", { class: "status " + cls }, txt));
        main.addEventListener("click", () => select(i, true));
        const li = el("li", { class: "finding-row" + (i === st.idx ? " current" : ""), id: "row-" + f.id }, main);
        if (canDecide() && isPending(f)) {
          const box = el("input", { type: "checkbox", "aria-label": `Select ${f.obs} for accepting together` });
          box.checked = st.picked.has(f.id);
          box.addEventListener("change", () => toggle(f.id));
          li.append(el("label", { class: "pick" }, box));
        }
        return li;
      }));
    }
    st.foot.replaceChildren(el("span", {}, `Showing ${all.length} of ${st.rows.filter((f) => (st.status === "nv" ? !isFinding(f) : st.status === "all" || isFinding(f))).length}`), el("span", { class: "spacer" }),
      keysOn() ? el("span", {}, el("kbd", {}, "j"), " ", el("kbd", {}, "k"), " move · ", el("kbd", {}, "?"), " keys") : "", st.helpBtn);
    st.bulkBtn.textContent = `Accept selected (${st.picked.size})`;
    st.bulkBtn.hidden = !canDecide() || !st.picked.size;
  }
  function refilter() { st.keep.clear(); st.idx = 0; renderStrip(); renderList(); select(0); }
  function toggle(id) { st.picked.has(id) ? st.picked.delete(id) : st.picked.add(id); renderList(); }

  async function select(i, byUser) {
    if (!st.shown.length) {
      st.body.replaceChildren(stateBox("empty", "Select a finding from the list.")); st.bar.replaceChildren(); st.detail = null; syncUrl(); return;
    }
    st.idx = Math.max(0, Math.min(i, st.shown.length - 1));
    const f = st.shown[st.idx];
    for (const li of st.list.querySelectorAll(".finding-row")) { li.classList.remove("current"); li.firstChild.removeAttribute("aria-current"); }
    const li = document.getElementById("row-" + f.id);
    if (li) { li.classList.add("current"); li.firstChild.setAttribute("aria-current", "true"); li.scrollIntoView({ block: "nearest" }); }
    if (byUser && compact.matches) st.root.classList.add("show-detail");
    syncUrl();
    st.body.replaceChildren(stateBox("loading", "Loading the finding…"));
    try { st.detail = await api("/api/finding/" + f.id); } catch (e) { return st.body.replaceChildren(stateBox("error", `Could not load this finding (error ${e.status}). Select it again.`)); }
    if (st.shown[st.idx] !== f) return; // moved on while loading
    st.ev = 0;
    renderDetail(f);
  }

  // ---------- finding summary, evidence, details ----------
  const where = (it) => (it.sheet ? `sheet ${it.sheet}, cell ${it.cell}` : it.page ? "page " + it.page : "");
  function clauseCard(c) {
    const ok = c.status === "VERIFIED";
    return el("div", { class: ok ? "clause" : "clause unverified" },
      el("div", {}, el("strong", {}, c.code), `, edition ${c.edition}, clause ${c.clause_table} `,
        el("span", { class: "clause-status " + (ok ? "verified" : "unverified") }, ok ? "Verified" : "Not yet verified")),
      el("div", { class: "small" }, `${c.parameter}: ${c.value} ${c.unit}`.trim()),
      el("div", { class: "muted small" }, [c.source_url, c.source_page].filter(Boolean).join(", ") + `. Register row ${c.id}.`,
        ok ? "" : " This finding can be raised only as Advisory until the clause is verified."));
  }
  function cellCard(card) {
    if (!card) return el("p", { class: "muted" }, "The cell could not be located in the workbook.");
    return el("div", { class: "cellcard" },
      el("div", {}, "Sheet ", el("b", {}, card.sheet), ", cell ", el("b", {}, card.cell), ": ", el("b", {}, card.cached_value),
        card.formula ? [". Formula ", el("code", {}, card.formula)] : "", card.row_label ? `. Row “${card.row_label}”` : "",
        card.hidden_sheet ? ". Hidden sheet" : ""),
      el("table", {}, card.neighbours.map((row) => el("tr", {}, row.map((c) => el("td", { class: c.ref === card.cell ? "hl" : "", title: c.ref }, c.value))))));
  }
  function figure(it, i) {
    const img = it.url ? el("img", { src: it.url, alt: `Highlighted extract from ${docName(it.doc_role)}, ${where(it)}` }) : null;
    if (img && st.zoom !== 100) { img.style.maxWidth = "none"; img.style.width = st.zoom + "%"; }
    const body = img || (it.kind === "cell" ? cellCard(it.card) : el("p", { class: "muted" }, "No image for this source: " + (it.reason || "it was not rendered") + "."));
    return el("figure", { class: "evidence" + (i === st.ev ? " current" : ""), id: "ev-" + i },
      el("figcaption", { class: "evidence-head" }, el("strong", {}, docName(it.doc_role)), where(it) ? ", " + where(it) : "",
        el("br", {}), el("span", { class: "muted" }, it.rel_path || ""), " ", el("span", { class: "muted mono" }, it.sha256 ? "sha256 " + it.sha256.slice(0, 12) : "")),
      el("div", { class: "evidence-body" }, body));
  }
  function renderViewer() {
    const items = st.detail ? st.detail.evidence : [];
    const n = items.length;
    const iconBtn = (label, key, text, fn) => { const b = el("button", { class: "btn btn-icon", type: "button", "aria-label": `${label} (${key})` }, text); b.addEventListener("click", fn); return b; };
    const splitBtn = el("button", { class: "btn", type: "button", "aria-pressed": String(st.split) }, "Side by side", kbd("s"));
    splitBtn.addEventListener("click", () => { st.split = !st.split; renderViewer(); });
    const bar = el("div", { class: "viewer-bar" }, el("strong", {}, n ? (st.split && n > 1 ? `${n} sources` : `Source ${st.ev + 1} of ${n}`) : "No source located"),
      n > 1 ? [iconBtn("Previous source", "[", "‹", () => cycle(-1)), iconBtn("Next source", "]", "›", () => cycle(1))] : "",
      el("span", { class: "spacer" }), iconBtn("Zoom out", "-", "−", () => zoom(-25)), el("span", { class: "small muted num" }, st.zoom + "%"),
      iconBtn("Zoom in", "+", "+", () => zoom(25)), n > 1 ? splitBtn : "");
    const shown = st.split ? items.map(figure) : n ? [figure(items[st.ev], st.ev)] : [];
    st.viewer.replaceChildren(bar, el("div", { class: "split" + (shown.length < 2 ? " single" : "") },
      shown.length ? shown : stateBox("empty", "This finding has no located source. Read the values and the reason below.")));
  }
  function cycle(d) { const n = st.detail ? st.detail.evidence.length : 0; if (n) { st.ev = (st.ev + d + n) % n; renderViewer(); } }
  function zoom(d) { st.zoom = Math.max(50, Math.min(300, st.zoom + d)); renderViewer(); }

  function renderDetail(f) {
    const d = st.detail, fd = d.finding;
    const [txt, cls] = statusText(f);
    const back = el("button", { class: "btn only-compact", type: "button" }, "‹ Back to the list");
    back.addEventListener("click", () => st.root.classList.remove("show-detail"));
    // The disagreement first: one block per source value (or the observed and required values when no source is located).
    const seen = new Set(), cmp = [];
    for (const it of d.evidence) {
      const val = `${it.value ?? ""} ${it.unit || ""}`.trim(), key = `${it.doc_role}|${where(it)}|${val}`;
      if (!val || seen.has(key) || cmp.length >= 4) continue;
      seen.add(key);
      cmp.push(el("div", { class: "cmp" }, el("span", { class: "cmp-doc" }, [docName(it.doc_role), where(it), it.section].filter(Boolean).join(", ")), el("span", { class: "cmp-val" }, val)));
    }
    if (cmp.length < 2) cmp.length = 0; // one source alone is not a comparison: show what was found against what was expected
    if (!cmp.length) for (const [k, v] of [["Value in the DPR", fd.observed_value], ["Requirement", fd.required_value]]) {
      if (v) cmp.push(el("div", { class: "cmp" }, el("span", { class: "cmp-doc" }, k), el("span", { class: "cmp-val" }, v)));
    }
    const kv = [["Value in the DPR", fd.observed_value], ["Requirement", fd.required_value], ["Chainage", km(fd.key_chainage_m)],
      ["Confidence", fd.confidence == null ? "" : Math.round(100 * Number(fd.confidence)) + "%"], ["Check", `${fd.rule_title || ""} (${fd.rule_id})`], ["Group", famName(fd.family)]];
    if (fd.reason) kv.push([fd.status === "NOT_VERIFIABLE" ? "Why it could not be checked" : "Note from the check", fd.reason]);
    const params = Object.entries(d.params || {}).map(([k, v]) => `${k} = ${v}`).join(", ");
    const hist = d.reviews.length ? el("ol", { class: "small review-hist", reversed: "" }, d.reviews.slice().reverse().map((r) =>
      el("li", {}, `${VERDICT[r.verdict] || r.verdict} by ${r.officer}, ${when(r.ts)}`, r.new_severity ? `. Severity now ${r.new_severity}` : "", r.reason ? `. ${r.reason}` : "",
        el("span", { class: "mono muted" }, " #" + r.hash.slice(0, 8))))) : el("p", {}, "No decision yet.");
    st.viewer = el("section", { class: "viewer", "aria-label": "Sources" });
    st.body.replaceChildren(
      el("div", { class: "detail-head" }, back, sevBadge(sevOf(f), fd.status), el("span", { class: "mono" }, d.obs),
        f.review_new_severity ? el("span", { class: "small muted" }, `(machine: ${fd.severity})`) : "",
        el("span", { class: "machine-label" }, fd.label || LABEL), el("span", { class: "small " + cls }, f.review_verdict ? txt : "")),
      el("h2", { class: "card-title" }, f.message || fd.message || fd.rule_title),
      cmp.length ? el("div", { class: "compare" }, cmp) : "",
      st.viewer,
      el("div", { class: "card-grid" },
        el("div", { class: "card-sec" }, el("h3", {}, "Why this is raised"), el("p", {}, d.explain || "—"), params ? el("p", { class: "small muted" }, "Settings: " + params) : ""),
        el("div", { class: "card-sec" }, el("h3", {}, "Suggested action"), el("p", {}, fd.action || "—")),
        el("div", { class: "card-sec" }, el("h3", {}, "Requirement"), d.clauses.length ? d.clauses.map(clauseCard) : el("p", {}, "Internal consistency: the documents must agree with each other. No code clause is involved.")),
        el("div", { class: "card-sec" }, el("h3", {}, "Details"), el("dl", { class: "kv" }, kv.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v || "—")]))),
        el("div", { class: "card-sec" }, el("h3", {}, d.sandbox ? "Your practice decisions (not in the audit log)" : "Officer decisions"), hist)));
    st.body.scrollTop = 0;
    renderViewer();
    renderBar(f);
  }
  function renderBar(f) {
    const btn = (cls, label, key, fn) => {
      const b = el("button", { class: "btn " + cls, type: "button", "aria-label": `${label} (${key})` }, label, kbd(key));
      b.disabled = !canDecide(); b.addEventListener("click", fn); return b;
    };
    const nav = (label, text, d) => { const b = el("button", { class: "btn btn-icon", type: "button", "aria-label": label }, text); b.addEventListener("click", () => select(st.idx + d, true)); return b; };
    const undoBtn = el("button", { class: "btn", type: "button" }, "Undo decision");
    undoBtn.addEventListener("click", () => undo(f));
    st.bar.replaceChildren(nav("Previous finding (k)", "‹", -1), nav("Next finding (j)", "›", 1),
      el("span", { class: "spacer" }),
      canDecide() ? (st.detail.sandbox ? el("span", { class: "note" }, "Practice mode: your decisions are not in the audit log.") : "")
        : el("span", { class: "note" }, el("a", { href: "#/login" }, "Sign in"), " to record a decision."),
      canDecide() && f.review_verdict ? undoBtn : "",
      btn("btn-accept", "Accept", "a", () => decide("ACCEPT")), btn("", "Modify", "m", openModify), btn("btn-reject", "Reject", "r", openReject));
  }

  // ---------- decisions ----------
  async function post(path, body) {
    try { return await api(path, { method: "POST", body: JSON.stringify(body) }); }
    catch (e) { if (e.status !== 401) toast(`Not recorded: ${e.message}. Try again.`); return null; }
  }
  function applyDecision(f, verdict, reason, newSev) {
    if (verdict === "NOTE") return;
    f.review_verdict = verdict; f.review_officer = me.user; f.review_reason = reason || null;
    f.review_new_severity = verdict === "MODIFY" ? newSev || f.review_new_severity : null;
  }
  async function decide(verdict, reason, newSev, newText) {
    const f = st.shown[st.idx];
    if (!f || !canDecide()) return;
    const r = await post("/api/review", { finding_id: f.id, verdict, reason: reason || null, new_severity: newSev || null, new_text: newText || null });
    if (!r) return;
    applyDecision(f, verdict, reason, newSev);
    if (newText) f.message = newText;
    st.keep.add(f.id); st.picked.delete(f.id);
    toast(`${f.obs} ${VERB[verdict]}` + (r.sandbox ? " (practice only)" : ""), "Undo", () => undo(f));
    renderList();
    const next = st.shown.findIndex((g, i) => i > st.idx && isPending(g));
    select(next >= 0 ? next : st.idx);
  }
  async function undo(f) {
    const r = await post("/api/review", { finding_id: f.id, verdict: "REOPEN", reason: "Decision undone" });
    if (!r) return;
    await reload(f.id);
    toast(`${f.obs} is pending again`);
  }
  async function reload(keepId) { // the server is the source of truth after an undo (it restores the machine's text and severity)
    try { st.rows = await api("/api/findings?run=" + st.run); } catch { return; }
    renderStrip(); renderList();
    const i = st.shown.findIndex((g) => g.id === keepId);
    select(i >= 0 ? i : st.idx);
  }
  function bulkAccept() {
    if (!st.picked.size || !canDecide()) return;
    const ids = [...st.picked];
    dialog(`Accept ${plural(ids.length, "finding")}?`, [el("p", {}, "Each one is recorded as accepted by you. You can undo them one at a time afterwards.")], () => {
      (async () => {
        const r = await post("/api/review/bulk", { finding_ids: ids, verdict: "ACCEPT" });
        if (!r) return;
        for (const f of st.rows) if (st.picked.has(f.id)) { applyDecision(f, "ACCEPT"); st.keep.add(f.id); }
        st.picked.clear();
        toast(`${plural(r.count, "finding")} accepted` + (r.sandbox ? " (practice only)" : ""));
        renderList(); select(st.idx);
      })();
    }, "Accept all");
  }
  const field = (id, label, input) => el("div", { class: "field" }, el("label", { for: id }, label), input);
  function openReject() {
    const f = st.shown[st.idx];
    if (!canDecide() || !f) return;
    const code = el("select", { id: "rj-code" }, REJECT_CODES.map((c) => el("option", { value: c }, c)));
    const remark = el("textarea", { id: "rj-remark", rows: "3" });
    dialog("Reject " + f.obs, [field("rj-code", "Reason", code), field("rj-remark", "Remark (needed when the reason is Other)", remark)], () => {
      const t = remark.value.trim();
      if (code.value === "Other" && !t) return "Write the reason in the remark.";
      decide("REJECT", code.value + (t ? ": " + t : ""));
    }, "Record rejection");
    code.focus();
  }
  function openModify() {
    const f = st.shown[st.idx];
    if (!canDecide() || !f) return;
    const sev = el("select", { id: "md-sev" }, SEVS.map((s) => el("option", { value: s }, s)));
    sev.value = sevOf(f) || "Advisory";
    const text = el("textarea", { id: "md-text", rows: "3" }); text.value = f.message || "";
    const remark = el("textarea", { id: "md-remark", rows: "2" });
    dialog("Modify " + f.obs, [field("md-sev", "Severity", sev), field("md-text", "Observation text", text), field("md-remark", "Why you changed it", remark)], () => {
      const newSev = sev.value !== sevOf(f) ? sev.value : null, newText = text.value.trim() !== (f.message || "") ? text.value.trim() : null;
      if (!newSev && !newText) return "Change the severity or the text first.";
      if (!remark.value.trim()) return "Say why you changed it.";
      decide("MODIFY", remark.value.trim(), newSev, newText);
    }, "Record change");
    sev.focus();
  }
  function openHelp() {
    const keys = [["j or n", "next finding"], ["k or p", "previous finding"], ["a", "accept"], ["m", "modify the severity or text"], ["r", "reject (a reason is asked)"],
      ["x", "select for accepting together"], ["Shift+A", "accept the selected findings"], ["/", "search"], ["s", "sources side by side"], ["[ and ]", "previous and next source"],
      ["+ and -", "zoom"], ["e", "export"], ["?", "this list"]];
    const box = el("input", { type: "checkbox", id: "keys-on" }); box.checked = keysOn();
    box.addEventListener("change", () => { localStorage.setItem("samanvay.keys", box.checked ? "on" : "off"); renderList(); if (st.detail) renderDetail(st.shown[st.idx]); });
    dialog("Keyboard shortcuts", [el("label", { class: "check" }, box, "Use single-key shortcuts on this screen"), el("dl", { class: "kv" }, keys.flatMap(([k, t]) => [el("dt", {}, el("kbd", {}, k)), el("dd", {}, t)]))]);
  }
  function onKey(ev) {
    if (!st || !document.body.contains(st.root) || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    const tag = (ev.target.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag)) { if (ev.key === "Escape") ev.target.blur(); return; }
    if (!keysOn() && ev.key !== "?") return;
    const act = {
      j: () => select(st.idx + 1, true), n: () => select(st.idx + 1, true), ArrowDown: () => select(st.idx + 1, true),
      k: () => select(st.idx - 1, true), p: () => select(st.idx - 1, true), ArrowUp: () => select(st.idx - 1, true),
      a: () => decide("ACCEPT"), A: bulkAccept, m: openModify, r: openReject,
      x: () => { const f = st.shown[st.idx]; if (f && isPending(f) && canDecide()) toggle(f.id); },
      "/": () => st.search.focus(), s: () => { st.split = !st.split; renderViewer(); },
      "[": () => cycle(-1), "]": () => cycle(1), "+": () => zoom(25), "=": () => zoom(25), "-": () => zoom(-25),
      e: () => openExports(st.run), "?": openHelp,
    }[ev.key];
    if (act) { ev.preventDefault(); act(); }
  }
  document.addEventListener("keydown", onKey);

  // ---------- view ----------
  window.viewReview = async function (run, query) {
    query = query || new URLSearchParams();
    show(stateBox("loading", "Loading findings…"));
    const cx = await projectCtx({ run });
    const nav = subnav(cx, "findings", "Findings");
    let rows;
    try { rows = await api("/api/findings?run=" + run); } catch (e) { return show(nav, stateBox("error", `Could not load the findings (error ${e.status}). Reload the page.`)); }
    const want = Number(query.get("f")) || null, target = want && rows.find((f) => f.id === want);
    const sev = (query.get("sev") || "").split(",").filter((s) => SEVS.includes(s));
    const kmq = query.get("km");
    st = { run, cx, rows, shown: [], idx: 0, sev: new Set(sev.length ? sev : SEVS), family: query.get("family") || "", q: query.get("q") || "",
      status: ["pending", "decided", "nv", "all"].includes(query.get("status")) ? query.get("status") : "pending",
      range: kmq === "none" ? "none" : /^\d+-\d+$/.test(kmq || "") ? kmq.split("-").map(Number) : null,
      picked: new Set(), keep: new Set(), open: new Set(), detail: null, ev: 0, split: true, zoom: 100 };
    if (target) { // a linked finding is always shown, whatever its state
      if (target.status === "NOT_VERIFIABLE") st.status = "nv"; else if (!isPending(target)) st.status = st.status === "pending" ? "all" : st.status;
      st.sev.add(sevOf(target)); st.open.add(target.rule_id);
    }
    st.search = el("input", { id: "q", type: "search", placeholder: "Search by text, OBS number or km", value: st.q });
    st.search.addEventListener("input", () => { st.q = st.search.value; refilter(); });
    const fam = el("select", { id: "f-fam", "aria-label": "Group" }, el("option", { value: "" }, "All groups"),
      [...new Set(rows.map((f) => f.family).filter(Boolean))].sort().map((f) => el("option", { value: f }, famName(f))));
    fam.value = st.family;
    fam.addEventListener("change", () => { st.family = fam.value; refilter(); });
    const stat = el("select", { id: "f-st", "aria-label": "Status" }, [["pending", "Pending"], ["decided", "Decided"], ["all", "All findings"], ["nv", "Could not be checked"]]
      .map(([v, t]) => el("option", { value: v }, t)));
    stat.value = st.status;
    stat.addEventListener("change", () => { st.status = stat.value; refilter(); });
    st.counter = el("div", { class: "counter", "aria-live": "polite" });
    st.chips = el("div", { class: "chips", role: "group", "aria-label": "Severity" });
    st.list = el("ul", { class: "list-body", "aria-label": "Findings, most severe first" });
    st.foot = el("div", { class: "list-foot" });
    st.helpBtn = el("button", { class: "btn-link", type: "button" }, "Keyboard shortcuts");
    st.helpBtn.addEventListener("click", openHelp);
    st.bulkBtn = el("button", { class: "btn btn-accept", type: "button", "aria-label": "Accept the selected findings (Shift+A)" });
    st.bulkBtn.addEventListener("click", bulkAccept);
    st.strip = el("div", { class: "strip", role: "group", "aria-label": "Findings along the road, by chainage" });
    st.body = el("div", { class: "detail-scroll" });
    st.bar = el("div", { class: "decision-bar" });
    st.viewer = el("section", {});
    st.root = el("div", { class: "review-root" }, nav, st.strip,
      el("div", { class: "review" },
        el("section", { class: "pane pane-list", "aria-label": "Findings" },
          el("div", { class: "list-head" }, st.counter, el("label", { class: "sr-only", for: "q" }, "Search findings"), st.search,
            el("div", { class: "toolbar-row" }, stat, fam), st.chips, st.bulkBtn),
          st.list, st.foot),
        el("section", { class: "pane pane-detail", id: "card", "aria-label": "Finding" }, st.body, st.bar)));
    show(st.root);
    renderStrip(); renderList();
    const at = target ? st.shown.indexOf(target) : -1;
    select(at >= 0 ? at : 0, at >= 0);
  };
})();
