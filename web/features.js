// JobBot dashboard - extra features: apply queue, job brief, written-question coach, Outbox, Events,
// and the Settings cards for Telegram, automation and AI usage.
// This file is loaded BEFORE app.js and uses app.js helpers ($, api, esc, toast, busy, openModal, JOBS...)
// only when its functions run, never while loading.

window.EXTRA_LOADERS = { outbox: () => loadOutbox(), events: () => loadEvents() };

// =====================================================================
// APPLY QUEUE (Today tab + ➕ Queue buttons)
// =====================================================================
async function queueJob(btn, id) {
  return busy(btn, "…", async () => {
    await api(`/api/queue/${id}`, { method: "POST" });
    toast("Queued. JobBot applies to queued jobs one at a time, within your hours (see the Today tab).");
    reloadTab();
  });
}

async function loadQueuePanel() {
  const q = await api("/api/queue");
  const s = q.status;
  const pause = $("#queue-pause");
  pause.textContent = s.paused ? "▶ Resume queue" : "⏸ Pause queue";
  pause.dataset.paused = s.paused ? "1" : "0";
  $("#queue-status").textContent = `${s.queued} waiting · ${s.started_today}/${s.max_per_day} started today · applies ${s.hours}`
    + (s.queued && q.waiting_reason ? ` · next: ${q.waiting_reason}` : "");
  const icon = { queued: "⏳", running: "🔄", done: "✅", failed: "⚠️", removed: "✖" };
  const items = q.items.filter((it) => it.status !== "removed").slice(0, 15);
  $("#queue-list").innerHTML = items.length ? items.map((it) => `
    <div class="item">
      <div><b>${esc(it.title)}</b><div class="muted">${esc(it.company)} · ${icon[it.status] || ""} ${esc(it.status)}
        ${it.note ? " · " + esc(it.note) : ""}</div></div>
      ${it.status === "queued" ? `<button class="small" data-unqueue="${it.job_id}">Remove</button>` : ""}
    </div>`).join("")
    : `<div class="empty">Nothing queued. Use <b>➕ Queue</b> on a job card.</div>`;
}

// =====================================================================
// JOB BRIEF
// =====================================================================
async function openBrief(id, aiPitch = false) {
  const job = JOBS[id] || {};
  openModal(`Brief · ${job.title || "Job"} · ${job.company || ""}`, `<div class="loading">Reading the posting…</div>`);
  try {
    const b = await api(`/api/jobs/${id}/brief${aiPitch ? "?ai_pitch=true" : ""}`);
    $("#rm-body").innerHTML = `<div class="side" style="grid-column:1/-1">${briefHtml(b)}</div>`;
    const btn = $("#brief-ai");
    if (btn) btn.onclick = () => openBrief(id, true);
  } catch (e) {
    $("#rm-body").innerHTML = `<div class="loading"><div class="warn">${esc(e.message)}</div></div>`;
  }
}

function briefHtml(b) {
  const list = (items) => items.map((x) => `<li>${esc(x)}</li>`).join("");
  return `
    <p><b>${esc(b.title)}</b> · ${esc(b.company)}${b.location ? " · " + esc(b.location) : ""}</p>
    <p>Fit <b>${b.fit_score}</b> (${esc(b.fit_label)}) · level: ${esc(b.level)}</p>
    <p>${esc(b.experience)}</p>
    ${b.you_have.length ? `<div class="chips"><span class="what">You have:</span>${chips(b.you_have, "ok")}</div>` : ""}
    ${b.gaps.length ? `<div class="chips"><span class="what">Gaps:</span>${chips(b.gaps, "bad")}</div>` : ""}
    ${b.watch_out.length ? `<h3>Watch out for</h3><ul>${b.watch_out.map((w) => `<li><b>${esc(w.label)}:</b> ${esc(w.text)}</li>`).join("")}</ul>` : ""}
    <h3>How to pitch yourself</h3>
    ${b.pitch ? `<p>${esc(b.pitch)}</p>` : `<p class="hint">Ask the AI for a short pitch using only your real skills.</p>`}
    ${b.prepare.length ? `<h3>Revise before an interview</h3><ul>${list(b.prepare)}</ul>` : ""}
    ${b.pitch ? "" : `<button id="brief-ai">✨ Suggest a pitch (AI)</button>`}`;
}

