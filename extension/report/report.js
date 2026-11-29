// Full research report: identity, four-store comparison, price history per source, review
// intelligence per store, the recommendation with its evidence, and what was/wasn't checked.
const { esc, rupees, when, day, kindTag, reasonList, reviewCard, chartSvg, legend, bar,
        setEvidence, evidenceList, claim, claimList, fmtVal } = CWUI;
// same theme as the side panel (dark unless the buyer switched to light)
try { document.documentElement.dataset.theme = localStorage.getItem("cw_theme") || "dark"; } catch (e) { document.documentElement.dataset.theme = "dark"; }
const params = new URLSearchParams(location.search);
const PRODUCT = Number(params.get("product"));

async function apiBase() {
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    const { apiBase } = await chrome.storage.local.get("apiBase");
    return apiBase || "http://localhost:8000";
  }
  return location.origin;
}

const section = (title, sub, html) => `<h2>${esc(title)} ${sub ? `<small>${esc(sub)}</small>` : ""}</h2>${html}`;

function verdictBlock(v, label) {
  if (!v) return "";
  return `<div class="card verdict"><div class="vlabel">${label}</div><h3>${esc(v.title)}</h3>
    <div class="row"><span class="price">${rupees(v.best_price)}</span><a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(v.store_name)} →</a></div>
    <div class="muted">Fit ${v.fit_pct}% · evidence covers ${v.evidence_coverage_pct}% of your priorities</div>
    ${v.ai_note ? `<p>${claim(v.ai_note)}</p>` : ""}${reasonList(v.reasons)}
    ${v.missing_information && v.missing_information.length ? `<p class="muted">Missing: ${esc(v.missing_information.join("; "))}</p>` : ""}
    ${v.score_breakdown ? `<details><summary>Score breakdown</summary><table class="data"><tr><th>Criterion</th><th>Weight</th><th>Assessment</th><th>Adds</th></tr>
      ${v.score_breakdown.map((r) => `<tr><td>${esc(r.criterion)}</td><td>${r.weight_pct}%</td><td>${esc(r.assessment)}</td><td>${r.contribution_pct == null ? "–" : r.contribution_pct + "%"}</td></tr>`).join("")}</table>
      <p class="muted">${esc(v.score_note || "")}</p></details>` : ""}</div>`;
}

