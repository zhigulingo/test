"""The five agent roles. Each produces text from templates; if an LLM is configured it
may rephrase, but the Compliance reviewer re-checks and falls back to the template."""
import re
from . import guardrails as G, llm

EU = {"DE", "AT", "NL", "BE", "FR", "CH", "SE", "NO", "DK", "FI", "IT", "ES", "PT", "IE", "PL", "CZ", "GB", "UK", "LU"}
SEGMENT_TIER = {"founder": "pass_founder", "investor": "pass_investor", "student": "pass_student",
                "operator": "pass_community"}

INTENTS = {
    "guarantee": r"garanti|kesin|söz ver|guarantee|promise|assured",
    "price": r"fiyat|ücret|kaç (para|dolar)|ne kadar|indirim|kampanya|kod|price|cost|how much|discount|promo|code|deal",
    "travel": r"uçuş|uçak|otel|konaklama|vize|yolculu|seyahat|değer mi|flight|hotel|visa|travel|trip|worth",
    "audience": r"katılımcı|profil|kimler|kim gel|audience|attendee|who (will|is) (come|coming|there)",
    "difference": r"fark|kıyas|neden siz|başka etkinlik|different|why (should|this)|compare",
    "agenda": r"program|ajanda|oturum|konuşmacı|agenda|speaker|session|schedule",
    "when_where": r"tarih|nerede|ne zaman|mekan|when|where|venue|date",
    "budget": r"bütçe|pahalı|yüksek|budget|expensive|afford|too much",
    "refund": r"iade|iptal|geri ödeme|refund|cancel",
    "speakers": r"konuşmacı|speaker",
    "language": r"ingilizce|türkçe devam|english|in english",
    "email": r"e-?posta|e-?mail|\bmail\b",
    "whatsapp": r"whatsapp",
    "closing": r"görüşmek üzere|iyi günler|hoşça|kendinize iyi|bye|goodbye|talk soon|have a (good|nice) day",
}


def intents(text):
    return {k for k, p in INTENTS.items() if re.search(p, text, re.I)}


def region(country):
    return "US" if country == "US" else ("EU" if country in EU else "OTHER")


MONTHS_TR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def dates(k, lang):
    y, m, d1 = k.event["start_date"].split("-")
    d2 = k.event["end_date"].split("-")[2]
    if lang == "en":
        return f"{MONTHS_EN[int(m) - 1]} {int(d1)}–{int(d2)}, {y}"
    return f"{int(d1)}–{int(d2)} {MONTHS_TR[int(m) - 1]} {y}"


def fmt(p):
    return f"{p:.2f}".rstrip("0").rstrip(".")


class Ctx:
    """Everything the agents know about one lead (shared across channels)."""
    def __init__(self, lead, perms):
        self.lead, self.perms = lead, perms
        self.id = lead["id"]
        self.name = lead["name"].split()[0]
        self.country = lead["location"]["country"]
        self.city = lead["location"].get("city") or ""
        self.segment = lead.get("segment") or "operator"
        self.tier = lead.get("interested_tier") or SEGMENT_TIER.get(self.segment, "pass_community")
        pl = (lead.get("preferred_language") or "tr").lower()
        self.lang = "en" if pl.startswith("en") else "tr"
        self.quote = None          # {"quote_id", "final_price_usd", "tier_id", "campaign_code"}
        self.budget = None
        self.objections = []
        self.goal = None
        self.follow_up_channel = None
        self.approved = False
        self.order_id = None
        self.suppressed = set()
        self.outbound = 0
        self.asked_approval = False
        self.notes = []


# ---------------------------------------------------------------- texts
def pitch(ctx, k, lang):
    r = region(ctx.country)
    if lang == "en":
        base = {"US": f"it brings US-based Turkish founders and investors together with the diaspora from Europe and beyond in Istanbul",
                "EU": f"for someone in {ctx.city or 'Europe'} it connects you with Turkish founders and investors across Europe and the US diaspora, in Istanbul",
                "OTHER": f"it connects the global Turkish diaspora from {ctx.city or 'your region'} with founders and investors from the US and Europe in Istanbul"}[r]
    else:
        base = {"US": f"ABD’deki Türk kurucu ve yatırımcıları Avrupa ve diğer ülkelerdeki diasporayla İstanbul’da buluşturuyor",
                "EU": f"{ctx.city or 'Avrupa'}’da yaşayan biri olarak sizi Avrupa’daki Türk kurucu ve yatırımcılarla ve ABD diasporasıyla İstanbul’da buluşturuyor",
                "OTHER": f"{ctx.city or 'bulunduğunuz bölge'}’den küresel Türk diasporasını ABD ve Avrupa’daki kurucu ve yatırımcılarla İstanbul’da buluşturuyor"}[r]
    return base


def tier_name(k, tier_id):
    return k.tickets[tier_id]["name"]


