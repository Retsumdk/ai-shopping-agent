/* The whole client: one composer, five screens, and nothing shown as a fact without its label. */

const app = document.getElementById("app");
const live = document.getElementById("live");
const drawer = document.getElementById("drawer");
const drawerBody = document.getElementById("drawer-body");

const state = {
  mission: null,
  overview: null,
  results: null,
  choice: null,
  handoff: null,
  passport: null,
  passportBusy: false,
  stage: "composer",
};

const STEPS = [
  ["composer", "Request"],
  ["questions", "Questions"],
  ["overview", "Market"],
  ["results", "Options"],
  ["choice", "Choice"],
];

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function announce(text) {
  live.textContent = "";
  window.setTimeout(() => { live.textContent = text; }, 40);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    ...options,
  });
  let body = {};
  try { body = await response.json(); } catch { body = {}; }
  if (!response.ok) {
    const error = new Error(body?.error?.message || `The request failed (${response.status}).`);
    error.hint = body?.error?.hint || "";
    throw error;
  }
  return body;
}

function money(amount, currency) {
  if (amount === null || amount === undefined) return "—";
  return `${currency || ""} ${amount}`.trim();
}

function showError(error) {
  const existing = app.querySelector(".error");
  if (existing) existing.remove();
  const box = el("div", { class: "error", role: "alert" },
    el("strong", { text: "That did not work. " }),
    error.message,
    error.hint ? el("p", { class: "small", text: error.hint }) : null,
  );
  app.prepend(box);
  box.focus?.();
}

function busy(button, on) {
  button.disabled = on;
  button.setAttribute("aria-busy", on ? "true" : "false");
}

/* --- chrome ------------------------------------------------------------------------------ */

function rail() {
  const list = el("ul", { class: "steps", "aria-label": "Mission steps" });
  for (const [key, label] of STEPS) {
    const reached = reachedStage(key);
    const button = el("button", {
      type: "button",
      "aria-current": state.stage === key ? "step" : null,
      disabled: !reached,
      onclick: () => go(key),
    }, label);
    list.append(el("li", {}, button));
  }
  return el("nav", { class: "rail", "aria-label": "Mission progress" }, list);
}

function reachedStage(key) {
  const order = STEPS.map(([name]) => name);
  const target = order.indexOf(key);
  if (!state.mission) return key === "composer";
  if (key === "composer") return true;
  if (key === "questions") return true;
  if (key === "overview") return Boolean(state.overview);
  if (key === "results") return Boolean(state.results);
  if (key === "choice") return Boolean(state.choice);
  if (key === "passport") return true;
  return target <= order.indexOf(state.stage);
}

function go(stage) {
  if (!reachedStage(stage)) return;
  state.stage = stage;
  render();
}

function render() {
  clear(app);
  app.append(rail());
  const view = {
    composer: viewComposer,
    questions: viewQuestions,
    overview: viewOverview,
    results: viewResults,
    choice: viewChoice,
    passport: viewPassport,
  }[state.stage] || viewComposer;
  app.append(view());
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* --- 1. the request ---------------------------------------------------------------------- */

const EXAMPLE = `I need a black winter coat. I'm 5'3", usually size S/M, want something warm but not bulky, preferably wool, below the knee, under $200, and delivered to Washington, DC within one week.`;

function viewComposer() {
  const panel = el("section", { class: "panel", "aria-labelledby": "composer-title" });
  panel.append(
    el("h1", { id: "composer-title", text: "What are you trying to buy?" }),
    el("p", { class: "lede", text: "Say it the way you would say it to a friend. The agent asks at most three questions, reads the shops, and shows its working." }),
  );
  const input = el("textarea", { id: "request", name: "request", rows: "4", maxlength: "600", "aria-describedby": "request-hint" });
  input.value = state.mission ? state.mission.text : "";
  const form = el("form", {
    onsubmit: (event) => { event.preventDefault(); startMission(input.value); },
  },
    el("label", { for: "request", text: "Your request" }),
    input,
    el("p", { id: "request-hint", class: "small", text: "Include what it is for, your size or measurements, a budget and a deadline if they matter. Nothing is shared with a shop." }),
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "submit" }, "Research this"),
      el("button", {
        class: "ghost", type: "button",
        onclick: () => { input.value = EXAMPLE; input.focus(); },
      }, "Use the example from the brief"),
    ),
    el("p", { class: "small" },
      "Your shopping passport (sizes, brands you avoid) is used only with your consent. ",
      el("button", { class: "linkish", type: "button", onclick: () => go("passport") }, "Open your passport"),
      " to see, export or delete it.",
    ),
  );
  panel.append(form);
  return panel;
}

