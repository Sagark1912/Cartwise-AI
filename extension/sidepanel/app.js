// CartWise AI panel: the side panel, and the panel inside the page's own CartWise card.
// Overview -> Compare (four stores) -> History (per source) -> Reviews (per store) -> For you.
// Everything shown comes from the backend's research; missing data is shown as missing.
// Opened in a normal browser tab (dev preview): ?dev=<demo-slug> or ?product=<id>.
const { esc, rupees, when, day, kindTag, reasonList, credBadge, reviewCard, chartSvg, donutSvg, legend, bar,
  setEvidence, evidenceList, claim, claimList, fmtVal } = CWUI;
const DEFAULT_API = "http://localhost:8000";
const isExtension = typeof chrome !== "undefined" && chrome.storage && chrome.storage.session;
const params = new URLSearchParams(location.search);
const EMBEDDED_TAB = params.get("tab") ? Number(params.get("tab")) : null;

const state = {
  api: DEFAULT_API, tab: "overview", match: null, research: null, compare: null, questions: null, questionsError: null,
  answers: {}, notes: "", result: null, resultFromCache: false, loadingKey: null, discover: null,
  discoverSeen: null, pageUrl: null, reviewStore: null, reviewGroup: "genuine", busy: false
};
const $ = (id) => document.getElementById(id);
const STORE_ICON = { "amazon.in": "🅰", "flipkart.com": "🅵", "croma.com": "🅲", "reliancedigital.in": "🆁" };

async function api(path, options) {
  const res = await fetch(state.api + path, options);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

function setStatus(text) { $("status").textContent = text || ""; }

function showMessage(icon, title, body) {
  $("productBar").classList.add("hidden");
  $("tabs").classList.add("hidden");
  $("openReportTop").classList.add("hidden");
  $("refreshBtn").classList.add("hidden");
  $("view").innerHTML = `<div class="empty"><div class="big">${icon}</div><h3>${esc(title)}</h3><p>${body}</p></div>`;
}

function showLoading(text) {
  $("view").innerHTML = `<div class="spinner"></div><p class="muted" style="text-align:center">${esc(text)}</p>
    <div class="card" aria-hidden="true"><div class="skeleton" style="width:40%"></div><div class="skeleton" style="height:34px;width:70%"></div><div class="skeleton"></div><div class="skeleton" style="width:85%"></div></div>`;
}

function reportUrl() {
  const path = `report/index.html?product=${state.match.product_id}`;
  return isExtension ? chrome.runtime.getURL(path) : `${location.origin}/dev/extension/${path}`;
}

// ---- answers are kept for the session (per product), so switching tabs doesn't lose them
async function saveAnswers() {
  if (!isExtension || !state.match) return;
  try { await chrome.storage.session.set({ [`answers_${state.match.product_id}`]: { answers: state.answers, notes: state.notes } }); } catch (e) { /* ignore */ }
}
async function loadAnswers(pid) {
  if (!isExtension) return;
  try {
    const saved = (await chrome.storage.session.get(`answers_${pid}`))[`answers_${pid}`];
    if (saved) { state.answers = saved.answers || {}; state.notes = saved.notes || ""; }
  } catch (e) { /* ignore */ }
}

// ---------- loading ----------
async function loadCompare(productId) {
  try {
    const cmp = await api(`/api/products/${productId}/compare`);
    if (state.match && state.match.product_id === productId) {
      state.compare = cmp;
      if (state.tab === "compare") renderCompare();
    }
  } catch (e) { /* ignore */ }
}

async function loadInsights(productId) {
  try {
    const ins = await api(`/api/products/${productId}/insights`);
    if (state.match && state.match.product_id === productId) {
      state.insights = ins;
      if (state.tab === "overview") renderOverview();
      else if (state.tab === "history") renderHistory();
    }
  } catch (e) { /* ignore */ }
}

async function loadQuestions(productId) {
  state.questionsError = null;
  try {
    const q = await api(`/api/products/${productId}/questions`);
    if (state.match && state.match.product_id === productId) {
      state.questions = q;
      if (state.tab === "foryou" && !state.result) renderForYou();
    }
  } catch (e) {
    if (state.match && state.match.product_id === productId) {
      state.questionsError = e.message;
      if (state.tab === "foryou" && !state.result) renderForYou();
    }
  }
}

async function loadProduct(match) {
  const key = `${match.product_id}:${match.listing_id}`;
  if (state.loadingKey === key && state.research) return render();
  state.loadingKey = key;
  Object.assign(state, { match, research: null, compare: null, insights: null, questions: null, questionsError: null, result: null, resultFromCache: false, answers: {}, notes: "", reviewStore: null,
    historyOverride: null, historyDays: undefined, historyStore: "all" });
  await loadAnswers(match.product_id);
  $("productBar").classList.remove("hidden");
  $("tabs").classList.remove("hidden");
  $("openReportTop").classList.remove("hidden");
  $("openReportTop").href = reportUrl();
  $("refreshBtn").classList.remove("hidden");
  $("productMeta").textContent = `${match.title} · Researching…`;
  showLoading("Researching this product: identity, prices on each store, price history and reviews…");
  // Load questions, category comparison & AI insights in the background so Overview renders immediately.
  loadQuestions(match.product_id);
  loadCompare(match.product_id);
  loadInsights(match.product_id);
  try {
    const research = await api(`/api/products/${match.product_id}/research`);
    state.research = research;
    if (research.advice && research.advice.verdicts && research.advice.evidence) {
      state.result = research.advice;
      state.resultFromCache = true;
      setEvidence(research.advice.evidence);
    }
    updateMeta();
    render();
  } catch (e) {
    showMessage("⚠️", "Couldn't reach the CartWise backend",
      `Start it with <code>uvicorn app.main:app --port 8000</code> in the backend folder.<br><span class="muted">${esc(e.message)}</span>`);
  }
}

async function refreshResearch() {
  if (!state.match) return;
  const pid = state.match.product_id;
  const research = await api(`/api/products/${pid}/research`);
  // A period picked on the History tab keeps its own copy of the history: refresh that too,
  // otherwise newly fetched history would never show.
  let override = null;
  if (state.historyOverride && state.historyDays !== undefined) {
    try { override = (await api(`/api/products/${pid}/history?days=${state.historyDays}`)).history; } catch (e) { /* keep old */ }
  }
  if (!state.match || state.match.product_id !== pid) return;
  state.research = research;
  if (override) state.historyOverride = override;
  updateMeta();
  if (state.tab !== "foryou") render();
}

function updateMeta() {
  const r = state.research;
  const found = r.stores.filter((s) => s.status === "found").length;
  $("productMeta").textContent = `${r.product.category} · ${found} store${found === 1 ? "" : "s"} matched · ${r.reviews.total} reviews read`;
}

// ---------- views ----------
function switchTab(tab) {
  state.tab = tab;
  if (state.research) render();
}

function render() {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));
  ({ overview: renderOverview, compare: renderCompare, history: renderHistory, reviews: renderReviews, foryou: renderForYou })[state.tab]();
  // Entrance motion only when a tab opens or another product loads, never on background refreshes
  const key = `${state.tab}|${state.loadingKey}`;
  if (state.animKey !== key) { state.animKey = key; playIntro(); }
}

