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


def write_html(d):
    e = lambda x: html.escape(str(x))
    rows = []
    for m in d["matches"][:25]:
        f = m["founder"]
        cards = "".join(
            f'<div class="m"><b>{e(t["investor"]["name"])}</b> <span class="sc">{t["score"]}</span><br>'
            f'<small>{e(t["investor"]["city"])}, {e(t["investor"]["country"])} · {e(", ".join(t["why"]))}</small></div>'
            for t in m["top"])
        upsell = '<span class="pill">Readiness pack eligible</span>' if f["attending"] and m["top"] and m["top"][0]["score"] >= 70 else ""
        rows.append(f'<tr><td><b>{e(f["name"])}</b><br><small>{e(f["city"])}, {e(f["country"])} · '
                    f'{"attending" if f["attending"] else e(f["stage"])}{" · budget ~" + e(f["budget_usd"]) if f["budget_usd"] else ""}</small> {upsell}</td>'
                    f'<td class="ms">{cards or "<small>no engaged investors yet</small>"}</td></tr>')
    slots = "".join(f'<li>{e(s["date"])} {e(s["start_time"])} · {e(s.get("available"))}/{e(s.get("capacity"))} free · request-only</li>' for s in d["slots"])
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Investor Matching</title><style>
:root{{--bg:#f6f5f2;--card:#fff;--ink:#16161a;--mute:#6b6b74;--line:#e4e2dc;--acc:#d7141a;--soft:#fbe9e9}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111114;--card:#1a1a1f;--ink:#f1f0ec;--mute:#9a99a3;--line:#2b2b33;--acc:#ff4b51;--soft:#3a1d1f}}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif}}main{{max-width:1100px;margin:0 auto;padding:24px 16px}}
h1{{margin:0 0 4px}}h1 em{{color:var(--acc);font-style:normal}}.sub,small{{color:var(--mute)}}
.flow{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin:16px 0}}.flow div{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px;font-size:13px}}
table{{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px}}td{{border-top:1px solid var(--line);padding:10px;vertical-align:top}}
.ms{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:6px}}.m{{background:var(--soft);border-radius:8px;padding:6px 8px;font-size:13px}}
.sc{{float:right;font-weight:700;color:var(--acc)}}.pill{{display:inline-block;margin-top:4px;font-size:11px;border:1px solid var(--acc);color:var(--acc);border-radius:99px;padding:1px 8px}}
.wrap{{overflow-x:auto}}</style></head><body><main>
<h1>Investor <em>Matching</em></h1><div class="sub">Run {e(d["run_id"][:8])} · {e(d["generated_at"])} · {d["founders"]} engaged founders × {d["investors"]} engaged investors · built only from sales-agent conversations</div>
<div class="flow"><div><b>1 Sell</b><br>calls, WhatsApp, e-mail</div><div><b>2 Learn</b><br>market, goal, budget, objections → profile</div>
<div><b>3 Match</b><br>founder ↔ investor score, top-3 each</div><div><b>4 Request</b><br>matchmaking slot request (organizer decides)</div>
<div><b>5 Upsell</b><br>Investment readiness pack: one-pager, deck review, data room, term-sheet prep</div></div>
<p class="sub">No meeting and no investment is ever promised: slots are request-only. Opted-out leads are excluded.</p>
<h2>Meeting slots</h2><ul>{slots}</ul><h2>Top matches</h2><div class="wrap"><table>{"".join(rows)}</table></div>
</main></body></html>"""
    open(os.path.join(OUT, "investor_matching.html"), "w", encoding="utf-8").write(page)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", type=int, default=0, help="file up to N matchmaking requests")
    a = ap.parse_args()
    d = build(sbx.ok("GET", "/me")["run_id"], a.request)
    print(f"{d['founders']} founders x {d['investors']} investors -> demo/investor_matching.html; requests: {d['requests_filed']}")
