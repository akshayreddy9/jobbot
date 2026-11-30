// JobBot dashboard - plain JavaScript, no build step.
// Sections: helpers · tabs · today · jobs · resume preview · apply panel · tracker · profile · settings · setup wizard

// =====================================================================
// helpers
// =====================================================================
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/** Call the JobBot API. Throws an Error with a friendly message if something fails. */
async function api(path, options = {}) {
  // "X-JobBot" proves the request comes from this dashboard (other websites can't add it)
  const opts = { ...options, headers: { "X-JobBot": "1" } };
  if (opts.body && !(opts.body instanceof FormData)) {
    opts.headers["Content-Type"] = "application/json";
    if (typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
  }
  let resp;
  try {
    resp = await fetch(path, opts);
  } catch {
    throw new Error("Can't reach JobBot. Is the JobBot window still running?");
  }
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(data.error || `Request failed (${resp.status})`);
    err.kind = data.kind;
    throw err;
  }
  return data;
}

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

let toastTimer;
function toast(message, ok = true) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast " + (ok ? "ok" : "bad");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), ok ? 3500 : 9000);
}

/** Disable a button while an async action runs; show errors as a toast. */
async function busy(button, label, fn) {
  const old = button.textContent;
  button.disabled = true;
  button.textContent = label;
  try { return await fn(); }
  catch (e) { toast(e.message, false); }
  finally { button.disabled = false; button.textContent = old; }
}

