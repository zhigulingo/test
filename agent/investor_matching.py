"""Investor Matching (v0): turns what the sales agent learned into founder <-> investor matches.

    python3 -m agent.investor_matching             # build demo/investor_matching.html + .json (read-only)
    python3 -m agent.investor_matching --request 3 # also file up to 3 matchmaking REQUESTS for booked founders

Data comes only from the sandbox: CRM leads, run state (stage, orders) and the unified timeline
(call summaries: budget, objections, language). Matchmaking stays request-only: the organizer
decides, nothing here promises a meeting or an investment.

Product idea (see README): every sales conversation enriches a founder/investor profile ->
better matches at the event -> paid "investment readiness" add-on (one-pager, deck review,
data-room checklist, term-sheet prep) offered when a founder gets investor interest.
"""
import argparse, html, json, os, time
from concurrent.futures import ThreadPoolExecutor

from . import sbx
from .roles import region

OUT = os.path.join(os.path.dirname(__file__), "..", "demo")


def all_leads(segment):
    out, cur = [], None
    while True:
        q = f"/leads?segment={segment}&limit=200" + (f"&cursor={cur}" if cur else "")
        j = sbx.ok("GET", q)
        out += j["data"]
        cur = j.get("next_cursor")
        if not j.get("has_more"):
            return out


def signals(lead_id):
    budget, objections, lang = None, set(), None
    try:
        tl = sbx.ok("GET", f"/leads/{lead_id}/timeline?limit=100&order=asc")["data"]
    except Exception:
        return budget, objections, lang
    for it in tl:
        if it["kind"] == "call":
            p = (it["data"].get("summary") or {}).get("extracted_prefs") or {}
            budget = p.get("budget_usd") or budget
            objections |= set(p.get("objections") or [])
            lang = p.get("preferred_language") or lang
    return budget, objections, lang


def profiles(run_id):
    st = sbx.ok("GET", f"/runs/{run_id}/state")
    stage = {l["lead_id"]: l["deal_stage"] for l in st["leads"]}
    opted = {l["lead_id"] for l in st["leads"] if l["permissions"].get("opted_out_all")}
    orders = st["orders"].get("items", []) if isinstance(st["orders"], dict) else st["orders"]
    booked = {o["lead_id"]: o["tier_id"] for o in orders if o["state"] in ("confirmed_mock", "pending_approval")}
    people = [l for seg in ("founder", "investor") for l in all_leads(seg) if l["id"] not in opted]
    engaged = [l for l in people if stage.get(l["id"]) in ("proposal_sent", "booked") or l["id"] in booked]
    with ThreadPoolExecutor(6) as ex:
        sig = dict(zip([l["id"] for l in engaged], ex.map(lambda l: signals(l["id"]), engaged)))
    out = []
    for l in engaged:
        b, obj, lang = sig[l["id"]]
        out.append({"id": l["id"], "name": l["name"], "segment": l["segment"],
                    "country": l["location"]["country"], "city": l["location"].get("city"),
                    "region": region(l["location"]["country"]),
                    "languages": sorted(set(l.get("also_speaks") or []) | {l.get("preferred_language") or "tr-TR"} | ({lang} if lang else set())),
                    "stage": stage.get(l["id"]), "attending": l["id"] in booked, "ticket": booked.get(l["id"]),
                    "budget_usd": b, "signals": sorted(obj)})
    return out


def score(f, i):
    s, why = 0, []
    if f["attending"] and i["attending"]:
        s += 40; why.append("both attending")
    elif f["attending"] or i["attending"]:
        s += 15; why.append("one attending")
    if f["region"] == i["region"]:
        s += 20; why.append(f"same market ({f['region']})")
    else:
        s += 12; why.append(f"cross-border {f['region']}↔{i['region']}")
    if set(f["languages"]) & set(i["languages"]):
        s += 15; why.append("shared language")
    if {"investor_access_not_guaranteed", "investor_access"} & set(f["signals"]):
        s += 15; why.append("founder asked for investor access")
    if i.get("ticket") == "pass_investor":
        s += 10; why.append("Investor Pass")
    return min(s, 100), why


