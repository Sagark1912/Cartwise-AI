"""What matters for each product category, and how CartWise measures it.

Every criterion is scored from two kinds of evidence, never invented:
  * specs   - values a store page actually stated (e.g. "RAM: 16 GB"), turned into 0..1 by simple rules
  * reviews - what buyers wrote about it (sentiment of sentences that mention it)
If neither exists, the criterion is "unknown" and the recommendation says so.
"""
import re

CATEGORY_WORDS = {
    "laptops": ["laptop", "notebook", "macbook", "chromebook", "ultrabook", "gaming laptop"],
    "phones": ["smartphone", "mobile phone", "iphone", "5g phone", "android phone", "galaxy s", "redmi note", "pixel"],
    "headphones": ["headphone", "headphones", "headset", "earbud", "earbuds", "earphone", "earphones", "tws", "neckband",
                   "airpods"],
    "monitors": ["monitor", "gaming monitor", "display monitor"],
    "keyboards": ["keyboard", "keypad"],
    "mice": ["mouse", "gaming mouse"],
    "cameras": ["camera", "dslr", "mirrorless", "camcorder", "action cam", "gopro"],
    "televisions": ["smart tv", "television", "led tv", "oled tv", "qled", "android tv", "google tv"],
    "smartwatches": ["smartwatch", "smart watch", "fitness band", "fitness tracker"],
    "tablets": ["tablet", "ipad", "galaxy tab"],
    "speakers": ["speaker", "soundbar", "home theatre", "home theater"],
    "appliances": ["refrigerator", "fridge", "washing machine", "air conditioner", "split ac", "window ac",
                   "microwave", "air fryer", "mixer grinder", "water purifier", "vacuum cleaner", "geyser",
                   "induction", "dishwasher", "air purifier", "chimney"],
}
# check longer/more specific phrases first
_CATEGORY_ORDER = ["laptops", "tablets", "televisions", "monitors", "smartwatches", "headphones", "speakers",
                   "keyboards", "mice", "cameras", "appliances", "phones"]


def detect_category(text: str) -> str:
    t = text.lower()
    for cat in _CATEGORY_ORDER:
        if any(re.search(rf"\b{re.escape(w)}\b", t) for w in CATEGORY_WORDS[cat]):
            return cat
    return "general"


# ---------------------------------------------------------------- spec helpers
def _find(specs: dict, title: str, *names: str) -> str | None:
    """First spec value whose name contains one of `names` (case-insensitive)."""
    for k, v in specs.items():
        kl = k.lower()
        if any(n in kl for n in names):
            return v["value"] if isinstance(v, dict) else str(v)
    return None


def _num(text: str | None, unit_re: str) -> float | None:
    if not text:
        return None
    m = re.search(rf"(\d+(?:\.\d+)?)\s*{unit_re}", text.lower())
    return float(m.group(1)) if m else None


def _scale(x: float, lo: float, hi: float) -> float:
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


def _all_text(specs: dict, title: str) -> str:
    return (title + " " + " ".join(f"{k} {v['value'] if isinstance(v, dict) else v}" for k, v in specs.items())).lower()


# Each rule returns (score 0..1, reason text) or None when the page gave nothing to judge.
def laptop_performance(specs, title):
    text = _all_text(specs, title)
    ram = _num(_find(specs, title, "ram", "memory") or text, r"gb\s*(?:ddr\d*\s*)?(?:ram|memory)?")
    cpu = None
    tiers = [(r"\b(i9|ryzen 9|m\d max|ultra 9)\b", 1.0), (r"\b(i7|ryzen 7|m\d pro|ultra 7)\b", 0.8),
             (r"\b(m1|m2|m3|m4)\b", 0.75), (r"\b(i5|ryzen 5|ultra 5)\b", 0.6), (r"\b(i3|ryzen 3)\b", 0.35),
             (r"\b(celeron|pentium|athlon|mediatek)\b", 0.15)]
    for pat, score in tiers:
        m = re.search(pat, text)
        if m:
            cpu = (score, m.group(1))
            break
    if cpu is None and ram is None:
        return None
    parts, scores = [], []
    if cpu:
        scores.append(cpu[0]); parts.append(f"{cpu[1].upper()} processor")
    if ram and ram <= 128:
        scores.append(_scale(ram, 4, 32)); parts.append(f"{ram:g} GB RAM")
    return sum(scores) / len(scores), "Spec: " + ", ".join(parts)