function fmtDay(iso) {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  return isNaN(d) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
const abs = (url) => (url && url.startsWith("/") ? location.origin + url : url);
const LABELS = { fit: "Fit", stretch: "Stretch", skip: "Low match" };
const DONE_STAGES = ["applied", "interview", "offer", "rejected", "closed"];
const STAGES = ["new", "ready", "applied", "interview", "offer", "rejected", "closed", "skipped"];
let STATUS = null;
const JOBS = {}; // id -> job card data (filled whenever we load jobs)

// =====================================================================
// tabs
// =====================================================================
const loaders = {
  setup: loadWizard, today: loadToday, jobs: loadJobs, tracker: loadTracker, profile: loadProfile, settings: loadSettings,
  ...(window.EXTRA_LOADERS || {}),   // Outbox, Events (web/features.js)
};

function currentTab() { return (location.hash || "#today").slice(1); }

function showTab() {
  const name = loaders[currentTab()] ? currentTab() : "today";
  $$(".tab").forEach((s) => s.classList.toggle("hidden", s.id !== "tab-" + name));
  $$("#tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === name));
  loaders[name]().catch((e) => toast(e.message, false));
}
window.addEventListener("hashchange", showTab);
function reloadTab() { showTab(); }

async function loadStatus() {
  STATUS = await api("/api/status");
  $("#demo-badge").classList.toggle("hidden", !STATUS.demo);
  $("#ai-pill").textContent = "AI: " + STATUS.ai_provider;
  $("#paths").innerHTML = Object.entries(STATUS.paths).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  if (STATUS.paths.extension && $("#ext-folder")) $("#ext-folder").textContent = STATUS.paths.extension;
  $("#stage-counts").innerHTML = Object.entries(STATUS.counts.stages)
    .map(([stage, n]) => `<div class="card stat"><div class="num">${n}</div><div class="label">${stage}</div></div>`).join("");
  return STATUS;
}

// =====================================================================
// TODAY
// =====================================================================
async function loadToday() {
  const [t, s, j] = await Promise.all([api("/api/today"), loadStatus(), api("/api/jobs")]);
  j.jobs.forEach((x) => (JOBS[x.id] = x));
  $("#today-progress-text").textContent = `${t.applied_today} / ${t.daily_target} applied today`;
  $("#today-progress-bar").style.width = Math.min(100, (100 * t.applied_today) / t.daily_target) + "%";
  $("#today-last-fetch").textContent = s.last_fetch_at ? "Last job fetch: " + fmtDay(s.last_fetch_at) : "No jobs fetched yet";

  $("#today-next").innerHTML = t.do_next.length
    ? t.do_next.map((x) => `
      <div class="item" data-job="${x.id}">
        <div><b>${esc(x.title)}</b><div class="muted">${esc(x.company)} · ${LABELS[x.fit_label]} ${x.fit_score} · ${x.stage === "ready" ? "resume approved ✓" : "posted " + fmtDay(x.posted_at)}</div></div>
        <div class="row" style="margin:0">
          <button class="small" data-act="resume">${x.resume_id ? "Resume" : "Build resume"}</button>
          <button class="small primary" data-act="apply">Apply</button>
        </div>
      </div>`).join("")
    : `<div class="empty">Nothing waiting. <a href="#jobs">Fetch new jobs</a> to find more.</div>`;

  $("#today-followups").innerHTML = t.follow_ups.length
    ? t.follow_ups.map((x) => `
      <div class="item" data-job="${x.id}">
        <div><b>${esc(x.title)}</b><div class="muted">${esc(x.company)} · no update for ${x.days ?? "7+"} days</div></div>
        <div class="row" style="margin:0">
          <button class="small" data-act="stage" data-stage="interview">Got interview</button>
          <button class="small" data-act="stage" data-stage="rejected">Rejected</button>
          <button class="small" data-act="note">Add note</button>
        </div>
      </div>`).join("")
    : `<div class="empty">No follow-ups due.</div>`;
  if (window.loadQueuePanel) await loadQueuePanel();     // apply queue (web/features.js)
}

// =====================================================================
// JOBS
// =====================================================================
let CATEGORY_TITLES = {};   // playbook name -> "Frontend / Web Developer"

async function loadJobs() {
  // All filtering happens on the server, so thousands of saved jobs stay fast
  const params = new URLSearchParams();
  if ($("#jobs-stage").value === "all") params.set("all", "true");
  for (const [key, sel] of [["label", "#jobs-filter"], ["remote", "#jobs-remote"], ["country", "#jobs-country"],
                            ["category", "#jobs-category"], ["q", "#jobs-search"]]) {
    if ($(sel).value) params.set(key, $(sel).value);
  }
  const [{ jobs }, facets] = await Promise.all([api("/api/jobs?" + params), api("/api/jobs-facets")]);
  fillJobFilters(facets);
  jobs.forEach((x) => (JOBS[x.id] = x));
  $("#jobs-count").textContent = `${jobs.length}${jobs.length >= 500 ? "+" : ""} job(s) · ${facets.remote} remote · ${facets.onsite} on-site/hybrid saved`;
  $("#jobs-list").innerHTML = jobs.length ? jobs.map(jobCard).join("")
    : `<div class="card empty">No jobs match. Change the filters above, click <b>Fetch new jobs</b>, or add one manually.</div>`;
}

/** Fill the country / role-type dropdowns with what is in your saved jobs (keeps the current choice). */
function fillJobFilters(f) {
  CATEGORY_TITLES = Object.fromEntries(f.all_categories.map((c) => [c.name, c.title]));
  const fill = (sel, first, entries) => {
    const el = $(sel), keep = el.value;
    el.innerHTML = `<option value="">${first}</option>` + entries.map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join("");
    el.value = entries.some(([v]) => v === keep) ? keep : "";
  };
  fill("#jobs-country", "All countries", Object.entries(f.countries).map(([c, n]) => [c, `${c} (${n})`]));
  fill("#jobs-category", "All role types", Object.entries(f.categories).sort((a, b) => b[1] - a[1])
    .map(([c, n]) => [c, `${CATEGORY_TITLES[c] || c} (${n})`]));
}

function chips(list, cls) {
  return list.slice(0, 12).map((s) => `<span class="chip ${cls}">${esc(s)}</span>`).join("") + (list.length > 12 ? `<span class="chip">+${list.length - 12}</span>` : "");
}

// Resume preview: how the ATS score compares with the 90% target, and why it can't go higher
function atsTargetHtml(r) {
  if (r.best_ats == null) return `<p class="hint">Click <b>Regenerate</b> to aim for an ATS score of ${r.target_ats}%+.</p>`;
  if (r.ats_score >= r.target_ats) return `<p style="color:var(--ok)">✓ Meets the ${r.target_ats}% ATS target.</p>`;
  if (r.best_ats < r.target_ats) {
    return `<div class="hint"><b>${r.best_ats}% is the highest honest score for this job.</b> To reach ${r.target_ats}%,
      the resume would need things that aren't in your profile:
      <div class="chips">${chips(r.blocked_keywords, "bad")}</div>
      JobBot never adds them for you. If one is genuinely true, add it to your <a href="#profile">Profile</a> and click Regenerate.</div>`;
  }
  return `<p class="hint">Below the ${r.target_ats}% target (your profile could reach ${r.best_ats}%). Try <b>Regenerate</b>.</p>`;
}

function jobCard(j) {
  const done = DONE_STAGES.includes(j.stage);
  const where = [j.company, j.location || "Location not listed", j.posted_at ? "posted " + fmtDay(j.posted_at) : "", j.source === "manual" ? "added by you" : ""]
    .filter(Boolean).map(esc).join(" · ");
  // Remote / hybrid / country badges, role type, and credit to the job board it came from
  const reach = j.remote ? (j.worldwide ? "worldwide" : [...(j.countries || []), ...(j.regions || [])].join(", ")) : (j.countries || []).join(", ");
  const badges = [
    j.remote ? `<span class="badge-remote">🌍 Remote${reach ? " · " + esc(reach) : ""}</span>` : "",
    j.hybrid ? `<span class="badge-soft">Hybrid</span>` : "",
    !j.remote && reach ? `<span class="badge-soft">${esc(reach)}</span>` : "",
    j.category ? `<span class="badge-soft">${esc(CATEGORY_TITLES[j.category] || j.category)}</span>` : "",
    j.via ? `<span class="badge-soft">via ${esc(j.via)}</span>` : "",
  ].filter(Boolean).join(" ");
  return `
  <div class="job" data-job="${j.id}">
    <div class="job-head">
      <div>
        <div class="job-title">${esc(j.title)}</div>
        <div class="job-meta">${where} · <span class="stage-tag">${esc(j.stage)}</span></div>
        ${badges ? `<div class="chips">${badges}</div>` : ""}
      </div>
      <div class="score ${j.fit_label}">${j.fit_score}<small>${LABELS[j.fit_label] || ""}</small></div>
    </div>
    ${j.matched_skills.length ? `<div class="chips"><span class="what">You have:</span>${chips(j.matched_skills, "ok")}</div>` : ""}
    ${j.missing_skills.length ? `<div class="chips"><span class="what">Missing:</span>${chips(j.missing_skills, "bad")}</div>` : ""}
    ${(j.warnings || []).length ? `<div class="warn">⚠ ${j.warnings.map(esc).join(" · ")}</div>` : ""}
    <div class="row">
      <button data-act="resume">${j.resume_id ? (j.resume_approved ? "Preview resume ✓" : "Preview resume") : "Build resume"}</button>
      ${done ? "" : `<button class="primary" data-act="apply" title="${j.auto_apply ? "JobBot fills the form in a browser window; you confirm" : "You apply on the site; JobBot gives you the resume + cover note"}">${j.auto_apply ? "Apply" : "Apply (manual)"}</button>`}
      ${done || !j.auto_apply ? "" : j.queued ? `<button disabled title="It will be applied automatically, spread through the day">Queued ✓</button>`
        : `<button data-act="queue" title="Apply automatically later (one at a time, within your hours)">➕ Queue</button>`}
      ${j.stage === "skipped" ? `<button data-act="stage" data-stage="new">Restore</button>` : done ? "" : `<button data-act="stage" data-stage="skipped">Skip</button>`}
      ${done || !j.url ? "" : `<button data-act="mybrowser" title="Opens the form in your normal browser. With the JobBot Helper extension, click 'Fill with JobBot' there. Captchas work normally.">🧩 Apply in my browser</button>`}
      <button data-act="brief" title="Fit, gaps and things to watch out for">Brief</button>
      ${done ? "" : `<button data-act="email" title="Draft an application email to HR with your resume attached">✉ Email HR</button>`}
      ${j.url ? `<a class="button" href="${esc(abs(j.url))}" target="_blank" rel="noopener">Open posting</a>` : ""}
    </div>
  </div>`;
}

$("#jobs-filter").addEventListener("change", () => loadJobs().catch((e) => toast(e.message, false)));
$("#jobs-stage").addEventListener("change", () => loadJobs().catch((e) => toast(e.message, false)));
["#jobs-remote", "#jobs-country", "#jobs-category"].forEach((s) =>
  $(s).addEventListener("change", () => loadJobs().catch((e) => toast(e.message, false))));
let searchTimer;
$("#jobs-search").addEventListener("input", () => {     // search as you type (waits until you pause)
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadJobs().catch((e) => toast(e.message, false)), 350);
});
$("#jobs-add-toggle").addEventListener("click", () => $("#jobs-add").classList.toggle("hidden"));

$("#jobs-fetch").addEventListener("click", (e) =>
  busy(e.target, "Fetching… (a few minutes with many companies)", async () => {
    const r = await api("/api/jobs/fetch", { method: "POST" });
    let msg = r.busy ? "" : `Found ${r.found} jobs: ${r.added} new, ${r.duplicates} already saved, ${r.filtered_out} filtered out.`;
    // Say WHY jobs were filtered out, so it's clear which filter to loosen (Settings → Filters)
    const reasons = Object.entries(r.reasons || {}).slice(0, 4).map(([why, n]) => `• ${n}: ${why}`);
    if (!r.busy && r.filtered_out && reasons.length) msg += "\nFiltered out because:\n" + reasons.join("\n");
    if (!r.busy && r.added === 0 && r.found > 0) msg += "\nTip: loosen the filters in Settings, or add more companies / remote boards.";
    if (r.warnings.length) msg += (msg ? "\n\n" : "") + r.warnings.join("\n");
    toast(msg, !r.busy && (r.warnings.length === 0 || r.added > 0));
    await loadJobs();
  }));

$("#add-save").addEventListener("click", (e) =>
  busy(e.target, "Adding…", async () => {
    const body = { title: $("#add-title").value, company: $("#add-company").value, location: $("#add-location").value,
                   url: $("#add-url").value, description: $("#add-desc").value };
    const r = await api("/api/jobs/manual", { method: "POST", body });
    ["#add-title", "#add-company", "#add-location", "#add-url", "#add-desc"].forEach((s) => ($(s).value = ""));
    $("#jobs-add").classList.add("hidden");
    toast(`Added. Fit score ${r.job.fit_score} (${LABELS[r.job.fit_label]}).`);
    await loadJobs();
  }));

// One click handler for every job button (Jobs, Today and Tracker tabs)
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-act]");
  const holder = btn && btn.closest("[data-job]");
  if (!btn || !holder) return;
  const id = Number(holder.dataset.job);
  const job = JOBS[id] || { id };
  const act = btn.dataset.act;
  if (act === "resume") return openResume(id, job.resume_id ? { resumeId: job.resume_id } : {});
  if (act === "apply") return startApply(job);
  if (act === "stage") {
    return busy(btn, "…", async () => {
      await api(`/api/jobs/${id}/stage`, { method: "POST", body: { stage: btn.dataset.stage } });
      toast(`Moved to ${btn.dataset.stage}`);
      reloadTab();
    });
  }
  if (act === "note") {
    const note = prompt("Add a note (e.g. 'Emailed recruiter', 'Interview on Monday'):");
    if (!note) return;
    return busy(btn, "…", async () => {
      await api(`/api/jobs/${id}/note`, { method: "POST", body: { note } });
      toast("Note saved");
      reloadTab();
    });
  }
  if (act === "history") return toggleHistory(id, holder);
  if (act === "queue") return queueJob(btn, id);          // web/features.js
  if (act === "brief") return openBrief(id);
  if (act === "mybrowser") {
    // Resume first, so the extension can attach it (a tailored resume is built if there isn't one yet)
    if (!job.resume_id) {
      return busy(btn, "Preparing resume…", async () => {
        await api(`/api/jobs/${id}/resume`, { method: "POST", body: {} });
        window.open(abs(job.apply_url || job.url), "_blank", "noopener");
        toast("Opened in a new tab. Click 'Fill with JobBot' on the form (needs the JobBot Helper extension).");
        reloadTab();
      });
    }
    window.open(abs(job.apply_url || job.url), "_blank", "noopener");
    return toast("Opened in a new tab. Click 'Fill with JobBot' on the form (needs the JobBot Helper extension).");
  }
  if (act === "email") return draftEmailForJob(btn, job);
});

