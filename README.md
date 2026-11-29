# CartWise AI

**Same product. Different people. Different recommendations.**

CartWise is a Chrome extension (Manifest V3) with a Python FastAPI backend. It researches the exact product you open across **Amazon.in, Flipkart, Croma and Reliance Digital**:

- prices on each store
- the previous 30 days of Amazon price history
- the credibility of every review, per store

It then asks questions about this kind of product, and recommends the best product and store **for you**, with the evidence behind every reason.

```
extension/    Chrome extension: store readers (Amazon.in, Flipkart, Croma, Reliance Digital, any shop),
              on-page card, side panel (Overview, Compare, History, Reviews, For you), full report
backend/      FastAPI: variant matching, prices & history, review intelligence, questions,
              recommendation engine, evidence layer, AI with validation, SQLite storage
demo-store/   Two fictional shops for automated tests only (never mixed with real products)
```

## 1. Set up and start the backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # then fill in the keys you have (see below)
.venv\Scripts\python -m app.check   # tests the database and AI settings
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

`backend\.env` settings. All are optional, and the app runs without any of them:

| Setting | What it does |
|---|---|
| `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` | AI review summaries, product-specific questions and explanations (validated). Without one, rules do this |
| `AIPRICEHISTORY_API_KEY` | Amazon's previous 30-day price history (server-side only, never sent to the extension) |
| `DATABASE_PROVIDER=sqlite` | Default. Data lives in `backend/data/cartwise.db`, is created on first run and kept between restarts |
| `DATABASE_PROVIDER=supabase` + `SUPABASE_DB_URL` | Optional Supabase PostgreSQL. Without the URL, CartWise uses SQLite |
| `PRICE_TRACKING=1`, `PRICE_CHECK_HOURS=12` | Background price checks (6–24 h). Only permitted sources: AIPriceHistory for Amazon, plus demo data |

Useful commands:
- **Back up the database:** `.venv\Scripts\python -m app.backup` (automatic before each migration)
- **Run one price check:** `.venv\Scripts\python -m jobs.snapshot`
- **API docs:** http://localhost:8000/docs
- **Side panel preview in a normal tab:** `http://localhost:8000/dev/extension/sidepanel/index.html?product=<id>`

## 2. Load the extension
1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and select the `extension` folder. Click ↻ after every update.
3. Open a product on Amazon.in, Flipkart, Croma or Reliance Digital. A card appears on the page; tap it, or the toolbar icon, to open the panel.

See **DEMO_CHECKLIST.md** for the four-store demonstration with a real product (Sony WH-1000XM5).

## How it works

| Step | How | Code |
|---|---|---|
| Read pages | Store readers for Amazon.in, Flipkart, Croma and Reliance Digital, plus JSON-LD / Open Graph / microdata on any shop. They read price, MRP, offers (by type, never deducted), shipping (only when shown), stock, seller, warranty, returns, specs, identifiers and reviews (with verified badge and variant). **Only pages you open** are read: no automated browsing | `extension/content/` |
| Exact variant | Four stages: identifiers (GTIN/EAN, MPN, model, ASIN/FSN/SKU), then attributes (RAM, storage, CPU, GPU, screen, capacity, colour, size, edition, condition), then title (supporting only), then a conflict veto. Results are **exact / probable / uncertain**; uncertain listings are kept out of the comparison. Variants never share history | `matching.py`, `attributes.py` |
| Prices | Listed price, MRP/discount and stated shipping; a final price only when every part is known. Each price has its source and check time | `prices.py` |
| 30-day history | Amazon: AIPriceHistory (MCP), identity-checked, cached, never copied to other stores. Others: CartWise's own timestamped observations. Coverage is shown as **full / partial / unavailable**; missing days are never filled in | `price_history.py`, `prices.py` |
| Review credibility | Inspectable signals: verified purchase, concrete detail, time of use, balance, helpful votes, exact/normalised/MinHash near-duplicates (also across stores), promotional wording, bursts with launch/sale context, rating/text mismatch. **Likely genuine / Suspicious / Uncertain**: signals, not proof. Thresholds live in `credibility_config.json` | `credibility.py`, `reviews.py` |
| Questions | 4–7 questions per category, chosen from what the shortlisted products actually offer and where they differ. Skippable, with an optional note. AI-written when available | `questionnaire.py`, `criteria.py` |
| Recommendation | A deterministic score from evidence and your answers. Hard requirements are enforced. Verdicts: **Best overall, Best budget, Best alternative, Not recommended, Also considered**, plus **where to buy** (not automatically the cheapest), a score breakdown, trade-offs, supporting reviews and missing information | `recommend.py` |
| Evidence & AI | Every fact has an id, value, source, URL, store, time and status (verified / unverified / conflicting / unavailable). The AI must cite evidence ids, and a validator rejects unsupported numbers, unknown ids and benchmark/guarantee claims. It retries once, then falls back to rules with a clear notice | `evidence.py`, `ai_guard.py`, `llm.py` |
| Storage | SQLite with versioned migrations, unique constraints against duplicate observations/reviews, indexes and backups. Supabase is optional through the same models | `db.py`, `migrations.py`, `backup.py` |

## Data sources and limits
- **Store pages:** CartWise reads the pages you open. It doesn't bypass CAPTCHAs or log-ins and doesn't run automated searches. The store adapters and `sources.py` are where approved APIs can be added later.
- **Croma** publishes only one review's text in its page data, and **Reliance Digital** shows ratings but not review text. CartWise says so instead of inventing reviews.
- **AIPriceHistory** covers Amazon only: 100 products a week on the free plan, prices checked about once a day, and listed price only (no coupons or bank offers). It has no documented caching policy, so CartWise caches results locally for about 20 hours to save your allowance.

## Tests
```powershell
cd backend
.venv\Scripts\python -m pytest -q
```
The suite (79 tests) covers:
- the database: migrations, legacy upgrades, restarts, backups, optional Supabase
- a 20-case hand-labelled matching set, plus real Sony WH-1000XM5 listings from all four stores
- Amazon history against a simulated provider
- a hand-labelled review-credibility set
- evidence/AI validation and fallbacks
- question changes per category, and different recommendations for different users



PS C:\Users\Sagar K\Documents\CartWise-AI> cd backend                                      
PS C:\Users\Sagar K\Documents\CartWise-AI\backend> .venv\Scripts\python -m uvicorn app.main:app --reload --port 8000   