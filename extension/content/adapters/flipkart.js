// Flipkart adapter. Flipkart's CSS class names are generated and change often, so this
// adapter leans on the JSON-LD data, spec tables and text patterns rather than class names.
// Keep saved product pages and re-check before a demo.
CW.adapters.push({
  name: "flipkart",
  matches: () => location.hostname.endsWith("flipkart.com"),
  isProductPage: () => /\/p\/itm/.test(location.pathname),
  extract() {
    const pid = new URLSearchParams(location.search).get("pid");
    const url = location.origin + location.pathname + (pid ? `?pid=${pid}` : "");
    const leaves = [...document.querySelectorAll("div, span")].filter((e) => e.childElementCount === 0).slice(0, 4000);
    const rupeeLeaves = leaves.filter((e) => /^₹[\d,]+$/.test(e.textContent.trim()));
    const struck = rupeeLeaves.find((e) => getComputedStyle(e).textDecorationLine.includes("line-through"));
    const firstPrice = rupeeLeaves.find((e) => e !== struck);
    const specs = {};
    for (const row of document.querySelectorAll("tr")) {
      const cells = row.querySelectorAll("td");
      if (cells.length === 2) {
        const k = cells[0].textContent.trim(), v = cells[1].textContent.trim();
        if (k && v && k.length <= 60 && v.length <= 200 && Object.keys(specs).length < 80) specs[k] = v;
      }
    }
    const offers = [];
    for (const m of document.body.innerText.matchAll(/^((?:Bank Offer|Special Price|Partner Offer|Cashback)[^\n]{3,200})$/gm)) {
      if (offers.length < 8) offers.push({ type: CW.classifyOffer(m[1]), text: m[1].trim() });
    }
    const top = (document.querySelector("h1") || document.body).closest("div") || document.body;
    const nearText = (top.parentElement || document.body).innerText.slice(0, 5000);
    return {
      store: "flipkart.com",
      url,
      title: CW.text("h1"),
      model: specs["Model Number"] || specs["Model Name"] || null,
      price: CW.num(firstPrice && firstPrice.textContent),
      list_price: struck ? CW.num(struck.textContent) : null,
      availability: /\b(sold out|currently unavailable|out of stock)\b/i.test(nearText) ? "out_of_stock" : null,
      seller: CW.text("#sellerName span span") || CW.text("#sellerName"),
      warranty: specs["Warranty Summary"] || specs["Domestic Warranty"] || null,
      returns_policy: (CW.findText(/(\d+\s+Days?\s+(?:Return|Replacement)[^\n]{0,40})/i) || [])[1] || null,
      offers,
      specs,
      description: CW.pageDescription(),
    };
  },
});