// =====================================================================
// RESUME PREVIEW / EDITOR
// =====================================================================
let currentResume = null;

function openModal(title, html) {
  $("#rm-title").textContent = title;
  $("#rm-body").innerHTML = html;
  $("#resume-modal").classList.remove("hidden");
}
function closeModal() {
  $("#resume-modal").classList.add("hidden");
  $("#rm-body").innerHTML = "";
  currentResume = null;
  reloadTab();
}
$("#rm-close").addEventListener("click", closeModal);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#resume-modal").classList.contains("hidden")) closeModal(); });

async function openResume(jobId, opts = {}) {
  const job = JOBS[jobId] || {};
  const title = job.title ? `${job.title} · ${job.company}` : "Resume";
  const useAi = opts.useAi !== false;
  openModal(title, `<div class="loading">${opts.resumeId ? "Loading…" : useAi && STATUS?.ai_provider !== "demo"
    ? "Building your tailored resume with AI…<br>This usually takes 20–90 seconds." : "Building your tailored resume…"}</div>`);
  try {
    const r = opts.resumeId
      ? await api(`/api/resumes/${opts.resumeId}`)
      : await api(`/api/jobs/${jobId}/resume`, { method: "POST", body: { force: !!opts.force, use_ai: useAi } });
    renderResume(r, title);
  } catch (e) {
    $("#rm-body").innerHTML = `<div class="loading"><div>
      <div class="warn">${esc(e.message)}</div>
      <div class="row" style="justify-content:center">
        <button id="rm-retry" class="primary">Try again</button>
        <button id="rm-noai">Build without AI</button>
      </div></div></div>`;
    $("#rm-retry").onclick = () => openResume(jobId, { ...opts, resumeId: null });
    $("#rm-noai").onclick = () => openResume(jobId, { force: true, useAi: false });
  }
}