// =====================================================================
// WRITTEN-QUESTION COACH (💡 button in the apply panel)
// =====================================================================
async function coachQuestion(btn) {
  const box = btn.nextElementSibling;
  const app = $("#apply-panel")._app || {};
  await busy(btn, "Thinking…", async () => {
    const c = await api("/api/coach", { method: "POST", body: { question: btn.dataset.coach, job_id: app.job_id } });
    box.innerHTML = `
      ${c.angle ? `<p><b>Angle:</b> ${esc(c.angle)}</p>` : ""}
      ${c.facts.length ? `<p><b>Your real examples:</b></p><ul>${c.facts.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : ""}
      ${c.example ? `<p><b>Example</b> (rewrite it in your own words): ${esc(c.example)}</p>` : ""}
      ${c.avoid.length ? `<p><b>Avoid:</b> ${c.avoid.map(esc).join("; ")}</p>` : ""}`;
  });
}

// =====================================================================
// OUTBOX
// =====================================================================
async function draftEmailForJob(btn, job) {
  let to = (job.hr_emails || [])[0] || "";
  to = prompt(to ? "Send the application email to this address? (you can change it)" :
                   "No email address in the posting. Type the HR / recruiter email address:", to);
  if (!to) return;
  return busy(btn, "Drafting…", async () => {
    await api(`/api/jobs/${job.id}/email`, { method: "POST", body: { to } });
    toast("Draft ready in the Outbox. Check it, then click Send.");
    location.hash = "#outbox";
  });
}

async function loadOutbox() {
  const o = await api("/api/outbox");
  const warn = !o.login_set ? "Set up your email address and app password in Settings → Email first."
    : !o.enabled ? "Sending is turned off. Turn it on in Settings → Apply queue & automatic work → Outbox." : "";
  $("#outbox-warn").textContent = warn;
  $("#outbox-warn").classList.toggle("hidden", !warn);
  const c = o.summary.counts;
  $("#outbox-summary").textContent = `${c.draft || 0} draft(s) · ${o.summary.sent_today}/${o.max_per_day} sent today · ` +
    `${(c.sent || 0) + (c.replied || 0)} sent in total · ${c.replied || 0} replied`;
  const items = o.items.filter((m) => m.status !== "discarded");
  $("#outbox-list").innerHTML = items.length ? items.map(outboxItem).join("")
    : `<div class="card empty">No emails yet. Use <b>✉ Email HR</b> on a job card.</div>`;
}

function outboxItem(m) {
  const about = m.title ? `${esc(m.title)} · ${esc(m.company || "")}` : "";
  if (m.status !== "draft") {
    const badge = { sent: "📤 sent", replied: "📬 replied", failed: "⚠️ failed" }[m.status] || m.status;
    return `<div class="card"><b>${badge}</b> · ${m.kind === "followup" ? "follow-up" : "application"} to ${esc(m.to_addr)}
      <div class="muted">${about} · ${fmtDay(m.sent_at)}${m.replied_at ? " · reply " + fmtDay(m.replied_at) : ""}</div>
      <div class="muted">${esc(m.subject)}</div></div>`;
  }
  return `
  <div class="card" data-mail="${m.id}">
    <div class="row space"><b>✉️ ${m.kind === "followup" ? "Follow-up draft" : "Draft"}</b><span class="muted">${about}</span></div>
    ${m.error ? `<div class="warn">${esc(m.error)}</div>` : ""}
    <label>To<input class="m-to" value="${esc(m.to_addr)}"></label>
    <label>Subject<input class="m-subject" value="${esc(m.subject)}"></label>
    <label>Message<textarea class="m-body" rows="9">${esc(m.body)}</textarea></label>
    ${m.attach_path ? `<p class="hint">📎 ${esc(m.attach_path.split(/[\\/]/).pop())}</p>` : ""}
    <div class="row">
      <button class="primary" data-mail-act="send">📤 Send</button>
      <button data-mail-act="save">Save changes</button>
      <button class="danger" data-mail-act="discard">Discard</button>
    </div>
  </div>`;
}

async function mailAction(btn) {
  const card = btn.closest("[data-mail]");
  const id = card.dataset.mail;
  const edits = { to_addr: $(".m-to", card).value, subject: $(".m-subject", card).value, body: $(".m-body", card).value };
  const act = btn.dataset.mailAct;
  await busy(btn, act === "send" ? "Sending…" : "…", async () => {
    if (act === "discard") {
      if (!confirm("Discard this draft?")) return;
      await api(`/api/outbox/${id}/discard`, { method: "POST" });
      toast("Discarded");
    } else {
      await api(`/api/outbox/${id}`, { method: "PUT", body: edits });     // save edits first
      if (act === "send") {
        await api(`/api/outbox/${id}/send`, { method: "POST" });
        toast("Sent ✓ The job is marked as applied.");
      } else toast("Saved");
    }
    await loadOutbox();
  });
}

// =====================================================================
// EVENTS
// =====================================================================
async function loadEvents() {
  const { items } = await api(`/api/events?when=${$("#events-when").value}`);
  const icon = { hackathon: "💻", "walk-in": "🚶", event: "📅" };
  $("#events-list").innerHTML = items.length ? items.map((e) => `
    <div class="item">
      <div>${icon[e.kind] || "📅"} <b>${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title)}</a>` : esc(e.title)}</b>
        <div class="muted">${esc(e.starts_on || "date not set")}${e.organizer ? " · " + esc(e.organizer) : ""}${e.location ? " · " + esc(e.location) : ""}
          · ${esc(e.kind)}${e.source !== "manual" ? " · from feed" : ""}</div>
        ${e.notes ? `<div class="hint">${esc(e.notes.slice(0, 220))}</div>` : ""}</div>
      <button class="small danger" data-event-del="${e.id}">Delete</button>
    </div>`).join("")
    : `<div class="empty">No events here. Add one, or add RSS feeds in Settings.</div>`;
}

