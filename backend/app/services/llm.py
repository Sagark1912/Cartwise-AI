"""Every AI call goes through this file: Claude (Anthropic) or Gemini (Google).

The API key stays on the backend. If no key is set (or a call fails), each function
returns None and the caller falls back to rule-based text, so the app keeps working.
"""
import hashlib
import json
import logging

import anthropic

from .. import config

log = logging.getLogger("cartwise.llm")
_cache: dict[str, dict | None] = {}

_claude = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY) if config.LLM_PROVIDER == "claude" else None
_gemini = None
if config.LLM_PROVIDER == "gemini":
    from google import genai
    from google.genai import errors as gemini_errors
    from google.genai import types as gemini_types
    # 25 s limit: a slow reply falls back to rule-based text instead of freezing the side panel.
    _gemini = genai.Client(api_key=config.GEMINI_API_KEY,
                           http_options=gemini_types.HttpOptions(timeout=25_000))


def enabled() -> bool:
    return config.LLM_ENABLED


def provider() -> str:
    return config.LLM_PROVIDER


def _claude_call(model: str, prompt: str, schema: dict, effort: str, max_tokens: int) -> dict | None:
    params = dict(
        model=model,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    try:
        if model.startswith("claude-sonnet-5-5"):
            # Server-side fallback: if the model declines, the API retries on a suitable model.
            resp = _claude.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
        else:
            resp = _claude.messages.create(**params)
        if resp.stop_reason in ("refusal", "max_tokens"):
            log.warning("Claude stopped with %s", resp.stop_reason)
            return None
        text = next((b.text for b in resp.content if b.type == "text"), None)
        return json.loads(text) if text else None
    except anthropic.RateLimitError:
        log.warning("Claude rate limited; using rule-based fallback")
    except anthropic.APIStatusError as e:
        log.warning("Claude API error %s: %s", e.status_code, e.message)
    except anthropic.APIConnectionError:
        log.warning("Claude unreachable; using rule-based fallback")
    except json.JSONDecodeError:
        log.warning("Claude returned unparseable output")
    return None


def _gemini_call(prompt: str, schema: dict) -> dict | None:
    try:
        resp = _gemini.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=prompt,
            config=gemini_types.GenerateContentConfig(
                response_mime_type="application/json", response_json_schema=schema),
        )
        text = resp.text
        return json.loads(text) if text else None
    except gemini_errors.APIError as e:
        # 429 = free-tier rate limit; 400/403 = bad key; 404 = unknown model name
        log.warning("Gemini API error %s: %s", e.code, (e.message or "")[:200])
    except json.JSONDecodeError:
        log.warning("Gemini returned unparseable output")
    except Exception as e:  # network errors surface as httpx exceptions
        log.warning("Gemini call failed: %s", type(e).__name__)
    return None


def _json_call(model: str, prompt: str, schema: dict, effort: str, max_tokens: int = 2000) -> dict | None:
    if not config.LLM_ENABLED:
        return None
    used_model = model if _claude else config.GEMINI_MODEL
    key = hashlib.sha256(f"{used_model}|{effort}|{prompt}".encode()).hexdigest()
    if key in _cache:
        return _cache[key]
    result = _claude_call(model, prompt, schema, effort, max_tokens) if _claude else _gemini_call(prompt, schema)
    if result is not None:
        _cache[key] = result  # cache only successes, so a rate-limited call can be retried later
    return result


def same_product(title_a: str, title_b: str) -> bool | None:
    """Tie-breaker for listings whose titles are similar but not clearly the same item."""
    out = _json_call(
        config.FAST_MODEL,
        "Two store listings are shown below. Decide whether they are the same product "
        "(same brand, same model and same variant; colour differences count as the same product).\n"
        f"Listing A: {title_a}\nListing B: {title_b}",
        {"type": "object", "properties": {"same": {"type": "boolean"}},
         "required": ["same"], "additionalProperties": False},
        effort="low", max_tokens=500,
    )
    return None if out is None else bool(out["same"])