function renderResume(r, title) {
  currentResume = r;
  const c = r.content;
  const textarea = (cls, value, rows = 3, extra = "") => `<textarea class="${cls}" rows="${rows}" ${extra}>${esc(value)}</textarea>`;
  const entries = (list, key) => list.map((e, i) => `
      <label>${esc(key === "experience" ? `${e.title}, ${e.company}` : e.name)} <span class="muted">(one bullet per line)</span>
        ${textarea(`rm-${key}`, e.bullets.join("\n"), Math.max(3, e.bullets.length + 1), `data-i="${i}"`)}</label>`).join("");
  const answers = Object.entries(r.screening_answers || {}).map(([q, a]) => `
      <label>${esc(q)}${textarea("rm-answer", a, 3, `data-q="${esc(q)}"`)}</label>`).join("");

  $("#rm-body").innerHTML = `
    <iframe class="pdf" title="Resume PDF" src="/api/resumes/${r.id}/pdf?t=${Date.now()}#view=FitH"></iframe>
    <div class="side">
      ${r.outdated ? `<div class="warn">Your profile changed after this resume was made. Click <b>Regenerate</b> to use the new profile.</div>` : ""}
      <div class="row space">
        <div><div class="ats">${r.ats_score}%</div><div class="muted">ATS keyword match · ${r.pages} page(s) · v${r.version} · ${r.used_ai ? "AI-tailored" : "built without AI"}</div></div>
        <div>${r.approved ? `<b style="color:var(--ok)">✓ Approved</b>` : ""}</div>
      </div>
      ${atsTargetHtml(r)}
      ${r.missing_keywords.length ? `<div class="chips"><span class="what">Job keywords not on this resume:</span>${chips(r.missing_keywords, "")}</div>` : ""}
      ${r.missing_skills.length ? `<div class="chips"><span class="what">Missing skills:</span>${chips(r.missing_skills, "bad")}</div>
        <p class="hint">JobBot never adds these for you. If you genuinely have one, add it to your <a href="#profile">Profile</a> and click Regenerate.</p>` : ""}
      ${r.removed_items.length ? `<details class="warn"><summary>The AI tried to add ${r.removed_items.length} thing(s) that aren't in your profile. They were removed.</summary>
        <ul>${r.removed_items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}
      <div class="row">
        <button class="primary" id="rm-approve" ${r.approved ? "disabled" : ""}>${r.approved ? "Approved" : "Approve"}</button>
        <button id="rm-save">Save edits</button>
        <button id="rm-regen">Regenerate</button>
        <button id="rm-noai2">Build without AI</button>
        <a class="button" href="/api/resumes/${r.id}/pdf" target="_blank" rel="noopener">Open PDF</a>
      </div>
      <p class="hint">Saved as: <code>${esc(r.pdf_path)}</code></p>
      <h3>Edit</h3>
      <label>Design
        <select id="rm-template">${["fresher", "experienced", "senior"].map((t) => `<option ${t === c.template ? "selected" : ""}>${t}</option>`).join("")}</select></label>
      <label>Summary${textarea("rm-summary", c.summary, 4)}</label>
      <label>Skills <span class="muted">(comma separated, most relevant first)</span>${textarea("rm-skills", c.skills.join(", "), 3)}</label>
      ${entries(c.experience, "experience")}
      ${entries(c.projects, "projects")}
      <h3>Cover note (max ~150 words)</h3>
      ${textarea("rm-cover", r.cover_note, 8)}
      <h3>Draft answers to common questions</h3>
      ${answers || `<p class="muted">None.</p>`}
    </div>`;

  $("#rm-approve").onclick = (e) => busy(e.target, "Approving…", async () => {
    renderResume(await api(`/api/resumes/${r.id}/approve`, { method: "POST" }), title);
    toast("Approved. The job is now Ready to apply.");
  });
  $("#rm-save").onclick = (e) => busy(e.target, "Saving…", async () => {
    const edits = {
      template: $("#rm-template").value,
      summary: $(".rm-summary").value,
      skills: $(".rm-skills").value,
      experience: $$(".rm-experience").map((t) => ({ bullets: t.value })),
      projects: $$(".rm-projects").map((t) => ({ bullets: t.value })),
      cover_note: $(".rm-cover").value,
      screening_answers: Object.fromEntries($$(".rm-answer").map((t) => [t.dataset.q, t.value])),
    };
    renderResume(await api(`/api/resumes/${r.id}`, { method: "PUT", body: edits }), title);
    toast("Saved and re-rendered. Approve it when you're happy.");
  });
  $("#rm-regen").onclick = () => openResume(r.job_id, { force: true });
  $("#rm-noai2").onclick = () => openResume(r.job_id, { force: true, useAi: false });
}

// =====================================================================
// APPLY PANEL
// =====================================================================
let pollTimer = null;
let panelKey = "";
let lastAppId = null;

async function startApply(job) {
  // Manual sites: open the posting right away (browsers block pop-ups opened later)
  if (!job.auto_apply && job.url) window.open(abs(job.apply_url || job.url), "_blank", "noopener");
  toast(job.resume_id ? "Starting…" : "Building your resume first… (up to a minute)");
  try {
    const app = await api(`/api/jobs/${job.id}/apply`, { method: "POST" });
    if (app.status === "manual") await copyForManual(app, true);
    pollApply();
  } catch (e) {
    toast(e.message, false);
  }
}

async function copyForManual(app, quiet = false) {
  const text = `Resume file: ${app.resume_path}\n\nCover note:\n${app.cover_note || ""}`;
  try {
    await navigator.clipboard.writeText(text);
    if (!quiet) toast("Copied resume path + cover note");
    else toast("Resume path and cover note copied to your clipboard. Apply on the site, then click \"Mark as applied\".");
  } catch {
    toast("Couldn't copy automatically. Use the Copy buttons in the panel.", false);
  }
}

async function pollApply() {
  clearTimeout(pollTimer);
  let app = null;
  try { app = (await api("/api/applications/active")).application; } catch { /* ignore one failed poll */ }
  if (app) {
    lastAppId = app.id;
    renderApplyPanel(app);
    pollTimer = setTimeout(pollApply, 1500);
  } else {
    $("#apply-panel").classList.add("hidden");
    document.title = "JobBot";
    panelKey = "";
    if (lastAppId) {
      const id = lastAppId;
      lastAppId = null;
      try {
        const done = await api(`/api/applications/${id}`);
        if (done.status === "submitted") toast(`Applied to ${done.company} ✓ (screenshot saved)`);
        else if (done.status === "marked_applied") toast(`Marked as applied: ${done.company} ✓`);
        else if (done.status === "failed") toast(done.error || "Applying failed.", false);
        else toast(done.message || "Apply cancelled.", true);
      } catch { /* ignore */ }
      reloadTab();
    }
  }
}

// Statuses where JobBot is waiting for the person. The browser tab title changes so it's easy to notice.
const NEEDS_YOU = ["waiting_user", "ready_to_submit", "check_browser", "code_needed", "login_needed", "captcha_needed", "manual"];

function renderApplyPanel(app) {
  document.title = NEEDS_YOU.includes(app.status) ? "⚠ JobBot needs you" : "JobBot";
  const key = `${app.id}|${app.status}|${app.message}|${app.pending_questions.length}`;
  if (key === panelKey) return; // don't redraw while the user is typing
  panelKey = key;
  const panel = $("#apply-panel");
  panel.classList.remove("hidden");
  const head = `<h2>Applying: ${esc(app.title)} · ${esc(app.company)}</h2>`;
  const cancel = `<button class="danger" data-ap="cancel">Cancel</button>`;
  let body = "";

  switch (app.status) {
    case "waiting_user":
      body = `<p>JobBot filled what it could from your profile. It needs you for these:</p>
        <form id="ap-form">${app.pending_questions.map(questionHtml).join("")}
        <label class="check"><input type="checkbox" id="ap-save"> Remember these answers for future applications</label>
        <div class="row"><button class="primary" type="submit">Fill these in</button>${cancel}</div></form>`;
      break;
    case "ready_to_submit":
      body = `<p>${esc(app.message)}</p><p class="hint">Look through every field in the browser window. You can fix anything there directly.</p>
        <div class="row"><button class="primary" data-ap="confirm">Confirm submit</button>${cancel}</div>`;
      break;
    case "check_browser":
      body = `<p class="warn">${esc(app.message)}</p>
        <p class="hint">Only click "It was submitted" when the site shows its "Thank you / application received" page.</p>
        <div class="row"><button class="primary" data-ap="yes">It was submitted</button><button data-ap="no">It was not submitted</button></div>
        ${normalBrowserHelp(app)}`;
      break;
    case "code_needed":
      body = `<p class="warn">${esc(app.message)}</p>
        <p class="hint">Look in your inbox (and spam) for an email from the company or Greenhouse. JobBot types the code into the form and submits again.</p>
        <label>Code from your email<input id="ap-code" autocomplete="one-time-code" spellcheck="false"></label>
        <div class="row"><button class="primary" data-ap="code">Enter code &amp; submit</button>
        <button data-ap="no">I'll finish in the browser myself</button>${cancel}</div>`;
      break;
    case "captcha_needed":
      body = `<p class="warn">🧩 ${esc(app.message)}</p>
        <p class="hint">This is the site checking that a real person is applying (e.g. "I'm not a robot" or picking pictures).
          Only you can do this part. JobBot never solves these. When you're done, JobBot carries on with no click needed here.</p>
        <div class="row"><button data-ap="no">I'll finish in the browser myself</button>${cancel}</div>
        ${normalBrowserHelp(app)}`;
      break;
    case "login_needed":
      body = `<p class="warn">${esc(app.message)}</p><p class="hint">JobBot never types or stores passwords.</p>
        <div class="row"><button class="primary" data-ap="continue">Continue</button>${cancel}</div>`;
      break;
    case "manual":
      body = `<p>This site can't be filled automatically, so you apply on the site yourself. JobBot opened the posting in a new tab.</p>
        <label>Your tailored resume<input readonly value="${esc(app.resume_path || "")}"></label>
        <label>Cover note<textarea readonly rows="5">${esc(app.cover_note || "")}</textarea></label>
        <div class="row">
          <button data-ap="copy">Copy both</button>
          ${app.apply_url ? `<a class="button" href="${esc(abs(app.apply_url))}" target="_blank" rel="noopener">Open posting again</a>` : ""}
          <button class="primary" data-ap="mark">Mark as applied</button>${cancel}
        </div>`;
      break;
    default: // starting / filling / submitting
      body = `<p>⏳ ${esc(app.message || "Working…")}</p><p class="hint">A browser window opens. Don't close it until JobBot says it's done.</p>
        <div class="row">${cancel}</div>`;
  }
  panel.innerHTML = head + body;
  panel.dataset.app = app.id;
  panel._app = app;
  const form = $("#ap-form");
  if (form) form.addEventListener("submit", submitAnswers);
}

