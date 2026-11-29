// Adapter for the fictional demo stores served by the backend at /demo-store/.
// Their pages mark every field with data-cw attributes, like a real store's stable selectors.
CW.adapters.push({
  name: "demo",
  matches: () => location.pathname.startsWith("/demo-store/") && !!document.body.dataset.cwStore,
  isProductPage: () => !!document.querySelector('[data-cw="product"]'),
  extract() {
    const q = (k) => document.querySelector(`[data-cw="${k}"]`);
    const delivery = q("delivery");
    const seller = q("seller");
    return {
      store: document.body.dataset.cwStore,
      url: location.origin + location.pathname,
      title: CW.text('[data-cw="title"]'),
      brand: CW.text('[data-cw="brand"]'),
      model: CW.text('[data-cw="model"]'),
      price: CW.num(q("price") && q("price").dataset.value),
      delivery_fee: CW.num(delivery && delivery.dataset.fee) || 0,
      delivery_days: CW.num(delivery && delivery.dataset.days),
      seller: seller && seller.textContent.trim(),
      seller_rating: CW.num(seller && seller.dataset.rating),
      rating: CW.num(q("rating") && q("rating").dataset.value),
      reviews: [...document.querySelectorAll('[data-cw="review"]')].map((r) => ({
        rating: CW.num(r.querySelector('[data-cw="review-rating"]').dataset.value),
        text: CW.text('[data-cw="review-text"]', r) || "",
        date: r.querySelector('[data-cw="review-date"]').getAttribute("datetime"),
        helpful: CW.num(CW.text('[data-cw="review-helpful"]', r)) || 0,
        author: CW.text("b", r),
      })),
    };
  },
});
