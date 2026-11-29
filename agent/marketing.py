"""Marketing engine: consent-based trigger campaigns inside the sandbox channels.

    python3 -m agent.marketing            # send campaigns, then handle replies/approvals
    python3 -m agent.marketing --dry-run  # only print who would get what

Campaigns (one touch per lead per campaign, idempotent, compliance-checked):
  budget_fit     price objection  -> quote for a cheaper tier that fits the stated budget
  early_bird     open quote with a campaign code -> reminder of the code's end date
  segment_value  proposal without reply -> value message tailored to segment and market
  post_purchase  booked customers -> agenda + matchmaking explained as request-only
Opt-outs, not_interested and missing consent are always skipped.
"""
import argparse, json, os, re, time
from collections import Counter

from . import sbx, roles as R, guardrails as G
from .main import Agent, key, log

LOG = os.path.join(os.path.dirname(__file__), "marketing_log.json")
SEG_VALUE = {
    "investor": ("Investor Lounge ve Investor Roundtables’ta ABD ve Avrupa’dan Türk kurucularla tanışabilirsiniz; matchmaking yalnızca başvurudur.",
                 "In the Investor Lounge and Roundtables you can meet Turkish founders from the US and Europe; matchmaking is request-only."),
    "founder": ("Startup Showcase ve Founder Sessions’da diaspora yatırımcı ve kurucu ağına girişiminizi anlatabilirsiniz; yatırımcı görüşmesi garanti değildir.",
                "Startup Showcase and Founder Sessions let you present to the diaspora founder and investor network; investor meetings are not guaranteed."),
    "student": ("Builder Sessions ve Community Networking ile kurucularla doğrudan tanışabilirsiniz; Student Pass öğrenci doğrulaması gerektirir.",
                "Builder Sessions and Community Networking connect you directly with founders; Student Pass needs student verification."),
    "operator": ("Main Stage ve Community Networking ile ABD, Avrupa ve diğer ülkelerden Türk teknoloji profesyonelleriyle tanışabilirsiniz.",
                 "Main Stage and Community Networking connect you with Turkish tech professionals from the US, Europe and beyond."),
}


def load_log():
    try:
        return json.load(open(LOG))
    except Exception:
        return {"sent": []}


def lead_signals(lead_id):
    """Budget / objections / last inbound text from the unified timeline."""
    tl = sbx.ok("GET", f"/leads/{lead_id}/timeline?limit=100&order=asc")["data"]
    budget, objections, last_in = None, set(), ""
    for it in tl:
        d = it["data"]
        if it["kind"] == "call":
            p = (d.get("summary") or {}).get("extracted_prefs") or {}
            budget = p.get("budget_usd") or budget
            objections |= set(p.get("objections") or [])
        elif it["kind"] == "message" and d.get("direction") == "inbound":
            last_in = d.get("text", "")
            m = re.search(r"b[üu]t[çc]e[^\d$]{0,25}\$?\s?(\d{2,5})|budget[^\d$]{0,25}\$?\s?(\d{2,5})", last_in, re.I)
            if m:
                budget = float(m.group(1) or m.group(2))
                objections.add("budget")
    return budget, objections, last_in


def plan(agent):
    st = sbx.ok("GET", f"/runs/{agent.run_id}/state")
    quotes = {}
    for q in R_items(st["quotes"]):
        quotes.setdefault(q["lead_id"], []).append(q)
    booked = {o["lead_id"] for o in R_items(st["orders"]) if o["state"] in ("confirmed_mock", "pending_approval")}
    done = {(x["lead_id"], x["campaign"]) for x in load_log()["sent"]}
    out = []
    for l in st["leads"]:
        lid, p, stage = l["lead_id"], l["permissions"], l["deal_stage"]
        if p.get("opted_out_all") or stage == "not_interested" or not (p.get("whatsapp") or p.get("email")):
            continue
        if lid in booked:
            if (lid, "post_purchase") not in done:
                out.append((lid, "post_purchase", None))
            continue
        if stage != "proposal_sent" or lid not in quotes:
            continue
        budget, obj, last_in = lead_signals(lid)
        q = sorted(quotes[lid], key=lambda x: x.get("final_price_usd", 0))[0]
        if budget and budget < q["final_price_usd"] and (lid, "budget_fit") not in done:
            out.append((lid, "budget_fit", {"budget": budget, "quote": q}))
        elif q.get("campaign_code") and (lid, "early_bird") not in done:
            out.append((lid, "early_bird", {"quote": q}))
        elif (lid, "segment_value") not in done:
            out.append((lid, "segment_value", {"quote": q}))
    return out