def laptop_graphics(specs, title):
    text = _all_text(specs, title)
    m = re.search(r"\b(rtx\s?\d{4}|gtx\s?\d{4}|radeon rx\s?\d{4}|arc a\d{3})\b", text)
    if m:
        name = m.group(1).upper()
        n = int(re.search(r"\d{4}", name).group(0))
        tier = (n % 100) / 100 if n >= 1000 else 0.5
        return min(1.0, 0.55 + tier), f"Spec: dedicated {name} graphics"
    if re.search(r"integrated|intel (iris|uhd)|radeon graphics|m\d\b", text):
        return 0.3, "Spec: integrated graphics only"
    return None


def battery_hours(lo, hi):
    def rule(specs, title):
        text = _find(specs, title, "battery life", "playback", "playtime", "battery backup", "battery") or title
        h = _num(text, r"(?:hours|hrs|hr|h)\b")
        if h is None or h > 400:
            return None
        return _scale(h, lo, hi), f"Spec: up to {h:g} hours battery (maker's claim)"
    return rule


def phone_battery(specs, title):
    text = _find(specs, title, "battery") or title
    mah = _num(text, r"mah")
    if mah is None:
        return None
    return _scale(mah, 3000, 6000), f"Spec: {mah:g} mAh battery"


def weight_portability(light, heavy, unit="kg"):
    def rule(specs, title):
        text = _find(specs, title, "weight")
        if not text:
            return None
        kg = _num(text, r"kg")
        if kg is None:
            g = _num(text, r"g\b|grams")
            kg = g / 1000 if g else None
        if kg is None:
            return None
        return 1 - _scale(kg, light, heavy), f"Spec: weighs {kg:g} kg"
    return rule


def display_quality(specs, title):
    text = _all_text(specs, title)
    s, parts = [], []
    hz = _num(text, r"hz")
    if hz and 30 <= hz <= 500:
        s.append(_scale(hz, 60, 165)); parts.append(f"{hz:g} Hz")
    if re.search(r"\b(oled|amoled|mini-?led)\b", text):
        s.append(1.0); parts.append("OLED/AMOLED panel")
    elif re.search(r"\bips\b", text):
        s.append(0.7); parts.append("IPS panel")
    elif re.search(r"\b(tn|va)\s+panel", text):
        s.append(0.4); parts.append("TN/VA panel")
    res = re.search(r"\b(4k|uhd|2160p|qhd|1440p|2k|full hd|fhd|1080p|hd ready|720p)\b", text)
    if res:
        r = res.group(1)
        s.append({"4k": 1, "uhd": 1, "2160p": 1, "qhd": .8, "1440p": .8, "2k": .8}.get(r, .55 if r in ("full hd", "fhd", "1080p") else .25))
        parts.append(r.upper())
    if not s:
        return None
    return sum(s) / len(s), "Spec: " + ", ".join(parts)


def storage(specs, title):
    text = _find(specs, title, "ssd", "storage", "rom", "internal memory", "hard disk") or ""
    tb = _num(text, r"tb")
    gb = tb * 1024 if tb else _num(text, r"gb")
    if gb is None:
        return None
    return _scale(gb, 64, 1024), f"Spec: {gb:g} GB storage"


def phone_camera(specs, title):
    text = _find(specs, title, "rear camera", "primary camera", "camera") or title
    mp = _num(text, r"mp")
    if mp is None:
        return None
    return _scale(mp, 12, 108), f"Spec: {mp:g} MP main camera (megapixels alone don't decide photo quality)"


def phone_performance(specs, title):
    text = _all_text(specs, title)
    tiers = [(r"snapdragon 8|dimensity 9\d{3}|a1[7-9] (pro|bionic)|tensor g\d|apple a1[6-9]", 0.95),
             (r"snapdragon 7|dimensity [78]\d{3}|exynos 1[34]\d{2}", 0.7),
             (r"snapdragon 6|dimensity [6]\d{3}|helio g9\d", 0.5),
             (r"snapdragon 4|helio|unisoc|dimensity [5]\d{3}", 0.3)]
    for pat, score in tiers:
        m = re.search(pat, text)
        if m:
            return score, f"Spec: {m.group(0).title()} chip"
    ram = _num(_find(specs, title, "ram") or "", r"gb")
    if ram:
        return _scale(ram, 4, 12), f"Spec: {ram:g} GB RAM"
    return None


def has_feature(words, yes_text, no_score=0.2):
    def rule(specs, title):
        text = _all_text(specs, title)
        if re.search(words, text):
            return 1.0, f"Spec: {yes_text}"
        if specs:  # specs were listed and the feature isn't among them
            return no_score, f"Specs don't mention {yes_text.lower()}"
        return None
    return rule