def summarise_reviews(positive: list[str], negative: list[str]) -> dict | None:
    if not positive and not negative:
        return None
    pos = "\n".join(f"- {t}" for t in positive)
    neg = "\n".join(f"- {t}" for t in negative)
    return _json_call(
        config.FAST_MODEL,
        "Summarise these product reviews for a shopper. Use only what the reviews say; do not add facts.\n"
        f"Positive reviews:\n{pos or '- (none)'}\nNegative reviews:\n{neg or '- (none)'}\n"
        "Return a 1-2 sentence summary, up to 3 things buyers praise and up to 3 common complaints, "
        "each a few words long.",
        {"type": "object",
         "properties": {"summary": {"type": "string"},
                        "praised": {"type": "array", "items": {"type": "string"}},
                        "complaints": {"type": "array", "items": {"type": "string"}}},
         "required": ["summary", "praised", "complaints"], "additionalProperties": False},
        effort="low",
    )


def explain(facts: dict) -> dict | None:
    """Writes the 'why this fits you' text. The ranking itself is decided by scoring.py."""
    return _json_call(
        config.WRITER_MODEL,
        "You explain a shopping recommendation to a user in India. The ranking has already been decided; "
        "do not change it. Use only the facts in the JSON below: do not invent prices, features or numbers.\n"
        f"{json.dumps(facts, ensure_ascii=False)}\n"
        "Write exactly 3 short reasons (one sentence each) why the chosen offer fits this user's answers, "
        "and one sentence on when the alternative would be the better pick.",
        {"type": "object",
         "properties": {"reasons": {"type": "array", "items": {"type": "string"}},
                        "alternative": {"type": "string"}},
         "required": ["reasons", "alternative"], "additionalProperties": False},
        effort="medium",
    )


STR = {"type": "string"}
STR_LIST = {"type": "array", "items": {"type": "string"}}


def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def generate_questions(title: str, category: str, specs: dict, crit: list[dict], examples: list[dict],
                       context: dict | None = None) -> dict | None:
    """Questions for this exact product. Weights may only use the given criteria keys."""
    crit_txt = "\n".join(f"- {c['key']}: {c['label']}" for c in crit)
    ex = json.dumps([{"text": q["text"], "options": [o["label"] for o in q["options"]]} for q in examples], ensure_ascii=False)
    schema = obj({"questions": {"type": "array", "items": obj({
        "text": STR,
        "options": {"type": "array", "items": obj({
            "label": STR,
            "weights": {"type": "array", "items": obj({"criterion": STR, "weight": {"type": "number"}})},
        })},
    })}})
    return _json_call(
        config.FAST_MODEL,
        f"A shopper in India is looking at this {category} product: \"{title}\".\n"
        f"Specs from the store page: {json.dumps(specs, ensure_ascii=False)[:1500]}\n"
        "Write 4 or 5 short multiple-choice questions that find out WHY and HOW this buyer will use it, "
        "so we can judge whether this product (or another) suits them. Ask about purpose, usage intensity, "
        "must-have features and trade-offs that matter for THIS kind of product. Do not ask about budget "
        "(asked separately). 2 to 5 options each, a few words per option.\n"
        "For every option, give weights (-1 to 4) saying how much that answer increases the importance of "
        f"these criteria. Use ONLY these criterion keys:\n{crit_txt}\n"
        f"Example style of questions: {ex}\n"
        f"What the shortlisted products actually offer: {json.dumps(context or {}, ensure_ascii=False)}\n"
        "Prefer questions about criteria that differ between the products. Do NOT ask whether the buyer needs a "
        "feature listed under features_no_product_offers as if a product had it; ask about their preference instead. "
        "Never state product capabilities in the questions.",
        schema, effort="low", max_tokens=3000,
    )


def extract_specs(title: str, text: str) -> dict | None:
    """Specs stated in the page text. Must not add anything the text doesn't say."""
    return _json_call(
        config.FAST_MODEL,
        "Extract the product specifications that are EXPLICITLY stated in this store page text. "
        "Copy values as written (with units). Do not guess or add specifications that are not in the text. "
        "If nothing is stated, return an empty list.\n"
        f"Product: {title}\nPage text:\n{text[:3500]}",
        obj({"specs": {"type": "array", "items": obj({"name": STR, "value": STR})}}),
        effort="low", max_tokens=2000,
    )


