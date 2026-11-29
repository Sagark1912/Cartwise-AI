// Service worker: sends detected products to the backend, looks for the same product on
// other stores, and keeps the result per tab for the side panel and the on-page card.
const DEFAULT_API = "http://localhost:8000";

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

async function apiBase() {
  const { apiBase } = await chrome.storage.local.get("apiBase");
  return apiBase || DEFAULT_API;
}

async function getTabState(tabId) {
  const key = `tab_${tabId}`;
  return (await chrome.storage.session.get(key))[key] || {};
}

async function setTabState(tabId, patch) {
  const next = { ...(await getTabState(tabId)), ...patch, at: Date.now() };
  await chrome.storage.session.set({ [`tab_${tabId}`]: next });
  chrome.tabs.sendMessage(tabId, { type: "CW_UPDATE", state: next }).catch(() => {});
  return next;
}

function badge(tabId, text, color) {
  chrome.action.setBadgeText({ tabId, text });
  if (color) chrome.action.setBadgeBackgroundColor({ tabId, color });
}

async function post(path, body) {
  const res = await fetch(`${await apiBase()}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`Backend replied ${res.status}`);
  return res.json();
}

async function handleProduct(tabId, data) {
  const page = { title: data.title, store: data.store, url: data.url };
  await chrome.storage.session.set({ [`tab_${tabId}`]: { status: "loading", page, at: Date.now() } });
  badge(tabId, "…", "#47271E");
  let match;
  try {
    match = await post("/api/match", data);
  } catch (e) {
    await setTabState(tabId, { status: "error", error: String(e.message || e) });
    badge(tabId, "!", "#EE7B43");
    return;
  }
  await setTabState(tabId, { status: "ready", match, summary: match, discover: { status: "searching" } });
  badge(tabId, String(match.stores), "#3EDC97");

  // Look for the same product on other stores (live web search when the backend has it enabled).
  try {
    const d = await post(`/api/products/${match.product_id}/discover?listing_id=${match.listing_id}`);
    await setTabState(tabId, { summary: d, discover: d });
    badge(tabId, String(d.stores), d.saving > 0 ? "#0D6B45" : "#3EDC97");
  } catch (e) {
    await setTabState(tabId, { discover: { status: "error", message: "Couldn't search other stores." } });
  }
}

async function handleSearch(tabId, data) {
  await chrome.storage.session.set({ [`tab_${tabId}`]: { kind: "search", status: "loading", page: { url: data.url, store: data.store }, at: Date.now() } });
  try {
    const result = await post("/api/search-page", data);
    await setTabState(tabId, { status: "ready", search: { ...result, count: data.items.length } });
    badge(tabId, String(data.items.length), "#47271E");
  } catch (e) {
    await setTabState(tabId, { status: "error", error: String(e.message || e) });
    badge(tabId, "!", "#EE7B43");
  }
}

async function clearTab(tabId) {
  await chrome.storage.session.remove(`tab_${tabId}`);
  chrome.action.setBadgeText({ tabId, text: "" });
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (sender.tab && msg.type === "CW_CLEAR") { clearTab(sender.tab.id); sendResponse({ ok: true }); return; }
  if (!sender.tab || (msg.type !== "CW_PRODUCT" && msg.type !== "CW_SEARCH")) return;
  sendResponse({ tabId: sender.tab.id });
  if (msg.type === "CW_PRODUCT") handleProduct(sender.tab.id, msg.data);
  else handleSearch(sender.tab.id, msg.data);
});

// Moving to another website (including sites CartWise never reads, like google.com): forget the
// previous product so the panel doesn't keep showing it. Same-site moves are handled by the page
// reader, which clears the panel once it's sure the new page isn't a product or search page.
chrome.tabs.onUpdated.addListener(async (tabId, change) => {
  if (!change.url) return;
  const s = await getTabState(tabId);
  const was = s.page && s.page.url;
  if (!was) return;
  try {
    if (new URL(was).hostname !== new URL(change.url).hostname) clearTab(tabId);
  } catch (e) { /* not a web address */ }
});

chrome.tabs.onRemoved.addListener((tabId) => chrome.storage.session.remove(`tab_${tabId}`));
