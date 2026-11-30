"""Reading application forms and deciding what to type in each field.

We find each field's *label text* (what a human reads, e.g. "First Name *") and match it
with simple rules against the profile. Anything we can't answer from the profile becomes a
question for the user (hard rule 4: pause instead of guessing).
"""
import re

import yaml

from .. import paths

# Runs inside the web page. Tags every visible field with data-jobbot-id and returns its label text.
SCAN_JS = r"""
(prefix) => {
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  const byId = (id) => { const el = document.getElementById(id); return el ? el.innerText : ''; };
  const labelOf = (el) => {
    let t = '';
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = l.innerText; }
    if (!t && el.closest('label')) t = el.closest('label').innerText;
    if (!t && el.getAttribute('aria-labelledby')) t = el.getAttribute('aria-labelledby').split(' ').map(byId).join(' ');
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) {
      const box = el.closest('.field, .application-question, fieldset, .form-group, li, .input-wrapper');
      const l = box && box.querySelector('label, legend, .application-label, .label');
      if (l) t = l.innerText;
    }
    if (!t) t = el.placeholder || el.name || '';
    return clean(t);
  };
  // The question text for a group of radio buttons / checkboxes: walk up from the input until we
  // find a heading-like element that is NOT the option's own label (e.g. "Yes").
  const groupLabel = (el) => {
    const own = el.closest('label') || (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]'));
    let node = el.parentElement;
    for (let depth = 0; node && depth < 8; depth++, node = node.parentElement) {
      const cands = node.querySelectorAll(':scope > legend, :scope > label, :scope > .application-label, :scope > .label, :scope > div > .application-label, :scope > p, :scope > span');
      for (const c of cands) {
        if (c === own || c.contains(el) || (own && own.contains(c))) continue;
        const t = clean(c.innerText);
        if (t) return t;
      }
    }
    return clean(el.name);
  };
  const isChoiceType = (t) => t === 'radio' || t === 'checkbox';
  const out = [];
  // Continue numbering after fields tagged in an earlier scan, so ids never repeat
  let n = document.querySelectorAll('[data-jobbot-id]').length;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    const visible = !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    // File/radio/checkbox inputs are often hidden behind a nicer-looking button
    if (!visible && !['file', 'radio', 'checkbox'].includes(type)) continue;
    if (el.disabled) continue;
    // Helper inputs that sites hide from people (e.g. behind custom dropdowns) are not real questions
    if (type !== 'file' && (el.getAttribute('aria-hidden') === 'true' || (el.tabIndex === -1 && !isChoiceType(type)))) continue;
    if (!el.dataset.jobbotId) el.dataset.jobbotId = prefix + (n++);
    const isChoice = isChoiceType(type);
    const label = isChoice ? groupLabel(el) : labelOf(el);
    const own = isChoice ? labelOf(el) : '';
    // Searchable dropdowns (e.g. Greenhouse "Country", "School") are text boxes with a pop-up list
    const combo = el.getAttribute('role') === 'combobox' || el.hasAttribute('aria-autocomplete') ||
                  el.getAttribute('aria-haspopup') === 'listbox' || el.classList.contains('select__input');
    out.push({
      id: el.dataset.jobbotId,
      tag: el.tagName.toLowerCase(),
      type: combo && el.tagName !== 'SELECT' ? 'combobox' : type,
      name: el.name || '',
      elid: el.id || '',
      label: label,
      option_label: own,
      required: el.required || el.getAttribute('aria-required') === 'true' || /[*✱]\s*$/.test(label),
      value: isChoice ? (el.checked ? 'checked' : '') : (type === 'file' ? (el.files && el.files.length ? 'file' : '') : (el.value || '')),
      options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => clean(o.text)).filter(t => t) : [],
    });
  }
  const hasPassword = !!Array.from(document.querySelectorAll('input[type=password]')).find(e => e.offsetWidth || e.offsetHeight);
  return { fields: out, hasPassword };
}
"""

VOLUNTARY = re.compile(r"gender|race|ethnic|veteran|disabilit|hispanic|latino|pronoun|sexual orientation|transgender")

# Labels that are yes/no style questions ("Are you subject to ... your current employer?").
# Those must never be answered with a profile fact such as a company name or a city.
QUESTION_START = re.compile(r"^(are|do|does|did|have|has|had|will|would|is|was|were|can|could|should)\b")