/** When a site keeps asking for captchas (it can tell JobBot's window is automated), the person can finish in
 *  their own browser instead: JobBot copies everything it typed so it can be pasted there. */
function normalBrowserHelp(app) {
  const n = Object.keys(app.filled || {}).length;
  if (!n) return "";
  return `<details class="hint"><summary>Finish in your normal browser instead</summary>
    <p>Your own Chrome/Edge isn't controlled by JobBot, so sites usually accept it straight away. JobBot copies the
      ${n} answer(s) it typed (plus your resume file location) to paste there. Then come back and click
      "It was submitted" or "It was not submitted".</p>
    <div class="row"><button data-ap="open-normal">Open in my normal browser</button><button data-ap="copy-answers">Copy my answers</button></div>
  </details>`;
}

async function copyAnswers(app) {
  const lines = Object.entries(app.filled || {}).map(([label, value]) => `${label}: ${value}`);
  const text = `Resume file: ${app.resume_path || ""}\n\n${lines.join("\n")}\n\nCover note:\n${app.cover_note || ""}`;
  try {
    await navigator.clipboard.writeText(text);
    toast("Your answers, resume location and cover note are copied. Paste them into the form.");
  } catch {
    toast("Couldn't copy automatically. The answers are:\n" + lines.slice(0, 12).join("\n"), false);
  }
}

function questionHtml(q) {
  const req = q.required ? ` <span style="color:var(--bad)">*</span>` : ` <span class="muted">(optional, leave blank to skip)</span>`;
  const note = q.note ? `<div class="hint">${esc(q.note)}</div>` : "";
  let input;
  if (q.kind === "manual") input = "";
  else if (q.kind === "choice") {
    input = `<select name="${esc(q.fid)}"><option value="">${q.required ? "Choose…" : "(leave blank)"}</option>
      ${q.options.map((o) => `<option>${esc(o)}</option>`).join("")}</select>`;
  } else input = `<textarea name="${esc(q.fid)}" rows="2"></textarea>`;
  // Written questions get an "Ideas" button: an angle + your real examples, to write in your own words
  const ideas = q.kind === "text" && q.label.length > 25
    ? `<button type="button" class="small" data-coach="${esc(q.label)}">💡 Ideas from my profile</button><div class="coach-box hint"></div>` : "";
  return `<div class="q"><b>${esc(q.label.replace(/[*✱]\s*$/, ""))}</b>${req}${note}${input}${ideas}</div>`;
}

async function submitAnswers(e) {
  e.preventDefault();
  const app = $("#apply-panel")._app;
  const answers = {};
  let missing = 0;
  for (const q of app.pending_questions) {
    const el = e.target.elements[q.fid];
    if (!el) continue;
    answers[q.fid] = el.value.trim();
    if (q.required && !answers[q.fid]) missing++;
  }
  if (missing && !confirm(`${missing} required question(s) are empty. The form will probably not submit. Continue anyway?`)) return;
  const btn = e.target.querySelector("button[type=submit]");
  await busy(btn, "Sending…", async () => {
    await api(`/api/applications/${app.id}/answers`, { method: "POST", body: { answers, save: $("#ap-save").checked } });
    panelKey = "";
  });
}