def research_explanation(facts: dict) -> dict | None:
    """Writes the research explanation. Rankings and verdicts are already decided by the engine."""
    sections = obj({
        "why_suitable": STR, "advantages": STR_LIST, "disadvantages": STR_LIST,
        "recurring_complaints": STR_LIST, "price_assessment": STR, "better_alternative": STR,
        "before_buying": STR_LIST,
    })
    return _json_call(
        config.WRITER_MODEL,
        "You are CartWise, a careful shopping researcher in India. The verdicts below were already decided "
        "by CartWise's scoring engine from the evidence; explain them, do not change them.\n"
        "Rules: use ONLY the facts in the JSON. Never invent specifications, prices, reviews or seller details. "
        "If something is unknown, say it is unknown. Keep each item to one sentence. Write for the buyer "
        "(second person). Prices are in rupees.\n"
        f"{json.dumps(facts, ensure_ascii=False)[:12000]}\n"
        "Explain the BEST OVERALL pick: why it suits this buyer, its biggest advantages, its disadvantages, "
        "recurring complaints from reviews, whether the current price is reasonable given the price records, "
        "whether there is a better alternative among the listed products, and what to check before buying. "
        "Also write one sentence for each other verdict listed under other_verdicts, in the same order.",
        obj({"best": sections, "other_verdicts": STR_LIST}),
        effort="medium", max_tokens=4000,
    )


def suggest_alternatives(title: str, category: str, answers: dict) -> dict | None:
    """Names of competing products worth researching. No prices or specs: those must come from pages."""
    return _json_call(
        config.FAST_MODEL,
        f"A shopper in India is considering \"{title}\" ({category}). Their needs: {json.dumps(answers, ensure_ascii=False)}.\n"
        "Name up to 4 competing products sold in India that are worth comparing for these needs. "
        "Give only the product name and a few words on why it could suit them. Do NOT state prices or "
        "detailed specifications.",
        obj({"alternatives": {"type": "array", "items": obj({"name": STR, "why": STR})}}),
        effort="low", max_tokens=1500,
    )


def _claim_schema() -> dict:
    return obj({"text": STR, "evidence_ids": STR_LIST})


def evidence_explanation(facts: dict, evidence: list[dict], feedback: list[str] | None = None) -> dict | None:
    """Explain already-decided verdicts. Every claim must cite evidence ids from the list given.
    Output is validated by ai_guard; numbers must come from the cited evidence."""
    claim, claims = _claim_schema(), {"type": "array", "items": _claim_schema()}
    schema = obj({
        "best": obj({"why_suitable": claim, "advantages": claims, "disadvantages": claims, "trade_offs": claims,
                     "recurring_complaints": claims, "supporting_reviews": claims, "price_assessment": claim,
                     "before_buying": STR_LIST, "missing_information": STR_LIST, "data_quality": STR}),
        "verdicts": {"type": "array", "items": obj({"product_id": {"type": "integer"}, "variant_id": {"type": "integer"},
                                                    "category": STR, "summary": claim,
                                                    "user_requirements": STR_LIST, "missing_information": STR_LIST})},
    })
    slim = [{k: e[k] for k in ("id", "field", "value", "source", "status", "quality") if e.get(k) not in (None, "")} for e in evidence]
    fix = ("\nYour previous answer was rejected for these reasons; fix them:\n- " + "\n- ".join(feedback)) if feedback else ""
    return _json_call(
        config.WRITER_MODEL,
        "You are CartWise, a careful shopping researcher in India. The verdicts below were decided by CartWise's "
        "scoring code from collected evidence. Explain them for the buyer; do NOT change them.\n"
        "STRICT RULES:\n"
        "1. Every claim must list the evidence ids it relies on (from EVIDENCE only).\n"
        "2. Use only facts present in the cited evidence. Every number you write (prices, %, GB, hours...) must "
        "appear in the cited evidence. Never compute new statistics.\n"
        "3. Evidence with status 'unavailable' means the fact is unknown: say it is unknown, never guess it.\n"
        "4. No performance benchmarks, FPS figures, lifespans or guarantees unless the evidence states them.\n"
        "5. Write for the buyer, one sentence per claim. Prices are in rupees (₹).\n"
        "Write: why the best overall pick suits this buyer, its advantages, disadvantages, trade-offs versus the "
        "other picks, recurring complaints, which credible reviews support the decision, whether the price looks "
        "reasonable against the price records, what to check before buying, and what information is missing. "
        f"Also one summary claim per verdict in VERDICTS (same product_id and variant_id).{fix}\n"
        f"VERDICTS: {json.dumps(facts['verdicts'], ensure_ascii=False)[:9000]}\n"
        f"BUYER: {json.dumps(facts['buyer_answers'], ensure_ascii=False)} budget={facts.get('budget_inr')}\n"
        f"EVIDENCE: {json.dumps(slim, ensure_ascii=False)[:14000]}",
        schema, effort="medium", max_tokens=6000,
    )