// ---------- motion ----------
const reduceMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let introTimer = null;
function playIntro() {
  const view = $("view");
  if (reduceMotion()) return;
  view.classList.remove("anim");
  void view.offsetWidth;          // restart the CSS animations
  view.classList.add("anim");
  clearTimeout(introTimer);
  introTimer = setTimeout(() => view.classList.remove("anim"), 1900);
  countUp(view.querySelectorAll(".hero-price, .sr-price, .tile b, .result-hero .price"));
}

// Prices count up to their value (from 85%), ending on the exact text that was rendered
function countUp(els) {
  els.forEach((el) => {
    const final = el.textContent;
    const m = final.match(/₹([\d,]+)/);
    if (!m) return;
    const target = Number(m[1].replace(/,/g, ""));
    if (!target) return;
    const t0 = performance.now(), dur = 700;
    const step = (t) => {
      if (!el.isConnected) return;
      const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      el.textContent = k < 1 ? final.replace(m[0], rupees(target * (0.85 + 0.15 * e))) : final;
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

// ---------- theme: dark by default, light on request (remembered per browser) ----------
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const btn = $("themeBtn");
  if (btn) {
    btn.setAttribute("aria-label", theme === "dark" ? "Switch to light theme" : "Switch to dark theme");
    btn.title = btn.getAttribute("aria-label");
    btn.classList.toggle("is-light", theme === "light");
  }
}
function savedTheme() { try { return localStorage.getItem("cw_theme") || "dark"; } catch (e) { return "dark"; } }
applyTheme(savedTheme());
if ($("themeBtn")) {
  $("themeBtn").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    try { localStorage.setItem("cw_theme", next); } catch (e) { /* private mode: just this session */ }
    applyTheme(next);
  });
}

const CONF_BADGE = {
  reference: ["Reference listing", "yellow"], exact: ["Exact Product Match", "best"], probable: ["Probable Match", "lilac"],
  uncertain: ["Uncertain Match", "cred-suspicious"]
};
const confBadge = (c) => (CONF_BADGE[c] ? `<span class="badge ${CONF_BADGE[c][1]}">${c === "exact" || c === "reference" ? "✓ " : ""}${CONF_BADGE[c][0]}</span>` : "");

function renderOverview() {
  const r = state.research, p = r.product;
  const offers = r.offers.filter((o) => o.match_confidence !== "uncertain");
  const lowest = offers.find((o) => o.is_lowest) || offers[0];
  const attrs = Object.entries(p.attributes || {}).filter(([k]) => !["model_numbers"].includes(k));
  const bestConf = offers.some((o) => o.match_confidence === "exact") ? "exact" : (offers[0] && offers[0].match_confidence) || "reference";

  // Pick the best available price history series for the Overview chart
  let chartSeries = [];
  for (const h of r.history || []) {
    const s = (h.series || []).find((x) => x.coverage && x.coverage.level !== "unavailable" && x.points && x.points.length >= 2);
    if (s) { chartSeries.push({ ...h, points: s.points }); break; }
  }

  const rv = r.reviews || { total: 0, counts: { genuine: 0, uncertain: 0, suspicious: 0 } };
  const pct = (n) => (rv.total ? Math.round((100 * (n || 0)) / rv.total) : 0);

  const fallbackThumb = `<svg viewBox="0 0 40 40" width="34" height="34" fill="none" stroke="var(--primary)" stroke-width="1.8"><rect x="7" y="9" width="26" height="22" rx="4"/><path d="M7 25l7-6 5 5 4-4 10 8"/><circle cx="15" cy="16" r="2.2"/></svg>`;

  $("view").innerHTML = `<div class="overview-grid">
    <div class="card hero-product span-2">
      <div class="hero-thumb">${p.image ? `<img src="${esc(p.image)}" alt="">` : fallbackThumb}</div>
      <div class="hero-info">
        <div class="hero-title">${esc(p.title)}</div>
        <div class="hero-sub">${esc(p.brand || "Brand not stated")}${p.model ? ` · ${esc(p.model.toUpperCase())}` : ""} · ${esc(p.category)}</div>
        <div>${confBadge(bestConf)}</div>
        ${attrs.length ? `<div class="chips">${attrs.slice(0, 4).map(([k, v]) => `<span class="chip">${esc(k.replace(/_gb$/, "").replace(/_/g, " "))}: ${esc(v)}${/_gb$/.test(k) ? " GB" : ""}</span>`).join("")}</div>` : ""}
      </div>
    </div>

    <div class="card deal-card">
      <div class="card-head">
        <h3>Best price found</h3>
        <button class="link-action" data-go-tab="compare">Compare (${r.stores.filter((s) => s.status === "found").length}/${r.stores.length}) →</button>
      </div>
      ${lowest ? `
        <div class="hero-price">${rupees(lowest.total)}</div>
        <div class="deal-meta">
          ${lowest.list_price && lowest.list_price > lowest.total ? `<span class="deal-mrp">${rupees(lowest.list_price)}</span>` : ""}
          ${lowest.discount_pct > 0 ? `<span class="deal-disc">↓ ${lowest.discount_pct}%</span>` : ""}
          <span class="muted">on ${esc(lowest.store_name)} · checked ${esc(when(lowest.last_checked || lowest.last_seen))}</span>
        </div>
      ` : '<p class="muted">No price recorded yet.</p>'}
      <div class="store-list">${storeRows(r, lowest)}</div>
      ${lowest ? `<a class="btn full" href="${esc(lowest.url)}" target="_blank" rel="noopener">View on ${esc(lowest.store_name)} →</a>` : ""}
    </div>

    <div class="card">
      <div class="card-head">
        <h3>Price history <span class="muted" style="font-weight:500">last 30 days</span></h3>
        <button class="link-action" data-go-tab="history">Details →</button>
      </div>
      ${(() => {
        const allStats = (r.history || []).flatMap((h) => (h.series || []).map((s) => s.stats).filter((st) => st && st.lowest != null));
        const histLow = allStats.length ? Math.min(...allStats.map((st) => st.lowest)) : null;
        const histHigh = allStats.length ? Math.max(...allStats.map((st) => st.highest)) : null;
        const avgs = allStats.map((st) => st.time_weighted_average || st.average).filter((v) => v != null);
        const histAvg = avgs.length ? avgs.reduce((a, b) => a + b, 0) / avgs.length : null;
        if (histLow == null) return '<p class="muted">Not enough history points yet. CartWise tracks prices as you browse.</p>';
        return `<div class="tiles">
          <div class="tile low"><span>Lowest</span><b>${rupees(histLow)}</b></div>
          <div class="tile high"><span>Highest</span><b>${rupees(histHigh)}</b></div>
          ${histAvg != null ? `<div class="tile"><span>Average</span><b>${rupees(histAvg)}</b></div>` : ""}
        </div>`;
      })()}
    </div>

    <div class="card">
      <div class="card-head">
        <h3>Reviews</h3>
        <button class="link-action" data-go-tab="reviews">See All →</button>
      </div>
      ${rv.total ? `
        <div class="donut-wrap">
          ${donutSvg(rv.counts, rv.total)}
          <div class="donut-list">
            <div class="donut-item"><span class="donut-label"><i class="dot genuine"></i>Likely Genuine</span><span class="donut-val">${pct(rv.counts.genuine)}%</span></div>
            <div class="donut-item"><span class="donut-label"><i class="dot suspicious"></i>Suspicious</span><span class="donut-val">${pct(rv.counts.suspicious)}%</span></div>
            <div class="donut-item"><span class="donut-label"><i class="dot uncertain"></i>Uncertain</span><span class="donut-val">${pct(rv.counts.uncertain)}%</span></div>
          </div>
        </div>
      ` : '<p class="muted">No reviews read on the pages opened so far.</p>'}
    </div>

    ${(() => {
          const ins = state.insights;
          return ins ? `<div class="card span-2">
        <div class="card-head"><h3>AI product insights</h3><span class="badge ${ins.ai_generated ? "lilac" : "cred-uncertain"}">${ins.ai_generated ? "Gemini AI" : "Rule-based"}</span></div>
        <p><b>Worth buying?</b> ${esc(ins.worth_buying)}</p>
        <p><b>Price &amp; deal:</b> ${esc(ins.price_deal)}</p>
        ${ins.before_buying && ins.before_buying.length ? `<div class="muted" style="margin-top:6px"><b>Check before buying:</b><ul style="margin:4px 0 0 16px;padding:0">${ins.before_buying.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
      </div>` : `<div class="card span-2"><div class="card-head"><h3>AI product insights</h3></div><p class="muted">Generating insights…</p></div>`;
        })()}

    <div class="rec-banner span-2">
      <div class="rec-banner-left">
        <div class="rec-spark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"><path d="M12 2l1.8 5.2L19 9l-5.2 1.8L12 16l-1.8-5.2L5 9l5.2-1.8L12 2Zm7 12 .9 2.6L22.5 17l-2.6.9L19 20.5l-.9-2.6L15.5 17l2.6-.9L19 14Z"/></svg>
        </div>
        <div>
          <div class="rec-banner-title">Personalized Recommendation</div>
          <div class="rec-banner-sub">Based on your preferences and product research</div>
        </div>
      </div>
      <button class="btn sm" data-go-tab="foryou">View Recommendations →</button>
    </div></div>`;

      $("view").querySelectorAll("[data-go-tab]").forEach((el) => {
        el.addEventListener("click", () => switchTab(el.dataset.goTab));
      });
    }

// One row per research store, like a world-clock list: label on the left, big price on the right.
// The lowest price for this exact variant is the dark row.
function storeRows(r, lowest) {
  const byStore = {}, relByStore = {};
  r.offers.forEach((o) => { if (!byStore[o.store]) byStore[o.store] = o; });
  (r.related_offers || []).forEach((o) => { if (!relByStore[o.store]) relByStore[o.store] = o; });
  const LABEL = { reference: "Exact listing", exact: "Exact match", probable: "Probable match", uncertain: "Uncertain match" };
  return r.stores.map((s) => {
    const o = s.status === "found" && byStore[s.store];
    const rel = !o && relByStore[s.store];
    const icon = STORE_ICON[s.store] || "";
    if (o) {
      const on = lowest && o.listing_id === lowest.listing_id;
      return `<a class="store-row ${on ? "on" : ""}" href="${esc(o.url)}" target="_blank" rel="noopener">
        <span class="sr-left"><span class="sr-label">${esc(LABEL[o.match_confidence] || "Listing")}${on ? " · lowest" : ""}</span><span class="sr-name">${icon} ${esc(s.store_name)}</span></span>
        <span class="sr-price">${rupees(o.total)}</span>${on ? '<i class="sr-dot" aria-hidden="true"></i>' : ""}</a>`;
    }
    if (rel) {
      return `<button type="button" class="store-row" data-go-tab="compare" title="${esc(rel.variant_note || "")}">
        <span class="sr-left"><span class="sr-label">Same model · ${rel.relation === "other_variant" ? "other variant" : "variant not stated"}</span><span class="sr-name">${icon} ${esc(s.store_name)}</span></span>
        <span class="sr-price soft">${rupees(rel.total)}</span></button>`;
    }
    return `<a class="store-row empty-row" href="${esc(s.search_url || "#")}" target="_blank" rel="noopener">
      <span class="sr-left"><span class="sr-label">Not checked yet</span><span class="sr-name">${icon} ${esc(s.store_name)}</span></span>
      <span class="sr-search">Search ↗</span></a>`;
  }).join("");
}

function offerCard(o) {
    const here = o.url === state.pageUrl;
    const how = {
      search: '<span class="badge lilac" title="Seen on the store\'s search results page">From search results</span>',
      web: '<span class="badge lilac" title="Found by web search; may be out of date">Web result · check price</span>'
    }[o.origin] || "";
    const offersByType = {};
    (o.offers || []).forEach((x) => { (offersByType[x.type] = offersByType[x.type] || []).push(x.text); });
    return `<div class="card offer ${o.is_lowest ? "lowest" : ""}">
    <div class="row"><h3>${STORE_ICON[o.store] || ""} ${esc(o.store_name)}</h3><span>${confBadge(o.match_confidence)} ${how} ${o.is_lowest ? '<span class="badge best">Lowest</span>' : ""}</span></div>
    <div class="row"><div><span class="price">${rupees(o.price)}</span> <span class="muted">listed price</span>
      ${o.list_price ? `<div class="muted">MRP <s>${rupees(o.list_price)}</s> · <b class="save-txt">${o.discount_pct}% off</b></div>` : '<div class="muted">MRP not shown</div>'}</div></div>
    <div class="muted">Shipping: ${o.shipping_known ? (o.delivery_fee ? rupees(o.delivery_fee) : "free (stated)") : "not shown"}
      ${o.final_price != null ? ` · total ${rupees(o.final_price)}` : ""}${o.delivery_text ? ` · ${esc(o.delivery_text)}` : ""}</div>
    <div class="muted">${esc(o.availability_label)} · ${esc(o.seller || "Seller not shown")}${o.seller_rating ? ` (${o.seller_rating}★ seller)` : ""}${o.rating ? ` · ${Math.round(o.rating * 10) / 10}/5 by buyers` : ""}</div>
    ${o.warranty || o.returns_policy ? `<div class="muted">${o.warranty ? "Warranty: " + esc(o.warranty) : ""}${o.warranty && o.returns_policy ? " · " : ""}${o.returns_policy ? "Returns: " + esc(o.returns_policy) : ""}</div>` : ""}
    ${Object.keys(offersByType).length ? `<details><summary>Offers shown on the page (not deducted)</summary>${Object.entries(offersByType).map(([t, xs]) =>
      `<div><b>${esc({ bank: "Bank / card", coupon: "Coupon", membership: "Membership", exchange: "Exchange", other: "Other" }[t] || t)}</b><ul>${xs.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`).join("")}</details>` : ""}
    <div class="muted">Source: ${esc(o.price_source)} · checked ${esc(when(o.last_checked || o.last_seen))}</div>
    <div style="margin-top:6px">${here ? '<span class="badge yellow">You are here</span>' : `<a href="${esc(o.url)}" target="_blank" rel="noopener">Open on ${esc(o.store_name)} →</a>`}</div>
  </div>`;
  }

  // The same model on another store, but not confirmed as the exact variant being viewed
  function relatedCard(o) {
    const cls = { other_variant: "yellow", variant_unconfirmed: "lilac", possible_match: "cred-suspicious" }[o.relation] || "lilac";
    const ai = /AI check/.test(o.variant_note || "") ? ' <span class="badge lilac">AI checked</span>' : "";
    return `<div class="card offer related">
    <div class="row"><h3>${STORE_ICON[o.store] || ""} ${esc(o.store_name)}</h3><span><span class="badge ${cls}">${esc(o.relation_text)}</span>${ai}</span></div>
    <div class="muted" title="${esc(o.variant_title || "")}">${esc(o.variant_note || "")}</div>
    <div class="row"><div><span class="price">${rupees(o.price)}</span> <span class="muted">listed price</span>
      ${o.list_price && o.discount_pct ? `<div class="muted">MRP <s>${rupees(o.list_price)}</s> · <b class="save-txt">${o.discount_pct}% off</b></div>` : ""}</div></div>
    <div class="muted">${esc(o.availability_label)} · ${esc(o.seller || "Seller not shown")}${o.rating ? ` · ${Math.round(o.rating * 10) / 10}/5 by buyers` : ""}</div>
    <div class="muted">Source: ${esc(o.price_source)} · checked ${esc(when(o.last_checked || o.last_seen))}</div>
    <div style="margin-top:6px"><a href="${esc(o.url)}" target="_blank" rel="noopener">Open on ${esc(o.store_name)} →</a></div>
  </div>`;
  }

  function specsHtml(limit = 8) {
    const s = state.research.specs;
    if (!s.length) return `<div class="card"><h3>Specifications</h3><p class="muted">No specifications were stated on the pages read so far.</p></div>`;
    return `<div class="card"><h3>Specifications</h3>
    <table class="specs">${s.slice(0, limit).map((x) => `<tr><th>${esc(x.name)}</th><td>${esc(x.value)}</td></tr>`).join("")}</table>
    <p class="muted">As stated on: ${esc([...new Set(s.map((x) => x.source))].join(", "))}${s.length > limit ? ` · ${s.length - limit} more in the full report` : ""}</p></div>`;
  }

  function renderCompare() {
    const r = state.research;
    const byStore = {};
    r.offers.forEach((o) => { if (!byStore[o.store]) byStore[o.store] = o; });
    const related = r.related_offers || [];
    const relByStore = {};
    related.forEach((o) => { if (!relByStore[o.store]) relByStore[o.store] = o; });
    const cards = r.stores.map((s) => s.status === "found" && byStore[s.store] ? offerCard(byStore[s.store]) :
      relByStore[s.store] ? relatedCard(relByStore[s.store]) :
      `<div class="card missing-store"><div class="row"><h3>${STORE_ICON[s.store] || ""} ${esc(s.store_name)}</h3><span class="badge cred-uncertain">No exact match found</span></div>
      <p class="muted">CartWise hasn't seen this exact variant on ${esc(s.store_name)} yet. Nothing is filled in.</p>
      <a class="chip" href="${esc(s.search_url || "#")}" target="_blank" rel="noopener">Search ${esc(s.store_name)} ↗</a></div>`).join("");

    const others = (state.compare && state.compare.products || []).filter((p) => p.product_id !== state.match.product_id).slice(0, 12);
    const categorySection = others.length ? `<div class="card">
    <div class="card-head"><h3>Similar ${esc(r.product.category)} researched (${others.length})</h3>
      ${state.compare.personalised ? '<span class="badge lilac">Ranked for you</span>' : ""}</div>
    ${others.map((p) => `<div class="nr">
      <div class="row"><b>${esc(p.title)}</b><span class="price" style="font-size:16px">${rupees(p.best_price)}</span></div>
      <div class="muted">${esc(p.store_name)}${p.rating ? ` · ${p.rating}★` : ""}${state.compare.personalised ? ` · <b>Fit ${p.fit_pct}%</b>` : ""}${p.discount_pct ? ` · ${p.discount_pct}% off` : ""}</div>
      ${p.strengths && p.strengths.length ? `<div class="chips">${p.strengths.slice(0, 3).map((s) => `<span class="chip good">👍 ${esc(s)}</span>`).join("")}</div>` : ""}
      <div style="margin-top:4px"><a href="${esc(p.url)}" target="_blank" rel="noopener">Open on ${esc(p.store_name)} →</a></div>
    </div>`).join("")}
  </div>` : "";

    const aiCmp = state.compare && state.compare.ai_analysis;
    const aiCompareCard = aiCmp ? `<div class="card">
    <div class="card-head"><h3>AI comparison</h3><span class="badge ${aiCmp.ai_generated ? "lilac" : "cred-uncertain"}">${aiCmp.ai_generated ? "Gemini AI" : "Rule-based"}</span></div>
    <p>${esc(aiCmp.summary)}</p>
    ${aiCmp.differences && aiCmp.differences.length ? `<div style="margin:6px 0"><b>Key differences:</b><ul style="margin:4px 0 0 16px;padding:0">${aiCmp.differences.map((d) => `<li><b>${esc(d.aspect)}:</b> ${esc(d.detail)}</li>`).join("")}</ul></div>` : ""}
    ${aiCmp.value_assessment ? `<p><b>Value for money:</b> ${esc(aiCmp.value_assessment)}</p>` : ""}
    ${aiCmp.verdict ? `<p><b>Verdict:</b> ${esc(aiCmp.verdict)}</p>` : ""}
  </div>` : "";

    const shownStores = new Set(r.stores.map((s) => s.store));
    const extraRelated = related.filter((o) => !shownStores.has(o.store) && relByStore[o.store] === o);
    const relatedNote = related.length ? `<p class="muted">Cards marked <b>Same model</b> are this model in another variant (for example another colour), or a listing whose page doesn't say which variant it is. They're shown to compare prices, but they aren't counted as the price of the exact variant you're viewing.</p>` : "";
    $("view").innerHTML = `<div class="compare-grid">${cards}${extraRelated.map(relatedCard).join("")}</div>` + relatedNote +
      (r.offers.length <= 1 ? `<div class="card row"><span class="muted">Want CartWise to search other stores with Gemini?</span><button type="button" class="btn sm" id="discoverBtn">Find on other stores ↻</button></div>` : "") +
      aiCompareCard + categorySection + specsHtml() +
      (state.discover && state.discover.message ? `<p class="muted">${esc(state.discover.message)}</p>` : "") +
      `<a class="btn ghost full" href="${esc(reportUrl())}" target="_blank" rel="noopener">Open full research report ↗</a>`;
    const dBtn = $("discoverBtn");
    if (dBtn) {
      dBtn.addEventListener("click", async () => {
        dBtn.disabled = true;
        dBtn.textContent = "Searching with Gemini…";
        try {
          state.discover = await api(`/api/products/${state.match.product_id}/discover?listing_id=${state.match.listing_id}`, { method: "POST" });
          await refreshResearch();
          loadCompare(state.match.product_id);
        } catch (e) {
          dBtn.disabled = false;
          dBtn.textContent = "Retry search ↻";
        }
      });
    }
  }

  function seriesCard(h, s) {
    const st = s.stats || {};
    const cov = s.coverage || {};
    return `<div class="series">
    <div class="row"><b>${esc(s.source_label)}</b><span class="badge ${cov.level === "full" ? "best" : cov.level === "partial" ? "yellow" : "cred-uncertain"}">${esc({ full: "Full", partial: "Partial", unavailable: "Unavailable" }[cov.level] || cov.level)}</span></div>
    <div class="muted">${esc(cov.text || "")}${s.message && cov.level === "unavailable" ? "" : ""}</div>
    ${cov.level !== "unavailable" && s.line && s.line.length >= 2 ? chartSvg([{ ...h, points: s.line, step: true }]) : ""}
    ${!st.observations && s.held_price != null && cov.level !== "unavailable" ? `<div class="muted">No price change in this period: the price held at <b>${rupees(s.held_price)}</b>.</div>` : ""}
    ${st.observations && cov.level !== "unavailable" ? `${s.line ? "" : chartSvg([{ ...h, points: s.points }])}
      <div class="stats"><span>Lowest <b>${rupees(st.lowest)}</b></span><span>Highest <b>${rupees(st.highest)}</b></span>
        <span>${st.time_weighted_average ? "Average per day" : "Average"} <b>${rupees(st.time_weighted_average || st.average)}</b></span><span>Latest <b>${rupees(st.most_recent)}</b> (${esc(st.most_recent_date || "")})</span></div>
      <div class="muted">${st.total_observations || st.observations} ${s.kind === "provider" ? "price change(s)" : "observation(s)"}${st.first_date ? ` · first ${esc(st.first_date)}` : ""}${st.last_date ? ` · last ${esc(st.last_date)}` : ""}${st.checks ? ` · ${st.checks} checks from ${esc(st.first_check)} to ${esc(st.last_check)}` : ""}</div>
      ${s.provider_reported && s.provider_reported.average_price ? `<div class="muted">Provider's own figures: lowest ${rupees(s.provider_reported.lowest_price)} (${esc(s.provider_reported.lowest_price_date || "")}), average ${rupees(s.provider_reported.average_price)}${s.provider_url ? ` · <a href="${esc(s.provider_url)}" target="_blank" rel="noopener">view on AIPriceHistory</a>` : ""}</div>` : ""}` : ""}
    <div class="muted">${s.retrieved_at ? "Retrieved " + esc(when(s.retrieved_at)) : ""}${s.note ? " · " + esc(s.note) : ""}</div>
  </div>`;
  }

  function renderHistory() {
    const r = state.research;
    const allHist = state.historyOverride || r.history || [];
    if (!allHist.length) {
      $("view").innerHTML = `<div class="card"><h3>Price history</h3><p class="muted">No CartWise price history yet. We'll build your price history as we collect more price observations.</p></div>`;
      return;
    }
    const days = state.historyDays !== undefined ? state.historyDays : 30;
    const storeFilter = state.historyStore || "all";
    const hist = storeFilter === "all" ? allHist : allHist.filter((h) => h.store === storeFilter);
    const statusFor = (id) => (r.history_status || []).find((x) => x.listing_id === id);
    const ins = state.insights;
    const priceAiCard = ins && ins.price_wait_or_buy ? `<div class="card">
    <div class="card-head"><h3>AI price intelligence</h3><span class="badge ${ins.ai_generated ? "lilac" : "cred-uncertain"}">${ins.ai_generated ? "Gemini AI" : "Rule-based"}</span></div>
    <p>${esc(ins.price_deal)}</p>
    <p><b>Buy or wait?</b> ${esc(ins.price_wait_or_buy)}</p>
  </div>` : "";
    const periods = [[7, "7d"], [30, "30d"], [90, "90d"], [0, "All"]];
    const controls = `<div class="hist-controls">
    <div class="seg" role="group" aria-label="Period">${periods.map(([d, lbl]) =>
      `<button type="button" class="${days === d ? "on" : ""}" aria-pressed="${days === d}" data-hist-days="${d}">${lbl}</button>`
    ).join("")}</div>
    ${allHist.length > 1 ? `<select id="histStoreSel" class="select" aria-label="Store">
      <option value="all" ${storeFilter === "all" ? "selected" : ""}>All stores (${allHist.length})</option>
      ${allHist.map((h) => `<option value="${esc(h.store)}" ${storeFilter === h.store ? "selected" : ""}>${esc(h.store_name)}</option>`).join("")}
    </select>` : ""}
  </div>`;
    $("view").innerHTML = priceAiCard + controls + `<p class="muted">${days ? `Previous ${days} days` : "All available history"}, per store and per source. AIPriceHistory and CartWise Records are kept separate.</p>` +
      hist.map((h) => {
        const st = statusFor(h.listing_id);
        const isAmz = h.store.startsWith("amazon");
        const providerMissing = isAmz && !h.series.some((s) => s.kind === "provider");
        return `<div class="card">
        <div class="row"><h3>${STORE_ICON[h.store] || ""} ${esc(h.store_name)}</h3><span class="muted">now ${rupees(h.current)}</span></div>
        <p style="margin:2px 0 6px">${esc(h.verdict)}</p>
        ${h.series.map((s) => seriesCard(h, s)).join("")}
        ${providerMissing && st ? `<p class="muted">Amazon history: ${esc(st.message || st.status)}</p>` : ""}
        ${isAmz ? `<div class="row" style="margin-top:6px"><button type="button" class="btn ghost sm" data-fetch-hist="${h.listing_id}">Fetch AIPriceHistory ↻</button><span class="muted" id="histMsg_${h.listing_id}"></span></div>` : ""}
      </div>`;
      }).join("");
    $("view").querySelectorAll("[data-hist-days]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const d = Number(btn.dataset.histDays);
        state.historyDays = d;
        try {
          const res = await api(`/api/products/${state.match.product_id}/history?days=${d}`);
          state.historyOverride = res.history;
        } catch (e) { /* keep existing */ }
        renderHistory();
      });
    });
    const sel = $("histStoreSel");
    if (sel) {
      sel.addEventListener("change", () => {
        state.historyStore = sel.value;
        renderHistory();
      });
    }
    $("view").querySelectorAll("[data-fetch-hist]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lid = btn.dataset.fetchHist;
        const msgEl = $(`histMsg_${lid}`);
        btn.disabled = true;
        btn.textContent = "Fetching AIPriceHistory…";
        try {
          const res = await api(`/api/listings/${lid}/history/refresh`, { method: "POST" });
          await refreshResearch();
          const afterMsg = $(`histMsg_${lid}`);
          if (afterMsg && res && res.message) afterMsg.textContent = res.message;
        } catch (e) {
          btn.disabled = false;
          btn.textContent = "Retry AIPriceHistory ↻";
          if (msgEl) msgEl.textContent = e.message;
        }
      });
    });
  }

  function storeReviewSection(s) {
    const c = s.credibility;
    if (s.availability) return `<div class="card"><h3>${STORE_ICON[s.store] || ""} ${esc(s.store_name)} reviews</h3><p class="muted">${esc(s.availability)}</p>
    ${s.store_rating ? `<p class="small">Store rating shown: ${s.store_rating}/5${s.store_rating_count ? ` from ${s.store_rating_count} ratings` : ""} (not analysed: no text).</p>` : ""}</div>`;
    return `<div class="card">
    <h3>${STORE_ICON[s.store] || ""} ${esc(s.store_name)} reviews <span class="muted">(${s.review_count} read)</span></h3>
    <div class="credbar"><span class="cred-genuine" style="width:${(100 * c.genuine) / s.review_count}%"></span><span class="cred-uncertain" style="width:${(100 * c.uncertain) / s.review_count}%"></span><span class="cred-suspicious" style="width:${(100 * c.suspicious) / s.review_count}%"></span></div>
    <div class="row muted"><span>${c.genuine} likely genuine</span><span>${c.uncertain} uncertain</span><span>${c.suspicious} suspicious</span></div>
    ${s.signals.map((g) => `<div class="signal"><b>Pattern</b>${esc(g.text)} A signal to weigh, not proof.</div>`).join("")}
    ${(s.activity.bursts || []).map((b) => `<div class="signal"><b>Review burst</b>${b.count} reviews between ${esc(b.start)} and ${esc(b.end)}${b.context.length ? " (" + esc(b.context.join("; ")) + ")" : ""}.</div>`).join("")}
    ${(s.activity.notes || []).map((n) => `<p class="muted">${esc(n)}</p>`).join("")}
    ${s.themes.positive.length || s.themes.complaints.length ? `<div class="chips">${s.themes.positive.map((t) => `<span class="chip good">👍 ${esc(t)}</span>`).join("")}${s.themes.complaints.map((t) => `<span class="chip bad">👎 ${esc(t)}</span>`).join("")}</div>` : ""}
    <details open><summary>Most useful positive (${s.positive.length})</summary>${s.positive.map((x) => reviewCard(x)).join("") || '<p class="muted">Not enough credible positive reviews.</p>'}</details>
    <details><summary>Most useful negative (${s.negative.length})</summary>${s.negative.map((x) => reviewCard(x)).join("") || '<p class="muted">No credible negative reviews.</p>'}</details>
  </div>`;
  }

  function renderReviews() {
    const r = state.research.reviews;
    const ordered = [...r.stores].sort((a, b) => (a.availability ? 1 : 0) - (b.availability ? 1 : 0));
    const group = r.groups[state.reviewGroup] || [];
    $("view").innerHTML = `
    <div class="card">
      <h3>Across all stores <span class="muted">(${r.total} reviews read)</span></h3>
      <div class="row muted"><span>${r.counts.genuine} likely genuine</span><span>${r.counts.uncertain} uncertain</span><span>${r.counts.suspicious} suspicious</span></div>
      <p style="margin:6px 0">${esc(r.summary.summary)} <span class="badge lilac">${r.summary.source === "ai" ? "AI summary" : "Summary"}</span></p>
      <p class="muted">Based on ${r.summary.based_on} likely genuine or uncertain reviews; suspicious ones are left out. ${esc(r.disclaimer)}</p>
      ${r.unavailable_signals.length ? `<p class="muted">Not available for this check: ${esc(r.unavailable_signals.join("; "))}.</p>` : ""}
      ${r.similarity_groups.filter((g) => g.assessment === "copied_wording").map((g) => `<div class="signal"><b>Similar wording</b>${g.size} reviews ${g.platforms.length > 1 ? "across " + esc(g.platforms.join(" and ")) : ""} share near-identical text (${esc(g.kind)}, similarity ${g.similarity}).</div>`).join("")}
    </div>
    ${ordered.map(storeReviewSection).join("")}
    <div class="store-switch">${["genuine", "uncertain", "suspicious"].map((k) => `<button data-group="${k}" class="${state.reviewGroup === k ? "active" : ""}">${{ genuine: "Likely genuine", uncertain: "Uncertain", suspicious: "Suspicious" }[k]} (${r.counts[k]})</button>`).join("")}</div>
    <div class="card cols">${group.slice(0, 15).map((x) => reviewCard(x)).join("") || '<p class="muted">None.</p>'}</div>`;
    document.querySelectorAll("[data-group]").forEach((b) => b.addEventListener("click", () => { state.reviewGroup = b.dataset.group; renderReviews(); }));
  }

  function renderForYou() {
    if (state.busy) return showLoading(RECOMMEND_LOADING);
    if (state.result) return renderResult();
    if (state.questionsError) {
      $("view").innerHTML = `<div class="card"><div class="signal">Couldn't load questions: ${esc(state.questionsError)}</div>
      <button class="btn sm" id="retryQ">Try again</button></div>`;
      $("retryQ").addEventListener("click", () => { state.questionsError = null; renderForYou(); loadQuestions(state.match.product_id); });
      return;
    }
    const q = state.questions;
    if (!q || !q.questions) {
      return showLoading("Preparing personalized questions for this product…");
    }
    const qs = q.questions;
    const goLabel = () => {
      const answered = qs.filter((x) => state.answers[x.id]).length;
      return `Research & recommend${answered < qs.length ? ` (${answered}/${qs.length} answered)` : ""}`;
    };
    $("view").innerHTML = `
    <p class="muted">${qs.length} questions for this ${esc(q.category)}${q.source === "ai" ? ", tailored by AI" : ""}, based on ${q.based_on.products_found} product(s) found${q.based_on.criteria_that_differ.length ? ` (differing on ${esc(q.based_on.criteria_that_differ.slice(0, 3).join(", "))})` : ""}. Skip any you can't answer.</p>
    ${(q.notes || []).map((n) => `<p class="muted">ℹ️ ${esc(n)}</p>`).join("")}
    <div class="questions-grid">
      ${qs.map((x) => `<div class="q" data-qid="${esc(x.id)}"><div class="q-text">${esc(x.text)}</div><div class="opts">
        ${x.options.map((o) => `<button type="button" class="opt ${state.answers[x.id] === o.label ? "selected" : ""}" data-q="${esc(x.id)}" data-o="${esc(o.label)}" ${o.note ? `title="${esc(o.note)}"` : ""}>${esc(o.label)}</button>`).join("")}
        <button type="button" class="opt skip ${state.answers[x.id] === "__skip__" ? "selected" : ""}" data-q="${esc(x.id)}" data-o="__skip__">Skip</button>
      </div></div>`).join("")}
    </div>
    <div class="q"><div class="q-text">Anything else CartWise should know? <span class="muted">(optional)</span></div>
      <textarea id="notes" rows="2" placeholder="e.g. I wear glasses, I mostly use it on flights">${esc(state.notes)}</textarea></div>
    <button type="button" class="btn full" id="go">${goLabel()}</button>`;

    document.querySelectorAll(".opt").forEach((b) => b.addEventListener("click", () => {
      const qid = b.dataset.q, val = b.dataset.o;
      state.answers[qid] = val;
      saveAnswers();
      // Update selection in-place so scroll position is preserved
      const group = b.closest(".q");
      if (group) group.querySelectorAll(".opt").forEach((btn) => btn.classList.toggle("selected", btn.dataset.o === val));
      $("go").textContent = goLabel();
    }));
    $("notes").addEventListener("input", (e) => { state.notes = e.target.value; saveAnswers(); });
    $("go").addEventListener("click", recommend);
  }

  const RECOMMEND_LOADING = "Comparing the evidence (specs, credible reviews, prices, history) against your answers…";

  async function recommend() {
    if (state.busy) return;
    state.busy = true;
    const pid = state.match.product_id;
    showLoading(RECOMMEND_LOADING);
    let error = null, result = null;
    try {
      result = await api("/api/recommend", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ product_id: pid, answers: { ...state.answers, _notes: state.notes } }),
      });
    } catch (e) {
      error = e;
    } finally {
      state.busy = false;
    }
    // The buyer may have opened another product meanwhile: drop the answer.
    if (!state.match || state.match.product_id !== pid) return;
    if (result) {
      state.result = result;
      state.resultFromCache = false;
      setEvidence(result.evidence);
      loadCompare(pid);
    }
    // Only draw on the For You tab; another tab the buyer switched to stays as it is.
    if (state.tab !== "foryou") return;
    if (error) {
      $("view").innerHTML = `<div class="card"><div class="signal">Couldn't get a recommendation: ${esc(error.message)}</div>
      <button class="btn ghost sm" id="backQ">Back to questions</button></div>`;
      $("backQ").addEventListener("click", () => renderForYou());
      return;
    }
    renderResult();
    playIntro();
  }

  function breakdown(v) {
    return `<details><summary>Score breakdown</summary><table class="records">
    <tr><th>Criterion</th><th>Weight</th><th>Assessment</th><th>Adds</th></tr>
    ${v.score_breakdown.map((r) => `<tr><td>${esc(r.criterion)}</td><td>${r.weight_pct}%</td><td>${esc(r.assessment)}</td><td>${r.contribution_pct == null ? "–" : r.contribution_pct + "%"}</td></tr>`).join("")}
  </table><p class="muted">${esc(v.score_note)}</p></details>`;
  }

  function verdictCard(v, title, cls) {
    if (!v) return "";
    return `<div class="card verdict ${cls}">
    <div class="vlabel">${title}</div>
    <h3>${esc(v.title)}</h3>
    <div class="row"><span class="price">${rupees(v.best_price)}</span><span>on <a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.store_name)}</a></span></div>
    <div class="muted">Fit for your needs ${v.fit_pct}% · evidence covers ${v.evidence_coverage_pct}% of what you care about</div>
    ${v.ai_note ? `<p>${claim(v.ai_note)}</p>` : ""}
    ${reasonList(v.reasons)}
    ${v.missing_information && v.missing_information.length ? `<p class="muted">Missing: ${esc(v.missing_information.join("; "))}</p>` : ""}
    ${v.score_breakdown ? breakdown(v) : ""}
  </div>`;
  }

  function purchaseOptions(v) {
    const opts = v.purchase_options || [];
    if (!opts.length) return "";
    return `<div class="card"><h3>Where to buy this exact product</h3>
    ${opts.map((o) => `<div class="nr"><div class="row"><b>${o.recommended ? "⭐ " : ""}${esc(o.store_name)}</b><span>${rupees(o.listed_price)}${o.shipping == null ? " + shipping?" : o.shipping ? " + " + rupees(o.shipping) : ""}</span></div>
      <div class="muted">${esc(o.notes.join(" · "))}</div>
      ${o.conditional_offers.length ? `<div class="muted">Offers (not deducted): ${esc(o.conditional_offers.join(" | "))}</div>` : ""}
      ${o.why ? `<p class="small">${esc(o.why)}</p>` : ""}${evidenceList(o.evidence_ids)}
      <a href="${esc(o.url)}" target="_blank" rel="noopener">Open listing →</a></div>`).join("")}
  </div>`;
  }

  function renderResult() {
    const r = state.result, v = r.verdicts, ex = r.explanation || {}, b = ex.best || {};
    $("view").innerHTML = `
    <div class="row" style="margin-bottom:8px">
      <span class="muted">${state.resultFromCache ? "Saved recommendation" : "Updated recommendation"}</span>
      <button type="button" class="link-action" id="againTop">Edit answers →</button>
    </div>
    <div class="ai-status ${r.ai_status === "ai_validated" ? "ok" : ""}">${esc(r.ai_status_text || "")}</div>
    ${(r.notes || []).map((n) => `<div class="signal">${esc(n)}</div>`).join("")}
    <div class="result-hero">
      <div class="vlabel">Best overall for you</div>
      <h3>${esc(v.best_overall.title)}</h3>
      <div class="row"><div class="price">${rupees(v.best_overall.best_price)}</div><div>on ${esc(v.best_overall.store_name)}</div></div>
      <div class="hero-muted">Fit ${v.best_overall.fit_pct}% · evidence covers ${v.best_overall.evidence_coverage_pct}% · ${r.products_compared} product${r.products_compared === 1 ? "" : "s"} compared</div>
      ${reasonList(v.best_overall.reasons)}
      <a class="btn" href="${esc(v.best_overall.url)}" target="_blank" rel="noopener">View offer →</a>
    </div>
    <div class="card">${breakdown(v.best_overall)}</div>
    ${purchaseOptions(v.best_overall)}
    <div class="card explain">
      <h3>Research explanation <span class="badge lilac">${ex.source === "ai" ? "AI, checked against evidence" : "CartWise rules"}</span></h3>
      ${b.why_suitable ? `<h4>Why it suits you</h4><p>${claim(b.why_suitable)}</p>` : ""}
      <h4>Biggest advantages</h4>${claimList(b.advantages)}
      <h4>Limitations</h4>${claimList(b.disadvantages)}
      <h4>Trade-offs</h4>${claimList(b.trade_offs)}
      <h4>Recurring complaints</h4>${claimList(b.recurring_complaints)}
      <h4>Reviews that support this</h4>${claimList(b.supporting_reviews)}
      ${b.price_assessment ? `<h4>Is the price reasonable?</h4><p>${claim(b.price_assessment)}</p>` : ""}
      ${b.better_alternative ? `<h4>Better alternative?</h4><p>${claim(b.better_alternative)}</p>` : ""}
      ${(b.before_buying || []).length ? `<h4>Before you buy</h4><ul>${b.before_buying.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      ${(b.missing_information || []).length ? `<h4>Missing information</h4><ul>${b.missing_information.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      ${b.data_quality ? `<p class="muted">${esc(b.data_quality)}</p>` : ""}
      <p class="muted">Tags show where each point comes from: ${kindTag("spec")} store page, ${kindTag("reviews")} buyers, ${kindTag("price")} price records, ${kindTag("analysis")} CartWise's judgement. Open "Evidence" under any point to see the source.</p>
    </div>
    ${verdictCard(v.best_budget, "Best budget option", "v-budget")}
    ${verdictCard(v.best_alternative, "Best alternative", "v-alt")}
    ${(v.not_recommended || []).length ? `<div class="card"><h3>Not recommended for you</h3>${v.not_recommended.map((n) => `
      <div class="nr"><b>${esc(n.title)}</b> <span class="muted">${rupees(n.best_price)} · ${esc(n.store_name)}</span>${n.ai_note ? `<p>${claim(n.ai_note)}</p>` : ""}${reasonList(n.reasons)}</div>`).join("")}</div>` : ""}
    ${(v.also_considered || []).length ? `<div class="card"><h3>Also considered</h3><p class="muted">These meet your requirements but fit a little less well.</p>${v.also_considered.map((n) => `
      <div class="nr"><b>${esc(n.title)}</b> <span class="muted">${rupees(n.best_price)} · ${esc(n.store_name)} · fit ${n.fit_pct}%</span>${reasonList(n.reasons)}</div>`).join("")}</div>` : ""}
    ${(r.research_more || []).length ? `<div class="card"><h3>Worth researching too</h3>
      <p class="muted">AI suggestions only: CartWise hasn't checked their prices, specs or reviews. Open one on a store to add it to the comparison.</p>
      ${r.research_more.map((a) => `<div class="nr"><b>${esc(a.name)}</b><p class="muted">${esc(a.why)}</p><div class="chips">${a.search_links.map((l) => `<a class="chip" href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.store_name)} ↗</a>`).join("")}</div></div>`).join("")}</div>` : ""}
    <div class="row"><button class="btn ghost" id="again">Change my answers</button>
    <a class="btn ghost" href="${esc(reportUrl())}" target="_blank" rel="noopener">Full report ↗</a></div>`;
    const resetAnswers = () => { state.result = null; state.resultFromCache = false; renderForYou(); };
    $("again").addEventListener("click", resetAnswers);
    $("againTop").addEventListener("click", resetAnswers);
  }

  // ---------- wiring ----------
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  $("refreshBtn").addEventListener("click", () => { if (state.match) refreshResearch().catch(() => { }); });

  function showSearch(s) {
    $("productBar").classList.add("hidden");
    $("tabs").classList.add("hidden");
    $("openReportTop").classList.add("hidden");
    $("refreshBtn").classList.add("hidden");
    const r = s.search;
    if (!r) return showLoading("Reading the search results…");
    $("view").innerHTML = `<div class="empty"><div class="big">🔎</div><h3>Noted ${r.count} products${r.query ? ` for "${esc(r.query)}"` : ""}</h3>
    <p>CartWise saved their prices and ratings as research candidates (${esc(r.category)}). Open any product and CartWise will research it, compare it with these, and ask questions for this kind of product.</p></div>`;
  }

  async function showTab(tabId) {
    const key = `tab_${tabId}`;
    const s = (await chrome.storage.session.get(key))[key];
    if (!s) {
      state.loadingKey = null;
      return showMessage("🛒", "Open a product or search results page",
        "Search for a product or open a product page on Amazon.in, Flipkart, Croma, Reliance Digital (or another shop), and CartWise starts researching it.");
    }
    if (s.kind === "search") { state.loadingKey = null; return showSearch(s); }
    state.discover = s.discover || null;
    const dKey = s.discover && `${s.discover.status}:${s.discover.added || 0}`;
    if (state.research && s.match && state.loadingKey === `${s.match.product_id}:${s.match.listing_id}` && dKey !== state.discoverSeen) {
      state.discoverSeen = dKey;
      return refreshResearch().catch(() => { });
    }
    state.discoverSeen = dKey;
    state.pageUrl = s.page && s.page.url;
    if (s.status === "loading") return showLoading(`Reading ${s.page.title || "the page"}…`);
    if (s.status === "error") return showMessage("⚠️", "Couldn't reach the CartWise backend",
      `Start it with <code>uvicorn app.main:app --port 8000</code> in the backend folder.<br><span class="muted">${esc(s.error)}</span>`);
    loadProduct(s.match);
  }

  async function startExtension() {
    const { apiBase } = await chrome.storage.local.get("apiBase");
    state.api = apiBase || DEFAULT_API;
    setStatus("Reads only product and search pages you open. Nothing else is sent.");
    if (EMBEDDED_TAB !== null) {
      document.body.classList.add("embedded");
      showTab(EMBEDDED_TAB);
      chrome.storage.session.onChanged.addListener((changes) => { if (changes[`tab_${EMBEDDED_TAB}`]) showTab(EMBEDDED_TAB); });
      return;
    }
    const current = async () => (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
    let tab = await current();
    if (tab) showTab(tab.id);
    chrome.tabs.onActivated.addListener(({ tabId }) => showTab(tabId));
    chrome.storage.session.onChanged.addListener(async (changes) => {
      tab = await current();
      if (tab && changes[`tab_${tab.id}`]) showTab(tab.id);
    });
  }

  async function startDev() {
    // Browser preview: /dev/extension/sidepanel/index.html?dev=<demo slug> or ?product=<id>
    state.api = location.protocol.startsWith("http") ? location.origin : DEFAULT_API;
    setStatus("Dev preview (not running inside the extension).");
    try {
      const productId = params.get("product");
      if (productId) {
        const research = await api(`/api/products/${productId}/research`);
        const here = research.offers.find((o) => o.origin === "page") || research.offers[0];
        state.pageUrl = here && here.url;
        return loadProduct({ product_id: Number(productId), listing_id: here && here.listing_id, title: research.product.title });
      }
      const slug = params.get("dev");
      if (!slug) return showMessage("🧪", "Dev preview", "Add <code>?dev=sonix-pulse-300</code> or <code>?product=1</code> to the URL.");
      const catalog = await api("/demo-store/catalog.json");
      const item = catalog.listings.find((l) => l.slug === slug);
      if (!item) return showMessage("❓", "Unknown demo product", esc(slug));
      const { history, product, base_price, slug: _s, suspicious, ...page } = item;
      state.pageUrl = page.url;
      const match = await api("/api/match", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(page) });
      state.discover = await api(`/api/products/${match.product_id}/discover?listing_id=${match.listing_id}`, { method: "POST" });
      loadProduct(match);
    } catch (e) {
      showMessage("⚠️", "Couldn't reach the CartWise backend", esc(e.message));
    }
  }

  isExtension ? startExtension() : startDev();