// =====================================================================
// SETTINGS: Telegram, automation, AI usage
// =====================================================================
async function loadExtraSettings() {
  const [tg, au, us] = await Promise.all([api("/api/settings/telegram"), api("/api/settings/automation"), api("/api/usage")]);
  $("#tg-enabled").checked = tg.enabled;
  $("#tg-token").value = "";
  $("#tg-token").placeholder = tg.token_set ? "saved - leave empty to keep it" : "123456789:ABC…";
  $("#tg-digest").value = tg.digest_time;
  $("#tg-newjobs").checked = tg.notify_new_jobs;
  const st = $("#tg-state");
  st.classList.remove("hidden");
  if (tg.running && tg.paired) { st.className = "result ok"; st.textContent = `✅ @${tg.username} is running and your phone is paired.`; }
  else if (tg.running) {
    st.className = "result ok";
    st.textContent = `Bot @${tg.username} is running. Now open it in Telegram and send:  /start ${tg.pair_code}`;
  } else if (tg.enabled) { st.className = "result bad"; st.textContent = "The bot isn't running. Check the token and your internet, then Save again."; }
  else st.classList.add("hidden");

  const q = au.queue || {}, s = au.schedule || {}, o = au.outreach || {}, p = au.power || {};
  $("#au-max").value = q.max_per_day ?? 20;
  $("#au-gap").value = q.min_gap_minutes ?? 10;
  $("#au-start").value = q.start_hour ?? 9;
  $("#au-end").value = q.end_hour ?? 21;
  $$("input[name=au-mode]").forEach((r) => (r.checked = r.value === (q.submit_mode || "confirm")));
  $("#au-fetch").value = s.fetch_every_hours ?? 4;
  $("#au-prepare").value = s.auto_prepare_resumes ?? 3;
  $("#au-awake").checked = p.keep_awake !== false;
  $("#au-battery").value = p.low_battery_percent ?? 20;
  $("#au-out-enabled").checked = !!o.enabled;
  $("#au-out-replies").checked = o.check_replies !== false;
  $("#au-out-max").value = o.max_per_day ?? 15;
  $("#au-out-follow").value = o.followup_after_days ?? 7;
  $("#au-out-smtp").value = o.smtp_server || "smtp.gmail.com";
  $("#au-feeds").value = ((au.events || {}).feeds || []).join("\n");

  const row = (title, list) => list.length ? list.map((r) => `<tr><td>${title}</td><td>${esc(r.provider)}</td><td>${r.calls}</td>
      <td>${r.failed || 0}</td><td>${r.tokens_in ? Math.round(r.tokens_in / 1000) + "k / " + Math.round((r.tokens_out || 0) / 1000) + "k" : "-"}</td>
      <td>${r.cost_usd ? "$" + Number(r.cost_usd).toFixed(2) : "-"}</td></tr>`).join("")
    : `<tr><td>${title}</td><td colspan="5" class="muted">no AI calls</td></tr>`;
  $("#usage-table").innerHTML = `<div class="table-wrap"><table><thead><tr><th>When</th><th>AI</th><th>Calls</th><th>Failed</th>
    <th>Tokens in / out</th><th>Cost</th></tr></thead><tbody>${row("Today", us.today)}${row("Last 7 days", us.last_7_days)}
    ${row("This month", us.this_month)}</tbody></table></div>
    <p class="hint">Claude Pro/Max plan limits are only shown by Claude itself (/usage in Claude Code). Cost appears only when the provider reports it.</p>`;
}

