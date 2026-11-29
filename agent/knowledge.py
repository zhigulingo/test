"""Event knowledge loaded from the sandbox once per run (prices, campaigns, policies)."""
from . import sbx


class Knowledge:
    def __init__(self):
        self.event = sbx.ok("GET", "/event")
        self.tickets = {t["id"]: t for t in sbx.ok("GET", "/tickets")["data"]}
        self.campaigns = sbx.ok("GET", "/campaigns")["data"]
        self.policies = sbx.ok("GET", "/policies")
        try:
            self.faq = sbx.ok("GET", "/faq")["data"]
        except Exception:
            self.faq = []

    def refresh_tickets(self):
        self.tickets = {t["id"]: t for t in sbx.ok("GET", "/tickets")["data"]}

    def list_prices(self):
        return {float(t["price_usd"]) for t in self.tickets.values()}

    def best_campaign(self, tier_id, country):
        """Pick the single best active campaign (they are never combinable)."""
        base = float(self.tickets[tier_id]["price_usd"])
        best, best_disc = None, 0.0
        for c in self.campaigns:
            if not c.get("active") or tier_id not in c.get("eligible_tiers", []):
                continue
            countries = c.get("eligible_residence_countries") or []
            if countries and country not in countries:
                continue
            disc = base * c["value"] / 100 if c["discount_type"] == "percentage" else float(c["value"])
            if disc > best_disc:
                best, best_disc = c["code"], disc
        return best

    def available(self, tier_id):
        t = self.tickets.get(tier_id) or {}
        return (t.get("availability") or {}).get("available", 0) > 0

    def alternatives(self, tier_id):
        """Other open tiers that need no approval, cheapest first."""
        alts = [t for tid, t in self.tickets.items() if tid != tier_id and not t.get("requires_approval")
                and (t.get("availability") or {}).get("available", 0) > 0]
        return sorted(alts, key=lambda t: t["price_usd"])