async function startMission(text) {
  const trimmed = text.trim();
  if (trimmed.length < 8) {
    showError(new Error("Tell the agent a little more — what the item is and what matters about it."));
    return;
  }
  const button = app.querySelector("button[type=submit]");
  if (button) busy(button, true);
  announce("Reading your request.");
  try {
    const mission = await api("/api/v1/missions", { method: "POST", body: JSON.stringify({ text: trimmed }) });
    state.mission = mission;
    state.overview = null;
    state.results = null;
    state.choice = null;
    if (mission.questions && mission.questions.length) {
      state.stage = "questions";
      render();
      announce(`${mission.questions.length} question(s) can change the answer.`);
    } else {
      await research();
    }
  } catch (error) {
    showError(error);
    if (button) busy(button, false);
  }
}

/* --- 2. the questions -------------------------------------------------------------------- */

function viewQuestions() {
  const mission = state.mission;
  const panel = el("section", { class: "panel", "aria-labelledby": "questions-title" });
  panel.append(
    el("h1", { id: "questions-title", text: "A few things the request did not say" }),
    el("p", { class: "lede", text: "Only the answers that can change the result are asked. Answer, say you are not sure, or let the agent decide and it will label the default." }),
  );
  const form = el("form", {
    onsubmit: (event) => { event.preventDefault(); submitAnswers(form); },
  });
  mission.questions.forEach((question, index) => {
    form.append(questionField(question, index));
  });
  form.append(
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "submit" }, "Continue to the shops"),
      el("button", { class: "ghost", type: "button", onclick: () => go("composer") }, "Edit the request"),
    ),
  );
  panel.append(form);
  return panel;
}

function questionField(question, index) {
  const fieldId = `q-${index}`;
  const wrap = el("div", { class: "question" });
  wrap.append(
    el("label", { for: fieldId, text: question.prompt }),
    el("p", { class: "why", text: question.why }),
  );
  const options = question.options || [];
  if (options.length) {
    const select = el("select", { id: fieldId, name: fieldId });
    select.append(el("option", { value: "", text: "Choose an answer" }));
    for (const option of options) select.append(el("option", { value: option.value, text: option.label }));
    select.append(el("option", { value: "__not_sure", text: "I am not sure" }));
    select.append(el("option", { value: "__decide", text: "Decide for me" }));
    wrap.append(select);
  } else {
    const input = el("input", { type: "text", id: fieldId, name: fieldId, autocomplete: "off" });
    wrap.append(input);
    const choices = el("div", { class: "options" },
      el("label", { class: "small" }, el("input", { type: "checkbox", name: `${fieldId}-notsure` }), " I am not sure"),
      el("label", { class: "small" }, el("input", { type: "checkbox", name: `${fieldId}-decide` }), " Decide for me"),
    );
    wrap.append(choices);
  }
  return wrap;
}