# Runs inside the page: the choices currently shown in an open dropdown list (visible ones only,
# because some sites keep other hidden lists, e.g. phone country codes, on the page).
VISIBLE_OPTIONS_JS = r"""
() => Array.from(document.querySelectorAll('[role=option], .select__option'))
  .filter(e => e.offsetWidth || e.offsetHeight || e.getClientRects().length)
  .map(e => (e.innerText || '').replace(/\s+/g, ' ').trim())
  .filter(t => t)
"""

# Runs inside the page after Submit: finds a box asking for a code that was emailed to the user
# (Greenhouse sends an 8-character "security code"). Tags the boxes and returns how many there are.
CODE_INPUTS_JS = r"""
() => {
  const visible = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const asksForCode = /security code|verification code|one[- ]time (pass)?code|\botp\b|enter (the )?code|code (has been |was )?sent/i;
  if (!asksForCode.test(document.body.innerText || '')) return 0;
  const textLike = (e) => {
    const type = (e.getAttribute('type') || 'text').toLowerCase();
    return ['text', 'tel', 'number', 'password', ''].includes(type);
  };
  const usable = Array.from(document.querySelectorAll('input')).filter((e) =>
    visible(e) && !e.disabled && !e.readOnly && textLike(e) && e.getAttribute('role') !== 'combobox');
  // 1) Boxes that say what they are (id / name / label / placeholder / autocomplete)
  let boxes = usable.filter((e) => {
    if (e.dataset.jobbotId && e.value) return false;          // an already-filled application field
    const words = [e.id, e.name, e.getAttribute('aria-label'), e.placeholder, e.autocomplete].join(' ');
    return e.autocomplete === 'one-time-code' || /code|otp|verif|security/i.test(words);
  });
  // 2) Otherwise: NEW empty boxes that appeared after Submit. Every application field JobBot saw while
  //    filling has a data-jobbot-id, so untagged boxes are the code boxes (e.g. Greenhouse's 8 single-letter boxes).
  if (!boxes.length) {
    boxes = usable.filter((e) => !e.dataset.jobbotId && !e.value && !/search/i.test(e.name + ' ' + e.id + ' ' + e.placeholder));
  }
  boxes.forEach((e, i) => { e.dataset.jobbotCode = String(i); });
  return boxes.length;
}
"""

# Runs inside the page: is a captcha ("prove you're a person") showing?
#   challenge = a puzzle/check is on screen right now and a PERSON must solve it
#   checkbox  = the form has an "I'm not a robot" box the person should tick before submitting
# JobBot never solves captchas. It only notices them so it can ask the user and wait.
# Sites often load reCAPTCHA invisibly on every form; that is ignored until a puzzle actually appears.
CAPTCHA_JS = r"""
() => {
  const onScreen = (e) => {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 40 && r.height > 40 && r.bottom > 0 && r.right > 0 &&
           s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0.1;
  };
  const frames = Array.from(document.querySelectorAll('iframe'));
  const isChallenge = (f) => {
    const t = (f.title || '').toLowerCase(), u = (f.src || '').toLowerCase();
    return /challenge/.test(t) ||                                  // reCAPTCHA, hCaptcha and Cloudflare all say "challenge"
           /recaptcha\/(api2|enterprise)\/bframe/.test(u) ||
           (/hcaptcha/.test(u) && /frame=challenge/.test(u)) ||
           /challenges\.cloudflare\.com/.test(u);
  };
  const isCheckbox = (f) => {
    const u = (f.src || '').toLowerCase();
    return !/size=invisible/.test(u) &&
           (/recaptcha\/(api2|enterprise)\/anchor/.test(u) || (/hcaptcha/.test(u) && /frame=checkbox/.test(u)));
  };
  const text = ((document.body && document.body.innerText) || '').slice(0, 20000);
  const asksHuman = /verify (that )?you are (a )?human|are you a robot|complete the security check|checking (if|whether) the site connection is secure/i.test(text);
  return {
    challenge: frames.some((f) => isChallenge(f) && onScreen(f)) || asksHuman,
    checkbox: frames.some((f) => isCheckbox(f) && onScreen(f)),
  };
}
"""


def norm_label(label: str) -> str:
    t = (label or "").lower().replace("✱", "").replace("*", "")
    t = re.sub(r"\(optional\)|\(required\)", "", t)
    return re.sub(r"\s+", " ", t).strip(" :?")


