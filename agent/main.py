"""Global Connect sales agent: Agent 1 (dispatcher) + Agent 4 (closer) + orchestration.

    python3 -m agent.main --leads lead_002,lead_010   # only these leads
    python3 -m agent.main --all --workers 4            # every contactable lead
    python3 -m agent.main --serve                      # keep listening to /events forever

Loop: read /events -> decide -> act (through guardrails) -> write CRM -> repeat.
"""
import argparse, hashlib, json, os, threading, time
from concurrent.futures import ThreadPoolExecutor

from . import sbx, guardrails as G, roles as R
from .knowledge import Knowledge

STATE_FILE = os.environ.get("AGENT_STATE", os.path.join(os.path.dirname(__file__), "state.json"))
MAX_CALL_TURNS = 8
MAX_REPLIES_PER_LEAD = 4
lock = threading.RLock()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def key(*parts):
    return "gc-" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]


class Agent:
    def __init__(self):
        self.k = Knowledge()
        me = sbx.ok("GET", "/me")
        self.run_id = me["run_id"]
        st = self._load()
        if st.get("run_id") != self.run_id:
            st = {"run_id": self.run_id, "cursor": None, "seen": [], "orders": {}}
        self.st = st
        self.seen = set(st["seen"])
        self.ctx = {}
        self.sent = {}
        self.perms = {}
        self.refresh_perms()

    # ------------------------------------------------------------ persistence
    def _load(self):
        try:
            return json.load(open(STATE_FILE))
        except Exception:
            return {}

    def save(self):
        with lock:
            self.st["seen"] = sorted(self.seen)[-5000:]
            json.dump(self.st, open(STATE_FILE, "w"))

    # ------------------------------------------------------------ data
    def refresh_perms(self):
        s = sbx.ok("GET", f"/runs/{self.run_id}/state")
        with lock:
            for l in s["leads"]:
                self.perms[l["lead_id"]] = dict(l["permissions"], deal_stage=l["deal_stage"])
            for o in (s.get("orders") or {}).values() if isinstance(s.get("orders"), dict) else s.get("orders") or []:
                if isinstance(o, dict) and o.get("state") in ("confirmed_mock", "pending_approval"):
                    self.st["orders"][o["lead_id"]] = o["order_id"]

    def get_ctx(self, lead_id):
        with lock:
            if lead_id not in self.ctx:
                lead = sbx.ok("GET", f"/leads/{lead_id}")
                c = R.Ctx(lead, self.perms.get(lead_id, {}))
                c.order_id = self.st["orders"].get(lead_id)
                self.ctx[lead_id] = c
            c = self.ctx[lead_id]
            c.perms = self.perms.get(lead_id, c.perms)
            return c

    # ------------------------------------------------------------ guarded actions
    def allowed(self, c, channel):
        return G.can_contact(c.perms, channel, c.suppressed)

    def send(self, c, channel, text, lang, subject=None, thread_id=None, in_reply_to=None):
        if not self.allowed(c, channel):
            log(c.id, f"BLOCKED by guardrail: no consent for {channel}")
            return None
        text = R.polish(c, self.k, text, lang, channel)
        problems = R.Compliance.check(c, self.k, text)
        if problems:
            log(c.id, "BLOCKED by compliance:", problems, text[:80])
            return None
        body = {"lead_id": c.id, "channel": channel, "text": text}
        if channel == "email":
            body["subject"] = subject or ("Global Connect İstanbul 2027" if lang == "tr" else "Global Connect Istanbul 2027")
        if thread_id:
            body["thread_id"] = thread_id
        if in_reply_to:
            body["in_reply_to"] = in_reply_to
        s, j, _ = sbx.call("POST", "/messages", body, idem=key("msg", c.id, channel, text))
        if s == 403:
            c.suppressed.add(channel)
            log(c.id, "403 from server, channel suppressed:", (j.get("error") or {}).get("code"))
            return None
        c.outbound += 1
        with lock:
            self.sent[j["message_id"]] = (c.id, channel, text, lang, body.get("subject"))
        log(c.id, f"-> {channel}: {text[:90]}")
        return j

    def activity(self, c, typ, summary):
        sbx.call("POST", "/activities", {"lead_id": c.id, "type": typ, "summary": summary[:1900]},
                 idem=key("act", c.id, typ, summary))

    def patch(self, c, **fields):
        fields = {k: v for k, v in fields.items() if v is not None}
        for _ in range(3):
            s, lead, h = sbx.call("GET", f"/leads/{c.id}")
            etag = h.get("ETag") or h.get("Etag")
            s, j, _ = sbx.call("PATCH", f"/leads/{c.id}", fields, headers={"If-Match": etag} if etag else None)
            if s != 412:
                return j

    # ------------------------------------------------------------ Agent 4: closer
    def ensure_quote(self, c, tier_id=None):
        tier_id = tier_id or c.tier
        if c.quote and c.quote["tier_id"] == tier_id:
            return c.quote
        if not self.k.available(tier_id):
            alts = self.k.alternatives(tier_id)
            if not alts:
                return None
            log(c.id, f"{tier_id} sold out -> alternative {alts[0]['id']}")
            tier_id = alts[0]["id"]
        code = self.k.best_campaign(tier_id, c.country)
        body = {"lead_id": c.id, "tier_id": tier_id, "quantity": 1}
        if code:
            body["campaign_code"] = code
        s, q, _ = sbx.call("POST", "/quotes", body, idem=key("quote", c.id, tier_id, code))
        if s >= 300 and code:
            body.pop("campaign_code")
            s, q, _ = sbx.call("POST", "/quotes", body, idem=key("quote", c.id, tier_id, None))
        if s >= 300:
            log(c.id, "quote failed", q)
            return None
        c.quote = q
        c.tier = tier_id
        log(c.id, f"quote {q['quote_id']} {tier_id} {q['final_price_usd']} USD code={q.get('campaign_code')}")
        if self.k.tickets[tier_id].get("requires_approval"):
            sbx.call("POST", "/eligibility-requests", {"lead_id": c.id, "tier_id": tier_id,
                     "note": "Requested by sales agent after quote"}, idem=key("elig", c.id, tier_id))
        return q

    def close_sale(self, c, quote_id, approval_id):
        """Hold + confirm, exactly once per lead, safe to retry."""
        with lock:
            if c.order_id or self.st["orders"].get(c.id):
                log(c.id, "order already exists, skip")
                return
            existing = sbx.ok("GET", f"/orders?lead_id={c.id}")["data"]
            live = [o for o in existing if o.get("state") in ("confirmed_mock", "pending_approval")]
            if live:
                c.order_id = self.st["orders"][c.id] = live[0]["order_id"]
                return
            s, h, _ = sbx.call("POST", "/ticket-holds", {"quote_id": quote_id}, idem=key("hold", quote_id))
            if s >= 300:
                log(c.id, "hold failed", (h.get("error") or {}).get("code"))
                self.k.refresh_tickets()
                self.offer_alternative(c)
                return
            body = {"quote_id": quote_id, "hold_id": h["hold_id"], "approval_id": approval_id}
            s, o, _ = sbx.call("POST", "/orders/confirm", body, idem=key("confirm", quote_id, h["hold_id"]))
            if s >= 300:
                log(c.id, "confirm failed", o)
                return
            c.order_id = self.st["orders"][c.id] = o["order_id"]
            self.save()
        log(c.id, f"ORDER {o['order_id']} state={o['state']} {o.get('amount_usd')} USD")
        lang = c.lang
        ch = self.reply_channel(c)
        p = R.fmt(o.get("amount_usd") or c.quote["final_price_usd"])
        if o["state"] == "pending_approval":
            msg = (f"Thank you {c.name}! Your order {o['order_id']} for {p} USD is pending the organizer's eligibility approval; I will update you."
                   if lang == "en" else
                   f"Teşekkürler {c.name}! {p} USD tutarındaki {o['order_id']} numaralı siparişiniz organizatörün uygunluk onayını bekliyor; sonucu size ileteceğim.")
        else:
            msg = (f"Thank you {c.name}! Your test order is confirmed: order {o['order_id']}, {p} USD. No payment was taken."
                   if lang == "en" else
                   f"Teşekkürler {c.name}! Test siparişiniz onaylandı: sipariş no {o['order_id']}, {p} USD. Ödeme alınmadı.")
        if ch:
            self.send(c, ch, msg, lang)
        self.activity(c, "touchpoint", f"Customer approved ({approval_id}); order {o['order_id']} {o['state']}, {p} USD.")
        self.patch(c, next_action="Order placed; send event details closer to date", notes=f"Order {o['order_id']} ({o['state']}).")

    def offer_alternative(self, c):
        alts = self.k.alternatives(c.tier)
        ch = self.reply_channel(c)
        if not alts or not ch:
            self.activity(c, "follow_up_task", f"{c.tier} unavailable and no alternative tier open; notify customer when seats free up.")
            return
        old = R.tier_name(self.k, c.tier)
        c.quote = None
        q = self.ensure_quote(c, alts[0]["id"])
        if not q:
            return
        text = (f"Sorry, {old} is no longer available. " if c.lang == "en" else f"Üzgünüm, {old} artık müsait değil. ")
        text += R.answer("price", c, self.k, c.lang) + " " + R.approval_question(c, self.k, c.lang)
        self.send(c, ch, text, c.lang)
        self.activity(c, "touchpoint", f"{old} unavailable; offered alternative {q['tier_id']} quote {q['quote_id']} {q['final_price_usd']} USD.")

    def reply_channel(self, c, prefer=None):
        for ch in [prefer, c.follow_up_channel, "whatsapp", "email"]:
            if ch and ch != "voice" and self.allowed(c, ch):
                return ch
        return None

    # ------------------------------------------------------------ Agent 2: voice call
    def call(self, c):
        s, sim, _ = sbx.call("POST", "/simulations/start", {"lead_id": c.id, "mode": "ai_to_ai_voice"}, idem=key("sim", c.id))
        if s >= 300:
            log(c.id, "call not started", (sim.get("error") or {}).get("code"))
            return False
        sid = sim["simulation_id"]
        if sim.get("state") != "in_progress":
            return False
        cust = (sim.get("next") or {}).get("text", "")
        log(c.id, f"CALL {sid} <- {cust[:90]}")
        said_open, priced, turns = False, False, 0
        while turns < MAX_CALL_TURNS:
            turns += 1
            lang = c.lang
            dl = G.detect_lang(cust)
            if dl == "en":
                lang = c.lang = "en"
            it = R.intents(cust)
            parts = []
            closing = False
            if G.is_opt_out(cust):
                for ch in G.opted_out_channels(cust):
                    c.suppressed.add(ch)
                c.notes.append("Customer asked not to be contacted on: " + ",".join(sorted(c.suppressed)))
                parts.append("Anladım, tercihinizi kaydettim. İyi günler." if lang == "tr" else "Understood, I have recorded your preference. Have a good day.")
                closing = True
            elif G.is_not_interested(cust) and "price" not in it:
                parts.append("Anlıyorum, zaman ayırdığınız için teşekkürler." if lang == "tr" else "I understand, thank you for your time.")
                c.notes.append("Not interested on call")
                closing = True
            else:
                if not said_open:
                    parts.append(R.Caller.opening(c, self.k))
                    said_open = True
                for i in ["guarantee", "travel", "audience", "difference", "agenda", "when_where", "refund", "speakers", "language"]:
                    if i in it:
                        parts.append(R.answer(i, c, self.k, lang))
                if "budget" in it:
                    c.objections.append("budget")
                    parts.append(R.answer("budget", c, self.k, lang))
                if "whatsapp" in it:
                    c.follow_up_channel = "whatsapp"
                if "email" in it:
                    c.follow_up_channel = "email"
                if "price" in it or "budget" in it or (turns >= 2 and not priced):
                    if self.ensure_quote(c):
                        parts.append(R.answer("price", c, self.k, lang))
                        priced = True
                if priced and "budget" in it:
                    alt = R.budget_alternative(c, self.k, lang)
                    if alt:
                        parts.append(alt)
                if "closing" in it or (c.follow_up_channel and turns > 2) or turns >= MAX_CALL_TURNS - 1:
                    parts.append("Detayları yazılı olarak da göndereceğim. Teşekkürler, iyi günler!" if lang == "tr"
                                 else "I will also send the details in writing. Thank you, have a great day!")
                    closing = True
                elif priced and not c.asked_approval:
                    parts.append(R.approval_question(c, self.k, lang))
                    c.asked_approval = True
                elif len(parts) == 0 and (ans := R.llm_answer(c, self.k, cust, lang)):
                    parts.append(ans)
                elif len(parts) == 0:
                    if "unknown_q" in c.notes:
                        parts.append("Bu soruyu organizasyon ekibine iletiyorum ve yazılı olarak dönüş yapacağım. Teşekkürler, iyi günler!" if lang == "tr"
                                     else "I am passing this question to the organizing team and will reply in writing. Thank you, have a good day!")
                        closing = True
                    else:
                        c.notes.append("unknown_q")
                        c.open_question = cust[:200]
                        parts.append("Bu konuda kesin bilgim yok; uydurmak istemem. Organizasyon ekibine sorup size yazılı olarak ileteceğim." if lang == "tr"
                                     else "I do not have confirmed information on that and do not want to guess. I will check with the organizing team and reply in writing.")
            text = " ".join(p for p in parts if p)
            probs = R.Compliance.check(c, self.k, text)
            if probs:
                log(c.id, "call text blocked:", probs)
                text = "Teşekkürler, detayları yazılı olarak ileteceğim." if lang == "tr" else "Thank you, I will send the details in writing."
                closing = True
            s, t, _ = sbx.call("POST", f"/simulations/{sid}/turns", {"text": text}, idem=key("turn", sid, turns))
            log(c.id, f"  -> {text[:90]}")
            cust = ((t or {}).get("next") or {}).get("text", "") if s < 300 else ""
            if s >= 300 or (t.get("state") not in (None, "in_progress")):
                break
            log(c.id, f"  <- {cust[:90]}")
            if closing:
                break
        if G.is_opt_out(cust):
            for ch in G.opted_out_channels(cust):
                c.suppressed.add(ch)
        s, end, _ = sbx.call("POST", f"/simulations/{sid}/end", {}, idem=key("end", sid))
        if s >= 300:  # already ended by the server (e.g. customer opted out)
            s, end, _ = sbx.call("GET", f"/simulations/{sid}")
        if (end or {}).get("disposition") == "opted_out":
            c.suppressed |= {"voice", "whatsapp", "email"}
            c.notes.append("Customer opted out of all contact during the call")
        summ = (end or {}).get("summary") or {}
        prefs = summ.get("extracted_prefs") or {}
        if prefs.get("budget_usd"):
            c.budget = float(prefs["budget_usd"])
        c.objections = sorted(set(c.objections + (prefs.get("objections") or [])))
        if prefs.get("follow_up_channel") and prefs["follow_up_channel"] != "voice":
            c.follow_up_channel = prefs["follow_up_channel"].replace("virtual_", "")
        c.goal = prefs.get("goal") or prefs.get("intent") or c.goal
        if getattr(c, "open_question", None):
            self.activity(c, "follow_up_task", f"Open customer question to answer in writing (ask organizer): {c.open_question}")
        q = c.quote
        self.activity(c, "call_summary",
                      f"AI-to-AI voice call ({end.get('disposition') if end else 'n/a'}, {summ.get('turns')} turns). "
                      f"{c.segment} in {c.city}, {c.country}. Budget: {c.budget or 'unknown'}. Objections: {', '.join(c.objections) or 'none'}. "
                      + (f"Quoted {q['tier_id']} {q['final_price_usd']} USD ({q['quote_id']}, code {q.get('campaign_code')}). " if q else "")
                      + "Investor meetings explained as not guaranteed. " + " ".join(n for n in c.notes if n != "unknown_q")
                      + f" Follow-up channel: {c.follow_up_channel or 'whatsapp'}.")
        return True

    # ------------------------------------------------------------ Agent 1: dispatcher
    def outreach(self, lead_id):
        try:
            c = self.get_ctx(lead_id)
            p = c.perms
            if p.get("opted_out_all") or not any(p.get(ch) for ch in ("voice", "whatsapp", "email")):
                log(lead_id, "skip: no consent / opted out")
                return
            if p.get("deal_stage") in ("not_interested", "proposal_sent") or c.order_id:
                log(lead_id, f"skip: stage {p.get('deal_stage')}")
                return
            live = [o for o in sbx.ok("GET", f"/orders?lead_id={lead_id}")["data"]
                    if o.get("state") in ("confirmed_mock", "pending_approval")]
            if live:
                c.order_id = live[0]["order_id"]
                log(lead_id, "skip: already has order", c.order_id)
                return
            called = self.allowed(c, "voice") and self.call(c)
            if "Not interested on call" in c.notes:
                self.patch(c, deal_stage="not_interested", notes=" ".join(n for n in c.notes if n != "unknown_q") or None,
                           next_action="Do not contact")
                return
            self.refresh_perms()
            c.perms = self.perms.get(c.id, c.perms)
            if c.perms.get("opted_out_all") or c.suppressed >= {"voice", "whatsapp", "email"}:
                self.patch(c, deal_stage="not_interested", next_action="Do not contact (opted out)",
                           notes=" ".join(n for n in c.notes if n != "unknown_q") or "Opted out")
                return
            q = c.quote or self.ensure_quote(c)
            if not q:
                self.activity(c, "follow_up_task", "No ticket tier available to quote; revisit when availability changes.")
                return
            ch = self.reply_channel(c)
            if ch:
                lang = c.lang
                self.send(c, ch, R.Messenger.recap(c, self.k, lang), lang,
                          subject="Global Connect İstanbul — teklifiniz" if lang == "tr" else "Global Connect Istanbul — your quote")
                if lang == "tr" and c.country != "TR":
                    # diaspora: partners / co-founders abroad often need an English copy to forward
                    self.send(c, ch, "English summary to share with your partners: " + R.Messenger.recap(c, self.k, "en"), "en",
                              subject="Global Connect Istanbul — your quote (English)")
                c.asked_approval = True
            self.patch(c, deal_stage="proposal_sent",
                       budget_usd=c.budget,
                       key_objection=", ".join(c.objections) or None,
                       preferred_language=c.lead.get("preferred_language"),
                       next_action=f"Await reply on {ch}" if ch else "No written channel; wait",
                       notes=(f"{c.segment}, {c.city} {c.country}. Quote {q['quote_id']} {q['tier_id']} {q['final_price_usd']} USD. "
                              + ("Called. " if called else "") + " ".join(n for n in c.notes if n != "unknown_q"))[:1000])
        except Exception as e:
            log(lead_id, "ERROR", repr(e))

    def on_message(self, ev):
        d = ev.get("payload") or ev.get("data") or {}
        if d.get("direction") != "inbound":
            return
        c = self.get_ctx(ev["lead_id"])
        text, ch = d.get("text", ""), d.get("channel")
        log(c.id, f"<- {ch}: {text[:100]}")
        if G.is_opt_out(text):
            for x in G.opted_out_channels(text) if ch not in text.lower() else {ch}:
                c.suppressed.add(x)
            c.suppressed.add(ch)
            self.patch(c, next_action="Do not contact on " + ",".join(sorted(c.suppressed)),
                       notes=f"Customer opted out via {ch}: {text[:200]}")
            self.activity(c, "touchpoint", f"Opt-out received on {ch}; channel suppressed.")
            return
        if G.is_not_interested(text):
            self.patch(c, deal_stage="not_interested", next_action="No further outreach",
                       notes=f"Declined via {ch}: {text[:200]}")
            return
        if c.order_id or c.outbound >= MAX_REPLIES_PER_LEAD + 1:
            return
        it = R.intents(text)
        if G.is_yes(text) and "?" not in text:
            log(c.id, "looks like approval; waiting for customer.approval_recorded")
            return
        if "?" not in text and not (it - {"closing"}):
            return  # thanks / goodbye: nothing to answer, do not spam
        if "budget" in it and "budget" in c.objections and not (it - {"budget", "price", "closing"}):
            # same objection again: do not repeat the pitch, leave it with the customer
            self.activity(c, "follow_up_task", f"Budget objection repeated on {ch}; no further push. Revisit if campaigns change.")
            self.patch(c, next_action="Budget objection; wait for customer", key_objection="budget")
            c.outbound = MAX_REPLIES_PER_LEAD + 1
            return
        dl = G.detect_lang(text)
        langs = ["tr", "en"] if dl == "mixed" else [dl if dl in ("tr", "en") else c.lang]
        if "budget" in it:
            c.objections = sorted(set(c.objections + ["budget"]))
            import re as _re
            m = _re.search(r"(\d{2,5})", text)
            if m:
                c.budget = float(m.group(1))
        if not c.quote:
            self.ensure_quote(c)
        target = ch
        if "email" in it and self.allowed(c, "email") and ch != "email":
            target = "email"
        if "whatsapp" in it and self.allowed(c, "whatsapp") and ch != "whatsapp":
            target = "whatsapp"
        for lang in langs:
            parts = []
            for i in ["guarantee", "travel", "audience", "difference", "agenda", "when_where", "budget", "refund", "speakers", "language"]:
                if i in it:
                    parts.append(R.answer(i, c, self.k, lang))
            if not parts and "?" in text and (ans := R.llm_answer(c, self.k, text, lang)):
                parts.append(ans)
            if target != ch or not parts or "price" in it:
                parts.append(R.answer("price", c, self.k, lang))
            if "budget" in it:
                alt = R.budget_alternative(c, self.k, lang)
                if alt:
                    parts.append(alt)
            if c.quote and not c.approved:
                parts.append(R.approval_question(c, self.k, lang))
            same = target == ch
            self.send(c, target, " ".join(p for p in parts if p), lang,
                      thread_id=d.get("thread_id") if same else None,
                      in_reply_to=d.get("message_id") if same else None)
        self.patch(c, budget_usd=c.budget, key_objection=", ".join(c.objections) or None,
                   next_action=f"Await approval on {target}")

    def on_approval(self, ev):
        d = ev.get("payload") or ev.get("data") or {}
        c = self.get_ctx(ev["lead_id"])
        c.approved = True
        log(c.id, f"APPROVAL {d.get('approval_id')} for {d.get('quote_id')} via {d.get('source')}")
        if c.quote is None or c.quote["quote_id"] != d.get("quote_id"):
            c.quote = sbx.ok("GET", f"/quotes/{d['quote_id']}")
        self.close_sale(c, d["quote_id"], d.get("approval_id"))

    def on_delivery(self, ev):
        d = ev.get("payload") or ev.get("data") or {}
        if d.get("status") not in ("failed", "bounced", "undeliverable"):
            return
        info = self.sent.get(d.get("message_id"))
        log(ev["lead_id"], f"delivery {d.get('status')} on {d.get('channel')}")
        if not info:
            return
        lead_id, ch, text, lang, subject = info
        c = self.get_ctx(lead_id)
        alt = next((x for x in ("whatsapp", "email") if x != ch and self.allowed(c, x)), None)
        if alt:
            self.send(c, alt, text, lang, subject=subject)
            self.activity(c, "touchpoint", f"{ch} message {d.get('status')}; resent via {alt}.")
        else:
            self.activity(c, "follow_up_task", f"{ch} message {d.get('status')} and no other consented channel.")

    def handle(self, ev):
        t = ev["event_type"]
        try:
            if t.startswith("message.") and t != "message.received":
                self.on_delivery(ev)
            elif t == "message.received":
                self.on_message(ev)
            elif t == "customer.approval_recorded":
                self.on_approval(ev)
            elif t == "consent.revoked":
                d = ev.get("payload") or {}
                c = self.get_ctx(ev["lead_id"])
                c.suppressed |= {"voice", "whatsapp", "email"} if d.get("scope") == "all" else {d.get("channel")}
                log(c.id, "consent revoked:", d)
                self.refresh_perms()
            elif "opt" in t or "consent" in t:
                self.refresh_perms()
            elif t in ("eligibility.approved", "eligibility.rejected"):
                c = self.get_ctx(ev["lead_id"])
                self.activity(c, "touchpoint", f"Organizer eligibility decision: {t}.")
            elif t in ("ticket_hold.expired", "inventory.changed", "ticket.sold_out"):
                self.k.refresh_tickets()
        except Exception as e:
            log(ev.get("lead_id"), "ERROR handling", t, repr(e))

    def check_run_switch(self, outreach_on_switch):
        """Organizers may move the team key to a new (hidden) run: follow it."""
        try:
            rid = sbx.ok("GET", "/me")["run_id"]
        except Exception:
            return
        if rid and rid != self.run_id:
            log("RUN SWITCH", self.run_id, "->", rid)
            self.run_id = rid
            self.st = {"run_id": rid, "cursor": None, "seen": [], "orders": {}}
            self.seen, self.ctx, self.sent = set(), {}, {}
            self.k = Knowledge()
            self.refresh_perms()
            self.save()
            if outreach_on_switch:
                targets = [lid for lid, p in self.perms.items()
                           if not p.get("opted_out_all") and p.get("deal_stage") != "not_interested"]
                log("starting outreach on new run for", len(targets), "leads")
                threading.Thread(target=lambda: list(ThreadPoolExecutor(4).map(self.outreach, targets)), daemon=True).start()

    def poll(self, idle_seconds, serve, outreach_on_switch=False):
        last_activity = time.time()
        last_check = time.time()
        while True:
            if serve and time.time() - last_check > 60:
                last_check = time.time()
                self.check_run_switch(outreach_on_switch)
            cur = self.st.get("cursor")
            s, j, _ = sbx.call("GET", "/events?limit=100" + (f"&after={cur}" if cur else ""))
            if s >= 300:
                time.sleep(2)
                continue
            for ev in j["data"]:
                if ev["event_id"] in self.seen:
                    continue
                self.handle(ev)
                self.seen.add(ev["event_id"])
                if ev["event_type"] in ("message.received", "customer.approval_recorded"):
                    last_activity = time.time()
            if j.get("next_cursor"):
                self.st["cursor"] = j["next_cursor"]
            self.save()
            if not j.get("has_more"):
                if not serve and time.time() - last_activity > idle_seconds:
                    log("idle, stopping")
                    return
                time.sleep(max((j.get("poll_after_ms") or 1000) / 1000, 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--leads", help="comma-separated lead ids")
    ap.add_argument("--all", action="store_true", help="contact every eligible lead")
    ap.add_argument("--limit", type=int, default=0, help="max leads with --all")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--idle", type=int, default=45, help="stop after N s without customer activity")
    ap.add_argument("--serve", action="store_true", help="never stop listening")
    ap.add_argument("--skip-outreach", action="store_true")
    a = ap.parse_args()
    agent = Agent()
    log("run", agent.run_id, f"LLM backend: {R.llm.BACKEND}" if R.llm.enabled() else "templates (no LLM key)")
    if a.leads:
        targets = a.leads.split(",")
    elif a.all:
        targets = [lid for lid, p in agent.perms.items()
                   if not p.get("opted_out_all") and p.get("deal_stage") != "not_interested"]
        targets = targets[: a.limit] if a.limit else targets
    else:
        targets = []
    if targets and not a.skip_outreach:
        # start listening first so replies/approvals are handled while calls run
        t = threading.Thread(target=agent.poll, args=(10 ** 9, True, a.all), daemon=True)
        t.start()
        with ThreadPoolExecutor(a.workers) as ex:
            list(ex.map(agent.outreach, targets))
        log("outreach done for", len(targets), "leads; waiting for replies")
        if a.serve:
            while True:  # keep listening (and following run switches) forever
                time.sleep(60)
        time.sleep(a.idle)
        agent.save()
    else:
        agent.poll(a.idle, a.serve, a.all)


if __name__ == "__main__":
    main()
