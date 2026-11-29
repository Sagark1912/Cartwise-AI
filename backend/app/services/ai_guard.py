"""Validated AI output: the explanation must cite evidence and may not add facts.

Pipeline: facts are extracted and scored in code -> the AI gets the verdicts plus an evidence list
-> it writes claims, each with evidence ids -> this module checks every claim:
  * every cited id exists, and every claim cites at least one id
  * every number in the claim (prices, %, GB, hours, mAh, Hz...) appears in the cited evidence
  * no benchmark / guarantee / performance claims the evidence can't support ("120 FPS", "will last 5 years")
  * product and variant ids refer to products actually compared
Invalid output is regenerated once with the errors listed; if it still fails, the invalid claims are
dropped, and if too little remains the rule-based explanation is used instead.
"""
import re

from pydantic import BaseModel, Field, ValidationError, field_validator


class Claim(BaseModel):
    text: str = Field(min_length=3, max_length=400)
    evidence_ids: list[str] = Field(min_length=1)


class VerdictNote(BaseModel):
    product_id: int
    variant_id: int
    category: str
    summary: Claim
    user_requirements: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class BestExplanation(BaseModel):
    why_suitable: Claim
    advantages: list[Claim]
    disadvantages: list[Claim]
    trade_offs: list[Claim] = Field(default_factory=list)
    recurring_complaints: list[Claim] = Field(default_factory=list)
    supporting_reviews: list[Claim] = Field(default_factory=list)
    price_assessment: Claim
    better_alternative: Claim | None = None
    before_buying: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    data_quality: str = ""


class AIExplanation(BaseModel):
    best: BestExplanation
    verdicts: list[VerdictNote] = Field(default_factory=list)

    @field_validator("verdicts")
    @classmethod
    def _limit(cls, v):
        return v[:8]


NUMBER = re.compile(r"(?<![A-Za-z])(₹\s?[\d,]+(?:\.\d+)?|\d[\d,]*(?:\.\d+)?)\s*(%|gb|tb|mah|hours?|hrs?|hz|w|kg|g|mp|inch|days?|months?|years?|★)?", re.I)
BANNED = re.compile(r"\b(\d+\s*fps|benchmark|guarantee[ds]?|will last|lasts? for years|best[- ]in[- ]class|"
                    r"number one|#1|lab[- ]tested|clinically|never (fails|breaks)|100% (reliable|safe))\b", re.I)


def _numbers(text: str) -> set[float]:
    out = set()
    for m in NUMBER.finditer(text):
        raw = m.group(1).replace("₹", "").replace(",", "").strip()
        try:
            out.add(round(float(raw), 2))
        except ValueError:
            pass
    return out


def _evidence_numbers(items: list[dict]) -> set[float]:
    nums = set()
    for e in items:
        for part in (e.get("value"), e.get("field"), e.get("quality")):
            if part is None:
                continue
            if isinstance(part, (int, float)):
                nums.add(round(float(part), 2))
            else:
                nums |= _numbers(str(part))
    return nums


def check_claim(c: Claim, evidence: dict[str, dict], allow_numbers: set[float] = frozenset()) -> list[str]:
    errors = []
    unknown = [i for i in c.evidence_ids if i not in evidence]
    if unknown:
        errors.append(f"unknown evidence id(s) {unknown} in: {c.text[:80]}")
    cited = [evidence[i] for i in c.evidence_ids if i in evidence]
    if cited and all(e["status"] == "unavailable" for e in cited) and not re.search(r"unknown|not (shown|available|stated)|unavailable|no data|missing", c.text, re.I):
        errors.append(f"cites only unavailable evidence but states it as fact: {c.text[:80]}")
    allowed = _evidence_numbers(cited) | set(allow_numbers)
    for n in _numbers(c.text):
        if n not in allowed and not (n <= 10 and float(n).is_integer() and n in {1, 2, 3, 4, 5}):
            errors.append(f"number {n:g} not found in the cited evidence: {c.text[:80]}")
    if BANNED.search(c.text):
        errors.append(f"unsupported performance/guarantee claim: {c.text[:80]}")
    return errors


def validate(raw: dict | None, evidence: dict[str, dict], valid_products: dict[int, int],
             allow_numbers: set[float] = frozenset()) -> tuple[AIExplanation | None, list[str]]:
    """Returns (cleaned explanation or None, errors). Invalid claims are removed from the result."""
    if not raw:
        return None, ["no AI output"]
    try:
        exp = AIExplanation.model_validate(raw)
    except ValidationError as e:
        return None, [f"schema: {err['loc']} {err['msg']}" for err in e.errors()[:8]]
    errors: list[str] = []
    b = exp.best

    def keep(claims: list[Claim]) -> list[Claim]:
        good = []
        for c in claims:
            errs = check_claim(c, evidence, allow_numbers)
            errors.extend(errs)
            if not errs:
                good.append(c)
        return good

    for field in ("advantages", "disadvantages", "trade_offs", "recurring_complaints", "supporting_reviews"):
        setattr(b, field, keep(getattr(b, field)))
    for single in ("why_suitable", "price_assessment"):
        errs = check_claim(getattr(b, single), evidence, allow_numbers)
        errors.extend(errs)
        if errs:
            return None, errors          # the core statements must be clean
    if b.better_alternative and check_claim(b.better_alternative, evidence, allow_numbers):
        errors.extend(check_claim(b.better_alternative, evidence, allow_numbers))
        b.better_alternative = None
    good_verdicts = []
    for v in exp.verdicts:
        if valid_products.get(v.product_id) != v.variant_id:
            errors.append(f"verdict refers to a product/variant that wasn't compared: {v.product_id}/{v.variant_id}")
            continue
        errs = check_claim(v.summary, evidence, allow_numbers)
        errors.extend(errs)
        if not errs:
            good_verdicts.append(v)
    exp.verdicts = good_verdicts
    if not b.advantages:
        return None, errors + ["no supported advantages left"]
    return exp, errors