# ---------- saved answers (answers the user gave on earlier forms) ----------
def saved_answers_path():
    return paths.DATA_DIR / "saved_answers.yaml"


def load_saved_answers() -> dict:
    f = saved_answers_path()
    if not f.exists():
        return {}
    try:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        return {norm_label(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except yaml.YAMLError:
        return {}


def save_answer(label: str, answer: str) -> None:
    data = load_saved_answers()
    data[norm_label(label)] = answer
    saved_answers_path().write_text(yaml.safe_dump(data, sort_keys=True, allow_unicode=True), encoding="utf-8")


def delete_saved_answer(label: str) -> None:
    data = load_saved_answers()
    data.pop(norm_label(label), None)
    saved_answers_path().write_text(yaml.safe_dump(data, sort_keys=True, allow_unicode=True), encoding="utf-8")


# ---------- matching labels to profile facts ----------
def _current_job(profile: dict) -> dict:
    exp = profile.get("experience") or []
    for e in exp:
        if str(e.get("end", "")).lower() in ("present", "current", "now", ""):
            return e
    return exp[0] if exp else {}


def _answer(ctx: dict, *keys) -> str:
    for k in keys:
        v = ctx["screening"].get(k)
        if v:
            return v
    return ""


# Rules whose answer is a plain fact (a name, a link, a company...). They are skipped for
# yes/no style questions, see QUESTION_START.
FACT_RULES_COUNT = 11


def build_rules(ctx: dict):
    """(pattern, value) pairs, checked in order. A value of None means 'no answer in the profile'.
    The first FACT_RULES_COUNT rules are plain facts."""
    p = ctx["profile"]
    std = p.get("standard_answers") or {}
    links = p.get("links") or {}
    name = str(p.get("name") or "").split()
    first, last = (name[0], " ".join(name[1:])) if name else ("", "")
    job = _current_job(p)
    company = ctx["company"]
    city = str(p.get("city") or "")
    country = city.split(",")[-1].strip() if "," in city else ""   # "Hyderabad, Telangana, India" -> "India"
    return [
        # ---- plain facts (FACT_RULES_COUNT rules) ----
        (r"\b(first|given|preferred first) name\b|^preferred name", first),
        (r"\b(last|family) name\b|surname", last),
        (r"^(your |full |legal )?name$|full name|legal name", p.get("name")),
        (r"e-?mail", p.get("email")),
        (r"phone|mobile|contact number", str(p.get("phone") or "")),
        (r"linkedin", links.get("linkedin")),
        (r"github", links.get("github")),
        (r"portfolio|website|personal site|blog|other url|^urls?$", links.get("portfolio") or links.get("github")),
        (r"current (or (most recent|previous) )?(company|employer|organi[sz]ation)|^org$|^company( name)?$", job.get("company")),
        (r"current (or (most recent|previous) )?(job )?(title|role|designation|position)", job.get("title")),
        (r"^country$|country of residence|which country do you (live|reside)", country or None),
        # ---- everything else ----
        (r"notice period|when can you start|earliest start|start date", p.get("notice_period")),
        (r"expected (ctc|salary|compensation)|salary expectation|desired (salary|compensation)|compensation expectation",
         p.get("expected_ctc") or None),
        (r"current (ctc|salary|compensation)", p.get("current_ctc") or None),
        (r"total (years of )?experience|years of (relevant |professional |work )?experience|how many years",
         str(p.get("total_experience_years") or "") or None),
        (r"relocat", std.get("willing_to_relocate")),
        (r"why .*(looking|leav|change|move)", std.get("why_looking_for_change") or _answer(ctx, "Why are you looking for a change?")),
        (r"why .*(join|work (for|at|with)|interested|us\b|this (company|role))|what interests you|why " + re.escape(company.lower()),
         std.get("why_this_company") or _answer(ctx, f"Why do you want to join {company}?")),
        (r"strength", std.get("strengths") or _answer(ctx, "What are your key strengths?")),
        (r"about yourself|introduce yourself", _answer(ctx, "Tell us about yourself")),
        (r"additional information|anything else|^comments|message to (the )?hiring|cover letter", ctx["cover_note"]),
        (r"^(city|location|current location|current city)|where are you (based|located)|location \(city\)", p.get("city")),
    ]


def choose_option(value: str, options: list[str]) -> str | None:
    """Pick the dropdown/radio option that matches an answer, or None (then we ask the user)."""
    v = (value or "").strip().lower()
    if not v:
        return None
    opts = [o for o in options if o and not o.lower().startswith(("select", "please select", "--"))]
    for o in opts:
        if o.lower() == v:
            return o

    def starts(text: str, start: str) -> bool:
        # "India" starts "India +91", but "1" must not start "10+ years" (needs a word break after it)
        return text.startswith(start) and (len(text) == len(start) or not text[len(start)].isalnum())

    for o in opts:
        if starts(o.lower(), v) or starts(v, o.lower()):
            return o
    first = v.split()[0].strip(",.;") if v.split() else ""
    if first in ("yes", "no"):
        for o in opts:
            if o.lower().split()[0].strip(",.;") == first:
                return o
    return None


def group_fields(fields: list[dict]) -> list[dict]:
    """Radio buttons / checkboxes sharing a name become one question with options."""
    out, groups = [], {}
    for f in fields:
        if f["type"] in ("radio", "checkbox") and f["name"]:
            key = (f["type"], f["name"])
            if key not in groups:
                groups[key] = {**f, "options": [], "option_ids": [], "value": ""}
                out.append(groups[key])
            g = groups[key]
            g["options"].append(f["option_label"] or f["label"])
            g["option_ids"].append(f["id"])
            g["required"] = g["required"] or f["required"]
            if f["value"]:
                g["value"] = "checked"
        else:
            out.append(f)
    # A lone checkbox ("I agree to ...") is a yes/no question about its own label
    for g in out:
        if g["type"] == "checkbox" and len(g.get("option_ids") or []) == 1:
            g["label"] = g["options"][0] or g["label"]
            g["options"] = ["Yes", "No"]
            g["single_checkbox"] = True
    return out


def plan(fields: list[dict], ctx: dict, skip_labels: set[str] = frozenset()):
    """Decide (field, value) to fill and which questions to ask the user.
    Returns (fills, questions, fields_by_id). Labels in skip_labels were already asked and left blank."""
    rules = build_rules(ctx)
    saved = ctx["saved"]
    fills, questions = [], []
    grouped = group_fields(fields)
    by_id = {g["id"]: g for g in grouped}
    for f in grouped:
        if f["value"] or norm_label(f["label"]) in skip_labels:   # already filled / already asked
            continue
        label = norm_label(f["label"])
        kind = f["type"]

        if kind == "file":
            # File inputs are often hidden behind an "Attach" button, so also look at their name/id
            what = f"{label} {f['name']} {f.get('elid', '')}".lower()
            if re.search(r"resume|\bcv\b|curriculum", what):
                fills.append((f, ctx["resume_path"]))
            elif re.search(r"cover", what) and ctx.get("cover_path"):
                fills.append((f, ctx["cover_path"]))
            elif f["required"]:
                questions.append(_question(f, "manual", "Please upload this file yourself in the browser window."))
            continue

        value = saved.get(label)
        if value is None:
            # A yes/no question that mentions e.g. "your current employer" must not get the company name
            usable = rules[FACT_RULES_COUNT:] if QUESTION_START.search(label) else rules
            for pattern, v in usable:
                if re.search(pattern, label):
                    value = v
                    break
        # Choice questions only get an answer if it clearly matches one of the options.
        # (Searchable dropdowns whose choices we could read count as choice questions too.)
        has_choices = kind in ("select", "radio", "checkbox") or f.get("single_checkbox") or \
            (kind == "combobox" and f["options"])
        if value and has_choices:
            opts = f["options"]
            picked = choose_option(str(value), opts)
            value = picked
        if value:
            fills.append((f, str(value)))
        elif f["required"] or VOLUNTARY.search(label) or kind in ("select", "radio", "textarea", "checkbox"):
            # Ask about required fields and anything that looks like a real question; skip optional blanks
            note = ("This is a searchable list in the form: type the option as it appears there "
                    "(e.g. a city name).") if kind == "combobox" and not f["options"] else ""
            questions.append(_question(f, "choice" if f["options"] else "text", note))
    return fills, questions, by_id


def _question(f: dict, kind: str, note: str = "") -> dict:
    return {
        "fid": f["id"], "label": f["label"] or f["name"] or "Unlabelled field", "kind": kind,
        "options": [o for o in f.get("options") or [] if not o.lower().startswith(("select", "please select", "--"))],
        "required": bool(f["required"]), "note": note,
        "voluntary": bool(VOLUNTARY.search(norm_label(f["label"]))),
    }