def wireless(specs, title):
    text = _all_text(specs, title)
    if re.search(r"\b(wireless|bluetooth|tws|true wireless)\b", text):
        return 1.0, "Spec: wireless (Bluetooth)"
    if re.search(r"\bwired\b|3\.5\s*mm|usb-c wired", text):
        return 0.0, "Spec: wired"
    return None


def energy_rating(specs, title):
    text = _all_text(specs, title)
    star = _num(text, r"star")
    if star is None or star > 5:
        return None
    return _scale(star, 1, 5), f"Spec: {star:g}-star energy rating"


def screen_size(lo, hi):
    def rule(specs, title):
        text = _find(specs, title, "screen size", "display size", "size") or title
        inch = _num(text, r"(?:inch|inches|\"|”|in\b)")
        if inch is None:
            cm = _num(text, r"cm")
            inch = cm / 2.54 if cm else None
        if inch is None or inch > 120:
            return None
        return _scale(inch, lo, hi), f"Spec: {inch:.0f}-inch screen"
    return rule


def mech_switch(specs, title):
    text = _all_text(specs, title)
    if re.search(r"mechanical|hot-?swap|(red|blue|brown) switch", text):
        return 1.0, "Spec: mechanical switches"
    if re.search(r"membrane|scissor|chiclet", text):
        return 0.35, "Spec: membrane/scissor keys"
    return None


def camera_video(specs, title):
    text = _all_text(specs, title)
    if re.search(r"\b(8k|6k)\b", text):
        return 1.0, "Spec: 6K/8K video"
    if re.search(r"\b4k\b", text):
        return 0.8, "Spec: 4K video"
    if re.search(r"1080p|full hd", text):
        return 0.4, "Spec: Full HD video"
    return None


def camera_sensor(specs, title):
    text = _all_text(specs, title)
    if re.search(r"full[- ]frame", text):
        return 1.0, "Spec: full-frame sensor"
    if re.search(r"aps-?c", text):
        return 0.75, "Spec: APS-C sensor"
    if re.search(r"micro four thirds|1-inch|1 inch sensor", text):
        return 0.55, "Spec: smaller (MFT/1-inch) sensor"
    mp = _num(text, r"mp")
    if mp:
        return _scale(mp, 12, 45), f"Spec: {mp:g} MP"
    return None


# ---------------------------------------------------------------- criteria per category
def C(key, label, words, spec=None):
    return {"key": key, "label": label, "words": words, "spec": spec}


GENERAL = [
    C("quality", "overall quality", ["quality", "excellent", "good product", "works well", "performance"]),
    C("durability", "durability", ["durable", "broke", "broken", "stopped working", "defect", "defective", "lasted", "months"]),
    C("value", "value for money", ["price", "value", "worth", "money", "expensive", "cheap"]),
    C("ease", "ease of use", ["easy", "setup", "install", "use", "confusing", "manual"]),
]

