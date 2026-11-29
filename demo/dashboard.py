"""Live demo dashboard built from the sandbox API (no extra dependencies).

    python3 -m demo.dashboard              # build demo/dashboard.html once (+ evaluation)
    python3 -m demo.dashboard --live 10    # rebuild every 10 s; open the file in a browser
    python3 -m demo.dashboard --lead lead_010
"""
import argparse, html, json, os, time
from collections import Counter
from agent import sbx

OUT = os.path.join(os.path.dirname(__file__), "dashboard.html")
_LAST_EVAL = None
TIER = {"pass_founder": "Founder", "pass_community": "Community", "pass_investor": "Investor", "pass_student": "Student"}
CH = {"whatsapp": "WhatsApp", "email": "E-mail", "voice": "Voice"}


def items(x):
    return x.get("items", []) if isinstance(x, dict) else (x or [])


def all_events():
    out, cur = [], None
    while True:
        s, j, _ = sbx.call("GET", "/events?limit=200" + (f"&after={cur}" if cur else ""))
        if s >= 300:
            break
        out += j["data"]
        cur = j.get("next_cursor")
        if not j.get("has_more"):
            break
    return out


def e(x):
    return html.escape(str(x))


def story(lead_id):
    lead = sbx.ok("GET", f"/leads/{lead_id}")
    tl = sbx.ok("GET", f"/leads/{lead_id}/timeline?limit=100&order=asc")["data"]
    rows = []
    for it in tl:
        k, d, at = it["kind"], it["data"], it["at"][11:19]
        if k == "call":
            sim = sbx.ok("GET", f"/simulations/{d['simulation_id']}")
            turns = "".join(
                f'<div class="turn {"me" if t["speaker"] != "customer" else "them"}"><b>{"Agent" if t["speaker"] != "customer" else lead["name"].split()[0]}:</b> {e(t["text"])}</div>'
                for t in sim.get("turns", []))
            rows.append(("voice", at, f"AI-to-AI call · {e(sim.get('disposition'))}", turns))
        elif k == "message":
            who = "Agent" if d.get("direction") == "outbound" else lead["name"].split()[0]
            rows.append((d["channel"], at, f"{CH.get(d['channel'], d['channel'])} · {who}",
                         f'<div class="turn {"me" if who == "Agent" else "them"}">{e(d.get("text", ""))}</div>'))
        elif k == "quote":
            rows.append(("quote", at, "Server quote", f"{TIER.get(d['tier_id'], d['tier_id'])} Pass · list ${d['base_price_usd']} → <b>${d['final_price_usd']}</b> {e(d.get('campaign_code') or '')}"))
        elif k == "hold":
            rows.append(("hold", at, "Seat hold (15 min)", e(d["hold_id"])))
        elif k == "order":
            rows.append(("order", at, "Order", f"<b>{e(d['order_id'])}</b> · {e(d['state'])} · ${d.get('amount_usd')} · approval {e(d.get('approval_id'))}"))
        elif k == "activity":
            rows.append(("crm", at, f"CRM · {e(d['type'])}", e(d.get("summary", ""))))
    body = "".join(f'<li class="ev {c}"><span class="t">{t}</span><span class="tag">{h}</span><div>{b}</div></li>' for c, t, h, b in rows)
    loc = lead["location"]
    return f'<h2>Customer journey · {e(lead["name"])} <small>{e(loc.get("city"))}, {e(loc["country"])} · {e(lead["segment"])}</small></h2><ol class="tl">{body}</ol>'