async function submitAnswers(form) {
  const answers = [];
  state.mission.questions.forEach((question, index) => {
    const fieldId = `q-${index}`;
    const field = form.elements[fieldId];
    if (!field) return;
    if (field.tagName === "SELECT") {
      const value = field.value;
      if (!value) return;
      if (value === "__not_sure") answers.push({ question_id: question.id, kind: "not_sure" });
      else if (value === "__decide") answers.push({ question_id: question.id, kind: "decide_for_me" });
      else answers.push({ question_id: question.id, kind: "answer", value });
    } else {
      const notSure = form.elements[`${fieldId}-notsure`];
      const decide = form.elements[`${fieldId}-decide`];
      if (decide && decide.checked) answers.push({ question_id: question.id, kind: "decide_for_me" });
      else if (notSure && notSure.checked) answers.push({ question_id: question.id, kind: "not_sure" });
      else if (field.value.trim()) answers.push({ question_id: question.id, kind: "answer", value: field.value.trim() });
    }
  });
  const button = form.querySelector("button[type=submit]");
  busy(button, true);
  announce("Recording your answers.");
  try {
    const mission = await api(`/api/v1/missions/${state.mission.mission_id}/answers`, {
      method: "POST", body: JSON.stringify({ answers }),
    });
    state.mission = mission;
    await research();
  } catch (error) {
    showError(error);
    busy(button, false);
  }
}

/* --- research ---------------------------------------------------------------------------- */

async function research() {
  announce("Reading the shops. This asks each one only what your rules need.");
  try {
    const overview = await api(`/api/v1/missions/${state.mission.mission_id}/research`, { method: "POST" });
    state.overview = overview;
    const results = await api(`/api/v1/missions/${state.mission.mission_id}/results?top=10`);
    state.results = results;
    state.stage = "overview";
    render();
    announce(`${overview.variants} distinct options found across ${overview.sources} ${overview.sources === 1 ? "shop" : "shops"}.`);
  } catch (error) {
    showError(error);
  }
}

/* --- 3. the market ----------------------------------------------------------------------- */

function viewOverview() {
  const overview = state.overview;
  const panel = el("section", { class: "panel", "aria-labelledby": "market-title" });
  panel.append(
    el("h1", { id: "market-title", text: "The market, before any recommendation" }),
    el("p", { class: "lede", text: overview.label }),
  );
  const stats = el("div", { class: "grid" });
  for (const [figure, what] of [
    [String(overview.variants), "distinct options"],
    [String(overview.sources), "shops answered"],
    [String(overview.brands), "brands"],
    [String(overview.duplicates), "duplicate listings collapsed"],
  ]) {
    stats.append(el("div", { class: "stat" }, el("span", { class: "figure", text: figure }), el("span", { class: "what", text: what })));
  }
  panel.append(stats);

  const primary = overview.prices && overview.prices[0];
  if (primary) {
    panel.append(el("h2", { text: "What the sample costs" }));
    panel.append(el("p", {}, `${money(primary.median, primary.currency)} median, ${money(primary.lowest, primary.currency)} to ${money(primary.highest, primary.currency)} across ${primary.variants} options.`));
  }
  if (overview.missing && overview.missing.length) {
    const worst = [...overview.missing].sort((a, b) => b.rate - a.rate)[0];
    if (worst && worst.rate > 0) {
      panel.append(el("p", { class: "note" }, el("strong", { text: "What the listings leave out: " }), worst.label));
    }
  }
  if (overview.tradeoffs && overview.tradeoffs.length) {
    panel.append(el("h2", { text: "What each rule costs you" }));
    const list = el("ul");
    for (const row of overview.tradeoffs) list.append(el("li", { text: row.label }));
    panel.append(list);
  }
  if (overview.coverage && overview.coverage.note) {
    panel.append(el("p", { class: overview.coverage.reduced ? "note warn" : "note", text: overview.coverage.note }));
  }
  if (!overview.sufficient && overview.refusal) {
    panel.append(el("p", { class: "note warn", text: overview.refusal }));
  }
  panel.append(
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "button", onclick: () => go("results") }, "See the options"),
    ),
  );
  panel.append(refinePanel());
  return panel;
}

/* --- 3b. changing your mind, from the market -------------------------------------------------- */