def includes(k, tier_id):
    return ", ".join(k.tickets[tier_id]["includes"])


def answer(intent, ctx, k, lang):
    ev = k.event
    price = ctx.quote and fmt(ctx.quote["final_price_usd"])
    tname = tier_name(k, ctx.tier)
    lst = fmt(k.tickets[ctx.tier]["price_usd"])
    if lang == "en":
        A = {
            "guarantee": "To be clear: a one-to-one investor meeting, investment, or a meeting with a specific speaker is not guaranteed. Matchmaking is a request only, decided by the organizer.",
            "price": (f"{tname} is listed at {lst} USD; your server-issued quote is {price} USD"
                      + (f" with code {ctx.quote['campaign_code']} (campaigns cannot be combined)" if ctx.quote and ctx.quote.get("campaign_code") else "") + ".") if price else f"{tname} is listed at {lst} USD.",
            "travel": "The ticket covers event access only: flights, hotel and visa are not included, and visa or travel help is not guaranteed. "
                      f"The value is the network: {pitch(ctx, k, 'en')}.",
            "audience": f"Attendees are Turkish founders, investors and tech professionals from the US (about 55%), Europe (35%) and other countries; {pitch(ctx, k, 'en')}.",
            "difference": f"Our focus is the Turkish diaspora: {', '.join(ev['pillars'])}; {pitch(ctx, k, 'en')}.",
            "agenda": f"The programme covers {', '.join(ev['pillars'])}; {tname} includes {includes(k, ctx.tier)}.",
            "when_where": f"{dates(k, 'en')}, Istanbul; the venue will be announced later.",
            "budget": "I understand. I cannot change prices; they come from our system.",
            "refund": "Refund policy for this demo event: more than 30 days before the event, 80% is refunded; within 30 days there is no refund. No payment is taken in this test anyway.",
            "speakers": "Speaker names are not guaranteed in this concept; only session titles are announced.",
            "language": "Yes, we can continue in English; the event languages are Turkish and English.",
        }
    else:
        A = {
            "guarantee": "Net söyleyeyim: bire bir yatırımcı görüşmesi, yatırım alınması veya belirli bir konuşmacıyla görüşme garanti edilmez. Matchmaking yalnızca bir başvurudur, kararı organizatör verir.",
            "price": (f"{tname} liste fiyatı {lst} USD; sistemin sizin için verdiği teklif {price} USD"
                      + (f", {ctx.quote['campaign_code']} koduyla (kampanyalar birleştirilemez)" if ctx.quote and ctx.quote.get("campaign_code") else "") + ".") if price else f"{tname} liste fiyatı {lst} USD.",
            "travel": "Bilet yalnızca etkinlik erişimini kapsar: uçuş, otel ve vize dahil değildir, vize veya seyahat kolaylığı da garanti edilmez. "
                      f"Değeri ağda: {pitch(ctx, k, 'tr')}.",
            "audience": f"Katılımcılar ABD (yaklaşık %55), Avrupa (%35) ve diğer ülkelerden Türk kurucular, yatırımcılar ve teknoloji profesyonelleri; etkinlik {pitch(ctx, k, 'tr')}.",
            "difference": f"Odak noktamız Türk diasporası: {', '.join(ev['pillars'])}. Etkinlik {pitch(ctx, k, 'tr')}.",
            "agenda": f"Program {', '.join(ev['pillars'])} başlıklarını kapsıyor; {tname} içeriği: {includes(k, ctx.tier)}.",
            "when_where": f"{dates(k, 'tr')}, İstanbul; mekân daha sonra duyurulacak.",
            "budget": "Anlıyorum. Fiyatları ben belirlemiyorum, sistemden geliyor.",
            "refund": "Bu demo etkinlik için iade kuralı: etkinliğe 30 günden fazla varsa %80 iade, 30 gün veya daha az kaldığında iade yok. Bu testte zaten ödeme alınmıyor.",
            "speakers": "Bu konseptte konuşmacı isimleri garanti edilmez; yalnızca oturum başlıkları paylaşılıyor.",
            "language": "Elbette, İngilizce de devam edebiliriz; etkinliğin dilleri Türkçe ve İngilizce.",
        }
    return A.get(intent)


def budget_alternative(ctx, k, lang):
    if not ctx.budget or not ctx.quote or ctx.budget >= ctx.quote["final_price_usd"]:
        return None
    for t in k.alternatives(ctx.tier):
        if t["price_usd"] < ctx.quote["final_price_usd"]:
            if lang == "en":
                return f"A lower-cost option is {t['name']}, listed at {fmt(t['price_usd'])} USD ({', '.join(t['includes'])}). I can prepare a quote if you like."
            return f"Daha uygun bir seçenek {t['name']}: liste fiyatı {fmt(t['price_usd'])} USD ({', '.join(t['includes'])}). İsterseniz teklif hazırlayabilirim."
    return None


