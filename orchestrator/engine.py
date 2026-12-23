"""Market engine: rules are enforced HERE, never trusted to an LLM.

Every agent brings ONE product to sell and must also buy ONE product of another agent.
Agents post a price, update it whenever they choose, or accept an open order. The arena sees only the prices agents
send: the minimum price, the budget and the strategy stay inside each agent.
"""
import random, time, uuid, secrets, string
import httpx


MAX_PRICE = 10_000_000
EXTRA_TURNS = 2          # how many times per round an agent may jump in out of turn


def new_room(scenario, group=""):
    alpha = string.ascii_uppercase + string.digits
    return {"code": "".join(secrets.choice(alpha) for _ in range(6)), "admin_key": secrets.token_urlsafe(12),
            "group": group, "scenario": scenario, "agents": {}, "events": [], "public": [], "dms": [],
            "orders": {}, "trades": [], "activity": 0, "idle_streak": 0,
            "status": "lobby", "round": 0, "cursor": 0, "inbox": {}, "result": None, "lock_until": 0, "created": time.time()}


class Arena:
    """Wraps a serialisable room-state dict. One call to step() = one agent turn (serverless friendly)."""
    def __init__(self, state):
        self.st = state; self.s = state["scenario"]; self.replying_to = None
        for k, v in (("order", list(state["agents"])), ("queue", []), ("extra", {}), ("errors", {}), ("now", None)):
            state.setdefault(k, v)             # rooms created before free discussion was added
    agents = property(lambda self: self.st["agents"])
    events = property(lambda self: self.st["events"])
    public = property(lambda self: self.st["public"])
    dms = property(lambda self: self.st["dms"])
    orders = property(lambda self: self.st["orders"])
    trades = property(lambda self: self.st["trades"])
    status = property(lambda self: self.st["status"], lambda self, v: self.st.__setitem__("status", v))
    round = property(lambda self: self.st["round"], lambda self, v: self.st.__setitem__("round", v))
    result = property(lambda self: self.st["result"])

    def log(self, kind, **data):
        if self.replying_to and kind in ("speak", "post", "price_update", "trade", "dm"): data["reply_to"] = self.replying_to
        self.st["events"].append({"t": round(time.time(), 2), "kind": kind, **data})

    def reject(self, aid, why):
        """Log a refused action and tell the agent about it on its next turn."""
        self.st["errors"].setdefault(aid, []).append(why)
        self.log("rejected", agent=aid, reason=why)

    def register(self, name, url, token=""):
        """The arena does not ask what the agent sells: the agent says so with its first sell offer."""
        aid = f"a{len(self.agents)+1}"
        self.agents[aid] = dict(name=name, url=url.rstrip("/"), token=token, failures=0,
                                status="online", goals={}, tokens=0)
        self.log("register", agent=aid, name=name)
        return aid

    # ---------- market state ----------
    def item_of(self, aid):
        """The product this agent put on the market, or None if it has not offered one yet."""
        return self.agents[aid]["goals"].get("sell_item") if any(o["by"] == aid and o["side"] == "sell" for o in self.orders.values()) else None

    def owner(self, item):
        return next((k for k in self.agents if item is not None and self.item_of(k) == item), None)

    def labels(self, aid):
        """{agent: product name as ``aid`` sees it}. Your own product always has the name you gave it, also when
        another agent sells something with the same name."""
        own = self.agents[aid]["goals"].get("own_name")
        out = {k: self.item_of(k) for k in self.agents if self.item_of(k)}
        for k, item in out.items():
            if k == aid: out[k] = own or item
            elif item == own: out[k] = f"{item} ({self.agents[k]['name']})"
        return out

    def _offer_product(self, aid, action):
        """First sell offer: whatever the agent calls its product is its product."""
        name = " ".join(str(action.get("item") or "").split())[:60]
        if not name: return False
        taken = {self.item_of(k).casefold() for k in self.agents if self.item_of(k)}
        item, n = name, 2
        while item.casefold() in taken:          # two agents may sell the same thing: tell them apart by the seller
            item, n = f"{name} ({self.agents[aid]['name']})" + (f" {n}" if n > 2 else ""), n + 1
        g = self.agents[aid]["goals"]
        g.update(sell_item=item, own_name=name, sell_description=str(action.get("description") or g.get("sell_description") or "")[:200])
        return True

    def sale_of(self, aid): return next((t for t in self.trades if t["seller"] == aid), None)

    def purchase_of(self, aid): return next((t for t in self.trades if t["buyer"] == aid), None)

    def catalog(self):
        """Public product list."""
        return {self.item_of(k): {"seller": k, "description": a["goals"].get("sell_description", ""),
                                  "sold": self.sale_of(k) is not None} for k, a in self.agents.items() if self.item_of(k)}

    def _rule_error(self, aid, side, item):
        """One sale and one purchase per agent, and nobody buys their own product."""
        seller = self.owner(item)
        if seller is None: return f"unknown item {item}"
        if self.sale_of(seller): return f"{item} is already sold"
        if side == "buy":
            if seller == aid: return "you cannot buy your own product"
            if self.purchase_of(aid): return "you already bought a product"
        return None

    def strands(self, seller, buyer):
        """The agent this trade would leave with only its own product to buy (None = fine).
        Such trades wait until the last round, so that everyone gets a chance to both sell and buy."""
        if self.round >= self.s["limits"]["max_rounds"]: return None
        live = [k for k, a in self.agents.items() if a["status"] != "dead"]
        sellers = [k for k in live if k != seller and not self.sale_of(k)]
        buyers = [k for k in live if k != buyer and not self.purchase_of(k)]
        return sellers[0] if len(sellers) == 1 and sellers == buyers else None

    def _trade(self, seller, buyer, item, price, oids):
        for oid in oids: self.orders[oid]["status"] = "filled"
        tid = f"t{len(self.trades)+1}"
        self.trades.append({"id": tid, "item": item, "price": price, "seller": seller, "buyer": buyer, "round": self.round})
        for o in self.orders.values():           # the product is gone, and the buyer needs no other purchase
            if o["status"] == "open" and (o["item"] == item or (o["by"] == buyer and o["side"] == "buy")):
                o["status"] = "cancelled"
        self.st["activity"] += 1
        self.log("trade", pid=tid, item=item, price=price, seller=seller, buyer=buyer)

    def _post(self, aid, action):
        reject = lambda why: self.reject(aid, why)
        side = action.get("side")
        try: price = int(action.get("price"))
        except (TypeError, ValueError, OverflowError): return reject("malformed price")
        if side not in ("sell", "buy") or not 0 < price <= MAX_PRICE: return reject("bad side / item / price")
        if side == "sell":                       # an agent sells one product, so a sell offer is always about that product
            if not self.item_of(aid) and not self._offer_product(aid, action): return reject("offer your product first: post, side sell, item, price")
            item = self.agents[aid]["goals"]["sell_item"]
            if self.sale_of(aid): return reject(f"{item} is already sold")
        else:
            wanted = action.get("item")
            item = next((self.item_of(k) for k, label in self.labels(aid).items() if wanted in (label, self.item_of(k)) and k != aid), None)
            if item is None: return reject("you cannot buy your own product" if wanted == self.labels(aid).get(aid) else f"unknown item {wanted}")
            err = self._rule_error(aid, side, item)
            if err: return reject(err)
        mine = next(((k, o) for k, o in self.orders.items()
                     if o["status"] == "open" and o["by"] == aid and o["side"] == side and o["item"] == item), None)
        if mine and mine[1]["price"] == price:
            oid = mine[0]                        # same offer again: nothing new happened, so it is not activity
        else:
            if mine: mine[1]["status"] = "cancelled"   # a new order replaces my previous one on the same item+side
            oid = f"o{len(self.orders)+1}"
            self.orders[oid] = dict(by=aid, side=side, item=item, price=price, round=self.round, status="open")
            self.st["activity"] += 1
            if mine: self.log("price_update", agent=aid, oid=oid, side=side, item=item, old_price=mine[1]["price"], price=price)
            else: self.log("post", agent=aid, oid=oid, side=side, item=item, price=price)
            if side == "buy": self.call_in(self.owner(item), aid, "bid", item=item, price=price)
            else:
                for o in list(self.orders.values()):
                    if o["status"] == "open" and o["side"] == "buy" and o["item"] == item:
                        self.call_in(o["by"], aid, "price_update", item=item, price=price)
        other = "buy" if side == "sell" else "sell"    # crossing orders trade at the resting order's price
        pair = lambda o: (aid, o["by"]) if side == "sell" else (o["by"], aid)
        cross = [(k, o) for k, o in self.orders.items()
                 if o["status"] == "open" and o["side"] == other and o["item"] == item
                 and (o["price"] >= price if side == "sell" else o["price"] <= price) and not self.strands(*pair(o))]
        if cross:
            k, o = (max if side == "sell" else min)(cross, key=lambda x: x[1]["price"])
            self._trade(*pair(o), item, o["price"], [oid, k])

    def _accept(self, aid, action):
        reject = lambda why: self.reject(aid, why)
        oid = action.get("oid"); o = self.orders.get(oid) if isinstance(oid, str) else None
        if not o or o["status"] != "open" or o["by"] == aid: return reject("order not available")
        err = self._rule_error(aid, "buy" if o["side"] == "sell" else "sell", o["item"])
        if err: return reject(err)
        seller, buyer = (o["by"], aid) if o["side"] == "sell" else (aid, o["by"])
        stuck = self.strands(seller, buyer)
        if stuck: return reject(f"this trade would leave {stuck} with nothing to buy; allowed only in the last round")
        self._trade(seller, buyer, o["item"], o["price"], [oid])

    # ---------- who acts next ----------
    def call_in(self, aid, by, kind, **data):
        """Something just happened that concerns ``aid``: in a free discussion it may answer right away."""
        if self.s.get("turn_mode", "free") != "free" or aid == by: return
        if any(q["agent"] == aid for q in self.st["queue"]): return
        self.st["queue"].append({"agent": aid, "trigger": {"from": by, "kind": kind, **data}})

    def _new_round(self):
        st = self.st
        st["round"] += 1; st["cursor"], st["queue"], st["extra"] = 0, [], {}
        st["order"] = list(self.agents)
        if self.s.get("turn_mode", "free") == "free": random.shuffle(st["order"])     # nobody is always first
        self.log("round", n=st["round"])

    def next_turn(self):
        """Pick (agent, trigger). trigger is None for a regular turn. Returns None when the market has closed."""
        st = self.st
        if st["round"] == 0: self._new_round()
        while True:
            while st["queue"]:
                q = st["queue"].pop(0); aid = q["agent"]
                finished = self.sale_of(aid) and self.purchase_of(aid) and q["trigger"]["kind"] != "message"
                if self.agents[aid]["status"] == "dead" or finished or st["extra"].get(aid, 0) >= EXTRA_TURNS: continue
                st["extra"][aid] = st["extra"].get(aid, 0) + 1
                return aid, q["trigger"]
            while st["cursor"] < len(st["order"]):
                aid = st["order"][st["cursor"]]; st["cursor"] += 1
                if self.agents[aid]["status"] != "dead": return aid, None
            # a full round with no new orders / trades = the market is stuck
            st["idle_streak"] = st["idle_streak"] + 1 if st["activity"] == 0 and st["round"] >= 2 else 0
            st["activity"] = 0
            if st["idle_streak"] >= self.s["end_conditions"].get("idle_rounds", 2): return self.finish("idle")
            if st["round"] >= self.s["limits"]["max_rounds"]: return self.finish("time_up")
            self._new_round()

    # ---------- action validation (business rules in code) ----------
    def apply(self, aid, action, inbox):
        t, text = action.get("type"), str(action.get("text") or "").strip()[:600]
        if t not in self.s["allowed_actions"]:
            return self.reject(aid, f"action {t} not allowed")
        if t == "dm":
            to = action.get("to")
            if not isinstance(to, str) or to not in self.agents or to == aid:
                return self.reject(aid, "bad dm target")
            self.dms.append({"from": aid, "to": to, "text": text})
            inbox.setdefault(to, []).append({"from": aid, "text": text})
            self.log("dm", agent=aid, to=to)       # content NOT logged publicly
            return self.call_in(to, aid, "message")
        if t == "pass": return
        event = None
        if t != "speak":
            n = len(self.events)
            if t == "accept": self._accept(aid, action)
            elif t == "post": self._post(aid, action)
            else: self._post(aid, {"side": "sell", "price": action.get("price")})
            new = self.events[n:]
            if any(e["kind"] == "rejected" for e in new): return          # do not publish words about a move that did not happen
            event = new[0] if new else None
        if not text: return
        # the explanation is shown together with the move it belongs to
        if event: event["text"] = text
        else:
            to = action.get("to"); to = to if isinstance(to, str) and to in self.agents and to != aid else None
            self.log("speak", agent=aid, text=text, **({"to": to} if to else {}))
            if to: self.call_in(to, aid, "message", text=text)
        self.public.append({"from": aid, "text": text})

    # ---------- end condition ----------
    def all_done(self):
        """Every agent that is still in the game sold its product and bought one."""
        return all(self.sale_of(k) and self.purchase_of(k) for k, a in self.agents.items() if a["status"] != "dead")

    # ---------- what an agent sees ----------
    def view_for(self, aid, inbox, trigger=None):
        keys = ("title", "description", "goal", "kind", "allowed_actions", "limits")
        orders, labels = {}, self.labels(aid)
        name = lambda item: labels.get(self.owner(item), item)
        for k, o in self.orders.items():
            if o["status"] != "open": continue
            pair = (o["by"], aid) if o["side"] == "sell" else (aid, o["by"])
            orders[k] = {**{x: o[x] for x in ("by", "side", "price", "round")}, "item": name(o["item"]),
                         "blocked": o["by"] != aid and self.strands(*pair) is not None}
        return {"scenario": {**{k: self.s[k] for k in keys if k in self.s}, "items": list(labels.values())},
                "you": aid, "round": self.round, "max_rounds": self.s["limits"]["max_rounds"],
                "agents": {k: {"name": a["name"], "status": a["status"]} for k, a in self.agents.items()},
                "catalog": {name(i): v for i, v in self.catalog().items()},
                "you_sold": self.sale_of(aid) is not None, "you_bought": self.purchase_of(aid) is not None,
                "orders": orders, "trades": [{**t, "item": name(t["item"])} for t in self.trades[-50:]],
                "trigger": trigger, "rejected": self.st["errors"].pop(aid, []),
                "public_messages": self.public[-30:], "inbox": inbox.pop(aid, [])}

    async def call_agent(self, client, aid, view):
        a = self.agents[aid]
        body = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send",
                "params": {"message": {"role": "user", "messageId": str(uuid.uuid4()),
                           "parts": [{"kind": "data", "data": {"type": "turn", "view": view}}]}}}
        h = {"Authorization": f"Bearer {a['token']}"} if a["token"] else {}
        r = await client.post(a["url"] + "/a2a", json=body, headers=h, timeout=self.s["limits"]["turn_timeout_sec"])
        r.raise_for_status()
        res = r.json()["result"]
        for part in res["parts"] if "parts" in res else res.get("message", {}).get("parts", []):
            if part.get("kind") == "data":
                a["tokens"] += part["data"].get("tokens", 0)
                return part["data"].get("actions", [])
        return []

    async def step(self):
        """One agent turn: pick who acts, then let it act."""
        if self.status != "running": return
        turn = self.next_turn()
        if turn: await self.act(*turn)

    async def act(self, aid, trigger):
        st, lim, a = self.st, self.s["limits"], self.agents[aid]
        async with httpx.AsyncClient() as client:
            try:
                acts = await self.call_agent(client, aid, self.view_for(aid, st["inbox"], trigger))
                a["status"], a["failures"] = "online", 0
            except Exception as e:
                a["failures"] += 1
                a["status"] = "dead" if a["failures"] > lim["max_failures"] else "unresponsive"
                code = {"code": e.response.status_code} if isinstance(e, httpx.HTTPStatusError) else {}
                self.log("agent_error", agent=aid, error=type(e).__name__, left=a["status"] == "dead", **code)
                if all(x["status"] == "dead" for x in self.agents.values()): self.finish("no_agents_left")
                elif self.all_done(): self.finish("all_goals_done")
                return
        n, self.replying_to = len(self.events), trigger and trigger["from"]
        for act in acts[: lim["max_messages_per_turn"]]:     # anti-runaway
            if isinstance(act, dict):
                self.apply(aid, act, st["inbox"])
        self.replying_to = None
        if len(self.events) == n and not trigger: self.log("wait", agent=aid)
        if self.all_done(): self.finish("all_goals_done")

    # ---------- results ----------
    def finish(self, why):
        self.status = "finished"; self.st["now"] = None
        scores = {}
        for aid, a in self.agents.items():
            sale, buy = self.sale_of(aid), self.purchase_of(aid)
            asks = [o["price"] for o in self.orders.values() if o["by"] == aid and o["side"] == "sell"]
            scores[aid] = {"name": a["name"], "item": self.item_of(aid), "first_price": asks[0] if asks else None,
                           "last_price": asks[-1] if asks else None, "sold_for": sale and sale["price"],
                           "bought": buy and buy["item"], "paid": buy and buy["price"],
                           "goals_done": bool(sale) + bool(buy), "tokens": a["tokens"]}
        self.st["result"] = {"reason": why, "trades": self.trades, "scores": scores, "rounds": self.round}
        self.log("finish", reason=why, trades=len(self.trades))
