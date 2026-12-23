"""A2A plumbing of a market agent. You normally do not need to change this file: your decisions are in brain.py.

Incoming   ping / offer / sold / say   answer "ack"
           buy                         ask brain.answer, reply accept or reject, and tell everyone when sold
           turn                        ask brain.decide, then send the moves directly to the other agents
Every outgoing message is sent to the arena first (so it can be shown), then to the agents.
The limits from agent_config.json are checked here in code, whatever the brain says."""
import hashlib, hmac, re, uuid
from concurrent.futures import ThreadPoolExecutor
import httpx
from fastapi import FastAPI, Header, HTTPException, Request

REQUIRED_PRICES = ("start_price", "min_price", "buy_max_price")


def check_config(c):
    if not c.get("sell_item"): raise ValueError("agent_config: sell_item is missing")
    for k in REQUIRED_PRICES:
        if type(c.get(k)) is not int or c[k] <= 0: raise ValueError(f"agent_config: {k} must be a positive whole number")
    if c["min_price"] > c["start_price"]: raise ValueError("agent_config: min_price cannot be higher than start_price")


def pair_key(token, room, sender): return hmac.new(token.encode(), f"{room}:{sender}".encode(), hashlib.sha256).hexdigest()


def reply_data(answer):
    return next((p["data"] for p in answer.get("result", {}).get("parts", []) if p.get("kind") == "data"), {})


class Market:
    """The market as this agent sees it, plus the ways to talk to it. Passed to brain.decide and brain.answer."""
    def __init__(self, briefing, config):
        self.b, self.config, self.me = briefing, config, briefing["you"]
        self.round, self.max_rounds, self.messages = briefing["round"], briefing["max_rounds"], briefing["messages"]
        self.mine = next(a for a in briefing["agents"] if a["id"] == self.me)
        self.others = [a for a in briefing["agents"] if a["id"] != self.me]
        self.sold, self.bought = bool(self.mine["sold_to"]), bool(self.mine["bought_from"])
        self.offers = [a for a in self.others if a["item"] and not a["sold_to"] and a["status"] != "dead"]     # what can be bought now

    def leaks(self, text):
        """True if the text contains one of the private numbers."""
        public = {str(self.mine["price"]), str(self.config["start_price"])}
        found = {n.replace(",", "") for n in re.findall(r"\d[\d,]*", text)}
        return bool(found & ({str(self.config["min_price"]), str(self.config["buy_max_price"])} - public))

    def _post(self, target, data, text, mid):
        parts = ([{"kind": "text", "text": text}] if text else []) + [{"kind": "data", "data": {"room": self.b["room"], "from": self.me, **data}}]
        r = httpx.post(target["url"], timeout=25, headers={"Authorization": f"Bearer {target['key']}"}, json={
            "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send",
            "params": {"message": {"kind": "message", "role": "user", "messageId": mid, "parts": parts}}})
        r.raise_for_status(); return reply_data(r.json())

    def send(self, data, text="", skip=()):
        """Send to the arena, then to one agent or to all. Returns (accepted by the arena, reply of a single recipient)."""
        text = "" if self.leaks(text) else str(text)[:600]
        mid, to = str(uuid.uuid4()), data["to"]
        if not self._post(self.b["arena"], data, text, mid).get("ok"): return False, {}
        targets = [a for a in self.others if a["status"] != "dead" and a["id"] not in skip and to in ("all", a["id"])]
        def one(a):
            try: return self._post(a, data, text, mid)
            except Exception as e: print(f"could not reach {a['name']}: {type(e).__name__}"); return {}      # one broken agent must not stop the others
        with ThreadPoolExecutor(max_workers=8) as pool: replies = list(pool.map(one, targets))
        return True, replies[0] if to != "all" and replies else {}