CRITERIA = {
    "laptops": [
        C("performance", "processing performance", ["fast", "slow", "lag", "performance", "processor", "multitask", "speed"], laptop_performance),
        C("graphics", "graphics / GPU", ["gaming", "gpu", "graphics", "render", "fps", "editing"], laptop_graphics),
        C("battery", "battery life", ["battery", "charge", "backup", "hours"], battery_hours(4, 14)),
        C("portability", "portability", ["light", "heavy", "weight", "carry", "portable", "bulky"], weight_portability(1.0, 2.6)),
        C("display", "display quality", ["display", "screen", "brightness", "colour", "color"], display_quality),
        C("cooling", "thermals / cooling", ["heat", "hot", "heating", "fan", "noise", "thermal", "cool"]),
        C("build", "build quality", ["build", "hinge", "keyboard", "sturdy", "plastic", "flex", "durable"]),
        C("storage", "storage", ["storage", "ssd", "space"], storage),
    ],
    "phones": [
        C("camera", "camera", ["camera", "photo", "photos", "picture", "video", "selfie", "night"], phone_camera),
        C("battery", "battery life", ["battery", "charge", "backup", "drain", "screen on time"], phone_battery),
        C("performance", "performance / gaming", ["fast", "smooth", "lag", "gaming", "game", "bgmi", "performance", "heats"], phone_performance),
        C("display", "display", ["display", "screen", "brightness", "amoled", "refresh"], display_quality),
        C("charging", "charging speed", ["charging", "charger", "fast charge", "charges"], has_feature(r"\b\d{2,3}\s*w\b|fast charging|turbo", "fast charging", 0.4)),
        C("software", "software & updates", ["software", "update", "updates", "bloatware", "ads", "ui", "bugs"]),
        C("build", "build quality", ["build", "glass", "plastic", "premium", "durable", "scratch"]),
        C("storage", "storage", ["storage", "space", "memory"], storage),
    ],
    "headphones": [
        C("sound", "sound quality", ["sound", "audio", "bass", "treble", "vocals", "soundstage", "music", "clarity"]),
        C("anc", "noise cancellation", ["noise cancellation", "anc", "noise", "isolation", "cancel"], has_feature(r"\banc\b|active noise|noise cancell", "active noise cancellation")),
        C("battery", "battery life", ["battery", "charge", "charging", "hours", "backup"], battery_hours(10, 60)),
        C("mic", "microphone / call quality", ["mic", "call", "calls", "microphone", "hear me", "echo", "meeting"], has_feature(r"\benc\b|\bmic\b|microphone", "a microphone", 0.1)),
        C("comfort", "comfort", ["comfortable", "comfort", "cushion", "light", "heavy", "pain", "hurts", "fit", "ear"]),
        C("latency", "low latency (gaming)", ["latency", "lag", "delay", "gaming", "sync"], has_feature(r"low latency|gaming mode|beast mode|\b\d{2}\s*ms\b", "a low-latency mode", 0.3)),
        C("wireless", "wireless", ["wireless", "bluetooth", "connection", "pairing", "disconnect"], wireless),
        C("workout", "fit for workouts (secure, sweat-proof)", ["gym", "workout", "workouts", "running", "run", "runs", "sweat", "sweatproof", "falls out", "secure", "fit"],
          has_feature(r"\bipx\d|\bip\d\d|sweat|water[- ]resist", "IPX sweat/water resistance", 0.3)),
        C("durability", "durability", ["build", "durable", "broke", "broken", "quality", "stopped working", "dropped", "plasticky"]),
    ],
    "monitors": [
        C("sharpness", "resolution & sharpness", ["sharp", "resolution", "crisp", "text", "4k", "pixel"], display_quality),
        C("smoothness", "refresh rate / motion", ["refresh", "smooth", "hz", "gaming", "ghosting", "response"],
          lambda s, t: (lambda hz: None if hz is None else (_scale(hz, 60, 240), f"Spec: {hz:g} Hz"))(_num(_all_text(s, t), r"hz"))),
        C("color", "colour accuracy", ["colour", "color", "srgb", "accurate", "editing", "hdr"], has_feature(r"srgb|dci-?p3|adobe rgb|hdr|ips|oled", "wide-colour / IPS / HDR panel", 0.3)),
        C("size", "screen size", ["size", "big", "small", "large"], screen_size(21, 34)),
        C("ports", "connectivity", ["hdmi", "displayport", "usb-c", "port", "ports"], has_feature(r"usb-?c|displayport|thunderbolt", "USB-C / DisplayPort", 0.4)),
        C("build", "stand & build", ["stand", "build", "wobble", "adjust", "height", "dead pixel", "backlight bleed"]),
    ],
    "keyboards": [
        C("typing", "typing feel", ["typing", "keys", "feel", "tactile", "switch", "clicky"], mech_switch),
        C("wireless", "wireless", ["wireless", "bluetooth", "dongle", "connection"], wireless),
        C("noise", "quietness", ["loud", "quiet", "noise", "noisy", "silent"]),
        C("build", "build quality", ["build", "durable", "sturdy", "flex", "keycaps", "plastic"]),
        C("battery", "battery life", ["battery", "charge"], battery_hours(20, 300)),
    ],
    "mice": [
        C("precision", "precision / sensor", ["sensor", "dpi", "precise", "tracking", "accurate"], lambda s, t: (lambda d: None if d is None else (_scale(d, 1000, 26000), f"Spec: {d:g} DPI"))(_num(_all_text(s, t), r"dpi"))),
        C("comfort", "comfort / grip", ["comfortable", "grip", "ergonomic", "hand", "fits"]),
        C("wireless", "wireless", ["wireless", "bluetooth", "dongle", "lag"], wireless),
        C("build", "build quality", ["build", "click", "double click", "scroll", "durable", "broke"]),
    ],
    "cameras": [
        C("image", "image quality", ["image", "photo", "photos", "sharp", "low light", "colours", "colors", "noise"], camera_sensor),
        C("video", "video", ["video", "4k", "vlog", "stabilization", "stabilisation", "recording"], camera_video),
        C("autofocus", "autofocus", ["autofocus", "focus", "tracking", "eye af"]),
        C("battery", "battery life", ["battery", "shots", "charge"]),
        C("ease", "ease of use", ["easy", "menu", "beginner", "controls", "app"]),
        C("portability", "size & weight", ["light", "heavy", "compact", "carry", "weight"], weight_portability(0.3, 1.2)),
    ],
    "televisions": [
        C("picture", "picture quality", ["picture", "colours", "colors", "contrast", "brightness", "black", "hdr"], display_quality),
        C("size", "screen size", ["size", "big", "room"], screen_size(32, 75)),
        C("smart", "smart features & apps", ["apps", "netflix", "smart", "remote", "slow", "os", "android", "google tv", "lag"]),
        C("sound", "built-in sound", ["sound", "audio", "speaker", "loud", "dialogue"], lambda s, t: (lambda w: None if w is None else (_scale(w, 10, 60), f"Spec: {w:g} W speakers"))(_num(_find(s, t, "sound output", "speaker", "audio output") or "", r"w\b|watt"))),
        C("gaming", "gaming (high refresh)", ["gaming", "ps5", "xbox", "120hz", "latency"], has_feature(r"120\s*hz|144\s*hz|allm|vrr|hdmi 2\.1", "120 Hz / HDMI 2.1 gaming features", 0.3)),
        C("service", "installation & service", ["installation", "service", "technician", "support", "warranty"]),
    ],
    "smartwatches": [
        C("battery", "battery life", ["battery", "charge", "days"], battery_hours(24, 336)),
        C("health", "health & fitness tracking", ["heart rate", "spo2", "steps", "sleep", "accurate", "tracking", "gps"]),
        C("display", "display", ["display", "screen", "brightness", "amoled", "sunlight"], display_quality),
        C("calls", "calling & notifications", ["call", "calling", "notifications", "bluetooth calling"], has_feature(r"bluetooth calling|calling", "Bluetooth calling", 0.3)),
        C("build", "build & strap", ["strap", "build", "scratch", "durable", "water"]),
    ],
    "tablets": [
        C("display", "display", ["display", "screen", "brightness"], display_quality),
        C("performance", "performance", ["fast", "slow", "lag", "gaming", "smooth", "performance"], phone_performance),
        C("battery", "battery life", ["battery", "charge", "hours"], phone_battery),
        C("pen", "stylus / note-taking", ["pen", "stylus", "notes", "drawing", "pencil"], has_feature(r"stylus|pen|pencil", "stylus support", 0.3)),
        C("storage", "storage", ["storage", "space"], storage),
    ],
    "speakers": [
        C("sound", "sound quality", ["sound", "bass", "clarity", "audio", "music", "vocals"]),
        C("loudness", "loudness", ["loud", "volume", "room", "party"], lambda s, t: (lambda w: None if w is None else (_scale(w, 5, 200), f"Spec: {w:g} W output"))(_num(_find(s, t, "output", "power", "watt") or t, r"w\b|watt"))),
        C("battery", "battery life", ["battery", "hours", "charge"], battery_hours(5, 24)),
        C("connectivity", "connectivity", ["bluetooth", "hdmi", "arc", "optical", "pairing", "connection"]),
        C("durability", "durability", ["durable", "water", "broke", "build"]),
    ],
    "appliances": [
        C("efficiency", "energy efficiency", ["electricity", "power", "energy", "bill", "consumption", "star"], energy_rating),
        C("performance", "performance", ["cooling", "cleaning", "wash", "works", "performance", "effective", "fast", "powerful"]),
        C("noise", "noise level", ["noise", "noisy", "quiet", "silent", "loud", "vibration"]),
        C("durability", "reliability & durability", ["stopped working", "broke", "defect", "durable", "months", "years", "rust"]),
        C("service", "installation & service", ["installation", "service", "technician", "support", "warranty", "demo"]),
        C("capacity", "capacity / size", ["capacity", "size", "litre", "liter", "kg", "family", "space"]),
    ],
}


def criteria_for(category: str) -> list[dict]:
    return CRITERIA.get(category, GENERAL)


def criteria_labels(category: str) -> dict[str, str]:
    return {c["key"]: c["label"] for c in criteria_for(category)}


def spec_scores(category: str, specs: dict, title: str) -> dict[str, tuple[float, str]]:
    out = {}
    for c in criteria_for(category):
        if c["spec"]:
            try:
                r = c["spec"](specs or {}, title or "")
            except (ValueError, ZeroDivisionError, AttributeError):
                r = None
            if r is not None:
                out[c["key"]] = (round(r[0], 3), r[1])
    return out
