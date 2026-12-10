// SAMANVAY review screen (T-29): keyboard triage, side-by-side evidence, clause cards, A/M/R decisions, bulk accept.
// Uses the helpers in app.js (el, api, show, stateBox, sevBadge, km, toast, me, LABEL, $). No inline styles or scripts (CSP).
"use strict";
(function () {
  const SEVS = ["Critical", "Major", "Minor", "Advisory"];
  const REJECT_CODES = ["Wrong extraction", "Wrong rule", "Not applicable", "Duplicate", "Other"];
  const VERB = { ACCEPT: "accepted", MODIFY: "modified", REJECT: "rejected", NOTE: "noted" };
  let st = null;

  const sevOf = (f) => f.review_new_severity || f.severity;
  const sevKey = (f) => (f.status === "NOT_VERIFIABLE" ? "nv" : sevOf(f));
  const canDecide = () => !!me;

  function statusText(f) {
    if (f.review_verdict === "ACCEPT") return ["Accepted by " + f.review_officer, "status-accepted"];
    if (f.review_verdict === "MODIFY") return ["Modified by " + f.review_officer, "status-accepted"];
    if (f.review_verdict === "REJECT") return ["Rejected: " + (f.review_reason || ""), "status-rejected"];
    if (f.status === "NOT_VERIFIABLE") return ["Abstained: " + (f.reason || f.message || ""), "muted"];
    return ["Pending officer review", "muted"];
  }

  function filtered() {
    const q = st.q.toLowerCase();
    return st.rows.filter((f) => st.sev.has(sevKey(f))
      && (!st.family || f.family === st.family)
      && (!st.status || (st.status === "pending" ? !f.review_verdict && f.status === "FINDING"
        : st.status === "decided" ? !!f.review_verdict : f.status === "NOT_VERIFIABLE"))
      && (!q || [f.obs, f.message, f.rule_title, f.rule_id, f.family, km(f.key_chainage_m)].join(" ").toLowerCase().includes(q)));
  }

  // ---------- list ----------
  // Rules with GROUP_MIN or more non-Critical findings collapse into one expandable group row, placed where its first
  // finding sorts. Critical findings are never folded away.
  const GROUP_MIN = 8;
  const foldable = (f) => sevOf(f) !== "Critical";
  function grouped(all) {
    const n = {};
    for (const f of all) if (foldable(f)) n[f.rule_id] = (n[f.rule_id] || 0) + 1;
    const items = [], seen = new Set();
    for (const f of all) {
      if (!foldable(f) || n[f.rule_id] < GROUP_MIN) { items.push(f); continue; }
      if (seen.has(f.rule_id)) continue;
      seen.add(f.rule_id);
      items.push({ group: f.rule_id, title: f.rule_title || f.rule_id, count: n[f.rule_id] });
      if (st.open.has(f.rule_id)) items.push(...all.filter((g) => g.rule_id === f.rule_id && foldable(g)));
    }
    return items;
  }

  function groupRow(g) {
    const open = st.open.has(g.group);
    const b = el("button", { class: "group-row", type: "button", "aria-expanded": String(open) },
      (open ? "▾ " : "▸ ") + `${g.group} · ${g.title} — ${g.count} findings`);
    b.addEventListener("click", () => { open ? st.open.delete(g.group) : st.open.add(g.group); renderList(); });
    return el("li", { class: "group" }, b);
  }

  function renderList() {
    const items = grouped(filtered());
    st.shown = items.filter((x) => !x.group);
    if (st.idx >= st.shown.length) st.idx = Math.max(0, st.shown.length - 1);
    const counts = {};
    for (const f of st.rows) counts[sevKey(f)] = (counts[sevKey(f)] || 0) + 1;
    st.chips.replaceChildren(...SEVS.concat(["nv"]).map((s) => {
      const b = el("button", { class: "chip", type: "button", "aria-pressed": String(st.sev.has(s)) },
        (s === "nv" ? "Not verifiable" : s) + " " + (counts[s] || 0));
      b.addEventListener("click", () => { st.sev.has(s) ? st.sev.delete(s) : st.sev.add(s); renderList(); select(st.idx); });
      return b;
    }));
    if (!items.length) {
      st.list.replaceChildren(el("li", {}, stateBox("empty", st.rows.length ? "No findings match these filters" : "No findings in this run")));
    } else {
      st.list.replaceChildren(...items.map((f) => {
        if (f.group) return groupRow(f);
        const i = st.shown.indexOf(f);
        const [txt, cls] = statusText(f);
        const box = el("input", { type: "checkbox", "aria-label": `Select ${f.obs} for bulk accept (x)` });
        box.checked = st.picked.has(f.id);
        box.addEventListener("click", (ev) => { ev.stopPropagation(); toggle(f.id); });
        const li = el("li", { class: "finding-row", role: "option", id: "row-" + f.id, "aria-selected": String(i === st.idx) },
          sevBadge(sevOf(f), f.status),
          el("span", { class: "title" }, f.message || f.rule_title || f.rule_id),
          el("span", { class: "meta" }, [f.obs, km(f.key_chainage_m), f.family, f.confidence == null ? "" : "conf " + Number(f.confidence).toFixed(2)].filter(Boolean).join(" · ")),
          el("span", { class: "status " + cls }, canDecide() && f.status === "FINDING" ? box : "", " ", txt));
        li.addEventListener("click", () => select(i));
        return li;
      }));
    }
    st.foot.replaceChildren(el("span", {}, el("kbd", {}, "j"), "/", el("kbd", {}, "k"), " move · ", el("kbd", {}, "/"), " search · ",
      el("kbd", {}, "?"), " help · ", `${st.rows.length} findings, ${st.shown.length} shown`));
    st.bulkBtn.textContent = `Accept selected (${st.picked.size})`;
    st.bulkBtn.disabled = !st.picked.size;
  }

  function toggle(id) {
    st.picked.has(id) ? st.picked.delete(id) : st.picked.add(id);
    renderList();
  }

  async function select(i) {
    if (!st.shown.length) { st.card.replaceChildren(stateBox("empty", "Select a finding")); st.viewer.replaceChildren(); return; }
    st.idx = Math.max(0, Math.min(i, st.shown.length - 1));
    for (const li of st.list.querySelectorAll(".finding-row")) li.setAttribute("aria-selected", "false");
    const f = st.shown[st.idx];
    const li = document.getElementById("row-" + f.id);
    if (li) { li.setAttribute("aria-selected", "true"); li.scrollIntoView({ block: "nearest" }); }
    st.card.replaceChildren(stateBox("loading", "Loading finding…"));
    try { st.detail = await api("/api/finding/" + f.id); } catch (e) { return st.card.replaceChildren(stateBox("error", "Could not load the finding (" + e.status + ")")); }
    if (st.shown[st.idx] !== f) return; // moved on while loading
    st.ev = 0;
    renderCard(f);
    renderViewer();
  }

  // ---------- finding card ----------
  function clauseCard(c) {
    const ok = c.status === "VERIFIED";
    return el("div", { class: ok ? "clause" : "clause unverified" },
      el("div", {}, el("strong", {}, c.code), ` · edition ${c.edition} · cl. ${c.clause_table} `,
        el("span", { class: "clause-status " + (ok ? "verified" : "unverified") }, c.status)),
      el("div", { class: "small" }, `${c.parameter}: ${c.value} ${c.unit}`.trim()),
      el("div", { class: "muted small" }, [c.source_url, c.source_page].filter(Boolean).join(" · ") + ` · register ${c.id}`,
        ok ? "" : " · finding capped at Advisory"));
  }

  function where(it) {
    return it.sheet ? `${it.sheet}!${it.cell}` : it.page ? "p." + it.page : "";
  }

  function renderCard(f) {
    const d = st.detail, fd = d.finding;
    const kv = [["Value in DPR", fd.observed_value], ["Requirement", fd.required_value], ["Chainage", km(fd.key_chainage_m)],
      ["Confidence", fd.confidence == null ? "" : Number(fd.confidence).toFixed(2)], ["Rule", `${fd.rule_id} · ${fd.rule_title || ""}`]];
    for (const it of d.evidence) kv.push([`${it.doc_role || "Document"} ${where(it)}`, `${it.value ?? ""} ${it.unit || ""}`.trim() + (it.section ? ` (${it.section})` : "")]);
    if (fd.reason) kv.push([fd.status === "NOT_VERIFIABLE" ? "Reason" : "Engine note", fd.reason]);
    const params = Object.entries(d.params || {}).map(([k, v]) => `${k} = ${v}`).join(", ");
    const hist = d.reviews.length ? el("ol", { class: "small review-hist", reversed: "" }, d.reviews.slice().reverse().map((r) =>
      el("li", {}, `${r.verdict} by ${r.officer} · ${r.ts}`, r.new_severity ? ` · severity → ${r.new_severity}` : "", r.reason ? ` · ${r.reason}` : "",
        el("span", { class: "mono muted" }, " #" + r.hash.slice(0, 8))))) : el("p", {}, "No decision yet.");
    const btn = (cls, label, key, fn) => {
      const b = el("button", { class: "btn " + cls, type: "button", "aria-label": `${label} (${key})` }, label + " ", el("kbd", {}, key));
      b.disabled = !canDecide(); b.addEventListener("click", fn); return b;
    };
    st.card.replaceChildren(
      el("div", {}, sevBadge(sevOf(f), fd.status), " ", el("span", { class: "mono" }, d.obs),
        f.review_new_severity ? el("span", { class: "small muted" }, ` (machine: ${fd.severity})`) : ""),
      el("span", { class: "machine-label" }, fd.label || LABEL),
      el("h2", { class: "card-title" }, f.message || fd.message || fd.rule_title),
      el("div", { class: "card-grid" },
        el("div", {},
          el("div", { class: "card-sec" }, el("h3", {}, "Values"), el("dl", { class: "kv" }, kv.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v || "—")]))),
          el("div", { class: "card-sec" }, el("h3", {}, "Requirement"),
            d.clauses.length ? d.clauses.map(clauseCard) : el("p", {}, "Internal consistency (no code clause)."))),
        el("div", {},
          el("div", { class: "card-sec" }, el("h3", {}, "Why"), el("p", {}, d.explain || "—"), params ? el("p", { class: "small muted" }, "Parameters: " + params) : ""),
          el("div", { class: "card-sec" }, el("h3", {}, "Suggested action"), el("p", {}, fd.action || "—")),
          el("div", { class: "card-sec" }, el("h3", {}, d.sandbox ? "Your sandbox decisions (not in the audit log)" : "Officer decisions"), hist),
          el("div", { class: "actions" },
            btn("btn-accept", "Accept", "a", () => decide("ACCEPT")),
            btn("", "Modify", "m", openModify),
            btn("btn-reject", "Reject", "r", openReject)),
          canDecide() ? "" : el("p", { class: "small muted" }, el("a", { href: "#/login" }, "Sign in"), " to record decisions."))));
  }

  // ---------- evidence viewer ----------
  function cellCard(card) {
    if (!card) return el("p", { class: "muted" }, "Cell not found");
    return el("div", { class: "cellcard" },
      el("div", {}, "Sheet ", el("b", {}, card.sheet), " · cell ", el("b", {}, card.cell), " · value ", el("b", {}, card.cached_value),
        card.formula ? [" · formula ", el("code", {}, card.formula)] : "", card.row_label ? ` · row “${card.row_label}”` : "",
        card.hidden_sheet ? " · hidden sheet" : ""),
      el("table", {}, card.neighbours.map((row) => el("tr", {}, row.map((c) => el("td", { class: c.ref === card.cell ? "hl" : "", title: c.ref }, c.value))))));
  }

  function figure(it, i) {
    const img = it.url ? el("img", { src: it.url, alt: `Highlighted crop: ${it.doc_role || "document"} ${where(it)}` }) : null;
    if (img && st.zoom !== 100) { img.style.maxWidth = "none"; img.style.width = st.zoom + "%"; }
    const body = img || (it.kind === "cell" ? cellCard(it.card) : el("p", { class: "muted" }, "No image: " + (it.reason || "not rendered")));
    return el("figure", { class: "evidence" + (i === st.ev ? " current" : ""), id: "ev-" + i },
      el("figcaption", { class: "evidence-head" }, el("strong", {}, it.doc_role || "Document"), ` · ${where(it)}`, it.side ? ` · side ${it.side}` : "",
        el("br", {}), el("span", { class: "muted" }, it.rel_path || ""), " ", el("span", { class: "muted mono" }, it.sha256 ? "sha256 " + it.sha256.slice(0, 12) : "")),
      el("div", { class: "evidence-body" }, body));
  }

  function renderViewer() {
    const items = st.detail ? st.detail.evidence : [];
    const n = items.length;
    const iconBtn = (label, key, text, fn) => { const b = el("button", { class: "btn btn-icon", type: "button", "aria-label": `${label} ( ${key} )` }, text); b.addEventListener("click", fn); return b; };
    const splitBtn = el("button", { class: "btn", type: "button", "aria-pressed": String(st.split) }, "Split view ", el("kbd", {}, "s"));
    splitBtn.addEventListener("click", () => { st.split = !st.split; renderViewer(); });
    const bar = el("div", { class: "viewer-bar" }, el("strong", {}, n ? `Evidence ${st.ev + 1} of ${n}` : "No evidence"),
      iconBtn("Previous evidence", "[", "‹", () => cycle(-1)), iconBtn("Next evidence", "]", "›", () => cycle(1)),
      el("span", { class: "spacer" }), iconBtn("Zoom out", "-", "−", () => zoom(-25)), el("span", { class: "small muted" }, st.zoom + "%"),
      iconBtn("Zoom in", "+", "+", () => zoom(25)), splitBtn);
    const shown = st.split ? items.map(figure) : n ? [figure(items[st.ev], st.ev)] : [];
    st.viewer.replaceChildren(bar, el("div", { class: "split" + (shown.length < 2 ? " single" : "") },
      shown.length ? shown : stateBox("empty", "This finding has no located evidence")));
    const cur = document.getElementById("ev-" + st.ev);
    if (cur && st.split) cur.scrollIntoView({ block: "nearest" });
  }
  function cycle(d) { const n = st.detail ? st.detail.evidence.length : 0; if (n) { st.ev = (st.ev + d + n) % n; renderViewer(); } }
  function zoom(d) { st.zoom = Math.max(50, Math.min(300, st.zoom + d)); renderViewer(); }

  // ---------- decisions ----------
  async function post(path, body) {
    try { return await api(path, { method: "POST", body: JSON.stringify(body) }); } catch (e) { toast("Not recorded: " + e.message); return null; }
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
    toast(`${f.obs} ${VERB[verdict]} · ` + (r.sandbox ? "sandbox only (the audit log is unchanged)" : "recorded in the audit log"));
    renderList();
    const next = st.shown.findIndex((g, i) => i > st.idx && !g.review_verdict && g.status === "FINDING");
    select(next >= 0 ? next : st.idx);
  }

  async function bulkAccept() {
    if (!st.picked.size || !canDecide()) return;
    const ids = [...st.picked];
    const r = await post("/api/review/bulk", { finding_ids: ids, verdict: "ACCEPT" });
    if (!r) return;
    for (const f of st.rows) if (st.picked.has(f.id)) applyDecision(f, "ACCEPT");
    st.picked.clear();
    toast(`${r.count} findings accepted · ` + (r.sandbox ? "sandbox only" : "recorded in the audit log"));
    renderList(); select(st.idx);
  }

  function dialog(title, fields, onOk) {
    const err = el("p", { class: "state-error small", role: "alert", hidden: "" });
    const ok = el("button", { class: "btn btn-primary", type: "submit" }, "Record");
    const cancel = el("button", { class: "btn", type: "button" }, "Cancel");
    const form = el("form", { method: "dialog" }, el("h2", {}, title), ...fields, err, el("div", { class: "actions" }, ok, cancel));
    const dlg = el("dialog", { class: "panel dialog", "aria-label": title }, form);
    cancel.addEventListener("click", () => dlg.close());
    dlg.addEventListener("close", () => dlg.remove());
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const msg = onOk();
      if (msg) { err.textContent = msg; err.hidden = false; } else dlg.close();
    });
    document.body.append(dlg);
    dlg.showModal();
    return dlg;
  }
  const field = (id, label, input) => el("div", { class: "field" }, el("label", { for: id }, label), input);

  function openReject() {
    if (!canDecide() || !st.shown[st.idx]) return;
    const code = el("select", { id: "rj-code" }, REJECT_CODES.map((c) => el("option", { value: c }, c)));
    const remark = el("textarea", { id: "rj-remark", rows: "3" });
    dialog("Reject " + st.shown[st.idx].obs, [field("rj-code", "Reason", code), field("rj-remark", "Remark (required for Other)", remark)], () => {
      const t = remark.value.trim();
      if (code.value === "Other" && !t) return "Write the reason";
      decide("REJECT", code.value + (t ? ": " + t : ""));
    });
    code.focus();
  }

  function openModify() {
    const f = st.shown[st.idx];
    if (!canDecide() || !f) return;
    const sev = el("select", { id: "md-sev" }, SEVS.map((s) => el("option", { value: s }, s)));
    sev.value = sevOf(f) || "Advisory";
    const text = el("textarea", { id: "md-text", rows: "3" }); text.value = f.message || "";
    const remark = el("textarea", { id: "md-remark", rows: "2" });
    dialog("Modify " + f.obs, [field("md-sev", "Severity", sev), field("md-text", "Observation text", text), field("md-remark", "Remark (required)", remark)], () => {
      const newSev = sev.value !== sevOf(f) ? sev.value : null, newText = text.value.trim() !== (f.message || "") ? text.value.trim() : null;
      if (!newSev && !newText) return "Change the severity or the text";
      if (!remark.value.trim()) return "Write a remark";
      decide("MODIFY", remark.value.trim(), newSev, newText);
    });
    sev.focus();
  }

  function openExports() {
    const final = el("input", { type: "checkbox", id: "ex-final" });
    const links = el("ul", {});
    const fill = () => links.replaceChildren(...[["xlsx", "Observation register (Excel)"], ["docx", "Observation letter (Word)"], ["pdf", "Committee summary (PDF)"],
      ["csv", "Coverage (CSV)"], ["zip", "Evidence pack (ZIP)"], ["html", "Self-contained HTML report"]].map(([f, t]) =>
      el("li", {}, el("a", { href: `/api/runs/${st.run}/export/${f}${final.checked ? "?final=1" : ""}`, download: "" }, t))));
    final.addEventListener("change", fill); fill();
    const dlg = dialog("Exports", [el("p", { class: "small" }, "Every export carries “" + LABEL + "” and the latest officer decisions."),
      el("label", {}, final, " Final: officer-accepted and modified findings only"), links], () => null);
    dlg.querySelector("button[type=submit]").hidden = true;
  }

  function openHelp() {
    const keys = [["j / n", "next finding"], ["k / p", "previous finding"], ["a", "accept"], ["m", "modify severity or text"], ["r", "reject (reason required)"],
      ["x", "select for bulk accept"], ["Shift+A", "accept selected"], ["/", "search"], ["s", "split view"], ["[ ]", "previous / next evidence"],
      ["+ / -", "zoom"], ["e", "exports"], ["?", "this help"]];
    const dlg = dialog("Keyboard shortcuts", [el("dl", { class: "kv" }, keys.flatMap(([k, t]) => [el("dt", {}, el("kbd", {}, k)), el("dd", {}, t)]))], () => null);
    dlg.querySelector("button[type=submit]").hidden = true;
  }

  function onKey(ev) {
    if (!st || !document.body.contains(st.root) || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    const tag = (ev.target.tagName || "").toLowerCase();
    if (["input", "textarea", "select"].includes(tag)) { if (ev.key === "Escape") ev.target.blur(); return; }
    const k = ev.key;
    const act = {
      j: () => select(st.idx + 1), n: () => select(st.idx + 1), ArrowDown: () => select(st.idx + 1),
      k: () => select(st.idx - 1), p: () => select(st.idx - 1), ArrowUp: () => select(st.idx - 1),
      a: () => decide("ACCEPT"), A: bulkAccept, m: openModify, r: openReject,
      x: () => { const f = st.shown[st.idx]; if (f && f.status === "FINDING" && canDecide()) toggle(f.id); },
      "/": () => st.search.focus(), s: () => { st.split = !st.split; renderViewer(); },
      "[": () => cycle(-1), "]": () => cycle(1), "+": () => zoom(25), "=": () => zoom(25), "-": () => zoom(-25),
      e: openExports, "?": openHelp,
    }[k];
    if (act) { ev.preventDefault(); act(); }
  }
  document.addEventListener("keydown", onKey);

  // ---------- view ----------
  window.viewReview = async function (run) {
    runHeader(run);
    show(stateBox("loading", "Loading findings…"));
    let rows;
    try { rows = await api("/api/findings?run=" + run); } catch (e) { return show(stateBox("error", "Could not load findings (" + e.status + ")")); }
    st = { run, rows, shown: [], idx: 0, sev: new Set(SEVS.concat(["nv"])), family: "", status: "", q: "", picked: new Set(),
      detail: null, ev: 0, split: true, zoom: 100, open: new Set() };
    st.search = el("input", { id: "q", type: "search", placeholder: "Search findings  ( / )" });
    st.search.addEventListener("input", () => { st.q = st.search.value; renderList(); select(0); });
    const fam = el("select", { id: "f-fam", "aria-label": "Family" }, el("option", { value: "" }, "All families"),
      [...new Set(rows.map((f) => f.family).filter(Boolean))].sort().map((f) => el("option", { value: f }, f)));
    fam.addEventListener("change", () => { st.family = fam.value; renderList(); select(0); });
    const stat = el("select", { id: "f-st", "aria-label": "Status" }, [["", "All statuses"], ["pending", "Pending"], ["decided", "Decided"], ["nv", "Not verifiable"]]
      .map(([v, t]) => el("option", { value: v }, t)));
    stat.addEventListener("change", () => { st.status = stat.value; renderList(); select(0); });
    st.chips = el("div", { class: "chips", "aria-label": "Severity filter" });
    st.list = el("ul", { class: "list-body", role: "listbox", "aria-label": "Findings sorted by severity and confidence" });
    st.foot = el("div", { class: "list-foot" });
    st.bulkBtn = el("button", { class: "btn btn-accept", type: "button", "aria-label": "Accept selected findings (Shift+A)" });
    st.bulkBtn.addEventListener("click", bulkAccept);
    st.bulkBtn.hidden = !canDecide();
    st.viewer = el("section", { class: "pane pane-viewer", "aria-label": "Source viewer" });
    st.card = el("aside", { class: "pane pane-card", id: "card", "aria-label": "Finding card", tabindex: "-1" });
    const tab = (label, sel, fn) => { const b = el("button", { class: "tab", role: "tab", type: "button", "aria-selected": String(sel) }, label); b.addEventListener("click", fn); return b; };
    st.root = el("div", {},
      el("nav", { class: "tabs", role: "tablist", "aria-label": "Run views" },
        tab("Findings", true, () => {}), tab("Coverage", false, () => { location.hash = `#/coverage/${run}`; }), tab("Agreement", false, () => { location.hash = `#/matrix/${run}`; }), tab("Exports", false, openExports)),
      el("div", { class: "review" },
        el("section", { class: "pane pane-list", "aria-label": "Findings" },
          el("div", { class: "list-head" }, el("label", { class: "sr-only", for: "q" }, "Search findings"), st.search, st.chips,
            el("div", { class: "toolbar-row" }, fam, stat), st.bulkBtn),
          st.list, st.foot),
        st.viewer, st.card));
    show(st.root);
    renderList();
    select(0);
  };
})();
