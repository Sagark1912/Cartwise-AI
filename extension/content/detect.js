// Runs on web pages. On a product page: reads the product and hands it to the background
// worker. On a store's search results page: reads the listed products as research candidates.
// Any other page is ignored and nothing is sent. Re-checks when the URL changes.
(() => {
  if (window.top !== window) return; // ignore iframes (ads, widgets)
  // Each address is checked a few times (shops often load the product after the page itself),
  // then left alone: ordinary pages aren't re-read forever.
  const MAX_TRIES = 8;           // x 2 s = 16 s
  let lastUrl = null, tries = 0, found = false;

  function readProduct() {
    const adapter = CW.adapters.find((a) => a.matches() && a.isProductPage());
    if (!adapter) return null;
    let data;
    try {
      // Store-specific fields win over the page's JSON-LD; JSON-LD fills any gaps.
      data = CW.merge(CW.readJsonLd(), adapter.extract());
    } catch (e) {
      console.warn("CartWise: adapter failed, using JSON-LD only", e);
      data = CW.merge(CW.readJsonLd(), { store: location.hostname.replace(/^www\./, ""), url: CW.canonicalUrl() });
    }
    if (!data.title || !data.store) return null;
    data.reviews = (data.reviews || []).filter((r) => r.text || r.rating).slice(0, 100);
    if (data.currency && typeof data.currency !== "string") delete data.currency;
    if (!data.specs || typeof data.specs !== "object") data.specs = {};
    return data;
  }

  function readSearch() {
    const reader = CW.searchReaders.find((r) => r.matches());
    if (!reader) return null;
    let items = [];
    try { items = reader.items(); } catch (e) { return null; }
    if (items.length < 3) return null;
    return { store: location.hostname.replace(/^www\./, ""), url: location.href, query: reader.query(), items: items.slice(0, 60) };
  }

  function send(type, data) {
    CW.widget.show();
    chrome.runtime.sendMessage({ type, data }, (reply) => {
      if (chrome.runtime.lastError || !reply) return;
      CW.widget.setTab(reply.tabId);
    });
  }

  function detect() {
    if (location.href !== lastUrl) { lastUrl = location.href; tries = 0; found = false; }
    if (found || tries >= MAX_TRIES) return;
    tries++;
    const product = readProduct();
    if (product) { found = true; return send("CW_PRODUCT", product); }
    const search = readSearch();
    if (search) { found = true; return send("CW_SEARCH", search); }
    if (tries === MAX_TRIES) {
      // Not a product or search page: the panel shouldn't keep showing the previous product
      CW.widget.hide();
      chrome.runtime.sendMessage({ type: "CW_CLEAR" }, () => void chrome.runtime.lastError);
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.type === "CW_UPDATE") CW.widget.update(msg.state);
  });

  detect();
  setInterval(detect, 2000);
})();
