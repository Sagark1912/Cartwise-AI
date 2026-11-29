// Helpers shared by the side panel and the full research report.
const CWUI = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const rupees = (n) => (n === null || n === undefined ? "–" : "₹" + Math.round(n).toLocaleString("en-IN"));
  const stars = (r) => (r ? "★".repeat(Math.round(r)) + "☆".repeat(5 - Math.round(r)) : "");
  const COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)"];
  const when = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  };
  const day = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  };

  // Where a statement comes from: shown next to every reason.
  const KIND = {
    spec: ["Spec", "Stated on a store page"],
    reviews: ["Reviews", "From what buyers wrote"],
    price: ["Price data", "From CartWise's price records"],
    analysis: ["Analysis", "CartWise's judgement from the facts"],
  };
  const kindTag = (k) => `<span class="kind kind-${esc(k)}" title="${esc((KIND[k] || [k, ""])[1])}">${esc((KIND[k] || [k])[0])}</span>`;
  const reasonList = (reasons) => `<ul class="reasons">${(reasons || []).map((r) => `<li>${kindTag(r.kind)} ${esc(r.text)}${evidenceList(r.evidence_ids)}</li>`).join("")}</ul>`;

  const CRED = {
    genuine: ["Likely genuine", "cred-genuine"],
    suspicious: ["Suspicious", "cred-suspicious"],
    uncertain: ["Uncertain", "cred-uncertain"],
  };
  const credBadge = (c) => (c ? `<span class="badge ${CRED[c][1]}">${CRED[c][0]}</span>` : "");

  function reviewCard(r, showWhy = true) {
    return `<div class="review">
      <div class="row"><span><span class="stars">${stars(r.rating)}</span> ${credBadge(r.credibility)} ${r.verified ? '<span class="badge yellow">Verified purchase</span>' : ""}</span>
      <span class="muted">${esc(r.store_name || "")}${r.date ? " · " + esc(r.date) : ""}</span></div>
      ${r.title ? `<b>${esc(r.title)}</b>` : ""}
      <div>${esc(r.text)}</div>
      <div class="muted">${esc(r.author || "")}${r.helpful ? ` · ${r.helpful} found this helpful` : ""}
        ${r.source_url ? ` · <a href="${esc(r.source_url)}" target="_blank" rel="noopener">source</a>` : ""}</div>
      ${r.variant ? `<div class="muted">Variant reviewed: ${esc(r.variant)}</div>` : ""}
      ${showWhy && (r.signals || r.reasons) ? `<details class="why"><summary>Why ${esc((CRED[r.credibility] || ["this"])[0].toLowerCase())}?</summary><ul>${
        (r.signals && r.signals.length ? r.signals.map((s) => `<li><span class="eff ${s.effect < 0 ? "neg" : "pos"}">${s.effect > 0 ? "+" : ""}${s.effect}</span> ${esc(s.explanation)}</li>`)
          : (r.reasons || []).map((x) => `<li>${esc(x)}</li>`)).join("")}</ul>
        ${r.similarity_group ? `<div class="muted">Similar-wording group: ${r.similarity_group.size} reviews (${esc(r.similarity_group.kind)} match${r.similarity_group.platforms.length > 1 ? ", on " + esc(r.similarity_group.platforms.join(" and ")) : ""}), judged as ${esc({ copied_wording: "copied wording", shared_terminology: "shared product terms (not penalised)", product_description: "text from the product description (not a customer review)" }[r.similarity_group.assessment] || r.similarity_group.assessment)}.</div>` : ""}
        <div class="muted">A signal to weigh, not proof.</div></details>` : ""}
    </div>`;
  }

  function shortDate(iso) {
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  }

  function chartSvg(series, width = 320, height = 140) {
    const all = series.flatMap((s) => s.points);
    if (all.length < 2) return "";
    const W = width, H = height, P = { l: 56, r: 10, t: 12, b: 22 };
    const dates = [...new Set(all.map((p) => p.date))].sort();
    const t0 = Date.parse(dates[0]), t1 = Date.parse(dates[dates.length - 1]) || t0 + 1;
    let lo = Math.min(...all.map((p) => p.price)), hi = Math.max(...all.map((p) => p.price));
    if (lo === hi) { lo = Math.max(0, lo - 100); hi += 100; }
    const mid = Math.round((lo + hi) / 2);
    const x = (d) => P.l + ((Date.parse(d) - t0) / Math.max(t1 - t0, 1)) * (W - P.l - P.r);
    const y = (v) => P.t + (1 - (v - lo) / (hi - lo)) * (H - P.t - P.b);
    const lines = series.map((s, i) => {
      const pts = [...s.points].sort((a, b) => a.date.localeCompare(b.date));
      // step: a price holds until the next change (provider change points), so draw flat then jump
      const d = pts.map((p, j) => j === 0 ? `M${x(p.date).toFixed(1)},${y(p.price).toFixed(1)}`
        : s.step ? `H${x(p.date).toFixed(1)} V${y(p.price).toFixed(1)}`
        : `L${x(p.date).toFixed(1)},${y(p.price).toFixed(1)}`).join(" ");
      const dots = pts.length <= 18 ? pts.map((p) => `<circle cx="${x(p.date).toFixed(1)}" cy="${y(p.price).toFixed(1)}" r="3" fill="${COLORS[i % 4]}"/>`).join("") : "";
      return `<path d="${d}" pathLength="1" fill="none" stroke="${COLORS[i % 4]}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>${dots}`;
    }).join("");
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Price history chart">
      <line x1="${P.l}" x2="${W - P.r}" y1="${y(hi)}" y2="${y(hi)}" stroke="var(--line)" stroke-dasharray="2,2"/>
      <line x1="${P.l}" x2="${W - P.r}" y1="${y(mid)}" y2="${y(mid)}" stroke="var(--line)" stroke-dasharray="2,2"/>
      <line x1="${P.l}" x2="${W - P.r}" y1="${y(lo)}" y2="${y(lo)}" stroke="var(--line)"/>
      <text x="${P.l - 5}" y="${y(hi) + 4}" text-anchor="end" font-size="9.5" fill="var(--ink-soft)">${rupees(hi)}</text>
      <text x="${P.l - 5}" y="${y(mid) + 4}" text-anchor="end" font-size="9.5" fill="var(--ink-soft)">${rupees(mid)}</text>
      <text x="${P.l - 5}" y="${y(lo) + 4}" text-anchor="end" font-size="9.5" fill="var(--ink-soft)">${rupees(lo)}</text>
      <text x="${P.l}" y="${H - 5}" font-size="9.5" fill="var(--ink-soft)">${esc(shortDate(dates[0]))}</text>
      <text x="${W - P.r}" y="${H - 5}" text-anchor="end" font-size="9.5" fill="var(--ink-soft)">${esc(shortDate(dates[dates.length - 1]))}</text>
      ${lines}${(() => {
        // red "latest" marker: a thin line down to the date axis and a ringed dot on the last price
        const last = [...series[0].points].sort((a, b) => a.date.localeCompare(b.date)).pop();
        if (!last) return "";
        const lx = x(last.date).toFixed(1), ly = y(last.price).toFixed(1);
        return `<line x1="${lx}" x2="${lx}" y1="${P.t}" y2="${H - P.b}" stroke="var(--red)" stroke-width="1.2"/>
          <circle cx="${lx}" cy="${ly}" r="5" fill="var(--card)" stroke="var(--red)" stroke-width="2"/>`;
      })()}</svg>`;
  }

  function donutSvg(counts, total) {
    const t = total || 1;
    const g = (counts.genuine || 0) / t;
    const s = (counts.suspicious || 0) / t;
    const u = Math.max(0, 1 - g - s);
    const r = 36, c = 2 * Math.PI * r;
    const segs = [
      { pct: g, color: "#16a34a" },
      { pct: s, color: "#f59e0b" },
      { pct: u, color: "#9ca3af" },
    ];
    let offset = 0;
    const arcs = segs.filter((x) => x.pct > 0.005).map((x) => {
      const len = x.pct * c;
      const el = `<circle cx="46" cy="46" r="${r}" fill="none" stroke="${x.color}" stroke-width="10" stroke-dasharray="${len.toFixed(2)} ${(c - len).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 46 46)"/>`;
      offset += len;
      return el;
    }).join("");
    const gPct = Math.round(g * 100);
    return `<svg class="donut-svg" viewBox="0 0 92 92" role="img" aria-label="${gPct}% likely genuine reviews">
      <circle cx="46" cy="46" r="${r}" fill="none" stroke="var(--line)" stroke-width="10"/>
      ${arcs}
      <text x="46" y="44" text-anchor="middle" font-size="15" font-weight="800" fill="var(--ink)">${gPct}%</text>
      <text x="46" y="55" text-anchor="middle" font-size="8" font-weight="600" fill="var(--ink-soft)">Likely</text>
      <text x="46" y="64" text-anchor="middle" font-size="8" font-weight="600" fill="var(--ink-soft)">Genuine</text>
    </svg>`;
  }

  function legend(series) {
    return `<div class="legend">${series.map((s, i) => `<span><i style="background:${COLORS[i % 4]}"></i>${esc(s.store_name)}</span>`).join("")}</div>`;
  }

  function bar(score, label, right) {
    const pct = Math.round((score || 0) * 100);
    return `<div class="aspect"><div class="row"><span>${esc(label)}</span><span class="muted">${right || ""}</span></div>
      <div class="bar"><span class="${score < 0.45 ? "low" : ""}" style="width:${pct}%"></span></div></div>`;
  }

  // ---- evidence: every reason/claim links to the facts behind it
  let EVIDENCE = {};
  const setEvidence = (list) => { EVIDENCE = {}; (list || []).forEach((e) => { EVIDENCE[e.id] = e; }); };
  const STATUS = { verified: "✓ verified", unverified: "unverified", conflicting: "⚠ conflicting", unavailable: "unavailable" };
  const fmtVal = (v) => (v === null || v === undefined ? "not available"
    : typeof v === "number" ? (v > 99 ? rupees(v) : String(v)) : typeof v === "object" ? Object.entries(v).filter(([, x]) => x !== null && x !== undefined).map(([k, x]) => `${k}: ${typeof x === "number" && x > 99 ? rupees(x) : x}`).join(", ") : String(v));
  function evidenceList(ids) {
    const items = (ids || []).map((i) => EVIDENCE[i]).filter(Boolean);
    if (!items.length) return "";
    return `<details class="evidence"><summary>Evidence (${items.length})</summary><ul>${items.map((e) => `
      <li><span class="ev-status ev-${esc(e.status)}">${esc(STATUS[e.status] || e.status)}</span>
        <b>${esc(e.field)}</b>: ${esc(fmtVal(e.value))}
        <div class="muted">${esc(e.source || "")}${e.marketplace && !String(e.source || "").includes(e.marketplace) ? " · " + esc(e.marketplace) : ""}${e.collected_at ? " · " + esc(when(e.collected_at)) : ""}${e.quality ? " · " + esc(e.quality) : ""}
        ${e.source_url ? ` · <a href="${esc(e.source_url)}" target="_blank" rel="noopener">source</a>` : ""}</div></li>`).join("")}</ul></details>`;
  }
  // Claims are {text, evidence_ids} (AI or rules) or plain strings
  const claim = (c, kind) => !c ? "" : typeof c === "string" ? esc(c)
    : `${kind ? kindTag(kind) + " " : ""}${esc(c.text)}${evidenceList(c.evidence_ids)}`;
  const claimList = (items) => (items && items.length) ? `<ul class="claims">${items.map((c) => `<li>${claim(c, c && c.kind)}</li>`).join("")}</ul>` : '<p class="muted">None found in the evidence.</p>';

  return { esc, rupees, stars, when, day, kindTag, reasonList, credBadge, reviewCard, chartSvg, donutSvg, legend, bar, COLORS,
           setEvidence, evidenceList, claim, claimList, fmtVal };
})();