function refinePanel() {
  const form = el("form", {
    class: "refine",
    onsubmit: (event) => { event.preventDefault(); submitRefine(form); },
  },
    el("h2", { text: "Change a requirement" }),
    el("p", { class: "small", text: "The market you just read came from your rules. Change one here and the shops are read again from that rule forward — the old view is kept as an earlier requirement version, never overwritten." }),
    refineField("price", "Budget (total, in the shop's currency)", "number", "250"),
    refineField("size", "Size", "text", "M"),
    refineField("material", "Material", "text", "wool"),
    refineField("delivery_date", "Delivered by", "date", ""),
    el("h2", { text: "Your rules so far" }),
    el("ul", { class: "reasons" }, ...((state.mission && state.mission.criteria) || []).map((rule) => el("li", { text: `${rule.rule} — ${rule.priority}` }))),
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "submit" }, "Update the market"),
      el("button", { class: "ghost", type: "button", onclick: () => go("composer") }, "Change the request instead"),
      el("button", { class: "ghost", type: "button", onclick: () => go("passport") }, "Your passport"),
    ),
  );
  return form;
}

function refineField(field, label, type, placeholder) {
  const id = `refine-${field}`;
  return el("div", { class: "question" },
    el("label", { for: id, text: label }),
    el("input", { id, name: field, type, placeholder, autocomplete: "off" }),
  );
}

async function submitRefine(form) {
  const changes = [];
  for (const field of ["price", "size", "material", "delivery_date"]) {
    const input = form.elements[field];
    if (input && input.value.trim()) changes.push({ field, value: input.value.trim() });
  }
  if (!changes.length) {
    showError(new Error("Fill in the one requirement you want to change."));
    return;
  }
  const button = form.querySelector("button[type=submit]");
  busy(button, true);
  announce("Applying your change and re-reading the shops from that rule forward.");
  try {
    const payload = await api(`/api/v1/missions/${state.mission.mission_id}/requirements`, {
      method: "PATCH",
      body: JSON.stringify({ changes }),
    });
    state.mission = payload.mission;
    state.results = null;
    state.choice = null;
    state.handoff = null;
    state.overview = await api(`/api/v1/missions/${state.mission.mission_id}/overview`);
    state.results = await api(`/api/v1/missions/${state.mission.mission_id}/results?top=10`);
    state.stage = "overview";
    render();
    const reran = payload.rerun && payload.rerun.research_rerun;
    announce(`Requirement version ${payload.requirement_version} recorded. ${reran ? "The shops were read again." : "The same listings were scored against the new rule."}`);
  } catch (error) {
    showError(error);
    busy(button, false);
  }
}

/* --- 4. the options ---------------------------------------------------------------------- */

function badge(item) {
  if (item.outcome !== "compliant") return el("span", { class: "badge bad" }, "Breaks a rule");
  if ((item.verdict.unknown_fields || []).length) return el("span", { class: "badge warn" }, "Unverified — a fact is unstated");
  return el("span", { class: "badge ok" }, "Verified against the listing");
}

function viewResults() {
  const results = state.results;
  const panel = el("section", { class: "panel", "aria-labelledby": "options-title" });
  panel.append(
    el("h1", { id: "options-title", text: "Options that survived your rules" }),
    el("p", { class: "lede" }, `${results.searched} listings read, ${results.shortlisted} kept for a closer look, ${results.compliant} meet every rule you set.`),
  );
  if (results.coverage && results.coverage.reduced) {
    panel.append(el("p", { class: "note warn", text: results.coverage.note }));
  }
  if (results.items && results.items.length) panel.append(actionBar(results.action));
  const cards = el("div", { class: "cards" });
  for (const item of results.items || []) {
    cards.append(optionCard(item));
  }
  if (!cards.childElementCount) {
    cards.append(el("p", { text: "No option survived the rules. Widen one rule at a time — the next screen says which." }));
  }
  panel.append(cards);
  if (results.comparison && results.comparison.length) panel.append(comparisonTable(results.comparison));
  panel.append(
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "button", onclick: chooseForMe }, "Choose for me"),
      el("button", { class: "ghost", type: "button", onclick: () => go("composer") }, "Start again"),
    ),
  );
  return panel;
}

/* The brief's other eight actions: they reorder what survived, they never change the rules. */
async function applyAction(type, params = {}) {
  announce("Re-ordering the options the way you asked.");
  try {
    const payload = await api(`/api/v1/missions/${state.mission.mission_id}/actions`, {
      method: "POST", body: JSON.stringify({ type, params }),
    });
    state.results = payload;
    render();
    if (payload.action && payload.action.note) announce(payload.action.note);
  } catch (error) {
    showError(error);
  }
}