function adviceHtml(a) {
  if (!a || !a.verdicts) {
    return `<div class="card"><p>No recommendation yet. Answer the questions in the CartWise panel ("For you") to get a personalised one.</p></div>`;
  }
  setEvidence(a.evidence || []);
  const v = a.verdicts, b = (a.explanation || {}).best || {};
  const po = v.best_overall.purchase_options || [];
  return `
    <div class="ai-status ${a.ai_status === "ai_validated" ? "ok" : ""}">${esc(a.ai_status_text || "")}</div>
    <div class="card"><b>Your answers:</b> ${a.answers.map((x) => `${esc(x.question)} <i>${esc(x.answer)}</i>`).join(" · ") || "none (all skipped)"}</div>
    ${a.notes.map((n) => `<div class="signal">${esc(n)}</div>`).join("")}
    <div class="grid2">
      ${verdictBlock(v.best_overall, "Best overall")}
      <div class="card explain"><h3>Research explanation <span class="badge lilac">${a.explanation.source === "ai" ? "AI, checked against evidence" : "CartWise rules"}</span></h3>
        <h4>Why it suits you</h4><p>${claim(b.why_suitable)}</p>
        <h4>Advantages</h4>${claimList(b.advantages)}<h4>Limitations</h4>${claimList(b.disadvantages)}
        <h4>Trade-offs</h4>${claimList(b.trade_offs)}
        <h4>Recurring complaints</h4>${claimList(b.recurring_complaints)}
        <h4>Supporting reviews</h4>${claimList(b.supporting_reviews)}
        <h4>Is the price reasonable?</h4><p>${claim(b.price_assessment)}</p>
        ${b.better_alternative ? `<h4>Better alternative?</h4><p>${claim(b.better_alternative)}</p>` : ""}
        <h4>Before you buy</h4><ul>${(b.before_buying || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        ${(b.missing_information || []).length ? `<h4>Missing information</h4><ul>${b.missing_information.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>
    </div>
    ${po.length ? `<div class="tablewrap"><table class="data"><tr><th>Where to buy</th><th>Listed price</th><th>Shipping</th><th>Notes</th><th>Offers (not deducted)</th></tr>
      ${po.map((o) => `<tr class="${o.recommended ? "me" : ""}"><td>${o.recommended ? "⭐ " : ""}<a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.store_name)}</a></td><td>${rupees(o.listed_price)}</td>
        <td>${o.shipping == null ? "not shown" : o.shipping ? rupees(o.shipping) : "free"}</td><td class="muted">${esc(o.notes.join(" · "))}${o.why ? "<br><b>" + esc(o.why) + "</b>" : ""}</td>
        <td class="muted">${esc(o.conditional_offers.join(" | ") || "–")}</td></tr>`).join("")}</table></div>` : ""}
    <div class="grid2">${verdictBlock(v.best_budget, "Best budget option")}${verdictBlock(v.best_alternative, "Best alternative")}</div>
    ${v.not_recommended.length ? `<div class="card"><h3>Not recommended</h3>${v.not_recommended.map((n) => `<div class="nr"><b>${esc(n.title)}</b> <span class="muted">${rupees(n.best_price)} · ${esc(n.store_name)}</span>${reasonList(n.reasons)}</div>`).join("")}</div>` : ""}
    ${(v.also_considered || []).length ? `<div class="card"><h3>Also considered</h3>${v.also_considered.map((n) => `<div class="nr"><b>${esc(n.title)}</b> <span class="muted">${rupees(n.best_price)} · ${esc(n.store_name)} · fit ${n.fit_pct}%</span>${reasonList(n.reasons)}</div>`).join("")}</div>` : ""}
    ${(a.evidence || []).length ? `<details class="card"><summary>All evidence used (${a.evidence.length})</summary><table class="data"><tr><th>ID</th><th>Fact</th><th>Value</th><th>Source</th><th>Status</th><th>Collected</th></tr>
      ${a.evidence.map((e) => `<tr><td class="muted">${esc(e.id)}</td><td>${esc(e.field)}</td><td>${esc(fmtVal(e.value))}</td><td>${e.source_url ? `<a href="${esc(e.source_url)}" target="_blank" rel="noopener">${esc(e.source)}</a>` : esc(e.source)}</td><td>${esc(e.status)}</td><td class="muted">${esc(when(e.collected_at))}</td></tr>`).join("")}</table></details>` : ""}`;
}

function compareHtml(c) {
  if (!c.products.length) return `<div class="card"><p>No products to compare yet.</p></div>`;
  return `<div class="tablewrap"><table class="data">
    <tr><th>Product (variant)</th><th>Best price</th><th>Stores</th>${c.personalised ? "<th>Fit for you</th>" : ""}<th>Buyer rating</th><th>Review credibility</th><th>Price trend</th><th>Strengths (evidence)</th><th>Weaknesses</th></tr>
    ${c.products.map((p) => `<tr class="${p.product_id === PRODUCT ? "me" : ""}">
      <td><a href="?product=${p.product_id}">${esc(p.title)}</a>${Object.keys(p.attributes || {}).length ? `<div class="muted">${esc(Object.entries(p.attributes).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(", "))}</div>` : ""}
        ${p.requirement_issues.length ? `<div class="muted">${esc(p.requirement_issues[0].text || p.requirement_issues[0])}</div>` : ""}</td>
      <td><b>${rupees(p.best_price)}</b><div class="muted"><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.store_name)}</a>${p.discount_pct ? ` · ${p.discount_pct}% off` : ""}${p.within_budget ? "" : " · over budget"}</div></td>
      <td>${p.stores_count}</td>
      ${c.personalised ? `<td><b>${p.fit_pct}%</b><div class="muted">evidence ${p.evidence_coverage_pct}%</div></td>` : ""}
      <td>${p.rating ? p.rating + "/5" : "–"}</td>
      <td>${p.review_counts.genuine + p.review_counts.uncertain + p.review_counts.suspicious ? `${p.review_counts.genuine} genuine · ${p.review_counts.uncertain} uncertain · ${p.review_counts.suspicious} suspicious` : '<span class="muted">no reviews read</span>'}</td>
      <td class="muted">${esc(p.price_verdict)}</td>
      <td><div class="tags">${p.strengths.map((s) => `<span class="tag-good">${esc(s)}</span>`).join("") || '<span class="muted">–</span>'}</div></td>
      <td><div class="tags">${p.weaknesses.map((s) => `<span class="tag-bad">${esc(s)}</span>`).join("") || '<span class="muted">–</span>'}</div></td>
    </tr>`).join("")}
  </table></div>
  <p class="muted">${c.personalised ? "Fit uses your latest answers. " : "Answer the questions in the panel to see how well each product fits you. "}Strengths and weaknesses come only from specs stated on store pages and from credible reviews. Fit scores are relative judgements, not measurements.</p>`;
}

function storesHtml(r) {
  const byStore = {};
  r.offers.forEach((o) => { if (!byStore[o.store]) byStore[o.store] = o; });
  const relByStore = {};
  (r.related_offers || []).forEach((o) => { if (!relByStore[o.store]) relByStore[o.store] = o; });
  return `<div class="tablewrap"><table class="data">
    <tr><th>Store</th><th>Match</th><th>Listed price</th><th>MRP / discount</th><th>Shipping</th><th>Stock</th><th>Seller</th><th>Warranty / returns</th><th>Offers (not deducted)</th><th>Checked</th></tr>
    ${r.stores.map((s) => {
      const o = byStore[s.store];
      const rel = relByStore[s.store];
      if ((!o || s.status !== "found") && rel) {
        return `<tr><td><a href="${esc(rel.url)}" target="_blank" rel="noopener">${esc(rel.store_name)}</a></td>
          <td><span class="badge yellow">${esc(rel.relation_text)}</span><div class="muted">${esc(rel.variant_note || "")}</div></td>
          <td><b>${rupees(rel.price)}</b><div class="muted">not counted for this variant</div></td>
          <td colspan="6" class="muted">${esc(rel.availability_label)}${rel.seller ? " · " + esc(rel.seller) : ""}</td>
          <td class="muted">${esc(rel.price_source)}<br>${esc(when(rel.last_checked || rel.last_seen))}</td></tr>`;
      }
      if (!o || s.status !== "found") return `<tr><td>${esc(s.store_name)}</td><td colspan="9" class="muted">No exact match found yet${s.search_url ? ` · <a href="${esc(s.search_url)}" target="_blank" rel="noopener">search ↗</a>` : ""}</td></tr>`;
      return `<tr><td><a href="${esc(o.url)}" target="_blank" rel="noopener">${esc(o.store_name)}</a>${o.is_lowest ? ' <span class="badge best">Lowest</span>' : ""}</td>
        <td>${esc(o.match_confidence || "")}</td><td><b>${rupees(o.price)}</b></td>
        <td>${o.list_price ? `${rupees(o.list_price)} · ${o.discount_pct}% off` : '<span class="muted">not shown</span>'}</td>
        <td>${o.shipping_known ? (o.delivery_fee ? rupees(o.delivery_fee) : "free") : '<span class="muted">not shown</span>'}${o.delivery_text ? `<div class="muted">${esc(o.delivery_text)}</div>` : ""}</td>
        <td>${esc(o.availability_label)}</td><td>${esc(o.seller || "not shown")}${o.seller_rating ? ` (${o.seller_rating}★)` : ""}</td>
        <td class="muted">${esc([o.warranty, o.returns_policy].filter(Boolean).join(" · ") || "not shown")}</td>
        <td class="muted">${esc((o.offers || []).map((x) => x.text).join(" | ") || "–")}</td>
        <td class="muted">${esc(o.price_source)}<br>${esc(when(o.last_checked || o.last_seen))}</td></tr>`;
    }).join("")}</table></div>
    ${r.matches.uncertain.length ? `<div class="card"><h3>Possible matches kept out of the comparison</h3>${r.matches.uncertain.map((u) => `<div class="nr"><b>${esc(u.store_name)}</b>: <a href="${esc(u.url)}" target="_blank" rel="noopener">${esc(u.title)}</a> ${u.price ? rupees(u.price) : ""}<div class="muted">${esc(u.reasons.join(" · "))}</div></div>`).join("")}</div>` : ""}`;
}

function historyHtml(h, statuses) {
  return h.map((x) => {
    const st = (statuses || []).find((s) => s.listing_id === x.listing_id);
    return `<div class="card"><h3>${esc(x.store_name)} <small class="muted">${esc((x.coverage || {}).text || "")}</small></h3>
      <p>${esc(x.verdict)}</p>
      ${x.series.map((s) => `<div class="series"><b>${esc(s.source_label)}</b> · ${esc((s.coverage || {}).text || "")}${s.retrieved_at ? ` · retrieved ${esc(when(s.retrieved_at))}` : ""}
        ${s.stats && s.stats.observations ? chartSvg([{ ...x, points: s.points }], 900, 200) + `<div class="stats"><span>Lowest <b>${rupees(s.stats.lowest)}</b></span><span>Highest <b>${rupees(s.stats.highest)}</b></span><span>${s.stats.time_weighted_average ? "Average per day" : "Average"} <b>${rupees(s.stats.time_weighted_average || s.stats.average)}</b></span><span>Latest <b>${rupees(s.stats.most_recent)}</b> (${esc(s.stats.most_recent_date)})</span><span>${s.stats.observations} records</span></div>
          <details><summary>Records</summary><table class="data">${s.points.slice().reverse().map((p) => `<tr><td>${esc(p.date)}</td><td>${rupees(p.price)}</td><td class="muted">${esc(s.source_label)}</td></tr>`).join("")}</table></details>` : ""}
        ${s.note ? `<div class="muted">${esc(s.note)}</div>` : ""}</div>`).join("")}
      ${st && x.store.startsWith("amazon.") && !x.series.some((s) => s.kind === "provider") ? `<p class="muted">Amazon history provider: ${esc(st.message || st.status)}</p>` : ""}
    </div>`;
  }).join("");
}

function reviewsHtml(r) {
  const per = r.stores.map((s) => `<div class="card"><h3>${esc(s.store_name)} <small class="muted">${s.review_count} reviews read</small></h3>
    ${s.availability ? `<p class="muted">${esc(s.availability)}</p>` : `
      <p>${s.credibility.genuine} likely genuine · ${s.credibility.uncertain} uncertain · ${s.credibility.suspicious} suspicious</p>
      ${s.themes.positive.length ? `<p>👍 ${esc(s.themes.positive.join(", "))}</p>` : ""}${s.themes.complaints.length ? `<p>👎 ${esc(s.themes.complaints.join(", "))}</p>` : ""}
      ${(s.activity.bursts || []).map((b) => `<div class="signal"><b>Burst</b>${b.count} reviews ${esc(b.start)}–${esc(b.end)}${b.context.length ? " (" + esc(b.context.join("; ")) + ")" : ""}</div>`).join("")}
      <div class="grid2"><div class="cols"><h4>Most useful positive</h4>${s.positive.map((x) => reviewCard(x)).join("") || '<p class="muted">None.</p>'}</div>
      <div class="cols"><h4>Most useful negative</h4>${s.negative.map((x) => reviewCard(x)).join("") || '<p class="muted">None.</p>'}</div></div>`}</div>`).join("");
  const group = (k, label) => `<details class="card"${k === "suspicious" ? " open" : ""}><summary><b>${label}</b> (${r.counts[k]})</summary>
    ${(r.groups[k] || []).map((x) => reviewCard(x)).join("") || '<p class="muted">None.</p>'}</details>`;
  return `<div class="card"><h3>Across stores <span class="badge lilac">${r.summary.source === "ai" ? "AI summary" : "Summary"}</span></h3><p>${esc(r.summary.summary)}</p>
      <p class="muted">${esc(r.disclaimer || "")} ${r.unavailable_signals.length ? "Not available: " + esc(r.unavailable_signals.join("; ")) + "." : ""}</p>
      ${r.similarity_groups.map((g) => `<div class="signal"><b>Similar wording (${esc(g.assessment.replace(/_/g, " "))})</b>${g.size} reviews${g.platforms.length > 1 ? " on " + esc(g.platforms.join(" and ")) : ""}, ${esc(g.kind)} match, similarity ${g.similarity}</div>`).join("")}</div>
    ${per}${group("genuine", "Likely genuine")}${group("uncertain", "Uncertain")}${group("suspicious", "Suspicious")}`;
}

function specsHtml(s) {
  if (!s.length) return `<div class="card"><p>No specifications were stated on the pages read so far.</p></div>`;
  return `<div class="tablewrap"><table class="data"><tr><th>Specification</th><th>Value</th><th>Source</th></tr>
    ${s.map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.value)}</td><td class="muted">${esc(x.source)}</td></tr>`).join("")}</table></div>`;
}