async function saveTelegram(extra = {}) {
  await api("/api/settings/telegram", { method: "POST", body: {
    enabled: $("#tg-enabled").checked, bot_token: $("#tg-token").value, digest_time: $("#tg-digest").value,
    notify_new_jobs: $("#tg-newjobs").checked, ...extra } });
  await loadExtraSettings();
}

// =====================================================================
// wiring (runs once the page and app.js are loaded)
// =====================================================================
document.addEventListener("DOMContentLoaded", () => {
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t.dataset.unqueue) {
      return busy(t, "…", async () => { await api(`/api/queue/${t.dataset.unqueue}/remove`, { method: "POST" }); await loadQueuePanel(); });
    }
    if (t.dataset.coach !== undefined && t.closest("#apply-panel")) return coachQuestion(t);
    if (t.dataset.mailAct) return mailAction(t);
    if (t.dataset.eventDel) {
      return busy(t, "…", async () => { await api(`/api/events/${t.dataset.eventDel}/delete`, { method: "POST" }); await loadEvents(); });
    }
  });

  $("#queue-pause").addEventListener("click", (e) => busy(e.target, "…", async () => {
    await api("/api/queue-pause", { method: "POST", body: { paused: e.target.dataset.paused !== "1" } });
    await loadQueuePanel();
  }));

  $("#outbox-check").addEventListener("click", (e) => busy(e.target, "Checking…", async () => {
    const r = await api("/api/outbox-check", { method: "POST" });
    toast(`${r.followups_drafted} follow-up(s) drafted · ${r.replies} new reply(ies)`);
    await loadOutbox();
  }));

  $("#events-when").addEventListener("change", () => loadEvents().catch((err) => toast(err.message, false)));
  $("#events-add-toggle").addEventListener("click", () => $("#events-add").classList.toggle("hidden"));
  $("#events-refresh").addEventListener("click", (e) => busy(e.target, "Reading feeds…", async () => {
    const r = await api("/api/events-refresh", { method: "POST" });
    toast(`${r.added} new event(s)` + (r.warnings.length ? "\n" + r.warnings.join("\n") : ""), !r.warnings.length);
    await loadEvents();
  }));
  $("#ev-save").addEventListener("click", (e) => busy(e.target, "Adding…", async () => {
    await api("/api/events", { method: "POST", body: {
      title: $("#ev-title").value, kind: $("#ev-kind").value, starts_on: $("#ev-date").value, organizer: $("#ev-org").value,
      location: $("#ev-location").value, url: $("#ev-url").value, notes: $("#ev-notes").value } });
    ["#ev-title", "#ev-date", "#ev-org", "#ev-location", "#ev-url", "#ev-notes"].forEach((s) => ($(s).value = ""));
    $("#events-add").classList.add("hidden");
    toast("Event added");
    await loadEvents();
  }));

  $("#tg-save").addEventListener("click", (e) => busy(e.target, "Saving…", async () => { await saveTelegram(); toast("Telegram settings saved"); }));
  $("#tg-unpair").addEventListener("click", (e) => {
    if (!confirm("Unpair your phone? You'll need to send a new pairing code to use the bot again.")) return;
    busy(e.target, "…", async () => { await saveTelegram({ unpair: true }); toast("Phone unpaired"); });
  });
  $("#tg-test").addEventListener("click", (e) => busy(e.target, "Sending…", async () => {
    const r = await api("/api/telegram/test", { method: "POST" });
    toast(r.message);
  }));

  $("#au-save").addEventListener("click", (e) => busy(e.target, "Saving…", async () => {
    await api("/api/settings/automation", { method: "POST", body: {
      queue: { max_per_day: $("#au-max").value, min_gap_minutes: $("#au-gap").value, start_hour: $("#au-start").value,
               end_hour: $("#au-end").value, submit_mode: ($("input[name=au-mode]:checked") || {}).value },
      schedule: { fetch_every_hours: $("#au-fetch").value, auto_prepare_resumes: $("#au-prepare").value },
      outreach: { enabled: $("#au-out-enabled").checked, check_replies: $("#au-out-replies").checked,
                  max_per_day: $("#au-out-max").value, followup_after_days: $("#au-out-follow").value, smtp_server: $("#au-out-smtp").value },
      events: { feeds: $("#au-feeds").value },
      power: { keep_awake: $("#au-awake").checked, low_battery_percent: $("#au-battery").value },
    } });
    toast("Saved");
    await loadExtraSettings();
  }));
});
