// Shared helpers + the JSON-LD reader. Many stores embed schema.org Product data in the page;
// it is the fallback whenever a store-specific selector breaks.
window.CW = window.CW || { adapters: [] };

CW.text = (sel, root = document) => {
  const el = root.querySelector(sel);
  const t = el && el.textContent.replace(/\s+/g, " ").trim();
  return t || null;
};

CW.num = (value) => {
  if (value === null || value === undefined) return null;
  const m = String(value).replace(/,/g, "").match(/\d+(\.\d+)?/);
  return m ? Number(m[0]) : null;
};

// Some shops (e.g. Croma) publish JSON-LD with extra text after the object; read the first
// complete JSON object instead of giving up. Nothing is guessed: unparseable blocks are skipped.
CW.parseJsonLoose = (text) => {
  try { return JSON.parse(text); } catch (e) { /* try the first balanced object */ }
  let depth = 0, start = -1, inStr = false, esc = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inStr) { if (esc) esc = false; else if (c === "\\") esc = true; else if (c === '"') inStr = false; continue; }
    if (c === '"') inStr = true;
    else if (c === "{") { if (depth === 0) start = i; depth++; }
    else if (c === "}") { depth--; if (depth === 0 && start >= 0) { try { return JSON.parse(text.slice(start, i + 1)); } catch (e) { return null; } } }
  }
  return null;
};

// Text of the first element whose own text matches a pattern (for labels like "MRP: ₹34,990").
CW.findText = (pattern, root = document.body) => {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    const m = n.nodeValue.match(pattern);
    if (m) return m;
  }
  // the label and the value may sit in different elements ("MRP" + "₹34,990"): try the visible text
  return (root.innerText || "").match(pattern);
};

// Offer lines as the page shows them, classified but never added up.
CW.classifyOffer = (text) => {
  const t = text.toLowerCase();
  if (/coupon/.test(t)) return "coupon";
  if (/bank|credit card|debit card|emi|cashback/.test(t)) return "bank";
  if (/prime|plus member|membership|neucoins|supercoin/.test(t)) return "membership";
  if (/exchange/.test(t)) return "exchange";
  return "other";
};

CW.readJsonLd = () => {
  const found = [];
  const walk = (node) => {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) return node.forEach(walk);
    const type = [].concat(node["@type"] || []);
    if (type.includes("Product")) found.push(node);
    if (node["@graph"]) walk(node["@graph"]);
  };
  for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
    const parsed = CW.parseJsonLoose(s.textContent);
    if (parsed) walk(parsed);
  }
  const p = found[0];
  if (!p) return null;
  const offer = [].concat(p.offers || [])[0] || {};
  const reviews = [].concat(p.review || []).map((r) => ({
    rating: CW.num(r.reviewRating && r.reviewRating.ratingValue),
    title: typeof r.name === "string" ? r.name : null,
    text: r.reviewBody || r.description || "",
    date: r.datePublished || null,
    author: (r.author && (r.author.name || r.author)) || null,
    helpful: 0,
  }));
  // List price (MRP / "was" price) when the shop states one
  const priceSpecs = [].concat(offer.priceSpecification || []);
  const listSpec = priceSpecs.find((x) => /ListPrice|StrikethroughPrice|MSRP/i.test(String(x.priceType || "")));
  const specs = {};
  for (const prop of [].concat(p.additionalProperty || [])) {
    if (prop && prop.name && prop.value != null) specs[String(prop.name)] = String(prop.value);
  }
  for (const k of ["color", "material", "weight", "size"]) {
    if (typeof p[k] === "string" && p[k]) specs[k[0].toUpperCase() + k.slice(1)] = p[k];
  }
  const desc = typeof p.description === "string" ? p.description.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim() : null;
  return {
    title: p.name || null,
    brand: (p.brand && (p.brand.name || p.brand)) || null,
    model: p.mpn || p.model || null,
    price: CW.num(offer.price || offer.lowPrice),
    list_price: CW.num(listSpec && listSpec.price) || null,
    availability: offer.availability ? String(offer.availability) : null,
    currency: offer.priceCurrency || "INR",
    seller: (offer.seller && offer.seller.name) || null,
    rating: CW.num(p.aggregateRating && p.aggregateRating.ratingValue),
    rating_count: CW.num(p.aggregateRating && (p.aggregateRating.reviewCount || p.aggregateRating.ratingCount)),
    image: [].concat(p.image || [])[0] || null,
    specs,
    description: desc ? desc.slice(0, 3000) : null,
    reviews,
  };
};

// Specification tables on the page: 2-column table rows or <dt>/<dd> pairs inside an area that
// looks like a spec/details section. Values are copied exactly as shown.
CW.readSpecTables = (root = document) => {
  const specs = {};
  const clean = (t) => (t || "").replace(/[‎‏]/g, "").replace(/\s+/g, " ").trim();
  const add = (k, v) => {
    k = clean(k).replace(/:+$/, "").trim();
    v = clean(v);
    if (k && v && k.length <= 60 && v.length <= 200 && !(k in specs) && Object.keys(specs).length < 80) specs[k] = v;
  };
  const areas = [...root.querySelectorAll("[id*=spec i], [class*=spec i], [id*=detail i], [class*=detail i], [id*=technical i], [class*=attribute i], [id*=overview i]")]
    .filter((el) => el.querySelector("tr, dt"));
  for (const area of areas.slice(0, 12)) {
    for (const row of area.querySelectorAll("tr")) {
      const cells = row.querySelectorAll("th, td");
      if (cells.length === 2) add(cells[0].textContent, cells[1].textContent);
    }
    for (const dt of area.querySelectorAll("dt")) {
      const dd = dt.nextElementSibling;
      if (dd && dd.tagName === "DD") add(dt.textContent, dd.textContent);
    }
  }
  return specs;
};

// A struck-through rupee amount is usually the MRP.
CW.readStrikePrice = (price) => {
  const els = document.querySelectorAll("s, del, strike, [class*=mrp i], [class*=strike i], [class*=compare i], [class*=was-price i], [class*=old-price i], [class*=regular-price i]");
  for (const el of [...els].slice(0, 60)) {
    const v = CW.num((el.textContent.match(/(₹|Rs\.?)\s?[\d,]+(\.\d+)?/) || [])[0]);
    if (v && (!price || (v > price && v < price * 5))) return v;
  }
  return null;
};

// The product's own descriptive text (used to read specs that aren't in a table).
CW.pageDescription = () => {
  const parts = [];
  const meta = document.querySelector('meta[name="description"]');
  if (meta && meta.content) parts.push(meta.content);
  const el = document.querySelector("#feature-bullets, #productDescription, [id*=description i], [class*=product-description i], [class*=productDescription i]");
  if (el) parts.push(el.innerText || el.textContent || "");
  const text = parts.join("\n").replace(/[ \t]+/g, " ").trim();
  return text ? text.slice(0, 3000) : null;
};

// Keeps only fields that have a value, so a failed selector never overwrites JSON-LD data.
CW.merge = (...parts) => {
  const out = {};
  for (const part of parts) {
    if (!part) continue;
    for (const [k, v] of Object.entries(part)) {
      if (v === null || v === undefined || v === "" || (Array.isArray(v) && v.length === 0)) continue;
      out[k] = v;
    }
  }
  return out;
};

CW.canonicalUrl = () => {
  const link = document.querySelector('link[rel="canonical"]');
  return (link && link.href) || location.origin + location.pathname;
};