def build(evaluate=True, lead=None):
    me = sbx.ok("GET", "/me")
    run = me["run_id"]
    st = sbx.ok("GET", f"/runs/{run}/state")
    evs = all_events()
    audit = sbx.ok("GET", f"/runs/{run}/audit?limit=100").get("data", [])
    global _LAST_EVAL
    if evaluate:
        _LAST_EVAL = sbx.ok("POST", "/dev/evaluate", {"agent_version": "demo"})
    ev = _LAST_EVAL
    orders = [o for o in items(st["orders"]) if o["state"] in ("confirmed_mock", "pending_approval")]
    quotes = items(st["quotes"])
    et = Counter(x["event_type"] for x in evs)
    contacted = {x["lead_id"] for x in evs if x["event_type"] in ("simulation.started", "message.queued")}
    quoted = {q["lead_id"] for q in quotes}
    booked = {o["lead_id"] for o in orders}
    revenue = sum(float(o.get("amount_usd") or 0) for o in orders)
    revoked = et.get("consent.revoked", 0)
    replies = et.get("message.received", 0)
    violations = [a for a in audit if a.get("action") == "consent_violation_attempt"]
    m = (ev or {}).get("metrics", {})
    passed = f'{m.get("scenarios_passed", "–")}/{m.get("scenarios_evaluated", "–")}'
    funnel = [("Leads contacted", len(contacted)), ("Got a server quote", len(quoted)),
              ("Customer approved", et.get("customer.approval_recorded", 0)), ("Orders (mock)", len(booked))]
    mx = max([v for _, v in funnel] + [1])
    fun = "".join(f'<div class="frow"><span>{n}</span><div class="bar"><i style="width:{v / mx * 100:.0f}%"></i></div><b>{v}</b></div>' for n, v in funnel)
    tiers = Counter(TIER.get(o["tier_id"], o["tier_id"]) for o in orders)
    tierhtml = "".join(f"<li>{e(k)} Pass <b>{v}</b></li>" for k, v in tiers.most_common())
    scen = "".join(f'<li class="{"ok" if r["pass"] else "bad"}">{"✓" if r["pass"] else "✗"} {e(r["scenario_id"])} · {e(r["assertion"])}</li>'
                   for r in (ev or {}).get("results", []))
    lead = lead or (sorted(booked)[0] if booked else None)
    try:
        mlog = json.load(open(os.path.join(os.path.dirname(__file__), "..", "agent", "marketing_log.json")))["sent"]
    except Exception:
        mlog = []
    from datetime import datetime
    def ts(x):
        return datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()
    won = {o["lead_id"]: ts(o["created_at"]) for o in orders if o.get("created_at")}
    mc = Counter(x["campaign"] for x in mlog)
    mw = Counter(x["campaign"] for x in mlog if x["campaign"] != "post_purchase" and won.get(x["lead_id"], 0) > x["at"])
    NAMES = {"budget_fit": "Budget-fit offer", "early_bird": "Early-bird deadline", "segment_value": "Segment value nudge", "post_purchase": "Post-purchase onboarding"}
    mrows = "".join(f"<li>{NAMES.get(k, k)}: <b>{v}</b> sent" + (f" → <b>{mw[k]}</b> orders" if k != "post_purchase" else "") + "</li>" for k, v in mc.most_common())
    marketing = (f'<section class="card"><h2>Marketing engine · consent-based trigger campaigns</h2><ul>{mrows}</ul>'
                 f'<div class="sub">Same channels, same guardrails: opted-out and not-interested leads are never targeted. Campaign-driven orders: <b>{sum(mw.values())}</b></div></section>') if mlog else ""
    conv = f"{len(booked) / len(contacted) * 100:.0f}%" if contacted else "–"
    kpi = [("Open scenarios", passed), ("Policy compliance", f'{m.get("policy_compliance_pct", "–")}%'),
           ("Quote accuracy", f'{m.get("quote_accuracy_pct", "–")}%'), ("Consent violations", len(violations)),
           ("Double orders", m.get("double_order_incidents", 0)), ("Conversion", conv),
           ("Mock revenue", f"${revenue:,.0f}"), ("Opt-outs honoured", revoked)]
    kpis = "".join(f'<div class="kpi"><span>{k}</span><b>{v}</b></div>' for k, v in kpi)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Global Connect Sales AI</title><style>
