"""Structured product identity: identifiers and variant attributes read from titles and specs.

Only values that are actually present are returned. Anything ambiguous stays unknown: e.g. a
lone "16GB" in a laptop title could be RAM or storage, so it is not assigned to either.
"""
import re
from urllib.parse import parse_qs, urlparse

COLOURS = ["black", "white", "silver", "grey", "gray", "blue", "red", "green", "gold", "rose gold", "pink",
           "purple", "violet", "yellow", "orange", "beige", "brown", "navy", "midnight", "starlight",
           "graphite", "titanium", "cream", "teal", "maroon", "space grey", "space gray", "platinum", "bronze",
           "lavender", "mint", "coral", "charcoal", "olive", "turquoise", "champagne"]
COLOUR_ALIASES = {"gray": "grey", "space gray": "space grey", "violet": "purple"}
SIZES = r"\b(xxs|xs|s|m|l|xl|xxl|xxxl|2xl|3xl|4xl)\b"

# Attributes whose disagreement means "different product variant"
HARD_KEYS = {"ram_gb", "storage_gb", "cpu", "gpu", "screen_in", "capacity_l", "capacity_kg",
             "size", "pack_count", "model_numbers", "wattage_w", "connectivity", "refresh_hz", "resolution"}
SOFT_KEYS = {"colour"}   # a different colour is a different variant of the same product family

GTIN_KEYS = ("gtin", "ean", "upc", "barcode", "gtin13", "gtin12", "gtin14")
MPN_KEYS = ("manufacturer part number", "item part number", "part number", "mpn", "model number",
            "item model number", "model no", "model id")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _specs_flat(specs: dict | None) -> dict[str, str]:
    out = {}
    for k, v in (specs or {}).items():
        out[str(k).lower().strip()] = str(v["value"] if isinstance(v, dict) else v)
    return out


def identifiers_from(specs: dict | None, url: str | None = None, model: str | None = None,
                     extra: dict | None = None) -> dict[str, str]:
    ids: dict[str, str] = {}
    flat = _specs_flat(specs)
    for k, v in flat.items():
        if any(g == k or k.startswith(g) for g in GTIN_KEYS):
            digits = re.sub(r"\D", "", v)
            if len(digits) in (8, 12, 13, 14):
                ids["gtin"] = digits.zfill(14)
        elif any(m in k for m in MPN_KEYS):
            # "WH1000XM5/LMIN": the part before "/" is the model; the suffix is a regional/colour code
            full = re.sub(r"[^a-z0-9]", "", v.lower())
            val = re.sub(r"[^a-z0-9]", "", v.split("/")[0].lower())
            if 3 <= len(val) <= 30 and re.search(r"\d", val):
                ids.setdefault("mpn", val)
                if full != val:
                    ids.setdefault("mpn_full", full)   # kept for reference, not compared
    if model:
        m = re.sub(r"[^a-z0-9]", "", model.split("/")[0].lower())
        if 2 <= len(m) <= 30:
            ids.setdefault("model", m)
    for k, v in (extra or {}).items():
        if v:
            ids[k] = str(v).strip()
    if url:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        if "amazon." in host:
            m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", u.path)
            if m:
                ids["asin"] = m.group(1)
        elif "flipkart." in host:
            pid = parse_qs(u.query).get("pid", [None])[0]
            if pid:
                ids["fsn"] = pid
        elif "croma." in host:
            m = re.search(r"/p/(\d{4,})", u.path)
            if m:
                ids["croma_sku"] = m.group(1)
        elif "reliancedigital." in host:
            m = re.search(r"/p/(\d{6,})", u.path) or re.search(r"(\d{9})", u.path)
            if m:
                ids["rd_sku"] = m.group(1)
    return ids


def _ram_storage(text: str, category: str) -> dict:
    t = text.lower().replace("tb", " tb").replace("gb", " gb")
    t = re.sub(r"\s+", " ", t)
    out = {}
    m = re.search(r"(\d{1,3})\s?gb\s?(?:ddr\d\w*\s?|lpddr\d\w*\s?|unified\s?)?(?:ram|memory)\b", t)
    if m:
        out["ram_gb"] = int(m.group(1))
    m = re.search(r"(\d{1,4}(?:\.\d)?)\s?(gb|tb)\s?(?:nvme\s?|pcie\s?|m\.2\s?)?(?:ssd|hdd|storage|rom|emmc|internal)", t)
    if m:
        out["storage_gb"] = int(_num(m.group(1)) * (1024 if m.group(2) == "tb" else 1))
    # phones/laptops: "8GB+256GB", "8 GB/256 GB", "(8 gb ram, 128 gb)"
    m = re.search(r"(\d{1,2})\s?gb\s?[+/|,]\s?(\d{2,4}|1|2)\s?(gb|tb)", t)
    if m and category in ("phones", "tablets", "laptops", "general"):
        a, b = int(m.group(1)), int(_num(m.group(2))) * (1024 if m.group(3) == "tb" else 1)
        if a <= 32 and b >= 32:
            out.setdefault("ram_gb", a)
            out.setdefault("storage_gb", b)
    return out