async function main() {
  const base = await apiBase();
  const get = (p) => fetch(base + p).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); });
  const root = document.getElementById("report");
  if (!PRODUCT) { root.innerHTML = '<div class="empty"><h3>No product selected</h3></div>'; return; }
  try {
    const [r, c] = await Promise.all([get(`/api/products/${PRODUCT}/research`), get(`/api/products/${PRODUCT}/compare`)]);
    document.title = `${r.product.title} · CartWise report`;
    const obs = r.history.reduce((a, h) => a + h.series.reduce((b, s) => b + ((s.stats || {}).observations || 0), 0), 0);
    const found = r.stores.filter((s) => s.status === "found").length;
    root.innerHTML = `
      <h1 style="margin:6px 0 2px">${esc(r.product.title)}</h1>
      <p class="muted">${esc(r.product.category)}${r.product.brand ? " · brand: " + esc(r.product.brand) : ""}${r.product.model ? " · model: " + esc(r.product.model.toUpperCase()) : ""}
        ${Object.keys(r.product.attributes || {}).length ? " · " + esc(Object.entries(r.product.attributes).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(", ")) : ""}</p>
      <div class="facts">
        <div class="fact"><b>${found}/4</b><span>research stores matched</span></div>
        <div class="fact"><b>${c.products.length}</b><span>products compared</span></div>
        <div class="fact"><b>${obs}</b><span>price records</span></div>
        <div class="fact"><b>${r.reviews.total}</b><span>reviews analysed</span></div>
        <div class="fact"><b>${r.specs.length}</b><span>specs found</span></div>
        <div class="fact"><b>${r.ai.enabled ? esc(r.ai.provider) : "off"}</b><span>AI analysis</span></div>
      </div>
      ${section("Recommendation", "based on your answers", adviceHtml(r.advice))}
      ${section("Four-store comparison", "this exact variant", storesHtml(r))}
      ${section("Comparison dashboard", `${c.products.length} ${r.product.category} researched`, compareHtml(c))}
      ${section("Price history", "previous 30 days, per store and source", historyHtml(r.history, r.history_status))}
      ${section("Review analysis", `${r.reviews.total} reviews`, reviewsHtml(r.reviews))}
      ${section("Specifications", "as stated on store pages", specsHtml(r.specs))}
      ${section("How CartWise researched this", "", `<ul class="method card">
        <li>${kindTag("spec")} Specifications and identity come from store pages; variants (RAM, storage, colour, size, edition) are never merged.</li>
        <li>${kindTag("price")} Prices are recorded with the time and how they were seen. Amazon history comes from AIPriceHistory and is never applied to other stores. Missing days are never filled in.</li>
        <li>${kindTag("reviews")} Reviews are read from pages you open. Credibility is judged from several signals; suspicious reviews are excluded from summaries and scores. Labels are signals, not proof.</li>
        <li>${kindTag("analysis")} Recommendations come from a transparent scoring of the evidence against your answers. The AI only explains that result, and its explanation is checked against the evidence.</li></ul>`)}`;
  } catch (e) {
    root.innerHTML = `<div class="empty"><div class="big">⚠️</div><h3>Couldn't load the report</h3><p>Is the CartWise backend running? (${esc(e.message)})</p></div>`;
  }
}
main();