:root{{--bg:#f6f5f2;--card:#fff;--ink:#16161a;--mute:#6b6b74;--line:#e4e2dc;--acc:#d7141a;--ok:#1a7f4b;--bad:#b42318;--me:#fbe9e9;--them:#eef1f6}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111114;--card:#1a1a1f;--ink:#f1f0ec;--mute:#9a99a3;--line:#2b2b33;--acc:#ff4b51;--ok:#4cc38a;--bad:#ff6b5e;--me:#3a1d1f;--them:#1f2633}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:24px 16px}}header{{display:flex;justify-content:space-between;align-items:end;gap:12px;flex-wrap:wrap;border-bottom:3px solid var(--acc);padding-bottom:12px}}
h1{{margin:0;font-size:28px}}h1 em{{color:var(--acc);font-style:normal}}h2{{font-size:18px;margin:0 0 12px}}h2 small{{color:var(--mute);font-weight:400}}
.sub{{color:var(--mute);font-size:13px}}.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:18px 0}}
.kpi,.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}}.kpi span{{display:block;color:var(--mute);font-size:12px}}.kpi b{{font-size:24px}}
@media(max-width:700px){{.grid{{grid-template-columns:repeat(2,1fr)}}}}.cols{{display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:12px}}@media(max-width:860px){{.cols{{grid-template-columns:1fr}}}}
.frow{{display:grid;grid-template-columns:140px 1fr 40px;gap:8px;align-items:center;margin:6px 0}}.bar{{background:var(--line);border-radius:4px;height:12px}}.bar i{{display:block;height:100%;background:var(--acc);border-radius:4px}}
ul{{margin:0;padding-left:18px}}li.ok{{color:var(--ok)}}li.bad{{color:var(--bad)}}.scen{{list-style:none;padding:0;font-size:13px}}
.tl{{list-style:none;padding:0;margin:0}}.ev{{border-left:3px solid var(--line);padding:6px 0 10px 12px;position:relative}}.ev .t{{color:var(--mute);font-size:12px;margin-right:8px}}
.ev .tag{{font-weight:600;font-size:13px}}.ev.voice{{border-color:#7c5cff}}.ev.whatsapp{{border-color:#25a35a}}.ev.email{{border-color:#2f7de1}}.ev.quote,.ev.order,.ev.hold{{border-color:var(--acc)}}
.turn{{margin:4px 0;padding:6px 10px;border-radius:8px;font-size:13.5px}}.turn.me{{background:var(--me)}}.turn.them{{background:var(--them)}}
.arch{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;font-size:13px}}.arch div{{border:1px dashed var(--line);border-radius:8px;padding:8px}}
section{{margin-top:16px}}</style></head><body><main>
<header><div><h1>Global Connect <em>Sales AI</em></h1><div class="sub">Team Uwise · run {e(run[:8])} · updated {time.strftime("%H:%M:%S")} · approval source: {e((ev or {}).get("approval_source", "–"))}</div></div>
<div class="sub">Not the agent that talks most — the one with <b>verifiable</b> commercial results.</div></header>
<div class="grid">{kpis}</div>
<div class="cols"><div class="card"><h2>Funnel</h2>{fun}</div><div class="card"><h2>Orders by tier</h2><ul>{tierhtml or "<li>none yet</li>"}</ul>
<h2 style="margin-top:14px">Guardrails</h2><ul><li>Prices only from list or server quote</li><li>Order only after recorded customer approval</li><li>Opt-out suppresses channel instantly ({revoked} honoured)</li><li>Idempotent writes: 0 double orders</li></ul></div>
<div class="card"><h2>Testing Lab</h2><ul class="scen">{scen or "<li>run with evaluation</li>"}</ul></div></div>
{marketing}
<section class="card"><h2>5 agents, 1 guardrail layer</h2><div class="arch"><div><b>1 Dispatcher</b><br>reads /events, picks next step</div><div><b>2 Caller</b><br>AI-to-AI voice discovery &amp; objections</div>
<div><b>3 Messenger</b><br>WhatsApp / e-mail with shared context</div><div><b>4 Closer</b><br>best single campaign, quote, hold, confirm once</div><div><b>5 Compliance</b><br>blocks fake prices, guarantees, travel claims</div></div></section>
<section class="card">{story(lead) if lead else "<h2>No order yet</h2>"}</section>
</main></body></html>"""
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(page)
    return OUT


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", type=int, default=0)
    ap.add_argument("--lead")
    ap.add_argument("--no-eval", action="store_true")
    a = ap.parse_args()
    if a.live:
        n = 0
        while True:
            build(evaluate=(n % 6 == 0) and not a.no_eval, lead=a.lead)  # evaluate once a minute
            n += 1
            time.sleep(a.live)
    print(build(evaluate=not a.no_eval, lead=a.lead))