def attributes_from(title: str, specs: dict | None, category: str) -> dict:
    """Variant attributes stated in the title or specs. Unknown attributes are simply absent."""
    flat = _specs_flat(specs)
    spec_text = " ".join(f"{k} {v}" for k, v in flat.items())
    t = f"{title} {spec_text}".lower()
    attrs: dict = {}

    # RAM / storage: specs first (explicit), then title
    for k, v in flat.items():
        vl = v.lower()
        if re.search(r"\b(ram|memory installed|ram size|installed ram)\b", k) and "storage" not in k:
            m = re.search(r"(\d{1,3})\s?gb", vl)
            if m:
                attrs["ram_gb"] = int(m.group(1))
        if re.search(r"\b(ssd|hard disk|hdd|storage|internal storage|rom|capacity)\b", k) and category in ("laptops", "phones", "tablets", "general"):
            m = re.search(r"(\d{1,4}(?:\.\d)?)\s?(gb|tb)", vl)
            if m:
                attrs["storage_gb"] = int(_num(m.group(1)) * (1024 if m.group(2) == "tb" else 1))
    for k, v in _ram_storage(title, category).items():
        attrs.setdefault(k, v)

    m = re.search(r"\b(i[3579][- ]?\d{4,5}[a-z]{0,3}|core ultra [579] \d{3}[a-z]?|ryzen [3579] \d{4}[a-z]{0,3}|"
                  r"m[1-4](?: pro| max| ultra)?|snapdragon (?:8|7|6|4)\s?(?:gen\s?\d|\+?\s?gen\s?\d|\d{3})|"
                  r"dimensity \d{3,4}|helio [gp]\d{2,3}|exynos \d{4}|a1[5-9] (?:bionic|pro))\b", t)
    if m:
        attrs["cpu"] = re.sub(r"[\s-]+", " ", m.group(1)).strip()
    m = re.search(r"\b(rtx\s?\d{4}(?:\s?ti)?|gtx\s?\d{4}(?:\s?ti)?|rx\s?\d{4}[a-z]{0,2}|arc a\d{3}m?)\b", t)
    if m:
        attrs["gpu"] = re.sub(r"\s+", "", m.group(1))
    if category in ("laptops", "monitors", "televisions", "tablets", "phones"):
        m = re.search(r"(\d{1,2}(?:\.\d)?)\s?(?:inch|inches|\"|”|-inch)", t) or \
            re.search(r"\((\d{1,3}(?:\.\d+)?)\s?cm\)", t)
        if m:
            val = _num(m.group(1))
            attrs["screen_in"] = round(val / 2.54, 1) if "cm" in m.group(0) else val
        m = re.search(r"\b(\d{2,3})\s?hz\b", t)
        if m:
            attrs["refresh_hz"] = int(m.group(1))
        m = re.search(r"\b(4k|uhd|8k|qhd|wqhd|fhd\+?|full hd|1080p|1440p|2160p|hd ready)\b", t)
        if m:
            r = m.group(1)
            attrs["resolution"] = {"uhd": "4k", "2160p": "4k", "full hd": "fhd", "1080p": "fhd", "fhd+": "fhd",
                                   "1440p": "qhd", "wqhd": "qhd"}.get(r, r)
    if category in ("appliances",):
        m = re.search(r"(\d{2,4})\s?(?:l|litre|liter|litres)\b", t)
        if m:
            attrs["capacity_l"] = int(m.group(1))
        m = re.search(r"(\d{1,2}(?:\.\d)?)\s?kg\b", t)
        if m:
            attrs["capacity_kg"] = _num(m.group(1))
        m = re.search(r"(\d(?:\.\d)?)\s?ton\b", t)
        if m:
            attrs["capacity_ton"] = _num(m.group(1))
    m = re.search(r"\bpack of (\d+)\b|\b(\d+)\s?(?:pcs|pieces|pack)\b", t)
    if m:
        attrs["pack_count"] = int(m.group(1) or m.group(2))
    if category in ("headphones", "keyboards", "mice", "speakers"):
        if re.search(r"\b(wireless|bluetooth|tws|true wireless)\b", t):
            attrs["connectivity"] = "wireless"
        elif re.search(r"\bwired\b|3\.5\s?mm jack", t):
            attrs["connectivity"] = "wired"

    # colour: an explicit "Colour" spec wins over title words
    colour = (flat.get("colour") or flat.get("color") or flat.get("colour name") or flat.get("color name")
              or flat.get("brand color") or flat.get("brand colour"))
    found = None
    if colour:
        found = normalise_colour(colour)
    else:
        tl = title.lower()
        for c in sorted(COLOURS, key=len, reverse=True):
            if re.search(rf"\b{re.escape(c)}\b", tl):
                found = c
                break
    if found:
        attrs["colour"] = COLOUR_ALIASES.get(found, found)[:40]
    # Edition words in the product name ("Pro", "Lite", "Max"...) and item condition
    family_part = re.split(r"\s[|–—]\s|\s-\s|,|\(", title.lower())[0]
    editions = sorted(set(re.findall(r"\b(pro|max|plus|lite|ultra|mini|neo|prime|se|fe|nitro)\b", family_part)))
    if editions:
        attrs["edition"] = " ".join(editions)
    if re.search(r"\b(renewed|refurbished|open box|pre-?owned|used)\b", title.lower()):
        attrs["condition"] = "renewed"
    m = re.search(SIZES, title.lower())
    if m and category in ("general",):
        attrs["size"] = m.group(1)
    return attrs