$("#apply-panel").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-ap]");
  if (!btn) return;
  const panel = $("#apply-panel");
  const app = panel._app;
  const id = app.id;
  const post = (path, body) => api(`/api/applications/${id}/${path}`, { method: "POST", body: body || {} });
  await busy(btn, "…", async () => {
    switch (btn.dataset.ap) {
      case "cancel": await post("cancel"); break;
      case "confirm": await post("confirm"); break;
      case "code": {
        const code = $("#ap-code").value.trim();
        if (!code) return toast("Type the code from your email first.", false);
        await post("code", { code });
        break;
      }
      case "continue": await post("continue"); break;
      case "yes": await post("resolve", { submitted: true }); break;
      case "no": await post("resolve", { submitted: false }); break;
      case "mark": await post("mark-applied"); break;
      case "copy": await copyForManual(app); return;
      case "copy-answers": await copyAnswers(app); return;
      case "open-normal":
        await copyAnswers(app);
        window.open(abs(app.job_url || app.apply_url), "_blank", "noopener");
        return;
    }
    panelKey = "";
    pollApply();
  });
});

// =====================================================================
// TRACKER
// =====================================================================
async function loadTracker() {
  const [{ jobs }, st] = await Promise.all([api("/api/jobs?all=true"), api("/api/stats"), loadStatus()]);
  jobs.forEach((x) => (JOBS[x.id] = x));
  const order = (j) => ["interview", "offer", "applied", "ready", "new", "rejected", "closed", "skipped"].indexOf(j.stage);
  const rows = jobs.sort((a, b) => order(a) - order(b) || b.fit_score - a.fit_score);
  $("#tracker-table").innerHTML = rows.length ? `<div class="table-wrap"><table>
    <thead><tr><th>Job</th><th>Stage</th><th>Fit</th><th>Notes</th><th></th></tr></thead>
    <tbody>${rows.map((j) => `
      <tr data-job="${j.id}">
        <td><b>${esc(j.title)}</b><div class="muted">${esc(j.company)}${j.location ? " · " + esc(j.location) : ""}</div></td>
        <td><select class="stage-select" aria-label="Stage">${STAGES.map((s) => `<option ${s === j.stage ? "selected" : ""}>${s}</option>`).join("")}</select>
            <div class="muted" style="font-size:12px">since ${fmtDay(j.stage_changed_at)}</div></td>
        <td>${j.fit_score} <span class="muted">${LABELS[j.fit_label] || ""}</span></td>
        <td style="white-space:pre-wrap;max-width:280px">${esc((j.notes || "").split("\n").slice(-2).join("\n"))}</td>
        <td style="white-space:nowrap"><button class="small" data-act="note">+ Note</button> <button class="small" data-act="history">History</button></td>
      </tr>`).join("")}</tbody></table></div>`
    : `<div class="empty">No jobs yet.</div>`;

  $("#stats-cards").innerHTML = [
    ["Applied", st.applied_total], ["Interviews", st.interviews_total], ["Interview rate", st.interview_rate + "%"],
  ].map(([l, n]) => `<div class="card stat"><div class="num">${n}</div><div class="label">${l}</div></div>`).join("");
  const max = Math.max(1, ...st.per_week.map((w) => w.count));
  $("#stats-weeks").innerHTML = st.per_week.map((w) => `
    <div class="bar" title="Week of ${w.week}: ${w.count}"><span class="n">${w.count}</span>
      <div style="height:${(100 * w.count) / max}%"></div><span>${fmtDay(w.week)}</span></div>`).join("");
  const rateTable = (list) => list.length ? `<table><thead><tr><th>Name</th><th>Applied</th><th>Interviews</th><th>Rate</th></tr></thead>
    <tbody>${list.map((x) => `<tr><td>${esc(x.name)}</td><td>${x.applied}</td><td>${x.interviews}</td><td>${x.rate}%</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">No applications yet.</p>`;
  $("#stats-playbook").innerHTML = rateTable(st.by_playbook);
  $("#stats-template").innerHTML = rateTable(st.by_template);
}

$("#tracker-table").addEventListener("change", async (e) => {
  if (!e.target.classList.contains("stage-select")) return;
  const id = e.target.closest("[data-job]").dataset.job;
  try {
    await api(`/api/jobs/${id}/stage`, { method: "POST", body: { stage: e.target.value } });
    toast(`Moved to ${e.target.value}`);
    loadTracker();
  } catch (err) { toast(err.message, false); }
});

async function toggleHistory(id, row) {
  const next = row.nextElementSibling;
  if (next && next.classList.contains("history-row")) return next.remove();
  const job = await api(`/api/jobs/${id}`);
  const tr = document.createElement("tr");
  tr.className = "history-row";
  tr.innerHTML = `<td colspan="5"><ul class="events">${job.events.map((ev) =>
    `<li>${fmtDay(ev.created_at)}: ${esc(ev.message || ev.kind)}</li>`).join("")}</ul></td>`;
  row.after(tr);
}

// =====================================================================
// PROFILE
// =====================================================================
async function loadProfile() {
  const p = await api("/api/profile");
  $("#profile-text").value = p.text;
  $("#profile-version").textContent = "version " + p.version;
  showProblem("#profile-problem", p.problem ? "Problem: " + p.problem : "");
  const { answers } = await api("/api/saved-answers");
  const entries = Object.entries(answers);
  $("#saved-answers").innerHTML = entries.length ? `<table><tbody>${entries.map(([q, a]) => `
      <tr><td>${esc(q)}</td><td><b>${esc(a)}</b></td><td><button class="small danger" data-forget="${esc(q)}">Forget</button></td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">None yet. When you answer a form question and tick "Remember", it shows up here.</p>`;
}

function showProblem(sel, text) {
  $(sel).textContent = text;
  $(sel).classList.toggle("hidden", !text);
}

$("#saved-answers").addEventListener("click", async (e) => {
  const label = e.target.dataset.forget;
  if (!label) return;
  await api("/api/saved-answers/delete", { method: "POST", body: { label } });
  loadProfile();
});

async function saveProfileText(text, problemSel) {
  try {
    const r = await api("/api/profile", { method: "POST", body: { text } });
    showProblem(problemSel, "");
    return r;
  } catch (err) {
    showProblem(problemSel, err.message);
    throw err;
  }
}

