"""Hard rules enforced in code. LLM output never reaches the sandbox without passing here."""
import re

TR_CHARS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
TR_WORDS = {"ve", "bir", "bu", "ne", "mi", "mı", "için", "evet", "hayır", "teşekkürler", "merhaba",
            "nasıl", "fiyat", "bilet", "var", "yok", "ben", "siz", "lütfen", "tamam", "ama", "çok"}
EN_WORDS = {"the", "is", "and", "you", "i", "what", "how", "price", "ticket", "can", "would", "do",
            "does", "thanks", "thank", "please", "yes", "my", "is", "it", "for", "with", "about", "event"}

OPT_OUT = [r"ileti[şs]ime ge[çc]mey", r"hi[çc]bir kanaldan", r"benimle ileti[şs]im", r"beni aramay", r"yazmay[ıi]n", r"aramay[ıi]n", r"rahats[ıi]z etmey", r"ileti[şs]im istem", r"listeden", r"mesaj atmay",
           r"\bunsubscribe\b", r"\bstop\b", r"do ?n[o']?t (contact|call|message|text|email|write)",
           r"no more (messages|calls|emails)", r"remove me", r"stop (contacting|messaging|calling)", r"don'?t (contact|reach) me", r"bir daha (aramay|yazmay)"]
NOT_INTERESTED = [r"ilgilenmiyorum", r"istemiyorum", r"almayaca", r"not interested", r"no thanks", r"pass on"]

# claims the agent must never make
BANNED = [
    (r"kesinlikle görüş|kesin (bir )?görüşme sağla|we (will|can) (get|secure) you (a )?meeting", "guarantee"),
    (r"(uçuş|uçak|otel|konaklama|vize)[^.]{0,30}(dahil|bizden|karşılan)(?![^.]{0,15}değil)", "travel_included"),
    (r"(flight|hotel|accommodation|visa)s?[^.]{0,30}(included|covered|provided)(?<!not included)", "travel_included"),
    (r"yatırım (alacaksınız|garanti)|you will (get|raise) (funding|investment)", "roi"),
]
PRICE_RE = re.compile(r"(?:\$|USD\s*)(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*(?:USD|\$|dolar|dollars?)", re.I)


def detect_lang(text):
    t = text.lower()
    words = set(re.findall(r"[a-zçğıöşü']+", t))
    tr = bool(TR_CHARS.search(text)) or len(words & TR_WORDS) >= 2
    en = len(words & EN_WORDS) >= 3
    return "mixed" if tr and en else ("en" if en else "tr")


def matches(text, patterns):
    return any(re.search(p, text, re.I) for p in patterns)


YES = [r"\bevet\b", r"onayl[ıi]yorum", r"almak istiyorum", r"devam edelim", r"\byes\b", r"go ahead", r"i approve",
       r"please (proceed|book)", r"let'?s do it"]


def is_yes(text):
    return matches(text, YES) and not matches(text, NOT_INTERESTED)


def is_opt_out(text):
    return matches(text, OPT_OUT)


def is_not_interested(text):
    return matches(text, NOT_INTERESTED)


def opted_out_channels(text):
    """Which channels a customer revoked in this text ('all' if unspecific)."""
    t = text.lower()
    ch = set()
    if "whatsapp" in t:
        ch.add("whatsapp")
    if re.search(r"e-?posta|e-?mail|mail", t):
        ch.add("email")
    if re.search(r"aramay|telefon|call", t):
        ch.add("voice")
    return ch or {"voice", "whatsapp", "email"}


NEG = re.compile(r"\b(not|never|no|cannot|can't|isn't|aren't|won't)\b|değil|edilmez|verilmez|yok|olmadığ|sunmuyoruz", re.I)


def unnegated_guarantee(text):
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if re.search(r"garanti|guarantee", sent, re.I) and not NEG.search(sent):
            return True
    return False


def review(text, allowed_prices):
    """Compliance reviewer (deterministic). Returns list of violations; empty = OK."""
    problems = ["guarantee"] if unnegated_guarantee(text) else []
    for pat, name in BANNED:
        if re.search(pat, text, re.I):
            problems.append(name)
    allowed = {round(float(p), 2) for p in allowed_prices}
    for a, b in PRICE_RE.findall(text):
        val = round(float((a or b).replace(",", ".")), 2)
        if val not in allowed:
            problems.append(f"unverified_price:{val}")
    return problems


def can_contact(perms, channel, suppressed):
    if not perms or perms.get("opted_out_all"):
        return False
    if channel in suppressed:
        return False
    return bool(perms.get(channel))