function actionBar(current) {
  const select = el("select", { id: "rerank-by", "aria-label": "Priority to re-rank by" });
  for (const [value, label] of [["cost", "price"], ["delivery", "delivery"], ["quality", "quality"], ["fit", "fit"], ["material", "material"], ["returns", "returns"]]) {
    select.append(el("option", { value, text: label }));
  }
  const bar = el("div", { class: "actions", role: "group", "aria-label": "Other ways to order the options" },
    el("button", { class: "chip", type: "button", onclick: () => applyAction("sooner") }, "Arrives sooner"),
    el("button", { class: "chip", type: "button", onclick: () => applyAction("quality") }, "Better quality"),
    el("button", { class: "chip", type: "button", onclick: () => applyAction("fit") }, "Better fit"),
    el("button", { class: "chip", type: "button", onclick: () => applyAction("brands") }, "Different brands"),
    el("span", { class: "inline-control" },
      select,
      el("button", { class: "chip", type: "button", onclick: () => applyAction("rerank", { prioritise: select.value }) }, "Re-rank"),
    ),
  );
  if (current) {
    bar.prepend(el("button", { class: "chip", type: "button", onclick: () => applyAction("top10") }, "Original order"));
  }
  const note = current && current.note ? el("p", { class: "note", text: current.note }) : null;
  return el("div", { class: "order-tools" }, bar, note);
}

function optionCard(item) {
  const card = el("article", { class: "card", "aria-labelledby": `card-${item.record_id}` });
  const price = money(item.price?.amount, item.price?.currency);
  card.append(
    el("div", {}, badge(item), " ", el("span", { class: "badge", text: item.source_id })),
    el("h3", { id: `card-${item.record_id}`, text: item.title }),
    el("p", { class: "price" }, price, item.delivered?.incomplete ? el("small", { text: ` · + unknown tax/shipping` }) : el("small", { text: ` · ${item.delivered?.label || ""}` })),
    el("p", { class: "meta", text: [item.brand, item.size ? `size ${item.size}` : null, item.colour].filter(Boolean).join(" · ") }),
    el("p", { class: "why", text: item.verdict.sentence }),
  );
  const actions = el("div", { class: "actions" },
    el("button", { class: "secondary", type: "button", onclick: () => showEvidence(item) }, "Why this one?"),
  );
  card.append(actions);
  return card;
}

function comparisonTable(rows) {
  const wrap = el("div", { class: "table-wrap" });
  const table = el("table", {},
    el("caption", { text: "Side by side, on your priorities" }),
    el("thead", {}, el("tr", {},
      el("th", { scope: "col", text: "Option" }),
      el("th", { scope: "col", text: "Price" }),
      el("th", { scope: "col", text: "Delivered" }),
      el("th", { scope: "col", text: "Size" }),
      el("th", { scope: "col", text: "Returns" }),
      el("th", { scope: "col", text: "Unstated" }),
    )),
  );
  const body = el("tbody");
  for (const row of rows) {
    body.append(el("tr", {},
      el("th", { scope: "row", text: row.title }),
      el("td", { text: money(row.price, row.currency) }),
      el("td", { text: row.delivered_total ? money(row.delivered_total, row.currency) : row.delivered_label }),
      el("td", { text: row.size || "—" }),
      el("td", { text: row.returns || "not stated" }),
      el("td", { text: (row.unknown_fields || []).join(", ") || "none" }),
    ));
  }
  table.append(body);
  wrap.append(table);
  return wrap;
}