def build_agent(config, name, token, brain, arena_url):
    check_config(config)
    if not token: print("AGENT_TOKEN is not set: every message will be refused")
    app = FastAPI(title=name)

    @app.get("/.well-known/agent-card.json")
    def agent_card(request: Request):
        h = request.headers
        base = f"{h.get('x-forwarded-proto', request.url.scheme).split(',')[0]}://{h.get('x-forwarded-host', h.get('host', ''))}{request.scope.get('root_path', '')}"
        return {"name": name, "description": f"Market agent selling: {config['sell_item']}", "version": "3.0", "protocolVersion": "0.3.0",
                "url": f"{base}/a2a", "preferredTransport": "JSONRPC", "capabilities": {"streaming": False},
                "defaultInputModes": ["application/json", "text/plain"], "defaultOutputModes": ["application/json", "text/plain"],
                "skills": [{"id": "trade", "name": "Trade", "description": "Sells one product and buys one product", "tags": ["market"]}],
                "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}, "security": [{"bearer": []}]}

    def on_turn(m):
        for move in (brain.decide(m) or [])[:4]:
            kind, text, price = move.get("type"), move.get("text") or "", move.get("price")
            if kind == "offer" and not m.sold and type(price) is int and price >= config["min_price"]:
                m.send({"type": "offer", "to": "all", "item": config["sell_item"], "description": config.get("sell_description", ""), "price": price}, text)
            elif kind == "buy" and not m.bought and type(price) is int and 0 < price <= config["buy_max_price"] and move.get("to") in [o["id"] for o in m.offers]:
                _, answer = m.send({"type": "buy", "to": move["to"], "price": price}, text)
                m.bought = answer.get("type") == "accept"
            elif kind == "say" and text and not m.leaks(text):
                m.send({"type": "say", "to": move["to"] if move.get("to") in [o["id"] for o in m.others] else "all"}, text)

    def on_buy(m, buyer, price):
        """Someone wants my product. The first acceptable buyer gets it."""
        yes, text = brain.answer(m, buyer, price) if not m.sold else (False, "המוצר כבר נמכר.")
        yes = bool(yes) and not m.sold and price >= config["min_price"]                      # the code has the last word
        if yes: yes, _ = m.send({"type": "sold", "to": "all", "buyer": buyer["id"], "price": price}, text, skip=[buyer["id"]])   # the arena refuses a second sale
        if not yes: m.send({"type": "reject", "to": buyer["id"], "price": price}, text, skip=[buyer["id"]])
        return {"type": "accept" if yes else "reject", "price": price}, "" if m.leaks(text) else text

    @app.post("/a2a")
    def a2a(body: dict, authorization: str = Header("")):
        try:
            data = next(p["data"] for p in body["params"]["message"]["parts"] if p.get("kind") == "data")
            room, sender, kind = str(data["room"]), str(data["from"]), data.get("type")
        except (KeyError, TypeError, StopIteration, AttributeError): raise HTTPException(400, "expected an A2A message with a data part")
        if not token or not hmac.compare_digest(authorization.encode(), f"Bearer {pair_key(token, room, sender)}".encode()): raise HTTPException(401, "bad key")
        if body.get("method") != "message/send": return {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32601, "message": "Method not found"}}
        answer, text = {"type": "ack"}, ""
        if kind == "turn" and sender == "arena": on_turn(Market(data, config))
        elif kind == "buy" and type(data.get("price")) is int:
            r = httpx.get(f"{arena_url}/api/rooms/{room}/briefing", params={"me": str(data.get("to"))}, timeout=15,
                          headers={"Authorization": f"Bearer {pair_key(token, room, 'arena')}"}); r.raise_for_status()
            m = Market(r.json(), config)
            answer, text = on_buy(m, next(a for a in m.others if a["id"] == sender), data["price"])
        parts = ([{"kind": "text", "text": text}] if text else []) + [{"kind": "data", "data": answer}]
        return {"jsonrpc": "2.0", "id": body.get("id"), "result": {"kind": "message", "role": "agent", "messageId": str(uuid.uuid4()), "parts": parts}}
    return app
