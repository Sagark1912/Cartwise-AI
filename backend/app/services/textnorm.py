"""Text normalisation shared by review de-duplication and credibility checks."""
import hashlib
import html
import re
import unicodedata

BOILERPLATE = re.compile(
    r"\b(read more|see more|show more|helpful|report( abuse)?|certified buyer|verified purchase|"
    r"permalink|translate review to english|was this review helpful\??)\b", re.I)


def normalise(text: str | None) -> str:
    """Lowercase, strip HTML, boilerplate, punctuation and extra spaces."""
    t = html.unescape(text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    t = unicodedata.normalize("NFKC", t).lower()
    t = BOILERPLATE.sub(" ", t)
    t = re.sub(r"[^\w\s₹%.]", " ", t)
    t = re.sub(r"(.)\1{2,}", r"\1\1", t)        # "soooo" -> "soo", "!!!!" handled above
    t = re.sub(r"\s+", " ", t).strip(" .")
    return t


def exact_hash(text: str | None) -> str:
    return hashlib.sha256((text or "").strip().encode()).hexdigest()


def normalised_hash(text: str | None) -> str:
    return hashlib.sha256(normalise(text).encode()).hexdigest()


def review_key(author: str | None, text: str | None) -> str:
    return hashlib.sha256(f"{(author or '').strip().lower()}|{normalise(text)[:400]}".encode()).hexdigest()[:64]