async function showEvidence(item) {
  drawerBody.replaceChildren(el("p", { text: "Reading the record…" }));
  if (typeof drawer.showModal === "function") drawer.showModal();
  else drawer.setAttribute("open", "");
  try {
    const evidence = await api(`/api/v1/offers/${item.record_id}/evidence?mission_id=${state.mission.mission_id}`);
    clear(drawerBody);
    const claims = evidence.claims || [];
    drawerBody.append(
      el("p", {}, el("strong", { text: evidence.title }), ` — ${evidence.source_id}`),
      el("h3", { text: "Facts as the shop stated them" }),
    );
    if (claims.length) {
      const list = el("ul");
      for (const claim of claims) {
        list.append(el("li", {}, el("strong", { text: claim.attribute_name }), `: ${claim.value}${claim.unit ? ` ${claim.unit}` : ""} `, el("span", { class: "badge", text: claim.evidence_class })));
      }
      drawerBody.append(list);
    } else {
      drawerBody.append(el("p", { text: "The listing made no claims this agent could quote." }));
    }
    const freshness = evidence.freshness || {};
    drawerBody.append(el("h3", { text: "How current it is" }));
    const fresh = el("ul");
    for (const [field, row] of Object.entries(freshness)) {
      fresh.append(el("li", {}, el("strong", { text: field }), `: ${row.label}. ${row.sentence}`));
    }
    drawerBody.append(fresh);
    drawerBody.append(el("h3", { text: "Rules this option was judged against" }));
    const rules = el("ul");
    for (const row of (evidence.verdict?.criteria || [])) {
      rules.append(el("li", {}, `${row.rule} — ${row.compliance}: ${row.reason}`));
    }
    drawerBody.append(rules.length ? rules : el("p", { text: "No rule was attached to this option." }));
  } catch (error) {
    clear(drawerBody);
    drawerBody.append(el("p", { class: "error", text: error.message }));
  }
}

drawer.querySelector("[data-close]").addEventListener("click", () => drawer.close());

/* --- 5. the choice ----------------------------------------------------------------------- */

async function chooseForMe() {
  announce("Choosing, and naming what the choice costs.");
  try {
    const payload = await api(`/api/v1/missions/${state.mission.mission_id}/actions`, {
      method: "POST", body: JSON.stringify({ type: "choose" }),
    });
    state.choice = payload;
    state.stage = "choice";
    render();
  } catch (error) {
    showError(error);
  }
}

function viewChoice() {
  const payload = state.choice;
  const panel = el("section", { class: "panel", "aria-labelledby": "choice-title" });
  if (!payload || !payload.choice) {
    panel.append(
      el("h1", { id: "choice-title", text: "Nothing met every rule — here is the honest way back" }),
      el("p", { class: "lede", text: payload?.no_result?.sentence || "No option was compliant." }),
    );
    const list = el("ul");
    for (const row of (payload?.no_result?.relaxations || [])) {
      list.append(el("li", { text: `${row.description} — would re-admit ${row.would_admit}` }));
    }
    panel.append(list, el("div", { class: "actions" },
      el("button", { class: "primary", type: "button", onclick: () => go("composer") }, "Change the request"),
    ));
    return panel;
  }
  const choice = payload.choice;
  panel.append(
    el("h1", { id: "choice-title", text: "One choice, and what it costs you" }),
    el("p", { class: "lede", text: choice.sentence }),
  );
  const card = el("article", { class: "card pick", "aria-labelledby": "pick-title" },
    el("h2", { id: "pick-title", text: choice.title }),
    el("p", { class: "meta", text: `${choice.label} · chosen for you` }),
    el("h3", { text: "Why it won" }),
    el("ul", { class: "reasons" }, ...(choice.reasons || []).map((text) => el("li", { text }))),
    el("h3", { text: "What you give up" }),
    el("p", { text: choice.trade_off }),
    el("p", { class: "note", text: choice.uncertainty }),
  );
  if (choice.alternatives && choice.alternatives.length) {
    card.append(el("h3", { text: "Closest alternatives, and why they lost" }));
    const list = el("ul", { class: "reasons" });
    for (const alt of choice.alternatives) list.append(el("li", { text: `${alt.title || alt.record_id} — ${alt.why_not}` }));
    card.append(list);
  }
  card.append(el("div", { class: "actions" },
    el("button", { class: "primary", type: "button", onclick: () => takeMeToTheShop(choice.record_id) }, "Take me to the shop"),
    el("button", { class: "ghost", type: "button", onclick: () => go("results") }, "Back to the options"),
  ));
  panel.append(card);
  if (state.handoff) panel.append(handoffPanel(state.handoff));
  return panel;
}

