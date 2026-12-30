// Product Fit — front end.
//
// The page never parses HTML from strings: every element is built with h(),
// which only sets text, properties and safe attributes. The server's CSP
// enforces this (Trusted Types: any innerHTML assignment throws).
"use strict";
(() => {
  const CSRF = document.querySelector('meta[name="csrf-token"]').content;
  const $ = (id) => document.getElementById(id);
  const SVGNS = "http://www.w3.org/2000/svg";

  // ------------------------------------------------------------------ DOM helpers
  const PROPS = new Set(["value", "checked", "selected", "disabled", "hidden", "tabIndex"]);
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    if (props) {
      for (const k in props) {
        const v = props[k];
        if (v == null || v === false) continue;
        if (k === "class") el.className = v;
        else if (k === "data") Object.assign(el.dataset, v);
        else if (k === "style") for (const p in v) el.style.setProperty(p, v[p]);
        else if (PROPS.has(k)) el[k] = v;
        else if (/^on/i.test(k)) throw new Error("inline handlers are not allowed");
        else el.setAttribute(k, v === true ? "" : String(v));
      }
    }
    append(el, kids);
    return el;
  }
  function append(el, kids) {
    for (const kid of kids) {
      if (kid == null || kid === false) continue;
      if (Array.isArray(kid)) append(el, kid);
      else el.append(kid instanceof Node ? kid : String(kid));
    }
  }
  function icon(name) {
    const s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("class", "ico");
    s.setAttribute("aria-hidden", "true");
    const u = document.createElementNS(SVGNS, "use");
    u.setAttribute("href", "#i-" + name);
    s.append(u);
    return s;
  }

  // ------------------------------------------------------------------ formatting
  const nf0 = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 0});
  const nf1 = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 1});
  const fmt = (v) => (v == null || !Number.isFinite(v) ? "–" : Math.abs(v) >= 1000 ? nf0.format(v) : nf1.format(v));
  const fmt0 = (v) => (v == null || !Number.isFinite(v) ? "–" : nf0.format(v));
  const pretty = (ind) => {
    const s = String(ind).replace(/_/g, " ").replace(/\bpct\b/g, "%").replace(/\bproj\b/g, "projected")
      .replace(/\best\b/g, "est.").replace(/\bgdp\b/g, "GDP").replace(/\b1000\b/g, "1,000");
    return s.charAt(0).toUpperCase() + s.slice(1);
  };
  const clone = (o) => (o == null ? o : JSON.parse(JSON.stringify(o)));

  // ------------------------------------------------------------------ state
  const GROUPS = [
    ["People", ["age_band", "gender", "education_level", "marital_status", "employment_status", "occupation",
      "economic_activity", "employer_sector", "pension_type", "internet_device", "citizenship"]],
    ["Households", ["family_type", "children_count", "household_size", "household_type", "household_equipment",
      "spending_category"]],
    ["Housing", ["housing_tenure", "dwelling_type", "dwelling_size", "dwelling_age", "heating_type", "building_type"]],
    ["Place & origin", ["qark", "bashki", "nuts2_region", "area_type", "origin", "foreign_residents",
      "residence_reason", "residence_duration"]],
    ["Vehicles", ["vehicle_type", "vehicle_fuel", "engine_size", "vehicle_age"]],
    ["Travel & tourism", ["travel_purpose", "travel_month", "visitor_origin", "visitor_purpose"]],
    ["Education", ["school_level", "field_of_study", "university"]],
    ["Businesses", ["business_sector", "business_group", "enterprise_size", "legal_form", "business_ownership"]],
    ["Trade & farming", ["trade_partner", "trade_product", "farm_size", "farm_manager_age"]],
  ];
  const SET_LABELS = {retail: "People & households", business: "Businesses", vehicles: "Vehicles",
    travel: "Travel & tourism", education: "Education", trade: "Foreign trade", agriculture: "Agriculture"};
  const GROUP_OF = new Map(GROUPS.flatMap(([g, dims], gi) => dims.map((d, i) => [d, [g, gi * 100 + i]])));
  const NEW_LOAN = {amount: 1000000, down_payment_pct: 0, annual_rate_pct: 8, term_months: 60, max_payment_to_income_pct: 40};

  let META = null, profile = null, gender = "total", result = null, activeDim = null;
  let timer = 0, inflight = null, editorDirty = true, savedSnapshot = "";

  // ------------------------------------------------------------------ server
  async function api(path, body, signal) {
    const opt = body
      ? {method: "POST", body: JSON.stringify(body), signal, cache: "no-store", credentials: "same-origin",
         headers: {"Content-Type": "application/json", "X-CSRF-Token": CSRF}}
      : {signal, cache: "no-store", credentials: "same-origin"};
    const r = await fetch(path, opt);
    let j;
    try { j = await r.json(); } catch { throw new Error(`Unexpected response from the server (${r.status})`); }
    if (!r.ok) throw new Error(j && j.error ? j.error : r.statusText);
    return j;
  }

  function setStatus(state, text) {
    const s = $("status");
    s.dataset.state = state;
    s.lastElementChild.textContent = text;
  }
  function showAlert(msg) { const a = $("alert"); a.lastElementChild.textContent = msg; a.hidden = false; }
  function hideAlert() { $("alert").hidden = true; }
  let toastTimer = 0;
  function toast(msg, isError) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.toggle("error", !!isError);
    t.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("on"), 4000);
  }

  // ------------------------------------------------------------------ profile helpers (mirror resolve_dimensions)
  function defaultSpec(dim) {
    for (const set of profile.defaults || []) {
      if (META.defaults[set] && META.defaults[set][dim]) return {spec: clone(META.defaults[set][dim]), set};
    }
    for (const set of Object.keys(META.defaults)) {
      if (META.defaults[set][dim]) return {spec: clone(META.defaults[set][dim]), set, inactive: true};
    }
    return null;
  }
  function specFor(dim) {
    if (profile.dimensions[dim]) return profile.dimensions[dim];
    const d = defaultSpec(dim);
    return d ? d.spec : {criteria: []};
  }
  function ownSpec(dim) { // copy a default spec into the profile before editing it
    if (!profile.dimensions[dim]) {
      const s = clone(specFor(dim));
      delete s.from_defaults;
      profile.dimensions[dim] = s;
    }
    return profile.dimensions[dim];
  }
  const label = (dim) => META.labels[dim] || dim;
  const indInfo = (dim, ind) => (META.catalog[dim] || []).find((x) => x.indicator === ind) || {};
  const dimResult = (dim) => result && result.dimensions.find((d) => d.id === dim);
  const orderOf = (dim) => (GROUP_OF.get(dim) || ["Other", 9999])[1];
  function orderedDims() { return [...result.dimensions].sort((a, b) => orderOf(a.id) - orderOf(b.id)); }
  function grouped(dims) {
    const out = [];
    for (const d of dims) {
      const g = (GROUP_OF.get(d.id) || ["Other"])[0];
      if (!out.length || out[out.length - 1][0] !== g) out.push([g, []]);
      out[out.length - 1][1].push(d);
    }
    return out;
  }

  // ------------------------------------------------------------------ loading
  async function init() {
    bindStatic();
    META = await api("/api/meta");
    renderSets();
    fillProducts();
    const first = META.products.find((p) => p.id === "car_loan") || META.products[0];
    if (first) await loadProduct(first.id); else newProduct();
    loadHistory();
  }
  function fillProducts(selected) {
    $("productSel").replaceChildren(...META.products.map((p) => h("option", {value: p.id}, p.name)));
    if (selected) $("productSel").value = selected;
  }
  function adopt(p) {
    profile = p;
    profile.dimensions = profile.dimensions || {};
    activeDim = null;
    editorDirty = true;
    fillSidebar();
    schedule(0);
  }
  async function loadProduct(id) {
    try {
      const p = await api("/api/product?id=" + encodeURIComponent(id));
      $("productSel").value = id;
      savedSnapshot = JSON.stringify(p);
      adopt(p);
    } catch (e) { toast(e.message, true); }
  }
  function newProduct() {
    savedSnapshot = "";
    adopt({id: "new_product", name: "New product", description: "", defaults: ["retail"], loan: {...NEW_LOAN},
      eligibility: {age_min: 18, age_max_at_maturity: 75}, dimensions: {}});
    $("productSel").value = "";
    $("pName").focus();
    $("pName").select();
  }

  function renderSets() {
    $("defaultSets").replaceChildren(...Object.keys(META.defaults).map((set) => {
      const dims = Object.keys(META.defaults[set]).map(label);
      return h("label", {class: "check", title: dims.join(", ")},
        h("input", {type: "checkbox", value: set}),
        h("span", null, SET_LABELS[set] || set), h("span", {class: "count"}, dims.length));
    }));
  }

  // ------------------------------------------------------------------ sidebar
  const LOAN_FIELDS = [["lAmount", "amount"], ["lDown", "down_payment_pct"], ["lRate", "annual_rate_pct"],
    ["lTerm", "term_months"], ["lPti", "max_payment_to_income_pct"]];

  function fillSidebar() {
    $("pName").value = profile.name || "";
    $("pId").value = profile.id || "";
    $("pDesc").value = profile.description || "";
    const loan = profile.loan;
    $("hasLoan").checked = !!loan;
    $("loanFields").hidden = !loan;
    $("noLoan").hidden = !!loan;
    for (const [id, key] of LOAN_FIELDS) { $(id).value = loan && loan[key] != null ? loan[key] : ""; $(id).removeAttribute("aria-invalid"); }
    const e = profile.eligibility || {};
    $("eMin").value = e.age_min ?? 18;
    $("eMax").value = e.age_max_at_maturity ?? e.age_max ?? "";
    for (const box of $("defaultSets").querySelectorAll("input")) box.checked = (profile.defaults || []).includes(box.value);
    renderHead();
  }
  function numberFrom(input) {
    const v = input.value.trim() === "" ? NaN : Number(input.value);
    // `step` only sets the arrow-key increment: any amount is fine, only bad input or the range limits are errors
    const bad = input.validity.badInput || input.validity.rangeUnderflow || input.validity.rangeOverflow;
    const ok = Number.isFinite(v) && !bad;
    input.setAttribute("aria-invalid", ok ? "false" : "true");
    return ok ? v : null;
  }

  function bindStatic() {
    $("pName").addEventListener("input", (e) => { profile.name = e.target.value; renderHead(); schedule(400); });
    $("pId").addEventListener("input", (e) => {
      const clean = e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_").slice(0, 40);
      if (clean !== e.target.value) e.target.value = clean;
      profile.id = clean;
      e.target.setAttribute("aria-invalid", /^[a-z0-9_]{2,40}$/.test(clean) && clean !== "defaults" ? "false" : "true");
      schedule(400);
    });
    $("pDesc").addEventListener("input", (e) => { profile.description = e.target.value; renderHead(); updateDirty(); });
    $("hasLoan").addEventListener("change", (e) => {
      if (e.target.checked) profile.loan = {...NEW_LOAN}; else delete profile.loan;
      fillSidebar(); schedule(0);
    });
    for (const [id, key] of LOAN_FIELDS) {
      $(id).addEventListener("input", () => {
        if (!profile.loan) return;
        const v = numberFrom($(id));
        if (v == null) delete profile.loan[key]; else profile.loan[key] = v;
        schedule();
      });
    }
    $("eMin").addEventListener("input", () => {
      profile.eligibility = profile.eligibility || {};
      const v = numberFrom($("eMin"));
      profile.eligibility.age_min = v ?? 18;
      schedule();
    });
    $("eMax").addEventListener("input", () => {
      profile.eligibility = profile.eligibility || {};
      delete profile.eligibility.age_max;
      const v = $("eMax").value.trim() === "" ? null : numberFrom($("eMax"));
      if (v == null) delete profile.eligibility.age_max_at_maturity; else profile.eligibility.age_max_at_maturity = v;
      schedule();
    });
    $("defaultSets").addEventListener("change", (e) => {
      const box = e.target;
      if (!box.matches("input[type=checkbox]")) return;
      const d = new Set(profile.defaults || []);
      if (box.checked) d.add(box.value); else d.delete(box.value);
      profile.defaults = Object.keys(META.defaults).filter((s) => d.has(s)); // keep the defaults.json order
      activeDim = null; editorDirty = true; schedule(0);
    });
    const seg = $("genderSeg");
    const pick = (b) => {
      gender = b.dataset.g;
      for (const x of seg.querySelectorAll("button")) {
        x.setAttribute("aria-checked", String(x === b));
        x.tabIndex = x === b ? 0 : -1;
      }
      schedule(0);
    };
    seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) pick(b); });
    seg.addEventListener("keydown", (e) => {
      if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      const bs = [...seg.querySelectorAll("button")];
      const i = bs.findIndex((b) => b.getAttribute("aria-checked") === "true");
      const next = bs[(i + (e.key === "ArrowRight" ? 1 : bs.length - 1)) % bs.length];
      pick(next); next.focus(); e.preventDefault();
    });
    for (const b of seg.querySelectorAll("button")) b.tabIndex = b.dataset.g === gender ? 0 : -1;

    $("productSel").addEventListener("change", (e) => loadProduct(e.target.value));
    $("newBtn").addEventListener("click", newProduct);
    $("saveProfileBtn").addEventListener("click", saveProfile);
    $("saveRunBtn").addEventListener("click", saveRun);

    // delegated handlers: bound once, survive every re-render
    const summary = $("summary");
    summary.addEventListener("click", (e) => { const r = e.target.closest("tr[data-dim]"); if (r) selectDim(r.dataset.dim, true); });
    summary.addEventListener("keydown", (e) => {
      const r = e.target.closest("tr[data-dim]");
      if (r && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); selectDim(r.dataset.dim, true); }
    });
    $("attrNav").addEventListener("click", onNavClick);
    $("attrSelect").addEventListener("change", (e) => selectDim(e.target.value));
    bindEditor();
    bindRanking();

    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => result && renderHeat());
    addEventListener("beforeunload", (e) => { if (isDirty()) e.preventDefault(); });
  }

  // ------------------------------------------------------------------ running
  function schedule(delay = 120) {
    clearTimeout(timer);
    setStatus("busy", "Updating");
    $("content").setAttribute("aria-busy", "true");
    updateDirty();
    timer = setTimeout(runNow, delay);
  }
  async function runNow() {
    if (inflight) inflight.abort(); // a newer edit supersedes the request in flight
    const ctl = new AbortController();
    inflight = ctl;
    const t0 = performance.now();
    try {
      const r = await api("/api/run", {profile, gender}, ctl.signal);
      if (ctl !== inflight) return;
      result = r;
      hideAlert();
      if (!activeDim || !dimResult(activeDim)) { activeDim = result.dimensions.length ? orderedDims()[0].id : null; editorDirty = true; }
      render();
      setStatus("ok", `Updated · ${Math.max(1, Math.round(performance.now() - t0))} ms`);
    } catch (e) {
      if (e.name === "AbortError") return;
      setStatus("error", "Not updated");
      showAlert(`Can't score this profile: ${e.message}`);
    } finally {
      if (ctl === inflight) { inflight = null; $("content").removeAttribute("aria-busy"); }
    }
  }
  function isDirty() { return profile && JSON.stringify(profile) !== savedSnapshot; }
  function updateDirty() {
    const b = $("saveProfileBtn");
    b.lastElementChild.textContent = isDirty() ? "Save profile •" : "Save profile";
  }

  // ------------------------------------------------------------------ rendering
  function render() {
    renderKpis();
    renderSummary();
    renderHeat();
    renderNav();
    renderDetail();
  }
  function renderHead() {
    $("prodTitle").textContent = profile.name || "Untitled product";
    $("prodDesc").textContent = profile.description || "";
  }

  function kpi(label, value, unit, sub, subClass) {
    return h("div", {class: "kpi"}, h("dt", null, label),
      h("dd", null, value, unit ? h("small", null, unit) : null),
      sub ? h("div", {class: "kpi-sub" + (subClass ? " " + subClass : "")}, sub) : null);
  }
  function renderKpis() {
    const r = result, items = [], loan = profile.loan;
    const hasAge = !!dimResult("age_band");
    if (r.pay != null && loan) {
      items.push(kpi("Monthly payment", fmt0(r.pay), "ALL",
        `${fmt0(loan.amount)} ALL · ${loan.term_months} months · ${nf1.format(loan.annual_rate_pct)}%`));
      if (r.wage) {
        const share = r.pay / r.wage * 100, over = r.max_pti && share > r.max_pti;
        items.push(kpi("Payment / average wage", nf1.format(share), "%",
          over ? `Above the ${fmt(r.max_pti)}% limit` : `Average gross wage ${fmt0(r.wage)} ALL`, over ? "caution" : ""));
      }
    }
    if (hasAge) {
      items.push(kpi("Eligible ages", `${r.age_min}–${r.age_max}`, null, "At signing"));
      items.push(kpi("Eligible residents", fmt0(r.eligible_pop), null, "Census 2023"));
    }
    const off = Object.keys(META.labels).length - r.dimensions.length;
    items.push(kpi("Attributes scored", r.dimensions.length, null, off > 0 ? `${off} not scored` : "All attributes"));
    $("kpis").replaceChildren(...items);
  }

  function renderSummary() {
    const head = h("thead", null, h("tr", null, h("th", null, "Attribute"), h("th", null, "Best segment"),
      h("th", null, "Score"), h("th", null, "Runner-up"), h("th", {class: "r"}, "Margin")));
    const body = h("tbody");
    for (const [g, dims] of grouped(orderedDims())) {
      body.append(h("tr", {class: "grouprow"}, h("td", {colspan: 5}, g)));
      for (const d of dims) {
        const [a, b] = d.rows;
        if (!a) continue;
        const gap = b ? a.score - b.score : null;
        body.append(h("tr", {data: {dim: d.id}, tabIndex: 0, "aria-current": d.id === activeDim ? "true" : null},
          h("td", null, d.label),
          h("td", null, h("span", {class: "cell-trunc seg-name", title: a.segment}, a.segment)),
          h("td", null, scoreCell(a.score)),
          h("td", {class: "runner"}, b ? h("span", {class: "cell-trunc", title: b.segment}, `${b.segment} · ${fmt0(b.score)}`) : "–"),
          h("td", {class: "r"}, gap == null ? "–" : gap < 3
            ? [h("span", {class: "badge caution", title: "Less than 3 points apart: treat as a tie"}, "Close"),
               h("span", {class: "gap"}, `+${nf1.format(gap)}`)]
            : `+${nf1.format(gap)}`)));
      }
    }
    $("summary").replaceChildren(head, body);
  }
  function scoreCell(score) {
    return h("div", {class: "score"}, h("b", null, fmt0(score)),
      h("span", {class: "track"}, h("i", {style: {"--w": Math.max(0, Math.min(100, score)) + "%"}})));
  }

  // heat map colours: a single-hue ramp, interpolated
  const RAMPS = {
    light: [[240, 244, 248], [198, 216, 234], [134, 172, 211], [62, 121, 179], [15, 76, 129]],
    dark: [[26, 33, 43], [28, 52, 82], [40, 84, 132], [72, 126, 185], [128, 176, 228]],
  };
  function ramp(t, dark) {
    const stops = dark ? RAMPS.dark : RAMPS.light;
    const x = Math.max(0, Math.min(1, t)) * (stops.length - 1), i = Math.min(stops.length - 2, Math.floor(x)), f = x - i;
    const c = stops[i].map((v, k) => Math.round(v + (stops[i + 1][k] - v) * f));
    return `rgb(${c[0]},${c[1]},${c[2]})`;
  }
  function renderHeat() {
    const j = result.joint || [];
    $("heatPanel").hidden = !j.length;
    if (!j.length) return;
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const ages = [...new Set(j.map((c) => c.age_band))].sort();
    const q = {};
    for (const r of (dimResult("qark") || {rows: []}).rows) q[r.segment] = r.score;
    const counties = [...new Set(j.map((c) => c.qark))].sort((a, b) => (q[b] ?? 0) - (q[a] ?? 0));
    const cell = new Map(j.map((c) => [c.age_band + "|" + c.qark, c]));
    let lo = Infinity, hi = -Infinity;
    for (const c of j) { lo = Math.min(lo, c.score); hi = Math.max(hi, c.score); }
    const span = hi - lo || 1, best = j[0];
    const head = h("thead", null, h("tr", null, h("th", {scope: "col"}, h("span", {class: "sr"}, "Age group")),
      counties.map((c) => h("th", {scope: "col"}, c))));
    const body = h("tbody", null, ages.map((a) => h("tr", null, h("th", {scope: "row"}, a), counties.map((c) => {
      const x = cell.get(a + "|" + c);
      if (!x) return h("td");
      const t = (x.score - lo) / span, strong = dark ? t > 0.55 : t > 0.5;
      return h("td", {class: x === best ? "best" : null,
        style: {"--c": ramp(t, dark), "--t": strong ? (dark ? "#0b1622" : "#fff") : "inherit"},
        title: `${a}, ${c}: score ${fmt(x.score)} · ${fmt0(x.population)} eligible residents`}, fmt0(x.score));
    }))));
    $("heat").replaceChildren(head, body);
    $("legendBar").style.setProperty("--grad", `linear-gradient(90deg, ${ramp(0, dark)}, ${ramp(.5, dark)}, ${ramp(1, dark)})`);
    const lg = $("legendBar").parentElement;
    lg.firstElementChild.textContent = fmt0(lo);
    lg.lastElementChild.textContent = fmt0(hi);
  }

  function renderNav() {
    const nav = [], scored = new Set(result.dimensions.map((d) => d.id));
    for (const [g, dims] of grouped(orderedDims())) {
      nav.push(h("h3", null, g));
      for (const d of dims) {
        const a = d.rows[0];
        nav.push(h("button", {type: "button", data: {dim: d.id}, "aria-current": d.id === activeDim ? "true" : null},
          h("span", {class: "n"}, d.label), h("span", {class: "s"}, a ? a.segment : "No segments"),
          h("span", {class: "v"}, a ? fmt0(a.score) : "")));
      }
    }
    const skipped = profile.skip_dimensions || [];
    const avail = Object.keys(META.labels).filter((d) => !scored.has(d) && META.catalog[d] && !skipped.includes(d));
    const offDims = [...skipped.map((d) => [d, "on", "Turned off"]), ...avail.map((d) => [d, "add", "Not in this test"])]
      .filter(([d]) => !scored.has(d)).sort((a, b) => orderOf(a[0]) - orderOf(b[0]));
    if (offDims.length) {
      nav.push(h("h3", null, "Not scored"));
      for (const [d, kind, why] of offDims) {
        nav.push(h("button", {type: "button", class: "off", data: {[kind]: d}, title: `Add ${label(d)} to the test`},
          h("span", {class: "n"}, label(d)), h("span", {class: "s"}, why), h("span", {class: "v"}, icon("plus"))));
      }
    }
    $("attrNav").replaceChildren(...nav);
    $("attrSelect").replaceChildren(...orderedDims().map((d) => h("option", {value: d.id, selected: d.id === activeDim}, d.label)));
  }
  function onNavClick(e) {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.dim) return selectDim(b.dataset.dim);
    if (b.dataset.on) {
      profile.skip_dimensions = (profile.skip_dimensions || []).filter((d) => d !== b.dataset.on);
      if (!profile.skip_dimensions.length) delete profile.skip_dimensions;
      activeDim = b.dataset.on;
    } else if (b.dataset.add) {
      const dim = b.dataset.add, d = defaultSpec(dim);
      const spec = d ? d.spec : {criteria: [{indicator: META.catalog[dim][0].indicator, weight: 1, direction: "higher"}]};
      delete spec.from_defaults;
      profile.dimensions[dim] = spec;
      activeDim = dim;
    }
    editorDirty = true;
    schedule(0);
  }
  function selectDim(dim, scroll) {
    if (!dimResult(dim)) return;
    activeDim = dim;
    editorDirty = true;
    for (const el of document.querySelectorAll("#attrNav [data-dim], #summary tr[data-dim]")) {
      el.setAttribute("aria-current", String(el.dataset.dim === dim));
    }
    $("attrSelect").value = dim;
    renderDetail();
    if (scroll) $("detail").scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start"});
  }

  // ------------------------------------------------------------------ detail: criteria editor + ranking
  function renderDetail() {
    const d = dimResult(activeDim);
    if (!d) {
      $("editor").replaceChildren(h("div", {class: "editor-empty"}, "No attributes are scored. Turn on default criteria under Scope, or add an attribute from the list."));
      $("ranking").replaceChildren();
      return;
    }
    if (editorDirty || $("editor").dataset.dim !== d.id) { editorDirty = false; renderEditor(d); }
    renderRanking(d);
  }

  function renderEditor(d) {
    const dim = d.id, spec = specFor(dim), inds = META.catalog[dim] || [], crit = spec.criteria || [];
    const own = !!profile.dimensions[dim], def = defaultSpec(dim), hasDefault = def && !def.inactive;
    const total = crit.reduce((s, c) => s + Math.abs(+c.weight || 0), 0);
    const options = (sel, blank) => [blank ? h("option", {value: ""}, blank) : null,
      ...inds.map((i) => h("option", {value: i.indicator, selected: i.indicator === sel, title: i.description || ""}, pretty(i.indicator)))];

    const head = h("div", {class: "editor-head"},
      h("h3", null, label(dim)),
      h("span", {class: own ? "badge accent" : "badge", id: "specBadge"}, own ? "Custom criteria" : `Default criteria · ${def ? def.set : ""}`),
      h("span", {class: "grow"}),
      own && hasDefault ? h("button", {type: "button", class: "btn btn-quiet", id: "resetDim"}, icon("undo"), "Reset to defaults") : null,
      h("button", {type: "button", class: "btn btn-quiet", id: "offDim"}, icon("off"), "Remove from test"));

    let table;
    if (crit.length) {
      table = h("div", {class: "scroll"}, h("table", {class: "table crit-table"},
        h("thead", null, h("tr", null, h("th", null, "Indicator"), h("th", null, "Better when"), h("th", null, "Weight"),
          h("th", null, "Share"), h("th", null, "Rationale"), h("th", null, h("span", {class: "sr"}, "Remove")))),
        h("tbody", null, crit.map((c, i) => {
          const dir = c.direction || "higher", info = indInfo(dim, c.indicator);
          return h("tr", {data: {i}},
            h("td", null, h("select", {class: "ci", "aria-label": "Indicator", title: info.description || ""}, options(c.indicator))),
            h("td", null, h("div", {class: "segmented sm", role: "group", "aria-label": "Better when"},
              h("button", {type: "button", data: {dir: "higher"}, "aria-pressed": String(dir === "higher")}, "Higher"),
              h("button", {type: "button", data: {dir: "lower"}, "aria-pressed": String(dir === "lower")}, "Lower"))),
            h("td", null, h("div", {class: "w-cell"},
              h("input", {type: "range", class: "cw", min: 0, max: 1, step: 0.05, value: String(c.weight), "aria-label": "Weight"}),
              h("output", null, (+c.weight).toFixed(2)))),
            h("td", null, h("div", {class: "share"}, h("span", {class: "track"}, h("i", {style: {"--w": shareOf(c.weight, total) + "%"}})),
              h("span", {class: "pct"}, nf0.format(shareOf(c.weight, total)) + "%"))),
            h("td", {class: "why"}, c.why || info.description || ""),
            h("td", null, h("button", {type: "button", class: "btn btn-quiet btn-icon", data: {remove: i},
              "aria-label": `Remove ${pretty(c.indicator)}`, title: "Remove"}, icon("x"))));
        }))));
    } else {
      table = h("div", {class: "editor-empty"}, "No criteria yet. Add an indicator below.");
    }

    const unused = inds.filter((i) => !crit.some((c) => c.indicator === i.indicator));
    const foot = h("div", {class: "editor-foot"},
      unused.length ? h("div", {class: "field"}, h("label", {class: "label", for: "addCrit"}, "Add criterion"),
        h("select", {id: "addCrit"}, h("option", {value: ""}, "Choose an indicator…"),
          unused.map((i) => h("option", {value: i.indicator, title: i.description || ""}, pretty(i.indicator))))) : null,
      h("div", {class: "field"}, h("label", {class: "label", for: "incomeSel", title: "Compare the monthly payment with this indicator"}, "Affordability check against"),
        h("select", {id: "incomeSel"}, options(spec.income_indicator, "No check"))),
      ["age_band", "qark"].includes(dim) ? h("div", {class: "field narrow"},
        h("label", {class: "label", for: "jointW"}, "Weight in age × county"),
        h("input", {type: "number", id: "jointW", min: 0, max: 10, step: 0.1, value: String(spec.weight_in_joint ?? 0.5)})) : null);

    $("editor").dataset.dim = dim;
    $("editor").replaceChildren(head, table, foot);
  }
  const shareOf = (w, total) => (total ? Math.abs(+w || 0) / total * 100 : 0);
  function refreshShares() {
    const dim = activeDim, crit = specFor(dim).criteria || [];
    const total = crit.reduce((s, c) => s + Math.abs(+c.weight || 0), 0);
    for (const row of $("editor").querySelectorAll("tr[data-i]")) {
      const c = crit[+row.dataset.i];
      if (!c) continue;
      const pct = shareOf(c.weight, total);
      row.querySelector(".share i").style.setProperty("--w", pct + "%");
      row.querySelector(".pct").textContent = nf0.format(pct) + "%";
    }
  }
  function markCustom() {
    const b = $("specBadge");
    if (b) { b.textContent = "Custom criteria"; b.className = "badge accent"; }
  }

  function bindEditor() {
    const ed = $("editor");
    const rowIndex = (el) => { const r = el.closest("tr[data-i]"); return r ? +r.dataset.i : -1; };
    ed.addEventListener("input", (e) => {
      const dim = activeDim, t = e.target;
      if (t.classList.contains("cw")) {
        const i = rowIndex(t);
        ownSpec(dim).criteria[i].weight = +t.value;
        t.nextElementSibling.textContent = (+t.value).toFixed(2);
        markCustom(); refreshShares(); schedule();
      } else if (t.id === "jointW") {
        const v = Number(t.value);
        if (t.value.trim() === "" || !Number.isFinite(v)) delete ownSpec(dim).weight_in_joint;
        else ownSpec(dim).weight_in_joint = v;
        markCustom(); schedule();
      }
    });
    ed.addEventListener("change", (e) => {
      const dim = activeDim, t = e.target;
      if (t.classList.contains("ci")) {
        const c = ownSpec(dim).criteria[rowIndex(t)];
        c.indicator = t.value; delete c.why;
      } else if (t.id === "addCrit") {
        if (!t.value) return;
        ownSpec(dim).criteria.push({indicator: t.value, weight: 0.2, direction: "higher"});
      } else if (t.id === "incomeSel") {
        const s = ownSpec(dim);
        if (t.value) s.income_indicator = t.value; else delete s.income_indicator;
      } else return;
      editorDirty = true; schedule(0);
    });
    ed.addEventListener("click", (e) => {
      const dim = activeDim, b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.dir) {
        ownSpec(dim).criteria[rowIndex(b)].direction = b.dataset.dir;
      } else if (b.dataset.remove != null) {
        ownSpec(dim).criteria.splice(+b.dataset.remove, 1);
      } else if (b.id === "resetDim") {
        delete profile.dimensions[dim];
      } else if (b.id === "offDim") {
        profile.skip_dimensions = [...new Set([...(profile.skip_dimensions || []), dim])];
        delete profile.dimensions[dim];
        activeDim = null;
      } else return;
      editorDirty = true; schedule(0);
    });
  }

  function renderRanking(d) {
    const crit = d.spec.criteria || [], prefer = d.spec.prefer || {};
    const showPti = d.rows.some((r) => r.pti != null), showCov = d.rows.some((r) => r.coverage < 0.999);
    const sizeExtra = d.size_indicator && !crit.some((c) => c.indicator === d.size_indicator) && d.rows.some((r) => r.population != null);
    const th = (text, unit, title, right = true) => h("th", {class: right ? "r" : null, title: title || null}, text,
      unit ? h("span", {class: "unit-h"}, unit) : null);

    const head = h("thead", null, h("tr", null,
      h("th", {class: "r"}, "#"), th("Segment", null, null, false), th("Score", null, null, false),
      crit.map((c) => th(pretty(c.indicator), d.units[c.indicator], indInfo(d.id, c.indicator).description)),
      sizeExtra ? th(pretty(d.size_indicator), d.units[d.size_indicator]) : null,
      showPti ? th("Payment / income", "%", `Monthly payment over ${pretty(d.spec.income_indicator || "")}`) : null,
      showCov ? th("Data", "coverage", "Share of the criteria weight this segment has data for") : null,
      th("Bonus", "points", "Points added to this segment's score"),
      h("th", {class: "act"}, h("span", {class: "sr"}, "Exclude"))));

    const body = h("tbody", null, d.rows.map((r) => {
      const over = r.pti != null && result.max_pti && r.pti > result.max_pti;
      return h("tr", null,
        h("td", {class: "r muted"}, r.rank),
        h("td", null, h("span", {class: "cell-trunc seg-name", title: r.segment}, r.segment)),
        h("td", null, scoreCell(r.score)),
        crit.map((c) => {
          const p = r.parts[c.indicator];
          return h("td", {class: "r"}, p ? [fmt(p.value), h("span", {class: "sub"}, fmt0(p.subscore) + " / 100")] : "–");
        }),
        sizeExtra ? h("td", {class: "r"}, fmt0(r.population)) : null,
        showPti ? h("td", {class: over ? "r over" : "r", title: over ? `Above the ${fmt(result.max_pti)}% limit` : null},
          r.pti == null ? "–" : nf1.format(r.pti) + "%") : null,
        showCov ? h("td", {class: "r"}, nf0.format(r.coverage * 100) + "%") : null,
        h("td", {class: "r"}, h("input", {type: "number", class: "bonus", step: 5, min: -100, max: 100, placeholder: "0",
          value: prefer[r.segment] != null ? String(prefer[r.segment]) : "", data: {seg: r.segment},
          "aria-label": `Bonus points for ${r.segment}`})),
        h("td", {class: "act"}, h("button", {type: "button", class: "btn btn-quiet", data: {ex: r.segment},
          title: "Exclude this segment", "aria-label": `Exclude ${r.segment}`}, icon("x"))));
    }));

    const wrap = h("div", {class: "rank-wrap"}, h("div", {class: "scroll"}, h("table", {class: "table ranking"}, head, body)));
    if (d.excluded.length) {
      wrap.append(h("div", {class: "excluded"}, `Excluded (${d.excluded.length}):`,
        d.excluded.map((s) => h("button", {type: "button", class: "chip", data: {inc: s}, title: "Include again"}, s, icon("undo")))));
    }
    const notes = [h("li", null, "Data periods: " + crit.map((c) => `${pretty(c.indicator)} ${d.periods[c.indicator] ?? "–"}`).join(" · "))];
    for (const [k, n] of Object.entries(d.notes)) if (crit.some((c) => c.indicator === k)) notes.push(h("li", null, `${pretty(k)}: ${n}`));
    if (showPti && result.max_pti) notes.push(h("li", null, `Amber = monthly payment above ${fmt(result.max_pti)}% of the segment's ${pretty(d.spec.income_indicator || "")}.`));
    $("ranking").replaceChildren(wrap, h("ul", {class: "notes"}, notes));
  }
  function bindRanking() {
    const rk = $("ranking");
    rk.addEventListener("change", (e) => {
      const t = e.target;
      if (!t.classList.contains("bonus")) return;
      const s = ownSpec(activeDim);
      s.prefer = s.prefer || {};
      const v = Number(t.value);
      if (t.value.trim() !== "" && Number.isFinite(v) && v !== 0) s.prefer[t.dataset.seg] = Math.max(-100, Math.min(100, v));
      else delete s.prefer[t.dataset.seg];
      if (!Object.keys(s.prefer).length) delete s.prefer;
      markCustom(); schedule(0);
    });
    rk.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const s = ownSpec(activeDim);
      if (b.dataset.ex != null) s.exclude = [...new Set([...(s.exclude || []), b.dataset.ex])];
      else if (b.dataset.inc != null) { s.exclude = (s.exclude || []).filter((x) => x !== b.dataset.inc); if (!s.exclude.length) delete s.exclude; }
      else return;
      markCustom(); schedule(0);
    });
  }

  // ------------------------------------------------------------------ saving
  async function withButton(btn, fn) {
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  }
  function saveProfile() {
    return withButton($("saveProfileBtn"), async () => {
      const r = await api("/api/save_profile", {profile});
      META.products = r.products;
      fillProducts(r.id);
      savedSnapshot = JSON.stringify(profile);
      updateDirty();
      toast(`Saved products/${r.id}.json`);
    });
  }
  function saveRun() {
    return withButton($("saveRunBtn"), async () => {
      setStatus("busy", "Saving");
      try {
        const r = await api("/api/save_run", {profile, gender});
        const url = URL.createObjectURL(new Blob([r.markdown], {type: "text/markdown;charset=utf-8"}));
        const a = h("a", {href: url, download: r.report.split("/").pop()});
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        toast(`Run ${r.run_id} saved · ${r.report}`);
        loadHistory();
      } finally { setStatus("ok", "Up to date"); }
    });
  }
  async function loadHistory() {
    try {
      const rows = await api("/api/runs");
      $("history").replaceChildren(...(rows.length ? rows.slice(0, 12).map((r) => h("div", {class: "run"},
        h("span", {class: "id"}, "#" + r.run_id), h("b", {title: r.product_name}, r.product_name),
        h("span", {class: "when"}, `${(r.run_at || "").replace("T", " ").slice(0, 16)} · ${r.gender === "total" ? "all" : r.gender}`)))
        : [h("p", {class: "muted small"}, "No saved runs yet.")]));
    } catch (e) {
      $("history").replaceChildren(h("p", {class: "muted small"}, "Could not load saved runs."));
    }
  }

  // ------------------------------------------------------------------ start
  document.addEventListener("DOMContentLoaded", () => {
    init().catch((e) => { setStatus("error", "Not loaded"); showAlert(`Could not load the app: ${e.message}`); });
  });
})();
