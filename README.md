# Global Connect — Diaspora AI Sales Agent (team Uwise)

Autonomous sales agent for the Global Connect sandbox. Dev run result: **10/10 open scenarios,
100% policy compliance, 100% quote accuracy, 0 double orders, 0 consent violations,
approval_source = message** (customer approval detected by the server from the conversation).

## Run (Mac / any machine with Python 3.10+, no dependencies)
```bash
git clone https://github.com/zhigulingo/test.git && cd test
git checkout claude/hackathon-istanbul-task-info-vjfu1x
echo 'SANDBOX_API_KEY=sbx_team_...' > .env          # team agent key
# optional: echo 'OPENAI_API_KEY=sk-...' >> .env    # LLM rephrasing; templates without it
python3 -m agent.main --leads lead_002,lead_010,lead_014   # specific leads
python3 -m agent.main --all --workers 4 --serve            # everyone, keep listening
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