async function takeMeToTheShop(recordId) {
  announce("Checking the price and stock before you leave.");
  try {
    const payload = await api(`/api/v1/missions/${state.mission.mission_id}/handoff`, {
      method: "POST", body: JSON.stringify({ record_id: recordId }),
    });
    state.handoff = payload.handoff;
    state.stage = "choice";
    render();
    const heading = document.getElementById("handoff-title");
    if (heading) heading.focus();
  } catch (error) {
    showError(error);
  }
}

function handoffPanel(package_) {
  const panel = el("section", { class: "panel", "aria-labelledby": "handoff-title" },
    el("h2", { id: "handoff-title", tabindex: "-1", text: "Before you go to the shop" }),
    el("p", {}, el("strong", { text: package_.refresh.label }), ` — ${package_.refresh.sentence}`),
  );
  for (const warning of package_.warnings || []) {
    panel.append(el("p", { class: "note warn", text: warning }));
  }
  panel.append(
    el("p", { class: "small", text: "The retailer's page and terms are the record, not this summary. Prices, tax and delivery are confirmed at checkout." }),
    el("div", { class: "actions" },
      el("a", { class: "primary", href: package_.url, target: "_blank", rel: "noopener noreferrer" }, "Open the listing at the shop"),
    ),
  );
  return panel;
}

/* --- 6. the shopping passport ------------------------------------------------------------ */

function passportUserId() {
  let id = window.localStorage.getItem("passport_user");
  if (!id) {
    id = `usr_${Math.random().toString(36).slice(2, 10)}`;
    window.localStorage.setItem("passport_user", id);
  }
  return id;
}

async function loadPassport() {
  if (state.passportBusy) return;
  state.passportBusy = true;
  try {
    state.passport = await api(`/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`);
  } catch (error) {
    showError(error);
  } finally {
    state.passportBusy = false;
    if (state.stage === "passport") render();
  }
}

function viewPassport() {
  if (!state.passport && !state.passportBusy) loadPassport();
  const panel = el("section", { class: "panel", "aria-labelledby": "passport-title" },
    el("h1", { id: "passport-title", text: "Your shopping passport" }),
    el("p", { class: "lede", text: "Sizes, measurements and brands you avoid. Nothing here is used for a search without your permission, and you can take all of it back." }),
  );
  const passport = state.passport;
  if (!passport) {
    panel.append(el("p", { class: "note", text: "Reading your passport…" }));
    return panel;
  }
  panel.append(el("p", { class: passport.scopes.length ? "small" : "note", text: passport.scopes.length
    ? `You have given permission for: ${passport.scopes.join(", ")}.`
    : "No permission given yet — nothing can be stored or used until you allow it." }));

  if (passport.facts.length) {
    const list = el("ul", { class: "reasons" });
    for (const fact of passport.facts) {
      const usable = (passport.usable_for_shopping || []).includes(fact.id);
      list.append(el("li", {
        text: `${fact.type.replace(/_/g, " ")}: ${fact.value}${fact.unit ? ` ${fact.unit}` : ""} — ${usable ? "may be used for a search" : "stored, not used (no live permission)"}`,
      }));
    }
    panel.append(el("h2", { text: "What is stored" }), list);
  } else {
    panel.append(el("p", { class: "small", text: "Nothing is stored yet." }));
  }

  if ((passport.derived_copies || []).length) {
    const list = el("ul", { class: "reasons" });
    for (const copy of passport.derived_copies) {
      list.append(el("li", { text: `Used in ${copy.kind.replace(/_/g, " ")} (${copy.fact_ids.length} fact${copy.fact_ids.length === 1 ? "" : "s"}) — deleting removes this too` }));
    }
    panel.append(el("h2", { text: "Where it has been used" }), list);
  }

  panel.append(passportForm());
  panel.append(el("div", { class: "actions" },
    el("button", { class: "ghost", type: "button", onclick: () => exportPassport() }, "Export everything"),
    el("button", { class: "ghost", type: "button", onclick: () => revokePassport() }, "Stop using it for searches"),
    el("button", { class: "ghost", type: "button", onclick: () => deletePassport() }, "Delete everything"),
    el("button", { class: "ghost", type: "button", onclick: () => go(state.mission ? "overview" : "composer") }, "Back"),
  ));
  return panel;
}

