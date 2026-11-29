// Reliance Digital adapter (reliancedigital.in). Reads only the product page the user opened.
// JSON-LD has the selling price, stock and rating; specs come from the page's specification list.
// Reliance Digital shows "Deal Price", "Offer Price" and "MRP" separately; they are kept apart.
CW.adapters.push({
  name: "reliance-digital",
  matches: () => location.hostname.endsWith("reliancedigital.in"),
  isProductPage: () => /\/product\//.test(location.pathname) || /\/p\/\d+/.test(location.pathname),
  extract() {
    const ld = CW.readJsonLd() || {};
    const specs = {};
    document.querySelectorAll("li.specifications-list").forEach((li) => {
      const k = (li.querySelector("span") || {}).textContent;
      const v = (li.querySelector(".specifications-list--right") || {}).textContent;
      const key = (k || "").replace(/\s+/g, " ").trim(), val = (v || "").replace(/\s+/g, " ").trim();
      if (key && val && key.length <= 60 && val.length <= 200 && !(key in specs)) specs[key] = val;
    });
    const mrp = CW.findText(/MRP\s*₹\s?([\d,]+(?:\.\d+)?)/);
    const deal = CW.findText(/^\s*Deal Price\s*$/) ? CW.findText(/₹\s?([\d,]+\.\d{2})/) : null;
    const offerPrice = (() => {
      const lines = document.body.innerText.split("\n");
      const i = lines.findIndex((l) => l.trim() === "Offer Price");
      return i >= 0 ? CW.num(lines[i + 1]) : null;
    })();
    const offers = [];
    if (offerPrice && ld.price && offerPrice !== ld.price) {
      offers.push({ type: "other", text: `Page also shows an "Offer Price" of ₹${offerPrice.toLocaleString("en-IN")}; the deal price shown is ₹${ld.price.toLocaleString("en-IN")}` });
    }
    const seen = new Set();
    for (const m of document.body.innerText.matchAll(/^([A-Z][A-Z ]+(?:CREDIT|DEBIT) CARD[^\n]{0,60})$/gm)) {
      if (!seen.has(m[1]) && seen.size < 4) { seen.add(m[1]); offers.push({ type: "bank", text: m[1].trim() }); }
    }
    const itemCode = specs["Item Code"] || null;
    return {
      store: "reliancedigital.in",
      url: location.origin + location.pathname,
      title: CW.text("h1") || ld.title,
      brand: specs["Brand"] || ld.brand || null,
      model: specs["Model"] || specs["Model Number"] || specs["Model Name"] || null,
      price: ld.price || (deal ? CW.num(deal[1]) : null),
      list_price: mrp ? CW.num(mrp[1]) : null,
      warranty: specs["Warranty"] || specs["Manufacturer Warranty"] || null,
      offers,
      specs,
      identifiers: itemCode ? { rd_sku: itemCode } : {},
    };
  },
});