$("#profile-save").addEventListener("click", (e) =>
  busy(e.target, "Saving…", async () => {
    const r = await saveProfileText($("#profile-text").value, "#profile-problem");
    $("#profile-version").textContent = "version " + r.version;
    toast(`Profile saved. Re-scored ${r.rescored} job(s).`);
  }));
$("#profile-reload").addEventListener("click", () => loadProfile().catch((e) => toast(e.message, false)));

async function draftFromFile(fileInput) {
  const file = fileInput.files[0];
  if (!file) throw new Error("Choose a PDF, DOCX or TXT file first.");
  const form = new FormData();
  form.append("file", file);
  return (await api("/api/profile/draft", { method: "POST", body: form })).text;
}

$("#profile-draft").addEventListener("click", (e) =>
  busy(e.target, "Reading your resume… (up to a minute)", async () => {
    $("#profile-text").value = await draftFromFile($("#profile-file"));
    showProblem("#profile-problem", "This is a DRAFT. Check every line, fix mistakes, then click Save profile.");
  }));

// Tab key inserts 2 spaces in the YAML editors instead of leaving the box
document.addEventListener("keydown", (e) => {
  if (e.key !== "Tab" || !e.target.classList.contains("code")) return;
  e.preventDefault();
  const t = e.target, s = t.selectionStart;
  t.value = t.value.slice(0, s) + "  " + t.value.slice(t.selectionEnd);
  t.selectionStart = t.selectionEnd = s + 2;
});

// =====================================================================
// SETTINGS
// =====================================================================
const AI_HELP = {
  claude_code: "Uses your Claude Pro/Max plan. Install Claude Code, open a terminal, run <code>claude</code> once and log in.",
  ollama: "Free and private. Install Ollama, then run <code>ollama pull qwen2.5:7b</code> in a terminal. Best with 16 GB RAM.",
  lmstudio: "Free and private. In LM Studio, download a model, then start the server in the Developer tab.",
  openai_compatible: "Any server with an OpenAI-style /v1/chat/completions endpoint.",
  gemini: 'Get a free key at <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a>.',
  groq: 'Get a free key at <a href="https://console.groq.com/keys" target="_blank" rel="noopener">console.groq.com/keys</a>.',
  demo: "A fake AI for trying JobBot out. Resumes are tailored with simple keyword rules instead.",
};

/** Draws the AI settings form (used on the Settings tab and in the setup wizard). */
async function renderAiForm(box) {
  const s = await api("/api/settings/ai");
  box.innerHTML = `
    <label>Which AI should JobBot use?
      <select class="ai-provider">${Object.entries(s.providers).map(([n, p]) => `<option value="${n}">${esc(p.label)}</option>`).join("")}</select></label>
    <p class="hint ai-help"></p>
    <div class="ai-fields"></div>
    <label>Timeout (seconds)<input class="ai-timeout" type="number" min="10" step="10" value="${s.timeout_seconds}"></label>
    <div class="row"><button class="primary ai-save">Save</button><button class="ai-test">Test AI connection</button></div>
    <div class="result hidden ai-result"></div>`;
  const select = $(".ai-provider", box);
  select.value = s.provider;
  const draw = () => {
    const p = s.providers[select.value];
    $(".ai-help", box).innerHTML = AI_HELP[select.value] || "";
    $(".ai-fields", box).innerHTML = p.fields.map((f) => {
      const secret = f.type === "secret";
      const ph = secret ? (f.is_set ? "saved - leave empty to keep it" : "paste your key") : "";
      return `<label>${esc(f.label)}<input data-key="${f.key}" type="${secret ? "password" : "text"}" autocomplete="off" value="${esc(f.value)}" placeholder="${ph}"></label>`;
    }).join("");
  };
  select.addEventListener("change", draw);
  draw();
  const save = async () => {
    const values = {};
    $$(".ai-fields input", box).forEach((i) => (values[i.dataset.key] = i.value));
    await api("/api/settings/ai", { method: "POST", body: { provider: select.value, timeout_seconds: $(".ai-timeout", box).value, values } });
    await loadStatus();
  };
  $(".ai-save", box).onclick = (e) => busy(e.target, "Saving…", async () => { await save(); toast("AI settings saved"); });
  $(".ai-test", box).onclick = (e) => busy(e.target, "Testing… (can take a minute)", async () => {
    const out = $(".ai-result", box);
    out.className = "result hidden ai-result";
    try {
      await save();
      const r = await api("/api/ai/test", { method: "POST" });
      out.className = "result ai-result " + (r.ok ? "ok" : "bad");
      out.textContent = r.ok ? `Connected to ${r.provider} (model: ${r.model}) in ${r.seconds}s.\nAI says: ${r.reply.message || "ok"}`
        : `The AI answered but not as expected: ${JSON.stringify(r.reply)}`;
    } catch (err) {
      out.className = "result bad ai-result";
      out.textContent = err.message;
    }
  });
}

let GENERAL = null;
const lines = (list) => (list || []).join("\n");

async function loadSettings() {
  await Promise.all([renderAiForm($("#settings-ai")), loadStatus()]);
  const [general, facets] = await Promise.all([api("/api/settings/general"), api("/api/jobs-facets")]);
  GENERAL = general;
  for (const [platform, sel] of PLATFORM_BOXES) $(sel).value = lines(GENERAL[platform]);
  $("#set-boards").innerHTML = Object.entries(GENERAL.board_names).map(([b, name]) =>
    `<label class="check"><input type="checkbox" data-board="${b}" ${GENERAL.boards[b] ? "checked" : ""}> ${esc(name)}</label>`).join("");
  $("#set-categories").innerHTML = facets.all_categories.map((c) =>
    `<label class="check"><input type="checkbox" data-category="${c.name}" data-software="${c.software ? 1 : 0}"
      ${GENERAL.categories.includes(c.name) ? "checked" : ""}> ${esc(c.title)}</label>`).join("");
  $$("input[name=remote-mode]").forEach((r) => (r.checked = r.value === GENERAL.remote));
  $("#set-countries").value = lines(GENERAL.countries);
  $("#set-fetch-startup").checked = GENERAL.fetch_on_startup;
  $("#set-titles").value = lines(GENERAL.title_keywords);
  $("#set-locations").value = lines(GENERAL.locations);
  $("#set-exclude").value = lines(GENERAL.exclude_words);
  $("#set-days").value = GENERAL.posted_within_days;
  $("#set-target").value = GENERAL.daily_target;
  $$("input[name=submit-mode]").forEach((r) => (r.checked = r.value === GENERAL.submit_mode));
  await loadEmailSettings();
  if (window.loadExtraSettings) await loadExtraSettings();   // Telegram, queue, outreach, usage (web/features.js)
}