def R_items(x):
    return x.get("items", []) if isinstance(x, dict) else (x or [])


def fits_budget(agent, c, budget):
    """Cheapest open tier at or under the budget (approval tiers only for matching segment)."""
    for t in sorted(agent.k.tickets.values(), key=lambda t: t["price_usd"]):
        if (t.get("availability") or {}).get("available", 0) <= 0 or t["id"] == c.tier:
            continue
        if t.get("requires_approval") and R.SEGMENT_TIER.get(c.segment) != t["id"]:
            continue
        if t["price_usd"] <= budget:
            return t
    return None


def run_campaign(agent, lid, name, data, dry):
    c = agent.get_ctx(lid)
    lang = c.lang
    if data and data.get("quote"):
        c.quote = c.quote or data["quote"]
    if name == "budget_fit":
        t = fits_budget(agent, c, data["budget"])
        if not t:
            return None
        if dry:
            return f"quote {t['id']} {t['price_usd']}"
        c.quote = None
        q = agent.ensure_quote(c, t["id"])
        if not q:
            return None
        text = ((f"Merhaba {c.name}, bütçenize uygun bir seçenek hazırladım: " if lang == "tr"
                 else f"Hello {c.name}, I prepared an option that fits your budget: ")
                + R.answer("price", c, agent.k, lang) + " " + R.approval_question(c, agent.k, lang))
    elif name == "early_bird":
        camp = next((x for x in agent.k.campaigns if x["code"] == c.quote.get("campaign_code")), None)
        if not camp:
            return None
        end = camp["ends_at"][:10]
        text = (f"Merhaba {c.name}, hatırlatma: {camp['code']} kampanyası {end} tarihinde bitiyor. "
                if lang == "tr" else f"Hello {c.name}, a reminder: the {camp['code']} campaign ends on {end}. ")
        text += R.answer("price", c, agent.k, lang) + " " + R.approval_question(c, agent.k, lang)
    elif name == "segment_value":
        tr, en = SEG_VALUE.get(c.segment, SEG_VALUE["operator"])
        text = (f"Merhaba {c.name}, Global Connect İstanbul ({R.dates(agent.k, 'tr')}) için kısa bir not: {tr} "
                if lang == "tr" else f"Hello {c.name}, a short note on Global Connect Istanbul ({R.dates(agent.k, 'en')}): {en} ")
        text += R.answer("price", c, agent.k, lang) + " " + R.approval_question(c, agent.k, lang)
    else:  # post_purchase
        agenda = ", ".join(agent.k.event["pillars"])
        text = (f"Merhaba {c.name}, kaydınız için teşekkürler! {R.dates(agent.k, 'tr')} İstanbul programı: {agenda}. "
                "Mekân daha sonra duyurulacak. Matchmaking başvurusu yapmak isterseniz yardımcı olurum; bu bir başvurudur, görüşme garanti edilmez."
                if lang == "tr" else
                f"Hello {c.name}, thanks for registering! Istanbul, {R.dates(agent.k, 'en')}: {agenda}. The venue will be announced later. "
                "If you would like to request a matchmaking slot I can help; it is a request, meetings are not guaranteed.")
    ch = agent.reply_channel(c)
    if not ch:
        return None
    if dry:
        return f"{ch}: {text[:100]}"
    j = agent.send(c, ch, text, lang, subject="Global Connect İstanbul" if lang == "tr" else "Global Connect Istanbul")
    if not j:
        return None
    agent.activity(c, "touchpoint", f"Marketing campaign '{name}' sent on {ch}.")
    return ch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--idle", type=int, default=45)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    agent = Agent()
    todo = plan(agent)
    todo = todo[: a.limit] if a.limit else todo
    log("campaign plan:", dict(Counter(n for _, n, _ in todo)))
    lg = load_log()
    for lid, name, data in todo:
        res = run_campaign(agent, lid, name, data, a.dry_run)
        if res is None and name == "budget_fit":
            name = "segment_value"
            res = run_campaign(agent, lid, name, data, a.dry_run)
        log(lid, name, "->", res)
        if res and not a.dry_run:
            lg["sent"].append({"lead_id": lid, "campaign": name, "at": time.time()})
            json.dump(lg, open(LOG, "w"))
    if not a.dry_run:
        agent.poll(a.idle, False)  # handle replies and approvals triggered by the campaigns


if __name__ == "__main__":
    main()
