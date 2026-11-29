"""Amazon price history from AIPriceHistory (MCP over Streamable HTTP, JSON responses).

Documented by the provider (https://aipricehistory.com/mcp):
  endpoint  https://aipricehistory.com/api/mcp, header "Authorization: Bearer <key>"
  tools     get_price_history(asin, marketplace, days?)   get_price_history_by_link(link, days?)
            get_usage()                                    (free; weekly allowance, used, left, reset)
  coverage  Amazon stores incl. amazon.in only. 100 products a week on the free plan; asking for the
            same product again that week is free; untracked products are not counted.
The response field names are not documented, so the parser accepts structured JSON or text and
only keeps (date, price) pairs it can read unambiguously. Nothing is estimated or filled in.

Rules enforced here:
  * the key stays on the server (never sent to the extension)
  * results are tied to one marketplace + ASIN and checked against the listing (identity check)
  * provider records go to historical_price_records, separate from CartWise's own observations
  * lookups are cached (provider checks prices about once a day) to avoid repeated calls
"""
import json
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx
from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..db import ApiUsage, HistoricalPriceRecord, HistoryFetch, Listing
from .ingest import as_utc

log = logging.getLogger("cartwise.history")
PROVIDER = "aipricehistory"
PROTOCOL_VERSION = "2025-06-18"
FOUND_TTL = timedelta(hours=20)       # provider checks prices about once a day
NOT_TRACKED_TTL = timedelta(days=3)
ERROR_BACKOFF = timedelta(minutes=10)
_transport = None                      # tests inject an httpx.MockTransport here

AMAZON_MARKETS = {"amazon.in", "amazon.com", "amazon.co.uk", "amazon.ca", "amazon.com.au", "amazon.ae", "amazon.sa",
                  "amazon.eg", "amazon.sg", "amazon.ie", "amazon.de", "amazon.fr", "amazon.it", "amazon.es",
                  "amazon.nl", "amazon.com.be", "amazon.pl", "amazon.se", "amazon.com.tr", "amazon.com.br",
                  "amazon.com.mx", "amazon.co.jp"}


class HistoryError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def enabled() -> bool:
    return bool(config.AIPRICEHISTORY_API_KEY)


def asin_of(listing: Listing) -> str | None:
    m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", listing.url or "")
    return (m.group(1) if m else None) or (listing.retailer_product_id if listing.store.startswith("amazon") else None)


# ---------------------------------------------------------------- MCP client
class MCPClient:
    def __init__(self):
        self.session_id = None
        if _transport:
            self.http = httpx.Client(timeout=30, transport=_transport)
        else:
            # Verify certificates with the operating system's trust store (still full verification),
            # so it works where antivirus HTTPS scanning re-signs certificates (e.g. Norton).
            try:
                import ssl
                import truststore
                verify = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            except ImportError:
                verify = True
            self.http = httpx.Client(timeout=30, verify=verify)
        self._id = 0

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {config.AIPRICEHISTORY_API_KEY}", "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    def _post(self, payload: dict) -> dict | None:
        r = self.http.post(config.AIPRICEHISTORY_MCP_URL, headers=self._headers(), json=payload)
        if r.status_code in (401, 403):
            raise HistoryError("unauthorized", "The AIPriceHistory key was rejected (invalid, revoked or expired).")
        if r.status_code == 429:
            raise HistoryError("quota", "AIPriceHistory rate limit or weekly allowance reached.")
        if r.status_code >= 400:
            raise HistoryError("error", f"AIPriceHistory returned HTTP {r.status_code}.")
        if r.headers.get("mcp-session-id"):
            self.session_id = r.headers["mcp-session-id"]
        if "id" not in payload or not r.content:
            return None
        ctype = r.headers.get("content-type", "")
        if "text/event-stream" in ctype:   # tolerate SSE even though the provider says JSON
            data = [line[5:].strip() for line in r.text.splitlines() if line.startswith("data:")]
            body = json.loads(data[-1]) if data else {}
        else:
            body = r.json()
        if "error" in body:
            msg = str(body["error"].get("message", body["error"]))
            if re.search(r"auth|token|key|unauthori", msg, re.I):
                raise HistoryError("unauthorized", msg)
            if re.search(r"quota|limit|allowance", msg, re.I):
                raise HistoryError("quota", msg)
            raise HistoryError("error", msg)
        return body.get("result")

    def _request(self, method: str, params: dict | None = None) -> dict | None:
        self._id += 1
        return self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})

    def initialize(self) -> None:
        self._request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                     "clientInfo": {"name": "cartwise-ai", "version": "0.4"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, arguments: dict) -> dict:
        result = self._request("tools/call", {"name": tool, "arguments": arguments}) or {}
        return result

    def close(self):
        self.http.close()