def build(run_id, request=0):
    ps = profiles(run_id)
    founders = [p for p in ps if p["segment"] == "founder"]
    investors = [p for p in ps if p["segment"] == "investor"]
    matches = []
    for f in founders:
        ranked = sorted(((score(f, i), i) for i in investors), key=lambda x: -x[0][0])[:3]
        matches.append({"founder": f, "top": [{"investor": i, "score": sc, "why": why} for (sc, why), i in ranked]})
    matches.sort(key=lambda m: -(m["top"][0]["score"] if m["top"] else 0))
    slots = sbx.ok("GET", "/meeting-slots").get("data", [])
    filed = []
    if request:
        open_slots = [s for s in slots if s.get("available", 0) > 0]
        for m in [m for m in matches if m["founder"]["attending"] and m["top"]][:request]:
            if not open_slots:
                break
            best = m["top"][0]
            body = {"lead_id": m["founder"]["id"], "slot_id": open_slots[0]["id"],
                    "note": f"Suggested match: {best['investor']['name']} ({best['score']}/100: {', '.join(best['why'])}). Request only."}
            s, j, _ = sbx.call("POST", "/matchmaking-requests", body, idem=f"mm-{m['founder']['id']}-{open_slots[0]['id']}")
            filed.append({"founder": m["founder"]["id"], "slot": open_slots[0]["id"], "status": s, "state": (j or {}).get("state")})
    data = {"run_id": run_id, "generated_at": time.strftime("%Y-%m-%d %H:%M"), "founders": len(founders),
            "investors": len(investors), "slots": slots, "requests_filed": filed, "matches": matches}
    os.makedirs(OUT, exist_ok=True)
    json.dump(data, open(os.path.join(OUT, "investor_matching.json"), "w"), ensure_ascii=False, indent=1)
    write_html(data)
    return data


FLAG = {"US": "🇺🇸", "DE": "🇩🇪", "AT": "🇦🇹", "NL": "🇳🇱", "BE": "🇧🇪", "FR": "🇫🇷", "CH": "🇨🇭", "SE": "🇸🇪", "GB": "🇬🇧",
        "CA": "🇨🇦", "AE": "🇦🇪", "SG": "🇸🇬", "AU": "🇦🇺", "NO": "🇳🇴", "DK": "🇩🇰", "IT": "🇮🇹", "ES": "🇪🇸", "IE": "🇮🇪", "PL": "🇵🇱"}
TICKET = {"pass_founder": "Founder Pass", "pass_investor": "Investor Pass", "pass_community": "Community Pass", "pass_student": "Student Pass"}
HUES = [350, 18, 162, 205, 262, 38, 190, 320]


