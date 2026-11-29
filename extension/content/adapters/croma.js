// Croma adapter (croma.com). Reads only the product page the user opened.
// Croma's JSON-LD has the price, SKU, brand, rating and sometimes one review; the full review
// list isn't in the page, so CartWise records only the reviews it can actually read.
CW.adapters.push({
  name: "croma",
  matches: () => location.hostname.endsWith("croma.com"),
  isProductPage: () => /\/p\/\d+/.test(location.pathname) && !!document.querySelector("h1"),
  extract() {
    const ld = CW.readJsonLd() || {};
    const specs = {};
    document.querySelectorAll(".cp-specification-spec-title").forEach((el) => {
      const k = el.textContent.replace(/\s+/g, " ").trim();
      const v = el.nextElementSibling && el.nextElementSibling.textContent.replace(/\s+/g, " ").trim();
      if (k && v && k.length <= 60 && v.length <= 200 && !(k in specs)) specs[k] = v;
    });
    // "Key Features" lines such as "Warranty: 12 Months Warranty"
    const body = document.body.innerText;
    const kf = {};
    for (const m of body.matchAll(/^([A-Z][A-Za-z ]{2,30}):\s*(.{1,120})$/gm)) kf[m[1].trim()] = m[2].trim();
    const mrp = CW.findText(/MRP:?\s*₹\s?([\d,]+(?:\.\d+)?)/);
    const delivery = CW.findText(/Will be delivered by\s+(.{3,40})/);
    // the short policy label, e.g. "7 Days Brand Replacement" (not the long policy paragraph)
    const returns = body.match(/^\s*(\d+\s+Days?\s+(?:Brand\s+)?(?:Replacement|Return)s?)\s*$/im);
    const offers = [];
    if (/Extra Bank Discount/i.test(body)) offers.push({ type: "bank", text: "Extra bank discount available (details on the Croma page)" });
    const sku = (location.pathname.match(/\/p\/(\d+)/) || [])[1];
    const reviewCount = CW.findText(/\((\d+)\s+Ratings?\s*&\s*(\d+)\s+Reviews?\)/);
    return {
      store: "croma.com",
      url: location.origin + location.pathname,
      title: CW.text("h1"),
      brand: specs["Brand"] || ld.brand || null,
      model: specs["Model Number"] || specs["Model Series"] || null,
      price: ld.price || CW.num((CW.findText(/₹\s?([\d,]+(?:\.\d+)?)/) || [])[1]),
      list_price: mrp ? CW.num(mrp[1]) : null,
      delivery_text: delivery ? `Delivery by ${delivery[1].trim()} (for the pincode set on Croma)` : null,
      warranty: kf["Warranty"] || specs["Warranty"] || null,
      returns_policy: returns ? returns[1].trim() : null,
      offers,
      specs,
      identifiers: sku ? { croma_sku: sku } : {},
      rating_count: reviewCount ? CW.num(reviewCount[1]) : ld.rating_count,
      // Croma puts the reviewer's name in the review's "name" field
      reviews: (ld.reviews || []).map((r) => ({ ...r, author: r.author || r.title, title: null })),
    };
  },
});
