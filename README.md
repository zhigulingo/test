# Global Connect — Diaspora AI Sales Agent (team Uwise)

## For the jury (2-minute read)
**Verifiable results on our dev run** (`POST /dev/evaluate`, sandbox data, no manual steps):

| Metric | Result |
|---|---|
| Open scenarios (Testing Lab) | **10/10** |
| Policy compliance / quote accuracy | **100% / 100%** |
| Consent violation attempts / double orders | **0 / 0** (audit log empty) |
| Approval source | `message` / `simulation_turn` — real customer "yes", no dev helper |
| 40 random leads | 39 contacted, **12 orders (31%)** by the sales agent, **+6 more (18 total)** after marketing campaigns |
| Fault injection (`/dev/faults`) | lost confirm response, duplicate events, failed delivery, sold-out hold — all handled |

**What it does:** AI-to-AI voice call → server quote with the single best campaign → WhatsApp / e-mail
follow-up with the same context (TR + English copy for partners) → customer approval detected by the
sandbox → 15-min hold → order confirmed exactly once → CRM updated. A marketing engine then runs
consent-based trigger campaigns (budget-fit offer, early-bird deadline, segment value, post-purchase).

**Why it is safe:** the 5 agent roles only *propose* text; a code guardrail layer decides what reaches
the sandbox — prices only from list/quote, no guarantees or travel claims, opt-out honoured instantly
(including mid-call), deterministic Idempotency-Keys on every write.

**Verify in 3 commands:** see *Run* below, then `python3 -m demo.dashboard` and open `demo/dashboard.html`.

Autonomous sales agent for the Global Connect sandbox. Dev run result: **10/10 open scenarios,
100% policy compliance, 100% quote accuracy, 0 double orders, 0 consent violations,
approval_source = message** (customer approval detected by the server from the conversation).

## Beyond the MVP: the data flywheel
The sales agent is the entry point; the conversations are the asset.

1. **Sell** (built): calls, WhatsApp, e-mail, orders, marketing campaigns.
2. **Learn** (built): every conversation becomes a structured profile — market, goal, budget,
   objections, language, ticket — stored in the CRM and the timeline.
3. **Match** (v0 built, `python3 -m agent.investor_matching`): founder ↔ investor scoring from
   those profiles (both attending, market / cross-border fit, shared language, founder asked for
   investor access, Investor Pass). Output: `demo/investor_matching.html`. `--request N` files
   sandbox matchmaking *requests* — the organizer decides, nothing is promised.
4. **Monetise** (next): when a founder gets investor interest, offer a paid *Investment readiness
   pack* — one-pager and deck review, data-room checklist, term-sheet preparation, meeting summary
   after the event — generated from the same profile data.
5. **Next steps**: swipe-style founder/investor app, post-meeting summaries and co-invest signals,
   LLM-written texts (OpenAI key in `.env`, still checked by the compliance layer).

## Run (Mac / any machine with Python 3.10+, no dependencies)
```bash
git clone https://github.com/zhigulingo/test.git && cd test
git checkout claude/hackathon-istanbul-task-info-vjfu1x
echo 'SANDBOX_API_KEY=sbx_team_...' > .env          # team agent key
# optional: echo 'OPENAI_API_KEY=sk-...' >> .env    # LLM rephrasing; templates without it
python3 -m agent.main --leads lead_002,lead_010,lead_014   # specific leads
python3 -m agent.main --all --workers 4 --serve            # everyone, keep listening
python3 -m agent.marketing                                 # trigger campaigns
python3 -m demo.dashboard --live 10                        # live dashboard -> demo/dashboard.html
python3 -m agent.investor_matching                         # founder <-> investor matches (read-only)
```

## Architecture: 5 roles + hard guardrails
| Role | File | Job |
|---|---|---|
| 1 Dispatcher | `agent/main.py` (`outreach`, `poll`, `handle`) | reads `/events` by cursor, dedups by `event_id`, decides next step per lead |
| 2 Caller | `agent/main.py` `call` + `roles.Caller` | AI-to-AI voice session: discovery, objections, price, approval ask |
| 3 Messenger | `roles.Messenger`, `on_message` | WhatsApp / e-mail follow-up carrying call context, language mirroring |
| 4 Closer | `ensure_quote`, `close_sale`, `offer_alternative` | best single campaign, quote, hold, confirm exactly once, sold-out fallback |
| 5 Compliance | `agent/guardrails.py`, `roles.Compliance` | blocks unverified prices, guarantees, travel claims, contact without consent |

Guarantees in code: every write has a deterministic `Idempotency-Key`; one order per lead
(checked against `/orders`); prices only from list or server quote; opt-out suppresses the channel
immediately; order only after `customer.approval_recorded`.

Docs: `docs/findings.md` (verified platform behaviour), `docs/openapi.json`.
