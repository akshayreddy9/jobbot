// JobBot Helper - runs inside job application pages in YOUR browser.
// It reads the form's questions, asks JobBot (on your laptop) what to type, fills them in, attaches your
// tailored resume, and highlights anything it couldn't answer. It NEVER clicks Submit: you check and submit.
(() => {
  if (window.__jobbotHelper) return;                 // already loaded in this page/frame
  window.__jobbotHelper = true;

  const clean = (t) => (t || "").replace(/\s+/g, " ").trim();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const visible = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const api = (method, path, body, asFile) =>
    new Promise((resolve) => chrome.runtime.sendMessage({ type: "jobbot-api", method, path, body, asFile }, resolve));

  // ---------- reading the form (same rules as JobBot's own Apply: jobbot/apply/fields.py SCAN_JS) ----------
  const byId = (id) => { const el = document.getElementById(id); return el ? el.innerText : ""; };
  function labelOf(el) {
    let t = "";
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = l.innerText; }
    if (!t && el.closest("label")) t = el.closest("label").innerText;
    if (!t && el.getAttribute("aria-labelledby")) t = el.getAttribute("aria-labelledby").split(" ").map(byId).join(" ");
    if (!t) t = el.getAttribute("aria-label") || "";
    if (!t) {
      const box = el.closest(".field, .application-question, fieldset, .form-group, li, .input-wrapper");
      const l = box && box.querySelector("label, legend, .application-label, .label");
      if (l) t = l.innerText;
    }
    if (!t) t = el.placeholder || el.name || "";
    return clean(t);
  }
  function groupLabel(el) {
    const own = el.closest("label") || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'));
    let node = el.parentElement;
    for (let depth = 0; node && depth < 8; depth++, node = node.parentElement) {
      const cands = node.querySelectorAll(":scope > legend, :scope > label, :scope > .application-label, :scope > .label, :scope > div > .application-label, :scope > p, :scope > span");
      for (const c of cands) {
        if (c === own || c.contains(el) || (own && own.contains(c))) continue;
        const t = clean(c.innerText);
        if (t) return t;
      }
    }
    return clean(el.name);
  }
  const isChoiceType = (t) => t === "radio" || t === "checkbox";
  const isCombo = (el) => el.getAttribute("role") === "combobox" || el.hasAttribute("aria-autocomplete") ||
    el.getAttribute("aria-haspopup") === "listbox" || el.classList.contains("select__input");
  const visibleOptions = () => Array.from(document.querySelectorAll("[role=option], .select__option"))
    .filter(visible).map((e) => clean(e.innerText)).filter(Boolean);

  async function scan() {
    const out = [];
    let n = document.querySelectorAll("[data-jobbot-id]").length;
    for (const el of document.querySelectorAll("input, textarea, select")) {
      const type = (el.getAttribute("type") || el.tagName).toLowerCase();
      if (["hidden", "submit", "button", "image", "reset", "search", "password"].includes(type)) continue;
      if (!visible(el) && !["file", "radio", "checkbox"].includes(type)) continue;
      if (el.disabled) continue;
      if (type !== "file" && (el.getAttribute("aria-hidden") === "true" || (el.tabIndex === -1 && !isChoiceType(type)))) continue;
      if (!el.dataset.jobbotId) el.dataset.jobbotId = "ext" + (n++);
      const choice = isChoiceType(type);
      const label = choice ? groupLabel(el) : labelOf(el);
      const combo = isCombo(el) && el.tagName !== "SELECT";
      let options = el.tagName === "SELECT" ? Array.from(el.options).map((o) => clean(o.text)).filter(Boolean) : [];
      if (combo && !el.value) options = await comboOptions(el);    // read the dropdown's choices
      out.push({
        id: el.dataset.jobbotId, tag: el.tagName.toLowerCase(), type: combo ? "combobox" : type,
        name: el.name || "", elid: el.id || "", label, option_label: choice ? labelOf(el) : "",
        required: el.required || el.getAttribute("aria-required") === "true" || /[*✱]\s*$/.test(label),
        value: choice ? (el.checked ? "checked" : "") : type === "file" ? (el.files && el.files.length ? "file" : "") : el.value || "",
        options,
      });
    }
    return out;
  }

  // ---------- typing into the page (works with React forms like Greenhouse's) ----------
  function setValue(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
      : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.dispatchEvent(new Event("blur", { bubbles: true }));
  }
  function openCombo(el) {
    el.focus();
    for (const type of ["mousedown", "mouseup", "click"]) el.dispatchEvent(new MouseEvent(type, { bubbles: true }));
  }
  function closeCombo(el) {
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    el.blur();
  }
  async function comboOptions(el) {
    openCombo(el);
    await sleep(350);
    const opts = visibleOptions();
    closeCombo(el);
    await sleep(100);
    return opts.length <= 300 ? opts : [];
  }
  async function pickCombo(el, value) {
    openCombo(el);
    setValue(el, value.split(",")[0]);                 // type the first part: "Hyderabad, India" -> "Hyderabad"
    await sleep(900);
    const want = value.toLowerCase();
    const options = Array.from(document.querySelectorAll("[role=option], .select__option")).filter(visible);
    const exact = options.find((o) => clean(o.innerText).toLowerCase() === want);
    const close = exact || options.find((o) => clean(o.innerText).toLowerCase().startsWith(want.split(",")[0]));
    if (!close) { closeCombo(el); return false; }
    for (const type of ["mousedown", "mouseup", "click"]) close.dispatchEvent(new MouseEvent(type, { bubbles: true }));
    await sleep(200);
    return true;
  }
  async function attachFile(el, jobId, kind) {
    const f = await api("GET", `/api/extension/file?job_id=${jobId}&kind=${kind}`, null, true);
    if (!f || f.error) return false;
    const bytes = Uint8Array.from(atob(f.base64), (c) => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], f.name, { type: f.type }));
    el.files = dt.files;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  }
  const byJobbotId = (id) => document.querySelector(`[data-jobbot-id="${CSS.escape(id)}"]`);

  async function applyFill(fill, jobId) {
    const el = byJobbotId(fill.id);
    if (!el) return false;
    const v = String(fill.value || "");
    if (fill.type === "file") return attachFile(el, jobId, v === "FILE:cover" ? "cover" : "resume");
    if (fill.type === "combobox") return pickCombo(el, v);
    if (fill.type === "select") {
      const opt = Array.from(el.options).find((o) => clean(o.text).toLowerCase() === v.toLowerCase());
      if (!opt) return false;
      setValue(el, opt.value);
      return true;
    }
    if ((fill.type === "radio" || fill.type === "checkbox") && fill.option_ids.length) {
      if (fill.single_checkbox) {
        if (/^y/i.test(v) && !el.checked) el.click();
        return true;
      }
      const i = fill.options.findIndex((o) => o.toLowerCase() === v.toLowerCase());
      const target = i >= 0 && byJobbotId(fill.option_ids[i]);
      if (!target) return false;
      if (!target.checked) target.click();
      return true;
    }
    setValue(el, v);
    return true;
  }

  // ---------- the panel on the page ----------
  let panel, needYou = [];
  function showPanel(html) {
    if (!panel) {
      panel = document.createElement("div");
      panel.id = "jobbot-helper-panel";
      panel.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:340px;background:#fff;" +
        "color:#1d2330;border:2px solid #2f6fed;border-radius:12px;padding:12px 14px;font:14px/1.45 system-ui,sans-serif;" +
        "box-shadow:0 8px 30px rgba(0,0,0,.25)";
      document.body.appendChild(panel);
    }
    panel.innerHTML = html;
    panel.querySelectorAll("[data-jb]").forEach((b) => b.addEventListener("click", onPanelClick));
  }
  const btn = (act, text, primary) => `<button data-jb="${act}" style="margin:6px 6px 0 0;padding:6px 10px;border-radius:6px;` +
    `cursor:pointer;border:1px solid #2f6fed;${primary ? "background:#2f6fed;color:#fff" : "background:#fff;color:#2f6fed"}">${text}</button>`;
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  async function onPanelClick(e) {
    const act = e.target.dataset.jb;
    if (act === "fill") return fillPage();
    if (act === "close") { panel.remove(); panel = null; return; }
    if (act === "applied") return markApplied();
  }

  async function fillPage() {
    showPanel("<b>🤖 JobBot</b><br>Reading the form and preparing your answers… (a tailored resume can take up to a minute)");
    const ping = await api("GET", "/api/extension/ping");
    if (!ping || ping.error) return showPanel(`<b>🤖 JobBot</b><br>${esc((ping && ping.error) || "JobBot isn't running.")}${btn("close", "Close")}`);
    const fields = await scan();
    if (!fields.length) return showPanel(`<b>🤖 JobBot</b><br>No form found on this page. Open the application form first.${btn("close", "Close")}`);
    const plan = await api("POST", "/api/extension/plan", { url: location.href, fields });
    if (!plan || plan.error) return showPanel(`<b>🤖 JobBot</b><br>${esc((plan && plan.error) || "Something went wrong.")}${btn("close", "Close")}`);
    let filled = 0;
    const failed = [];
    for (const fill of plan.fills) {
      try { (await applyFill(fill, plan.job && plan.job.id)) ? filled++ : failed.push(fill.label); }
      catch (err) { failed.push(fill.label); }
    }
    // Highlight what you still need to do
    document.querySelectorAll("[data-jobbot-need]").forEach((el) => { el.style.outline = ""; el.removeAttribute("data-jobbot-need"); });
    needYou = plan.questions.map((q) => byJobbotId(q.id)).filter(Boolean);
    for (const f of plan.fills.filter((x) => failed.includes(x.label))) { const el = byJobbotId(f.id); if (el) needYou.push(el); }
    needYou.forEach((el) => { el.style.outline = "3px solid #f5b400"; el.setAttribute("data-jobbot-need", "1"); });
    if (needYou[0]) needYou[0].scrollIntoView({ block: "center", behavior: "smooth" });
    const job = plan.job ? `<i>${esc(plan.job.title)} · ${esc(plan.job.company)}</i><br>` : "";
    const resume = plan.resume ? `📎 ${esc(plan.resume.name)} attached<br>` : "";
    showPanel(`<b>🤖 JobBot</b><br>${job}✅ Filled ${filled} field(s). ${resume}` +
      (needYou.length ? `🟡 <b>${needYou.length} need you</b> (outlined in yellow).<br>` : "") +
      (plan.message ? `<small>${esc(plan.message)}</small><br>` : "") +
      `<small>Check every field, solve any captcha, then click the site's own <b>Submit</b> button.</small><br>` +
      `<label style="font-size:12px"><input type="checkbox" id="jobbot-remember"> Remember my answers to the yellow questions</label><br>` +
      btn("applied", "✅ I submitted it — mark as applied", true) + btn("fill", "Fill again") + btn("close", "Close"));
  }

  async function markApplied() {
    const remember = !!(panel && panel.querySelector("#jobbot-remember") && panel.querySelector("#jobbot-remember").checked);
    const answers = {};
    for (const el of needYou) {
      const label = el.type === "radio" || el.type === "checkbox" ? groupLabel(el) : labelOf(el);
      const val = el.tagName === "SELECT" ? clean((el.selectedOptions[0] || {}).text) : el.type === "file" ? "" : el.value;
      if (label && val) answers[label] = val;
    }
    const r = await api("POST", "/api/extension/applied", { url: location.href, answers, remember });
    showPanel(`<b>🤖 JobBot</b><br>${r && r.ok ? `✅ Marked as applied: ${esc(r.job.title)} · ${esc(r.job.company)}`
      : esc((r && r.error) || "Couldn't mark it.")}${btn("close", "Close")}`);
  }

  // Messages from the toolbar popup
  chrome.runtime.onMessage.addListener((msg, _s, reply) => {
    if (msg && msg.type === "jobbot-fill" && document.querySelector("input, textarea, select")) { fillPage(); reply({ ok: true }); }
    if (msg && msg.type === "jobbot-applied") { markApplied(); reply({ ok: true }); }
    return false;
  });

  // On job-board application pages, offer a "Fill with JobBot" button (only where there is a real form)
  function offer() {
    // On this computer (127.0.0.1 / localhost) only the demo form gets the offer, never JobBot's own dashboard
    if (/^(127\.0\.0\.1|localhost)$/.test(location.hostname) && !location.pathname.startsWith("/demo-form/")) return;
    const inputs = Array.from(document.querySelectorAll("input, textarea, select")).filter(visible);
    if (inputs.length >= 3 && !panel) {
      showPanel(`<b>🤖 JobBot</b><br>Fill this application from your JobBot profile?<br>` + btn("fill", "Fill with JobBot", true) + btn("close", "Not now"));
    }
  }
  setTimeout(offer, 1500);
})();
