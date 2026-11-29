// Works on any shopping website that describes its product in a standard way:
// schema.org JSON-LD, Open Graph "product" tags, or schema.org microdata.
// Pages without a product description are ignored and nothing is sent anywhere.
CW.readOpenGraph = () => {
  const meta = (p) => {
    const el = document.querySelector(`meta[property="${p}"], meta[name="${p}"]`);
    return el && el.content ? el.content.trim() : null;
  };
  const type = (meta("og:type") || "").toLowerCase();
  const price = meta("product:price:amount") || meta("og:price:amount");
  if (!type.includes("product") && !price) return null;
  return {
    title: meta("og:title"),
    brand: meta("product:brand"),
    price: CW.num(price),
    currency: meta("product:price:currency") || meta("og:price:currency") || null,
    image: meta("og:image"),
  };
};

CW.readMicrodata = () => {
  const root = document.querySelector('[itemtype*="schema.org/Product"]');
  if (!root) return null;
  const prop = (name, scope = root) => {
    const el = scope.querySelector(`[itemprop="${name}"]`);
    if (!el) return null;
    return (el.getAttribute("content") || el.getAttribute("value") || el.textContent || "").replace(/\s+/g, " ").trim() || null;
  };
  return {
    title: prop("name"),
    brand: prop("brand"),
    model: prop("mpn") || prop("model"),
    price: CW.num(prop("price")),
    currency: prop("priceCurrency"),
    rating: CW.num(prop("ratingValue")),
    rating_count: CW.num(prop("reviewCount") || prop("ratingCount")),
    reviews: [...root.querySelectorAll('[itemprop="review"]')].slice(0, 50).map((r) => ({
      rating: CW.num(prop("ratingValue", r)),
      text: prop("reviewBody", r) || prop("description", r) || "",
      date: prop("datePublished", r),
      author: prop("author", r),
      helpful: 0,
    })),
  };
};

CW.adapters.push({
  name: "generic",
  matches: () => true,
  isProductPage() {
    const ld = CW.readJsonLd();
    if (ld && ld.title && ld.price) return true;
    const og = CW.readOpenGraph();
    if (og && og.title && og.price) return true;
    const md = CW.readMicrodata();
    return !!(md && md.title && md.price);
  },
  extract() {
    // Later parts win: JSON-LD is usually the cleanest, Open Graph titles often carry " | Shop name".
    const base = CW.merge(CW.readOpenGraph(), CW.readMicrodata(), CW.readJsonLd());
    return CW.merge(base, {
      store: location.hostname.replace(/^www\./, ""),
      url: CW.canonicalUrl(),
      specs: Object.assign({}, CW.readSpecTables(), base.specs || {}),
      list_price: base.list_price || CW.readStrikePrice(base.price),
      description: base.description || CW.pageDescription(),
    });
  },
});