function passportForm() {
  const form = el("form", { class: "passport", onsubmit: (event) => { event.preventDefault(); savePassportFact(form); } },
    el("h2", { text: "Add a fact" }),
    el("div", { class: "question" },
      el("label", { for: "passport-type", text: "What kind of fact" }),
      el("select", { id: "passport-type", name: "type" },
        el("option", { value: "measurement", text: "A measurement" }),
        el("option", { value: "size", text: "Your size" }),
        el("option", { value: "brand_avoid", text: "A brand to avoid" }),
        el("option", { value: "budget", text: "A usual budget" }),
      ),
    ),
    el("div", { class: "question" },
      el("label", { for: "passport-value", text: "The fact itself" }),
      el("input", { id: "passport-value", name: "value", type: "text", autocomplete: "off", placeholder: "chest 92 / M / Acme" }),
    ),
    el("div", { class: "question" },
      el("label", { for: "passport-unit", text: "Unit (optional)" }),
      el("input", { id: "passport-unit", name: "unit", type: "text", autocomplete: "off", placeholder: "cm" }),
    ),
    el("label", { class: "small" },
      el("input", { type: "checkbox", name: "consent" }),
      " I allow this app to store this fact and use it for searches.",
    ),
    el("div", { class: "actions" },
      el("button", { class: "primary", type: "submit" }, "Save the fact"),
    ),
  );
  return form;
}

async function revokePassport() {
  announce("Withdrawing permission to use your passport.");
  try {
    state.passport = await api("/api/v1/passport", {
      method: "PUT",
      body: JSON.stringify({ user_id: passportUserId(), revoke_scopes: ["shopping"], facts: [] }),
    });
    render();
    announce("Permission withdrawn. Your facts are kept, and no search may use them.");
  } catch (error) {
    showError(error);
  }
}

async function savePassportFact(form) {
  const value = form.elements.value.value.trim();
  const consent = form.elements.consent.checked;
  if (!value) {
    showError(new Error("Write the fact you want to save."));
    return;
  }
  if (!consent) {
    showError(new Error("Nothing is stored without your permission."));
    return;
  }
  const button = form.querySelector("button[type=submit]");
  busy(button, true);
  announce("Saving your fact.");
  try {
    state.passport = await api("/api/v1/passport", {
      method: "PUT",
      body: JSON.stringify({
        user_id: passportUserId(),
        grant_scopes: ["shopping"],
        facts: [{
          type: form.elements.type.value,
          value,
          unit: form.elements.unit.value.trim() || null,
          consent_scope: "shopping",
          source: "user",
        }],
      }),
    });
    render();
    announce("Saved. Only a search you start may use it.");
  } catch (error) {
    showError(error);
    busy(button, false);
  }
}

async function exportPassport() {
  announce("Exporting everything in your passport.");
  try {
    const payload = await api(`/api/v1/passport/export?user_id=${encodeURIComponent(passportUserId())}`);
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const link = el("a", { href: URL.createObjectURL(blob), download: "shopping-passport.json" }, "Download your passport");
    link.click();
    URL.revokeObjectURL(link.href);
    announce("Your passport was written to a file.");
  } catch (error) {
    showError(error);
  }
}

async function deletePassport() {
  const sure = window.confirm("Delete every saved fact and every copy of it? This cannot be undone.");
  if (!sure) return;
  announce("Deleting your passport.");
  try {
    const receipt = await api(`/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`, { method: "DELETE" });
    state.passport = await api(`/api/v1/passport?user_id=${encodeURIComponent(passportUserId())}`);
    render();
    announce(`Deleted ${receipt.facts_deleted} fact(s) and ${receipt.derived_copies_deleted} copy/copies of them.`);
  } catch (error) {
    showError(error);
  }
}

/* --- boot --------------------------------------------------------------------------------- */

render();
announce("Ready. Describe what you want to buy.");

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