def _log_usage(db: Session, tool: str, status: str, detail: str = "") -> None:
    db.add(ApiUsage(provider=PROVIDER, tool=tool, status=status, detail=detail[:500]))


# ---------------------------------------------------------------- parsing
DATE_KEYS = ("date", "time", "timestamp", "at", "observed_at", "checked_at", "day", "when")
PRICE_KEYS = ("price", "amount", "value", "new_price", "to")


def _norm_date(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (int, float)) and v > 10**9:            # epoch seconds / ms
        ts = v / 1000 if v > 10**11 else v
        return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
    s = str(v).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m:
        return m.group(1)
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s[:20], fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _num(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        return _num(v.get("amount") or v.get("value"))
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
    return float(m.group(0).replace(",", "")) if m else None


def _points_from(obj) -> list[tuple[str, float]]:
    """Find a list of {date, price} items anywhere in a JSON object."""
    found: list[tuple[str, float]] = []

    def walk(o):
        if isinstance(o, list) and o and all(isinstance(x, dict) for x in o):
            pts = []
            for x in o:
                lk = {k.lower(): v for k, v in x.items()}
                d = next((_norm_date(lk[k]) for k in DATE_KEYS if k in lk), None)
                p = next((_num(lk[k]) for k in PRICE_KEYS if k in lk and _num(lk[k]) is not None), None)
                if d and p:
                    pts.append((d, p))
            if len(pts) >= 1 and len(pts) >= len(o) // 2:
                found.extend(pts)
                return
        if isinstance(o, list) and o and all(isinstance(x, list) and len(x) == 2 for x in o):
            for d, p in o:
                if _norm_date(d) and _num(p):
                    found.append((_norm_date(d), _num(p)))
            return
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return found


TEXT_POINT = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Z][a-z]{2,8}\s+\d{4})[^\n\d₹]{0,40}(?:₹|Rs\.?|INR)\s?([\d,]+(?:\.\d+)?)")


def parse_history(result: dict) -> dict:
    """-> {"status", "title", "asin", "currency", "points": [(date, price)], "provider_summary": {...}, "text"}"""
    texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict) and c.get("type") == "text"]
    text = "\n".join(texts)
    data = result.get("structuredContent")
    if data is None:
        for t in texts:
            try:
                data = json.loads(t)
                break
            except (json.JSONDecodeError, TypeError):
                continue
    untracked = re.search(r"(do(es)? not|don't|isn't|is not|not yet) (track|tracked|have)|not tracked|no (price )?history|not found",
                          text, re.I)
    points = _points_from(data) if data is not None else []
    if untracked and not points:
        return {"status": "not_tracked", "text": text[:500], "points": []}
    if result.get("isError"):
        raise HistoryError("error", (text or "AIPriceHistory reported an error")[:300])
    if not points:
        points = [(_norm_date(d), _num(p)) for d, p in TEXT_POINT.findall(text)]
        points = [(d, p) for d, p in points if d and p]
    flat = json.dumps(data) if data is not None else text
    title = None
    if isinstance(data, dict):
        product = data.get("product") if isinstance(data.get("product"), dict) else {}
        title = data.get("title") or product.get("title")
    if not title:
        m = re.search(r"(?im)^\s*(?:title|product)\s*[:\-]\s*(.+)$", text)
        title = m.group(1).strip() if m else None
    asin = None
    m = re.search(r"\b(B0[A-Z0-9]{8})\b", flat)
    if m:
        asin = m.group(1)
    currency = "INR" if ("₹" in flat or "INR" in flat) else None
    summary = {}
    if isinstance(data, dict):
        for k in ("lowest", "highest", "average", "current", "checks", "number_of_checks", "link", "url",
                  "lowest_price", "lowest_price_date", "highest_price", "highest_price_date", "average_price",
                  "current_price", "first_check", "last_check", "days_covered", "price_history_url",
                  "allowance_remaining_this_week", "notes"):
            if k in data:
                summary[k] = data[k]
    return {"status": "found" if points else "no_points", "title": title, "asin": asin, "currency": currency,
            "points": sorted(set(points)), "provider_summary": summary, "text": text[:2000]}


# ---------------------------------------------------------------- service
def _latest_fetch(db: Session, marketplace: str, asin: str) -> HistoryFetch | None:
    return db.scalars(select(HistoryFetch).where(HistoryFetch.provider == PROVIDER, HistoryFetch.marketplace == marketplace,
                                                 HistoryFetch.product_ref == asin).order_by(HistoryFetch.id.desc())).first()


def identity_ok(listing: Listing, parsed: dict, asin: str) -> tuple[bool, str]:
    if parsed.get("asin") and parsed["asin"] != asin:
        return False, f"Provider returned a different ASIN ({parsed['asin']})"
    if parsed.get("title"):
        sim = fuzz.token_set_ratio(parsed["title"].lower(), (listing.title or "").lower()) / 100
        if sim < 0.6:
            return False, f"Provider's product title doesn't match this listing (similarity {sim:.2f})"
    return True, "ASIN matches the listing" + (" and the titles agree" if parsed.get("title") else "")


