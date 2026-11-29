// Reads the product list on a store's SEARCH RESULTS page the user is viewing, so every
// product listed becomes a candidate CartWise can compare (title, price, MRP, rating, link).
// Generic product-card reader: a link to a product page plus the ₹ amounts and rating inside the
// same card. The first ₹ amount is the selling price; a larger second one is the MRP.
CW.cardsFromLinks = (selector, isProduct) => {
  const seen = new Set(), out = [];
  for (const a of document.querySelectorAll(selector)) {
    let u;
    try { u = new URL(a.href, location.origin); } catch (e) { continue; }
    if (!isProduct(u) || seen.has(u.pathname)) continue;
    let card = a;
    for (let i = 0; i < 6 && card.parentElement; i++) {
      card = card.parentElement;
      if (/₹/.test(card.innerText) && card.innerText.length > 40) break;
    }
    const text = card.innerText || "";
    const rupees = [...text.matchAll(/₹\s?([\d,]+(?:\.\d+)?)/g)].map((m) => CW.num(m[1])).filter((n) => n && n > 50);
    const title = (a.getAttribute("title") || [...card.querySelectorAll("h2, h3, a")].map((e) => e.innerText.trim())
      .find((t) => t.length > 15 && !t.startsWith("₹")) || "").replace(/^(LIMITED_TIME_OFFER|NEWLY_LAUNCHED|BESTSELLER)\s*/i, "").trim();
    if (!title || !rupees.length) continue;
    seen.add(u.pathname);
    const rating = text.match(/\b([1-5](?:\.\d)?)\s*\(\s*\d+\s*\)/);
    out.push({ url: u.origin + u.pathname, title, price: rupees[0],
               list_price: rupees[1] && rupees[1] > rupees[0] ? rupees[1] : null,
               rating: rating ? Number(rating[1]) : null, image: (card.querySelector("img") || {}).src || null });
  }
  return out;
};

CW.searchReaders = [
  {
    name: "amazon-in",
    matches: () => location.hostname.endsWith("amazon.in") && /^\/s\b/.test(location.pathname),
    query: () => new URLSearchParams(location.search).get("k") || "",
    items() {
      return [...document.querySelectorAll('div[data-component-type="s-search-result"][data-asin]')].map((el) => {
        const asin = el.getAttribute("data-asin");
        // Newer layout: brand and product name are separate headings inside the title block
        const recipe = el.querySelector('[data-cy="title-recipe"]');
        const h2s = [...el.querySelectorAll("h2")].map((h) => h.getAttribute("aria-label") || h.textContent.trim());
        const raw = recipe ? recipe.innerText.replace(/\s*\n\s*/g, " ") : h2s.join(" ");
        const title = raw.replace(/^Sponsored Ad\s*-\s*/i, "").replace(/\s+/g, " ").trim();
        return {
          url: `https://www.amazon.in/dp/${asin}`, title,
          price: CW.num(CW.text(".a-price:not(.a-text-price) .a-offscreen", el)),
          list_price: CW.num(CW.text(".a-price.a-text-price .a-offscreen", el)),
          rating: CW.num(CW.text(".a-icon-alt", el)),
          rating_count: CW.num(((el.querySelector('[aria-label*="ratings"], .s-underline-text') || {}).textContent) || null),
          image: (el.querySelector("img.s-image") || {}).src || null,
        };
      }).filter((i) => i.title && /\/dp\/[A-Z0-9]{10}$/.test(i.url));
    },
  },
  {
    name: "flipkart",
    matches: () => location.hostname.endsWith("flipkart.com") && /^\/search/.test(location.pathname),
    query: () => new URLSearchParams(location.search).get("q") || "",
    items() {
      const seen = new Set(), out = [];
      for (const a of document.querySelectorAll('a[href*="/p/itm"]')) {
        const u = new URL(a.href, location.origin);
        if (seen.has(u.pathname)) continue;
        const card = a.closest("[data-id]") || a.parentElement;
        if (!card) continue;
        const texts = [...card.querySelectorAll("div, span")].filter((e) => e.childElementCount === 0).map((e) => e.textContent.trim());
        const rupees = texts.filter((t) => /^₹[\d,]+$/.test(t)).map(CW.num);
        const img = card.querySelector("img");
        const title = (a.getAttribute("title") || (img && img.alt) || texts.find((t) => t.length > 15 && !t.startsWith("₹")) || "").trim();
        if (!title || !rupees.length) continue;
        seen.add(u.pathname);
        const pid = u.searchParams.get("pid");
        out.push({
          url: u.origin + u.pathname + (pid ? `?pid=${pid}` : ""), title,
          price: rupees[0], list_price: rupees[1] && rupees[1] > rupees[0] ? rupees[1] : null,
          rating: CW.num(texts.find((t) => /^\d\.\d$/.test(t))), image: img ? img.src : null,
        });
      }
      return out;
    },
  },
  {
    name: "croma",
    matches: () => location.hostname.endsWith("croma.com") && /^\/search/i.test(location.pathname),
    query: () => (new URLSearchParams(location.search).get("text") || "").trim(),
    items() { return CW.cardsFromLinks('a[href*="/p/"]', (u) => /\/p\/\d+/.test(u.pathname)); },
  },
  {
    name: "reliance-digital",
    matches: () => location.hostname.endsWith("reliancedigital.in") && /^\/(products|search)/.test(location.pathname),
    query: () => new URLSearchParams(location.search).get("q") || "",
    items() { return CW.cardsFromLinks('a[href*="/product/"]', (u) => /\/product\//.test(u.pathname)); },
  },
  {
    // Any shop that lists its results as schema.org ItemList data
    name: "generic",
    matches: () => true,
    query: () => { const p = new URLSearchParams(location.search); return p.get("q") || p.get("k") || p.get("query") || p.get("search") || ""; },
    items() {
      const out = [];
      const walk = (n) => {
        if (!n || typeof n !== "object") return;
        if (Array.isArray(n)) return n.forEach(walk);
        if ([].concat(n["@type"] || []).includes("ItemList")) {
          for (const el of [].concat(n.itemListElement || [])) {
            const it = el.item || el;
            const offer = [].concat(it.offers || [])[0] || {};
            const link = it.url || el.url;
            if (it.name && link) out.push({ url: new URL(link, location.href).href, title: it.name, price: CW.num(offer.price || offer.lowPrice) });
          }
        }
        if (n["@graph"]) walk(n["@graph"]);
      };
      for (const s of document.querySelectorAll('script[type="application/ld+json"]')) { try { walk(JSON.parse(s.textContent)); } catch (e) { /* skip */ } }
      return out.filter((i) => i.price);
    },
  },
];
