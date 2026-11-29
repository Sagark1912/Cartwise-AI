// The CartWise card shown inside the shopping page itself (bottom-right corner).
// A small pill gives the headline (e.g. "Save ₹200 on Flipkart"); clicking it opens the
// full CartWise panel in the same tab. Built in a shadow root so the site's CSS can't break it.
CW.widget = (() => {
  let host, root, pill, panel, frame, tabId = null, state = null, open = false, hidden = false;
  const rupees = (n, cur) => (n == null ? "" : (cur && cur !== "INR" ? cur + " " : "₹") + Math.round(n).toLocaleString("en-IN"));

  const CSS = `
    :host { all: initial; isolation: isolate; }
    *, *::before, *::after { box-sizing: border-box; }
    /* sits above the chat bubbles many shops put in the bottom-right corner */
    .wrap { position: fixed; right: 16px; bottom: 88px; z-index: 2147483646; font: 13px/1.35 "Inter", "Segoe UI", system-ui, sans-serif; }
    .pill { display: flex; align-items: center; gap: 8px; background: #111112; color: #ffffff; border: 1px solid rgba(255,255,255,.08); border-radius: 999px;
      padding: 8px 14px 8px 8px; cursor: pointer; box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35); max-width: 340px; font: inherit; text-align: left;
      animation: cwIn .5s cubic-bezier(.2,.8,.2,1) both; }
    .pill:hover { transform: translateY(-2px); }
    @keyframes cwIn { from { opacity: 0; transform: translateY(14px) scale(.96); } to { opacity: 1; transform: none; } }
    .pill img { width: 28px; height: 28px; border-radius: 50%; flex: none; background: #ff5f1f; padding: 3px; box-shadow: 0 4px 14px rgba(255,95,31,.45); }
    .pill .t { font-weight: 700; } .pill .s { opacity: .92; font-size: 12px; }
    .pill.save { background: linear-gradient(135deg, #ff5f1f, #d94408); border-color: transparent; box-shadow: 0 10px 28px rgba(255,95,31,.4); } .pill.save img { background: #fff; }
    .pill.best { background: #111112; } .pill.err { background: #7f1d1d; border-color: #991b1b; }
    .x { position: absolute; top: -8px; right: -8px; width: 22px; height: 22px; border-radius: 50%; border: 1px solid rgba(255,255,255,.12); cursor: pointer;
      background: #222224; color: #f5f5f4; font: 700 12px/20px system-ui; box-shadow: 0 2px 6px rgba(0,0,0,.22); padding: 0; }
    .panel { position: fixed; right: 16px; bottom: 142px; width: min(390px, calc(100vw - 32px)); height: min(650px, calc(100vh - 170px));
      border-radius: 22px; border: 1px solid rgba(255,255,255,.08); overflow: hidden; box-shadow: 0 18px 48px rgba(0, 0, 0, 0.45); background: #0b0b0c; z-index: 2147483647; display: none; }
    .panel.open { display: block; animation: cwIn .35s cubic-bezier(.2,.8,.2,1) both; }
    .panel iframe { width: 100%; height: 100%; border: 0; background: #0b0b0c; display: block; }
    @media (max-width: 440px) { .panel { right: 8px; left: 8px; width: auto; } }
    @media (prefers-reduced-motion: no-preference) { .pill { transition: background .25s, transform .2s; } }
    @media (prefers-reduced-motion: reduce) { .pill, .panel.open { animation: none; } }
  `;

  function build() {
    if (host) return;
    host = document.createElement("cartwise-ai");
    root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `<style>${CSS}</style>
      <div class="panel"></div>
      <div class="wrap">
        <button class="pill" aria-expanded="false" title="Open CartWise AI">
          <img alt="" src="${chrome.runtime.getURL("icons/icon48.png")}">
          <span><div class="t">CartWise AI</div><div class="s">Comparing prices…</div></span>
        </button>
        <button class="x" title="Hide CartWise on this page" aria-label="Hide CartWise on this page">×</button>
      </div>`;
    pill = root.querySelector(".pill");
    panel = root.querySelector(".panel");
    pill.addEventListener("click", toggle);
    root.querySelector(".x").addEventListener("click", () => { hidden = true; host.remove(); host = null; });
    document.documentElement.appendChild(host);
  }

  function toggle() {
    if (tabId == null) return;
    open = !open;
    if (open && !frame) {
      frame = document.createElement("iframe");
      frame.title = "CartWise AI";
      frame.src = chrome.runtime.getURL(`sidepanel/index.html?tab=${tabId}&embedded=1`);
      panel.appendChild(frame);
    }
    panel.classList.toggle("open", open);
    pill.setAttribute("aria-expanded", String(open));
  }

  function setText(title, sub, kind) {
    pill.className = "pill " + (kind || "");
    pill.querySelector(".t").textContent = title;
    pill.querySelector(".s").textContent = sub;
  }

  function render() {
    if (!host || !state) return;
    const s = state.summary;
    if (state.status === "error") return setText("CartWise AI", "Backend offline: start it to compare", "err");
    if (state.kind === "search") {
      if (!state.search) return setText("CartWise AI", "Reading these search results…");
      return setText(`Noted ${state.search.count} products`, "Open any of them: CartWise will compare it with these", "best");
    }
    if (!s) return setText("CartWise AI", "Comparing prices…");
    const searching = state.discover && state.discover.status === "searching";
    if (s.saving > 0 && s.lowest) {
      return setText(`Save ${rupees(s.saving, s.currency)} on ${s.lowest.store_name}`,
        `${rupees(s.lowest.total, s.currency)} there${s.lowest.origin === "web" ? " (check price)" : ""} · tap for details`, "save");
    }
    if (s.stores > 1) return setText("Best price is here ✓", `Compared ${s.stores} stores · tap for reviews & advice`, "best");
    setText("CartWise AI", searching ? "Looking for this product on other stores…" : "Tap for price history, reviews & advice", "best");
  }

  return {
    show() { if (!hidden) build(); },
    hide() { if (host) { host.remove(); host = null; frame = null; open = false; state = null; } },
    setTab(id) { tabId = id; },
    update(next) { state = next; render(); },
  };
})();