// ----- Email: reading emailed security codes (optional) -----
async function loadEmailSettings() {
  const em = await api("/api/settings/email");
  $("#em-enabled").checked = em.enabled;
  $("#em-address").value = em.address;
  $("#em-server").value = em.imap_server;
  $("#em-password").value = "";
  $("#em-password").placeholder = em.password_set ? "saved (type to replace)" : "16-letter app password";
}

const saveEmail = (extra) => api("/api/settings/email", { method: "POST", body: {
  enabled: $("#em-enabled").checked, address: $("#em-address").value, imap_server: $("#em-server").value,
  app_password: $("#em-password").value, ...(extra || {}),
} });

$("#em-save").addEventListener("click", (e) =>
  busy(e.target, "Saving…", async () => { await saveEmail(); toast("Email settings saved"); await loadEmailSettings(); }));

$("#em-test").addEventListener("click", (e) =>
  busy(e.target, "Testing…", async () => {
    if ($("#em-password").value) await saveEmail();   // test what was just typed
    const r = await api("/api/email/test", { method: "POST", body: {} });
    toast(r.message);
    await loadEmailSettings();
  }));

$("#em-forget").addEventListener("click", (e) => {
  if (!confirm("Remove the saved app password from this computer? Reading codes will be turned off.")) return;
  busy(e.target, "…", async () => { await saveEmail({ forget_password: true }); toast("App password removed"); await loadEmailSettings(); });
});

// Settings boxes for each company hiring platform
const PLATFORM_BOXES = [["greenhouse", "#set-gh"], ["lever", "#set-lever"], ["ashby", "#set-ashby"],
                        ["smartrecruiters", "#set-smartrecruiters"], ["workable", "#set-workable"], ["recruitee", "#set-recruitee"]];

function generalSettingsBody() {
  return {
    ...Object.fromEntries(PLATFORM_BOXES.map(([platform, sel]) => [platform, $(sel).value])),
    boards: Object.fromEntries($$("[data-board]").map((c) => [c.dataset.board, c.checked])),
    categories: $$("[data-category]").filter((c) => c.checked).map((c) => c.dataset.category),
    remote: ($("input[name=remote-mode]:checked") || {}).value || "include",
    countries: $("#set-countries").value,
    fetch_on_startup: $("#set-fetch-startup").checked,
    title_keywords: $("#set-titles").value, locations: $("#set-locations").value, exclude_words: $("#set-exclude").value,
    posted_within_days: $("#set-days").value, daily_target: $("#set-target").value,
    submit_mode: ($("input[name=submit-mode]:checked") || {}).value || "confirm",
  };
}

$("#set-save").addEventListener("click", (e) =>
  busy(e.target, "Saving…", async () => {
    await api("/api/settings/general", { method: "POST", body: generalSettingsBody() });
    toast("Settings saved. Click Fetch new jobs on the Jobs tab to use them.");
    await loadSettings();
  }));

$("#set-add-directory").addEventListener("click", (e) =>
  busy(e.target, "Adding…", async () => {
    await api("/api/settings/general", { method: "POST", body: generalSettingsBody() });   // keep unsaved edits
    const r = await api("/api/sources/add-directory", { method: "POST" });
    toast(`Added ${r.added} companies (${r.total} in the verified list). Click Fetch new jobs on the Jobs tab.`);
    await loadSettings();
  }));

$("#cat-all-software").addEventListener("click", () =>
  $$("[data-category]").forEach((c) => (c.checked = c.dataset.software === "1")));
$("#cat-clear").addEventListener("click", () => $$("[data-category]").forEach((c) => (c.checked = false)));

// =====================================================================
// SETUP WIZARD (first run)
// =====================================================================
function wizardGo(step) {
  $$(".wizard").forEach((w) => w.classList.toggle("hidden", w.dataset.step !== String(step)));
  $$("#wizard-steps li").forEach((li) => li.classList.toggle("active", li.dataset.step === String(step)));
  if (step === 2 && !$("#wiz-profile").value) api("/api/profile").then((p) => ($("#wiz-profile").value = p.text));
  if (step === 3) renderAiForm($("#wiz-ai")).catch((e) => toast(e.message, false));
  if (step === 4) api("/api/settings/general").then((g) => { GENERAL = g; $("#wiz-gh").value = lines(g.greenhouse); $("#wiz-lever").value = lines(g.lever); });
}

async function loadWizard() {
  await loadStatus();
  $("#wiz-ai-name").textContent = STATUS.ai_provider;
  wizardGo(1);
}

document.addEventListener("click", (e) => {
  const go = e.target.closest("[data-wiz-go]");
  if (go) wizardGo(Number(go.dataset.wizGo));
});

$("#wiz-upload").addEventListener("click", (e) =>
  busy(e.target, "Reading your resume… (up to a minute)", async () => {
    $("#wiz-profile").value = await draftFromFile($("#wiz-file"));
    showProblem("#wiz-profile-problem", "This is a DRAFT made by the AI. Check every line before saving.");
    wizardGo(2);
  }));

$("#wiz-save-profile").addEventListener("click", (e) =>
  busy(e.target, "Saving…", async () => {
    await saveProfileText($("#wiz-profile").value, "#wiz-profile-problem");
    toast("Profile saved");
    wizardGo(3);
  }));

$("#wiz-finish").addEventListener("click", (e) =>
  busy(e.target, "Saving…", async () => {
    const g = GENERAL || (await api("/api/settings/general"));
    const withBoards = $("#wiz-directory").checked
      ? { boards: Object.fromEntries(Object.keys(g.board_names || {}).map((b) => [b, true])) } : {};
    await api("/api/settings/general", { method: "POST", body: { ...g, greenhouse: $("#wiz-gh").value, lever: $("#wiz-lever").value, ...withBoards } });
    if ($("#wiz-directory").checked) await api("/api/sources/add-directory", { method: "POST" });
    await api("/api/setup/done", { method: "POST" });
    toast("All set! Click \"Fetch new jobs\" to find your first matches.");
    location.hash = "#jobs";
  }));

// =====================================================================
// start
// =====================================================================
(async function start() {
  try {
    await loadStatus();
    if (!STATUS.setup_done && !location.hash) location.hash = "#setup";
  } catch (e) {
    toast(e.message, false);
  }
  showTab();
  pollApply();
})();