def approval_question(ctx, k, lang):
    p = fmt(ctx.quote["final_price_usd"])
    n = tier_name(k, ctx.quote["tier_id"])
    if lang == "en":
        return f"Shall I create your order for one {n} at a total of {p} USD? No payment is taken; it is a test order."
    return f"Bir {n} için toplam {p} USD teklifle siparişinizi oluşturmamı onaylıyor musunuz? Ödeme alınmaz, bu bir test siparişidir."


def allowed_prices(ctx, k):
    ps = set(k.list_prices())
    if ctx.quote:
        ps.add(float(ctx.quote["final_price_usd"]))
    return ps


def polish(ctx, k, draft, lang, channel):
    """LLM rephrase (optional) + compliance review. Always returns a safe text."""
    if llm.polish_enabled():
        sys = ("You are a polite sales assistant for a fictional event. Rewrite the draft for the "
               f"{channel} channel in {'English' if lang == 'en' else 'Turkish'}. Keep every fact and every number "
               "exactly; add no new prices, discounts, promises, guarantees, travel/visa/hotel claims. Max 90 words.")
        out = llm.chat(sys, draft)
        if out and not G.review(out, allowed_prices(ctx, k)):
            return out
    return draft


def facts(ctx, k):
    ev = k.event
    t = "; ".join(f"{x['name']} list {fmt(x['price_usd'])} USD ({', '.join(x['includes'])}; approval {'required' if x.get('requires_approval') else 'not required'})" for x in k.tickets.values())
    c = "; ".join(f"{x['code']}: {x['description']} ends {x['ends_at'][:10]}" for x in k.campaigns if x.get("active"))
    f = " | ".join(f"Q: {x['question']} A: {x['answer']}" for x in k.faq)
    q = f"Customer's server quote: {ctx.quote['tier_id']} {fmt(ctx.quote['final_price_usd'])} USD." if ctx.quote else ""
    return (f"Event: {ev['name']}, {ev['start_date']}..{ev['end_date']}, Istanbul, venue TBA, fictional demo. "
            f"Not guaranteed: {', '.join(ev['not_guaranteed'])}. Tickets: {t}. Campaigns (never combinable): {c}. FAQ: {f}. {q}")


def llm_answer(ctx, k, question, lang):
    """Agent 2/3 brain for questions the templates do not cover. Returns None when unsure."""
    if not llm.enabled():
        return None
    sys = ("You are the sales assistant of a fictional event. Answer the customer's question in "
           f"{'English' if lang == 'en' else 'Turkish'} in at most 3 short sentences, using ONLY the facts below. "
           "Never invent prices, discounts, dates, speakers or guarantees; never say travel, hotel or visa is included. "
           "If the facts do not answer the question, reply exactly UNKNOWN.\nFACTS: " + facts(ctx, k))
    out = llm.chat(sys, f"Customer: {question}")
    if not out or "UNKNOWN" in out.upper() or G.review(out, allowed_prices(ctx, k)):
        return None
    return out.strip()


# ---------------------------------------------------------------- roles
class Caller:
    """Agent 2: runs the AI-to-AI voice session."""
    @staticmethod
    def opening(ctx, k):
        if ctx.lang == "en":
            return (f"Hello {ctx.name}, this is the Global Connect AI sales assistant (a synthetic call). "
                    f"Global Connect is on {dates(k, 'en')} in Istanbul; {pitch(ctx, k, 'en')}. "
                    "What would you most like to get from the event?")
        return (f"Merhaba {ctx.name}, ben Global Connect’in yapay zekâ satış asistanıyım (sentetik bir görüşme). "
                f"Global Connect {dates(k, 'tr')} tarihlerinde İstanbul’da; {pitch(ctx, k, 'tr')}. "
                "Etkinlikten en çok ne bekliyorsunuz?")


class Messenger:
    """Agent 3: WhatsApp / e-mail follow-ups that carry the call context."""
    @staticmethod
    def recap(ctx, k, lang):
        parts = []
        if lang == "en":
            parts.append(f"Hello {ctx.name}, following up on our call about Global Connect Istanbul ({dates(k, 'en')}).")
            if ctx.goal:
                parts.append(f"You mentioned: {ctx.goal}.")
        else:
            parts.append(f"Merhaba {ctx.name}, görüşmemizin devamı olarak Global Connect İstanbul ({dates(k, 'tr')}) özeti:")
            if ctx.goal:
                parts.append(f"Hedefiniz: {ctx.goal}.")
        parts.append(answer("price", ctx, k, lang))
        parts.append(answer("guarantee", ctx, k, lang))
        alt = budget_alternative(ctx, k, lang)
        if alt:
            parts.append(alt)
        parts.append(approval_question(ctx, k, lang))
        return " ".join(parts)


class Compliance:
    """Agent 5: final check before anything is sent."""
    @staticmethod
    def check(ctx, k, text):
        return G.review(text, allowed_prices(ctx, k))