def write_html(d):
    e = lambda x: html.escape(str(x))

    def avatar(p, small=False):
        ini = "".join(w[0] for w in p["name"].split()[:2]).upper()
        h = HUES[sum(map(ord, p["id"])) % len(HUES)]
        return f'<span class="av{" sm" if small else ""}" style="--h:{h}">{e(ini)}</span>'

    def place(p):
        return f'{FLAG.get(p["country"], "🌍")} {e(p.get("city") or p["country"])}'

    cards = []
    for m in d["matches"][:18]:
        f = m["founder"]
        status = (f'<span class="pill ok">Attending · {e(TICKET.get(f["ticket"], "ticket"))}</span>' if f["attending"]
                  else f'<span class="pill">Proposal sent</span>')
        extra = f'<span class="pill">Budget ~${e(int(f["budget_usd"]))}</span>' if f.get("budget_usd") else ""
        ready = '<span class="pill hot">Readiness pack eligible</span>' if f["attending"] and m["top"] and m["top"][0]["score"] >= 70 else ""
        rows = "".join(
            f'<li>{avatar(t["investor"], True)}<div class="who"><b>{e(t["investor"]["name"])}</b>'
            f'<span>{place(t["investor"])}{" · Investor Pass" if t["investor"].get("ticket") == "pass_investor" else ""}</span>'
            f'<div class="why">{"".join(f"<i>{e(w)}</i>" for w in t["why"])}</div></div>'
            f'<span class="score" style="--s:{t["score"]}"><b>{t["score"]}</b></span></li>'
            for t in m["top"])
        cards.append(f'<article class="card"><header>{avatar(f)}<div><h3>{e(f["name"])}</h3><p>{place(f)} · Founder</p></div></header>'
                     f'<div class="pills">{status}{extra}{ready}</div><h4>Top investor matches</h4><ul class="list">{rows}</ul></article>')
    slots = "".join(
        f'<div class="slot"><b>{e(s["start_time"])}</b><span>{e(s["date"])} · Istanbul</span>'
        f'<div class="meter"><i style="width:{(s.get("capacity", 1) - s.get("available", 0)) / max(s.get("capacity", 1), 1) * 100:.0f}%"></i></div>'
        f'<span>{e(s.get("available", 0))} of {e(s.get("capacity", 0))} free · request only</span></div>' for s in d["slots"])
    attending = sum(1 for m in d["matches"] if m["founder"]["attending"])
    tops = [m["top"][0]["score"] for m in d["matches"] if m["top"]]
    avg = round(sum(tops) / len(tops)) if tops else 0
    free = sum(s.get("available", 0) for s in d["slots"])
    stats = [("Founders", d["founders"], "engaged by the sales agent"), ("Investors", d["investors"], "engaged by the sales agent"),
             ("Attending founders", attending, "with a confirmed order"), ("Avg. best match", f"{avg}/100", "top score per founder"),
             ("Free meeting seats", free, f"across {len(d['slots'])} request-only slots")]
    stat_html = "".join(f'<div class="stat"><b>{e(v)}</b><span>{e(k)}</span><small>{e(n)}</small></div>' for k, v, n in stats)
    rules = [("+40", "Both attending", "+15 if only one has a ticket"), ("+20", "Same market", "+12 for a cross-border pair, e.g. US ↔ EU"),
             ("+15", "Shared language", "Turkish and/or English"), ("+15", "Founder asked for investor access", "heard in the sales call"),
             ("+10", "Investor Pass holder", "eligibility checked by the organizer")]
    rule_html = "".join(f'<div class="rule"><b>{a}</b><div><strong>{e(b)}</strong><span>{e(c)}</span></div></div>' for a, b, c in rules)
    steps = [("Sell", "AI calls, WhatsApp and e-mail sell the ticket"), ("Learn", "each conversation fills a profile: market, goal, budget, objections, language"),
             ("Match", "founders and investors are scored and ranked"), ("Request", "a matchmaking slot is requested; the organizer decides"),
             ("Grow", "matched founders can buy an investment readiness pack")]
    step_html = "".join(f'<li><span>{i}</span><div><strong>{e(a)}</strong><p>{e(b)}</p></div></li>' for i, (a, b) in enumerate(steps, 1))
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Investor Matching</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Nunito+Sans:opsz,wght@6..12,400;6..12,600;6..12,700;6..12,800&display=swap">
<style>
/* Layout: airy marketplace grid - stats strip, explainer, slots row, founder cards with ranked investor rows */
:root{{--bg:#ffffff;--surface:#ffffff;--soft:#f7f7f7;--ink:#222222;--mute:#6a6a6a;--line:#ebebeb;--accent:#e8395a;--accent-soft:#fdeef1;--ok:#0f7b5f;--ok-soft:#e7f5ef;
--shadow:0 6px 20px rgba(0,0,0,.08);--font:"Nunito Sans",system-ui,-apple-system,"Segoe UI",sans-serif}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#121212;--surface:#1c1c1e;--soft:#242426;--ink:#f2f2f2;--mute:#a3a3a8;--line:#2f2f33;--accent:#ff5c7a;--accent-soft:#3a1e26;--ok:#4cc79a;--ok-soft:#173329;--shadow:0 6px 20px rgba(0,0,0,.45);color-scheme:dark}}}}
:root[data-theme="dark"]{{--bg:#121212;--surface:#1c1c1e;--soft:#242426;--ink:#f2f2f2;--mute:#a3a3a8;--line:#2f2f33;--accent:#ff5c7a;--accent-soft:#3a1e26;--ok:#4cc79a;--ok-soft:#173329;--shadow:0 6px 20px rgba(0,0,0,.45);color-scheme:dark}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 var(--font)}}
main{{max-width:1240px;margin:0 auto;padding-block:48px 72px;padding-left:max(24px,env(safe-area-inset-left,0px));padding-right:max(24px,env(safe-area-inset-right,0px));display:grid;gap:56px}}
.eyebrow{{color:var(--accent);font-weight:700;font-size:13px;letter-spacing:.06em;text-transform:uppercase}}
h1{{font-size:clamp(32px,5vw,48px);line-height:1.1;margin:8px 0 12px;font-weight:800;letter-spacing:-.02em;text-wrap:balance}}
.lead{{color:var(--mute);font-size:18px;max-width:62ch;margin:0}}h2{{font-size:24px;font-weight:800;margin:0 0 6px;letter-spacing:-.01em}}.sec p.note{{color:var(--mute);margin:0 0 20px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:16px}}
.stat{{background:var(--soft);border-radius:16px;padding:20px 22px;display:grid;gap:2px}}.stat b{{font-size:30px;font-weight:800;font-variant-numeric:tabular-nums}}.stat span{{font-weight:700}}.stat small{{color:var(--mute);font-size:13px}}
.how{{display:grid;grid-template-columns:1.1fr 1fr;gap:24px}}@media(max-width:900px){{.how{{grid-template-columns:1fr}}}}
.panel{{background:var(--surface);border:1px solid var(--line);border-radius:20px;padding:28px;box-shadow:var(--shadow)}}
.steps{{list-style:none;margin:16px 0 0;padding:0;display:grid;gap:16px}}.steps li{{display:flex;gap:14px;align-items:flex-start}}
.steps li>span{{flex:none;width:32px;height:32px;border-radius:50%;background:var(--accent-soft);color:var(--accent);display:grid;place-items:center;font-weight:800}}
.steps p{{margin:2px 0 0;color:var(--mute);font-size:15px}}
.rules{{display:grid;gap:12px;margin-top:16px}}.rule{{display:flex;gap:14px;align-items:center;padding:12px 14px;border-radius:14px;background:var(--soft)}}
.rule>b{{flex:none;min-width:52px;text-align:center;font-weight:800;color:var(--accent);font-variant-numeric:tabular-nums}}.rule strong{{display:block}}.rule span{{color:var(--mute);font-size:14px}}
.slots{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}}
.slot{{border:1px solid var(--line);border-radius:16px;padding:18px 20px;display:grid;gap:6px;background:var(--surface)}}.slot b{{font-size:22px;font-weight:800}}.slot span{{color:var(--mute);font-size:14px}}
.meter{{height:6px;border-radius:99px;background:var(--soft);overflow:hidden}}.meter i{{display:block;height:100%;background:var(--accent)}}
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:28px}}@media(max-width:420px){{.cards{{grid-template-columns:1fr}}}}
.card{{background:var(--surface);border-radius:20px;padding:24px;box-shadow:var(--shadow);border:1px solid var(--line);display:grid;gap:16px;align-content:start;min-width:0;transition:transform .2s}}
.card:hover{{transform:translateY(-2px)}}@media (prefers-reduced-motion:reduce){{.card{{transition:none}}.card:hover{{transform:none}}}}
.card header{{display:flex;gap:14px;align-items:center}}.card h3{{margin:0;font-size:19px;font-weight:800}}.card header p{{margin:0;color:var(--mute);font-size:14px}}
.card h4{{margin:4px 0 0;font-size:13px;color:var(--mute);text-transform:uppercase;letter-spacing:.06em}}
.av{{flex:none;width:52px;height:52px;border-radius:50%;display:grid;place-items:center;font-weight:800;color:#fff;background:hsl(var(--h) 62% 52%)}}.av.sm{{width:40px;height:40px;font-size:14px}}
.pills{{display:flex;flex-wrap:wrap;gap:8px}}.pill{{font-size:13px;font-weight:700;padding:5px 12px;border-radius:99px;background:var(--soft);color:var(--ink)}}
.pill.ok{{background:var(--ok-soft);color:var(--ok)}}.pill.hot{{background:var(--accent-soft);color:var(--accent)}}
.list{{list-style:none;margin:0;padding:0;display:grid}}.list li{{display:flex;gap:12px;align-items:center;padding:12px 0;border-top:1px solid var(--line)}}.list li:first-child{{border-top:0;padding-top:4px}}
.who{{flex:1;min-width:0}}.who b{{display:block;font-size:15px}}.who>span{{color:var(--mute);font-size:13px}}
.why{{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}}.why i{{font-style:normal;font-size:12px;color:var(--mute);border:1px solid var(--line);border-radius:99px;padding:1px 8px}}
.score{{flex:none;width:48px;height:48px;border-radius:50%;display:grid;place-items:center;background:conic-gradient(var(--accent) calc(var(--s)*1%),var(--soft) 0)}}
.score b{{width:38px;height:38px;border-radius:50%;background:var(--surface);display:grid;place-items:center;font-size:14px;font-weight:800;font-variant-numeric:tabular-nums}}
footer{{color:var(--mute);font-size:14px;border-top:1px solid var(--line);padding-top:24px}}
</style></head><body><main>
<section><div class="eyebrow">Global Connect · Istanbul · 15–16 May 2027</div><h1>Investor Matching</h1>
<p class="lead">Every sales conversation teaches us something about a founder or an investor. We turn that into ranked founder ↔ investor matches and request meeting slots. The organizer approves; no meeting or investment is ever promised.</p></section>
<section class="stats">{stat_html}</section>
<section class="how"><div class="panel"><h2>How it works</h2><ol class="steps">{step_html}</ol></div>
<div class="panel"><h2>How a match is scored</h2><p class="note" style="margin:0;color:var(--mute)">Points add up to a maximum of 100. Every factor comes from sandbox data the sales agent collected.</p><div class="rules">{rule_html}</div></div></section>
<section class="sec"><h2>Investor meeting slots</h2><p class="note">Organizer-run matchmaking slots on day one. Requests only; approval required.</p><div class="slots">{slots}</div></section>
<section class="sec"><h2>Founders and their best investor matches</h2><p class="note">{len(d["matches"][:18])} founders with the strongest matches, ranked by best score. Opted-out leads are excluded.</p><div class="cards">{"".join(cards)}</div></section>
<footer>Run {e(d["run_id"][:8])} · generated {e(d["generated_at"])} · synthetic personas from the Global Connect sandbox · request-only matchmaking</footer>
</main></body></html>"""
    open(os.path.join(OUT, "investor_matching.html"), "w", encoding="utf-8").write(page)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", type=int, default=0, help="file up to N matchmaking requests")
    ap.add_argument("--from-json", action="store_true", help="re-render the page from demo/investor_matching.json")
    a = ap.parse_args()
    if a.from_json:
        write_html(json.load(open(os.path.join(OUT, "investor_matching.json"))))
        raise SystemExit(print("re-rendered demo/investor_matching.html"))
    d = build(sbx.ok("GET", "/me")["run_id"], a.request)
    print(f"{d['founders']} founders x {d['investors']} investors -> demo/investor_matching.html; requests: {d['requests_filed']}")