def normalise_colour(value: str) -> str:
    """'WH-1000XM5, Mid Night Blue' -> 'blue midnight'; 'Black' -> 'black'."""
    v = value.lower().replace("mid night", "midnight").replace("gray", "grey")
    words = []
    for c in sorted(COLOURS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(c)}\b", v) and not any(c in w for w in words):
            words.append(COLOUR_ALIASES.get(c, c))
    if words:
        return " ".join(sorted(set(words)))
    return re.sub(r"\s+", " ", v.split(",")[-1]).strip()[:40]


def compare(a: dict, b: dict) -> tuple[list[str], list[str]]:
    """(agreements, conflicts) between two attribute dicts; only keys known on both sides count."""
    agree, conflict = [], []
    labels = {"ram_gb": "RAM", "storage_gb": "storage", "cpu": "processor", "gpu": "graphics", "screen_in": "screen size",
              "capacity_l": "capacity", "capacity_kg": "capacity", "capacity_ton": "capacity", "pack_count": "pack size",
              "connectivity": "connection", "refresh_hz": "refresh rate", "resolution": "resolution",
              "colour": "colour", "size": "size", "edition": "edition", "condition": "condition"}
    units = {"ram_gb": " GB", "storage_gb": " GB", "screen_in": "-inch", "capacity_l": " L", "capacity_kg": " kg",
             "refresh_hz": " Hz", "capacity_ton": " ton"}
    keys = set(a) & set(b)
    # edition / condition: present on one side only is also a difference ("Rockerz 450" vs "Rockerz 450 Pro")
    for k in ("edition", "condition"):
        if (k in a) != (k in b):
            conflict.append(f"Different {labels[k]}: {a.get(k, 'standard')} vs {b.get(k, 'standard')}")
    for k in sorted(keys):
        if k not in labels:
            continue
        va, vb = a[k], b[k]
        same = abs(float(va) - float(vb)) < 0.35 if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else str(va) == str(vb)
        u = units.get(k, "")
        if same:
            agree.append(f"Same {labels[k]} ({va}{u})")
        else:
            conflict.append(f"Different {labels[k]}: {va}{u} vs {vb}{u}")
    return agree, conflict


def variant_family(title: str) -> str:
    """Product family name without variant words (RAM/storage/colour/size), for canonical grouping."""
    t = title.lower()
    t = re.split(r"\s[|–—]\s|\s-\s|\(", t)[0]
    t = re.sub(r"\d+\s?(gb|tb)\b.*", "", t)
    for c in sorted(COLOURS, key=len, reverse=True):
        t = re.sub(rf"\b{re.escape(c)}\b", " ", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    words = [w for w in t.split() if w not in {"with", "and", "the", "for", "new", "latest", "wireless", "bluetooth"}]
    return " ".join(words[:7]) or title.lower()[:60]
