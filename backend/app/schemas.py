"""Shapes of the data the extension sends to the backend."""
from pydantic import BaseModel, Field


class ReviewIn(BaseModel):
    rating: int | None = None
    text: str = ""
    date: str | None = None
    helpful: int = 0
    author: str | None = None
    verified: bool | None = None
    reviewer_reviews: int | None = None
    title: str | None = None
    variant: str | None = None      # e.g. "Colour: Black", as shown on the review


class ProductIn(BaseModel):
    """What a store adapter reads from a product page."""
    store: str
    url: str
    title: str
    brand: str | None = None
    model: str | None = None
    price: float | None = None
    currency: str = "INR"
    delivery_fee: float | None = None        # None = the page didn't show it (never assumed free)
    delivery_days: int | None = None
    delivery_text: str | None = None
    seller: str | None = None
    seller_rating: float | None = None
    rating: float | None = None
    rating_count: int | None = None
    image: str | None = None
    category: str | None = None
    list_price: float | None = None
    availability: str | None = None
    specs: dict[str, str] = Field(default_factory=dict)   # spec name -> value, exactly as the page shows it
    identifiers: dict[str, str] = Field(default_factory=dict)  # gtin / mpn / model as stated on the page
    offers: list[dict] = Field(default_factory=list)      # [{"type": "bank"|"coupon"|"membership"|"other", "text": ...}]
    warranty: str | None = None
    returns_policy: str | None = None
    description: str | None = None                        # product text from the page (for spec extraction)
    reviews: list[ReviewIn] = Field(default_factory=list)


class SearchItem(BaseModel):
    url: str
    title: str
    price: float | None = None
    list_price: float | None = None
    rating: float | None = None
    rating_count: int | None = None
    image: str | None = None


class SearchPageIn(BaseModel):
    """Products listed on a store's search results page the user is looking at."""
    store: str
    url: str
    query: str = ""
    items: list[SearchItem] = Field(default_factory=list)


class RecommendIn(BaseModel):
    product_id: int
    answers: dict[str, str | list[str]]
