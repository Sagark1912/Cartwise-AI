// Amazon.in adapter. Reads only the page the user has open.
// Store layouts change: keep a few saved product pages and re-check these selectors before a demo.
CW.adapters.push({
  name: "amazon-in",
  matches: () => location.hostname.endsWith("amazon.in"),
  isProductPage: () => !!document.querySelector("#productTitle"),
  extract() {
    const asin = (location.pathname.match(/\/(?:dp|gp\/product)\/([A-Z0-9]{10})/) || [])[1];
    const specs = {};
    const clean = (t) => (t || "").replace(/[‎‏]/g, "").replace(/\s+/g, " ").trim();
    const add = (k, v) => {
      k = clean(k).replace(/:+$/, "").trim();
      v = clean(v);
      if (k && v && k.length <= 60 && v.length <= 200 && !(k in specs)) specs[k] = v;
    };
    document.querySelectorAll("#productOverview_feature_div tr, #productDetails_techSpec_section_1 tr, #productDetails_techSpec_section_2 tr, #productDetails_detailBullets_sections1 tr, #tech tr, table.prodDetTable tr")
      .forEach((tr) => { const c = tr.querySelectorAll("th, td"); if (c.length === 2) add(c[0].textContent, c[1].textContent); });
    document.querySelectorAll("#detailBullets_feature_div li").forEach((li) => {
      const t = clean(li.textContent);
      const i = t.indexOf(":");
      if (i > 0) add(t.slice(0, i), t.slice(i + 1));
    });
    const model = specs["Item model number"] || specs["Model Number"] || specs["Model Name"] || null;
    const deliveryText = CW.text("#mir-layout-DELIVERY_BLOCK") || CW.text("#deliveryBlockMessage") || "";
    // Selling price: the price-to-pay block (its off-screen copy is sometimes empty), then fallbacks
    const priceInput = document.querySelector("#twister-plus-price-data-price");
    const price = CW.num(CW.text("#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen") ||
                         CW.text("#corePriceDisplay_desktop_feature_div .priceToPay .a-price-whole") ||
                         (priceInput && priceInput.value) ||
                         CW.text("#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen") ||
                         CW.text("#corePriceDisplay_desktop_feature_div .a-price:not(.a-text-price) .a-price-whole"));
    const mrp = CW.num(CW.text("#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen") ||
                       CW.text("#corePriceDisplay_desktop_feature_div .a-text-price .a-offscreen") ||
                       CW.text("#corePrice_feature_div .a-text-price .a-offscreen"));
    return {
      store: "amazon.in",
      url: asin ? `https://www.amazon.in/dp/${asin}` : CW.canonicalUrl(),
      title: CW.text("#productTitle"),
      brand: specs["Brand"] || (CW.text("#bylineInfo") || "").replace(/^(Visit the|Brand:)\s*/i, "").replace(/\s*Store$/i, "") || null,
      model,
      price,
      list_price: mrp && price && mrp > price ? mrp : null,
      availability: CW.text("#availability span") || CW.text("#availability"),
      // Shipping only when the page states it: "FREE delivery" -> 0, "₹40 delivery" -> 40, otherwise unknown
      delivery_fee: /free/i.test(deliveryText) ? 0 : (CW.num((deliveryText.match(/₹\s?[\d,]+/) || [])[0]) ?? null),
      delivery_text: deliveryText ? deliveryText.slice(0, 200) : null,
      warranty: specs["Warranty"] || specs["Manufacturer warranty"] || (CW.findText(/(\d+\s+(?:Year|Month)s?\s+(?:Manufacturer\s+)?Warranty)/i) || [])[1] || null,
      returns_policy: (CW.findText(/(\d+\s+days?\s+(?:Replacement|Return|Service Centre Replacement)[^\n]{0,30})/i) || [])[1] || null,
      offers: [...document.querySelectorAll("#sopp_feature_div .a-carousel-card, #vsxoffers_feature_div .a-carousel-card, #couponText, #promoPriceBlockMessage_feature_div")]
        .map((el) => el.innerText.replace(/\s+/g, " ").trim()).filter((t) => t && t.length < 300)
        .slice(0, 8).map((t) => ({ type: CW.classifyOffer(t), text: t })),
      seller: CW.text("#sellerProfileTriggerId") || CW.text("#merchantInfoFeature_feature_div .offer-display-feature-text"),
      rating: CW.num(CW.text("#acrPopover .a-icon-alt")),
      rating_count: CW.num(CW.text("#acrCustomerReviewText")),
      image: (document.querySelector("#landingImage") || {}).src || null,
      specs,
      description: CW.pageDescription(),
      reviews: [...document.querySelectorAll('[data-hook="review"]')].map((r) => ({
        rating: CW.num(CW.text('[data-hook="review-star-rating"] .a-icon-alt, [data-hook="cmps-review-star-rating"] .a-icon-alt', r)),
        title: (CW.text('[data-hook="reviewTitle"]', r) || CW.text('[data-hook="review-title"] > span:last-child', r) || "")
          .replace(/^\d(\.\d)? out of 5 stars\s*/, "") || null,
        text: ((r.querySelector('[data-hook="reviewText"], [data-hook="review-body"]') || {}).innerText || "")
          .replace(/\s*Read (more|less)\s*/g, " ").replace(/\s+/g, " ").trim(),
        date: CW.text('[data-hook="review-date"]', r),
        helpful: CW.num(CW.text('[data-hook="helpful-vote-statement"]', r)) || 0,
        author: CW.text(".a-profile-name", r),
        variant: CW.text('[data-hook="format-strip"]', r),   // e.g. "Colour: Black"
        // Amazon shows a "Verified Purchase" badge on reviews from buyers
        verified: !!r.querySelector('[data-hook="avp-badge"], [data-hook="avp-badge-linkless"]'),
      })),
    };
  },
});