def fetch_for_listing(db: Session, listing: Listing, days: int | None = None, force: bool = False) -> dict:
    """Get (or reuse cached) Amazon history for this listing. Returns a status dict for the UI."""
    days = days or config.HISTORY_LOOKBACK_DAYS
    norm_store = (listing.store or "").replace("amazon-", "amazon.")
    market = norm_store if norm_store in AMAZON_MARKETS else None
    asin = asin_of(listing)
    if not market or not asin:
        return {"status": "unsupported", "message": "AIPriceHistory covers Amazon stores only."}
    if not enabled():
        return {"status": "not_configured", "message": "Add AIPRICEHISTORY_API_KEY to backend/.env to load Amazon price history."}
    now = datetime.now(timezone.utc)
    last = _latest_fetch(db, market, asin)
    if last and not force:
        age = now - as_utc(last.retrieved_at)
        if (last.status in ("found", "mismatch", "no_points") and age < FOUND_TTL) \
                or (last.status == "not_tracked" and age < NOT_TRACKED_TTL) \
                or (last.status in ("error", "quota", "unauthorized") and age < ERROR_BACKOFF):
            return {"status": last.status, "message": last.message, "cached": True,
                    "retrieved_at": as_utc(last.retrieved_at).isoformat()}
    client = MCPClient()
    try:
        client.initialize()
        result = client.call("get_price_history", {"asin": asin, "marketplace": market, "days": days})
        parsed = parse_history(result)
        _log_usage(db, "get_price_history", parsed["status"], asin)
    except HistoryError as e:
        _log_usage(db, "get_price_history", e.status, str(e))
        db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status=e.status, message=str(e)))
        db.commit()
        return {"status": e.status, "message": str(e)}
    except (httpx.HTTPError, json.JSONDecodeError, ValueError) as e:
        _log_usage(db, "get_price_history", "error", type(e).__name__)
        db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status="error",
                            message=f"Couldn't reach AIPriceHistory ({type(e).__name__})."))
        db.commit()
        return {"status": "error", "message": f"Couldn't reach AIPriceHistory ({type(e).__name__})."}
    finally:
        client.close()

    if parsed["status"] == "not_tracked":
        msg = "AIPriceHistory doesn't track this Amazon product yet, so no history is available from it."
        db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status="not_tracked", message=msg,
                            summary={"provider_text": parsed.get("text", "")[:300]}))
        db.commit()
        return {"status": "not_tracked", "message": msg}
    ok, why = identity_ok(listing, parsed, asin)
    if not ok:
        db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status="mismatch", message=why))
        db.commit()
        return {"status": "mismatch", "message": f"History rejected: {why}."}
    if parsed["status"] != "found":
        msg = "AIPriceHistory answered, but CartWise couldn't read dated prices from the answer."
        db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status="no_points", message=msg,
                            summary={"provider_text": parsed.get("text", "")[:500]}))
        db.commit()
        return {"status": "no_points", "message": msg}
    existing = {(r.observed_at, r.price) for r in db.scalars(select(HistoricalPriceRecord).where(
        HistoricalPriceRecord.provider == PROVIDER, HistoricalPriceRecord.marketplace == market,
        HistoricalPriceRecord.product_ref == asin))}
    added = 0
    for d, p in parsed["points"]:
        if (d, p) not in existing:
            db.add(HistoricalPriceRecord(variant_id=listing.product_id, listing_id=listing.id, provider=PROVIDER,
                                         marketplace=market, product_ref=asin, observed_at=d, price=p,
                                         currency=parsed["currency"] or listing.currency))
            added += 1
    db.add(HistoryFetch(provider=PROVIDER, marketplace=market, product_ref=asin, status="found",
                        message=f"{len(parsed['points'])} dated price records; identity check: {why}.",
                        summary={"provider_summary": parsed["provider_summary"], "title": parsed.get("title")}))
    db.commit()
    return {"status": "found", "records": len(parsed["points"]), "added": added, "identity": why}


def usage() -> dict:
    if not enabled():
        return {"status": "not_configured"}
    client = MCPClient()
    try:
        client.initialize()
        result = client.call("get_usage", {})
        texts = [c.get("text", "") for c in result.get("content", []) if isinstance(c, dict)]
        return {"status": "ok", "usage": result.get("structuredContent") or "\n".join(texts)[:1000]}
    except HistoryError as e:
        return {"status": e.status, "message": str(e)}
    except httpx.HTTPError as e:
        return {"status": "error", "message": type(e).__name__}
    finally:
        client.close()
