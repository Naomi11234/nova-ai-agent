"""Discussion engine: rules are enforced HERE, never trusted to an LLM.

Scenario kinds (``scenario["kind"]``):
  allocation  split ``total_budget`` over ``categories`` (propose/vote, majority)   [default]
  choice      pick one of ``options`` (propose/vote, majority)
  market      open market over ``items``: agents post asks/bids or accept open orders
"""
import json, time, uuid, secrets, string
import httpx

KINDS = ("allocation", "choice", "market")


def new_room(scenario, group=""):
    alpha = string.ascii_uppercase + string.digits
    return {"code": "".join(secrets.choice(alpha) for _ in range(6)), "admin_key": secrets.token_urlsafe(12),
            "group": group, "scenario": scenario, "agents": {}, "events": [], "public": [], "dms": [], "proposals": {},
            "orders": {}, "trades": [], "done": {}, "activity": 0, "idle_streak": 0,
            "status": "lobby", "round": 0, "cursor": 0, "inbox": {}, "result": None, "lock_until": 0, "created": time.time()}


class Arena:
    """Wraps a serialisable room-state dict. One call to step() = one agent turn (serverless friendly)."""
    def __init__(self, state):
        self.st = state; self.s = state["scenario"]
        for k, v in (("orders", {}), ("trades", []), ("done", {}), ("activity", 0), ("idle_streak", 0), ("group", "")):
            state.setdefault(k, v)             # rooms created by older versions
    agents = property(lambda self: self.st["agents"])
    events = property(lambda self: self.st["events"])
    public = property(lambda self: self.st["public"])
    dms = property(lambda self: self.st["dms"])
    proposals = property(lambda self: self.st["proposals"])
    orders = property(lambda self: self.st["orders"])
    trades = property(lambda self: self.st["trades"])
    kind = property(lambda self: self.s.get("kind", "allocation"))
    status = property(lambda self: self.st["status"], lambda self, v: self.st.__setitem__("status", v))
    round = property(lambda self: self.st["round"], lambda self, v: self.st.__setitem__("round", v))
    result = property(lambda self: self.st["result"])

    def log(self, kind, **data):
        self.st["events"].append({"t": round(time.time(), 2), "kind": kind, **data})

    def register(self, name, url, token="", goals=None):
        aid = f"a{len(self.agents)+1}"
        self.agents[aid] = dict(name=name, url=url.rstrip("/"), token=token, failures=0,
                                status="online", goals=goals or {}, tokens=0)
        self.log("register", agent=aid, name=name)
        return aid

    def goals(self, aid):
        return self.agents[aid].get("goals") or {}

    # ---------- market helpers ----------
    def _limit_error(self, aid, side, item, price):
        """Engine-side red lines for a market action, from the goals the student declared at registration."""
        g = self.goals(aid)
        if g.get("sell") is None and g.get("buy") is None:
            return None                                       # nothing declared -> nothing to enforce
        book = g.get(side) or {}
        if item not in book:
            return f"{item} is not in your declared {side} list"
        if item in self.st["done"].get(aid, {}).get(side, []):
            return f"already traded {item}"
        if side == "sell" and price < book[item]:
            return f"price below your minimum for {item}"
        if side == "buy" and price > book[item]:
            return f"price above your maximum for {item}"
        return None

    def _trade(self, seller, buyer, item, price, oids):
        for oid in oids:
            if oid: self.orders[oid]["status"] = "filled"
        tid = f"t{len(self.trades)+1}"
        self.trades.append({"id": tid, "item": item, "price": price, "seller": seller, "buyer": buyer, "round": self.round})
        for aid, side in ((seller, "sell"), (buyer, "buy")):
            if self.goals(aid).get(side) is not None:
                self.st["done"].setdefault(aid, {}).setdefault(side, []).append(item)
                for o in self.orders.values():                # an item is traded once: pull its other open orders
                    if o["status"] == "open" and o["by"] == aid and o["side"] == side and o["item"] == item:
                        o["status"] = "cancelled"
        self.st["activity"] += 1
        self.log("trade", pid=tid, item=item, price=price, seller=seller, buyer=buyer)

    def _apply_market(self, aid, action, t):
        if t == "post":
            side, item = action.get("side"), action.get("item")
            try: price = int(action.get("price"))
            except Exception: return self.log("rejected", agent=aid, reason="malformed price")
            if side not in ("sell", "buy") or item not in self.s["items"] or price <= 0:
                return self.log("rejected", agent=aid, reason="bad side / item / price")
            err = self._limit_error(aid, side, item, price)
            if err: return self.log("rejected", agent=aid, reason=err)
            for o in self.orders.values():                    # a new order replaces my previous one on the same item+side
                if o["status"] == "open" and o["by"] == aid and o["side"] == side and o["item"] == item:
                    o["status"] = "cancelled"
            oid = f"o{len(self.orders)+1}"
            self.orders[oid] = dict(by=aid, side=side, item=item, price=price, round=self.round, status="open")
            self.st["activity"] += 1
            self.log("post", agent=aid, oid=oid, side=side, item=item, price=price)
            other = "buy" if side == "sell" else "sell"       # crossing orders trade at the resting order's price
            cross = [(k, o) for k, o in self.orders.items()
                     if o["status"] == "open" and o["side"] == other and o["item"] == item and o["by"] != aid
                     and (o["price"] >= price if side == "sell" else o["price"] <= price)]
            if cross:
                k, o = max(cross, key=lambda x: x[1]["price"]) if side == "sell" else min(cross, key=lambda x: x[1]["price"])
                s, b = (aid, o["by"]) if side == "sell" else (o["by"], aid)
                self._trade(s, b, item, o["price"], [oid, k])
        elif t == "accept":
            oid = action.get("oid"); o = self.orders.get(oid)
            if not o or o["status"] != "open" or o["by"] == aid:
                return self.log("rejected", agent=aid, reason="order not available")
            mine = "buy" if o["side"] == "sell" else "sell"
            err = self._limit_error(aid, mine, o["item"], o["price"])
            if err: return self.log("rejected", agent=aid, reason=err)
            s, b = (o["by"], aid) if o["side"] == "sell" else (aid, o["by"])
            self._trade(s, b, o["item"], o["price"], [oid])

    # ---------- action validation (business rules in code) ----------
    def apply(self, aid, action, inbox):
        t = action.get("type")
        if t not in self.s["allowed_actions"]:
            return self.log("rejected", agent=aid, reason=f"action {t} not allowed")
        if t == "speak":
            m = {"from": aid, "text": str(action.get("text", ""))[:600]}
            self.public.append(m); self.log("speak", agent=aid, text=m["text"])
        elif t == "dm":
            to = action.get("to")
            if to not in self.agents or to == aid:
                return self.log("rejected", agent=aid, reason="bad dm target")
            text = str(action.get("text", ""))[:600]
            self.dms.append({"from": aid, "to": to, "text": text})
            inbox.setdefault(to, []).append({"from": aid, "text": text})
            self.log("dm", agent=aid, to=to)       # content NOT logged publicly
        elif t in ("post", "accept") and self.kind == "market":
            self._apply_market(aid, action, t)
        elif t == "propose":
            if self.kind == "choice":
                opt = action.get("option")
                if opt not in self.s["options"]:
                    return self.log("rejected", agent=aid, reason="unknown option")
                if opt in self.goals(aid).get("blocked", []):
                    return self.log("rejected", agent=aid, reason="option violates your red line")
                pid = f"p{len(self.proposals)+1}"
                self.proposals[pid] = dict(by=aid, option=opt, votes={aid: True}, round=self.round)
                return self.log("propose", agent=aid, pid=pid, option=opt)
            alloc = action.get("allocation", {})
            cats = self.s["categories"]
            try:
                alloc = {c: int(alloc[c]) for c in cats}
            except Exception:
                return self.log("rejected", agent=aid, reason="malformed allocation")
            if sum(alloc.values()) != self.s["total_budget"] or min(alloc.values()) < 0:
                return self.log("rejected", agent=aid, reason="allocation must sum to total budget")
            pid = f"p{len(self.proposals)+1}"
            self.proposals[pid] = dict(by=aid, allocation=alloc, votes={aid: True}, round=self.round)
            self.log("propose", agent=aid, pid=pid, allocation=alloc)
        elif t == "vote":
            p = self.proposals.get(action.get("pid"))
            if not p:
                return self.log("rejected", agent=aid, reason="unknown proposal")
            approve = bool(action.get("approve"))
            if approve and self.kind == "choice" and p.get("option") in self.goals(aid).get("blocked", []):
                approve = False; self.log("guard", agent=aid, reason="approve on a red-line option forced to reject")
            p["votes"][aid] = approve
            self.log("vote", agent=aid, pid=action["pid"], approve=approve)

    # ---------- end conditions ----------
    def check_end(self):
        if self.kind == "market":
            declared = any(a["goals"].get("sell") is not None or a["goals"].get("buy") is not None for a in self.agents.values())
            if declared and self.market_remaining() == 0:
                return "all", "all_goals_done"
            return None, None
        n = len(self.agents); need = self.s["end_conditions"]["threshold"]
        for pid, p in self.proposals.items():
            yes = sum(1 for v in p["votes"].values() if v)
            if yes / n >= need:
                return pid, "majority"
        return None, None

    def market_remaining(self):
        rem = 0
        for aid, a in self.agents.items():
            d = self.st["done"].get(aid, {})
            for side in ("sell", "buy"):
                rem += len([i for i in (a["goals"].get(side) or {}) if i not in d.get(side, [])])
        return rem

    def resolve_timeout(self):
        if self.kind == "market":
            return None, "time_up"
        if not self.proposals:
            return None, "no_proposals"
        pid = max(self.proposals, key=lambda k: sum(self.proposals[k]["votes"].values()))
        return pid, "tie_break_most_supported"

    # ---------- what an agent sees ----------
    def view_for(self, aid, inbox):
        keys = ("title", "description", "goal", "kind", "total_budget", "categories", "items", "options", "allowed_actions", "limits")
        view = {"scenario": {k: self.s[k] for k in keys if k in self.s},
                "you": aid, "round": self.round, "max_rounds": self.s["limits"]["max_rounds"],
                "agents": {k: {"name": a["name"], "status": a["status"]} for k, a in self.agents.items()},
                "public_messages": self.public[-30:],
                "proposals": {k: {x: p.get(x) for x in ("by", "allocation", "option", "votes") if x in p} for k, p in self.proposals.items()},
                "inbox": inbox.pop(aid, [])}
        if self.kind == "market":
            view["orders"] = {k: {x: o[x] for x in ("by", "side", "item", "price")} for k, o in self.orders.items() if o["status"] == "open"}
            view["trades"] = self.trades[-50:]
        return view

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
        """Execute exactly one agent turn, then advance cursor / round / end-conditions."""
        st, lim = self.st, self.s["limits"]
        if st["status"] != "running":
            return
        ids = list(self.agents)
        if st["round"] == 0:
            st["round"], st["cursor"] = 1, 0; self.log("round", n=1)
        if st["cursor"] >= len(ids):
            if self.kind == "market":                       # a full round with no orders/trades = market is stuck
                st["idle_streak"] = st["idle_streak"] + 1 if st["activity"] == 0 and st["round"] >= 2 else 0
                st["activity"] = 0
                if st["idle_streak"] >= self.s.get("end_conditions", {}).get("idle_rounds", 2):
                    return self.finish(None, "idle")
            st["round"] += 1; st["cursor"] = 0
            if st["round"] > lim["max_rounds"]:
                return self.finish(*self.resolve_timeout())
            self.log("round", n=st["round"])
        aid = ids[st["cursor"]]; st["cursor"] += 1
        a = self.agents[aid]
        if a["status"] == "dead":
            return
        async with httpx.AsyncClient() as client:
            try:
                acts = await self.call_agent(client, aid, self.view_for(aid, st["inbox"]))
                a["status"], a["failures"] = "online", 0
            except Exception as e:
                a["failures"] += 1
                a["status"] = "dead" if a["failures"] > lim["max_failures"] else "unresponsive"
                return self.log("agent_error", agent=aid, error=type(e).__name__)
        for act in acts[: lim["max_messages_per_turn"]]:     # anti-runaway
            if isinstance(act, dict):
                self.apply(aid, act, st["inbox"])
        pid, why = self.check_end()
        if why:
            self.finish(pid, why)

    # ---------- results ----------
    def finish(self, pid, why):
        self.status = "finished"
        if self.kind == "market":
            res = self._result_market(why)
        elif self.kind == "choice":
            res = self._result_choice(pid, why)
        else:
            res = self._result_allocation(pid, why)
        self.st["result"] = res
        self.log("finish", **res)
        return res

    def _result_allocation(self, pid, why):
        alloc = self.proposals[pid]["allocation"] if pid else None
        scores = {}
        for aid, a in self.agents.items():
            g = a["goals"]
            if alloc and g.get("priorities"):
                tot = sum(g["priorities"].values()) or 1
                u = sum(g["priorities"].get(c, 0) / tot * (alloc[c] / self.s["total_budget"]) for c in alloc)
                ok = all(alloc[c] >= v for c, v in g.get("minimums", {}).items())
                scores[aid] = {"name": a["name"], "utility": round(u, 3), "red_lines_respected": ok, "tokens": a["tokens"]}
        return {"winner_proposal": pid, "reason": why, "allocation": alloc,
                "votes": self.proposals[pid]["votes"] if pid else {}, "scores": scores, "rounds": self.round}

    def _result_choice(self, pid, why):
        opt = self.proposals[pid]["option"] if pid else None
        scores = {}
        for aid, a in self.agents.items():
            g = a["goals"]
            if opt and g.get("preferences"):
                top = max(g["preferences"].values()) or 1
                scores[aid] = {"name": a["name"], "utility": round(g["preferences"].get(opt, 0) / top, 3),
                               "red_lines_respected": opt not in g.get("blocked", []), "tokens": a["tokens"]}
        return {"winner_proposal": pid, "reason": why, "option": opt,
                "votes": self.proposals[pid]["votes"] if pid else {}, "scores": scores, "rounds": self.round}

    def _result_market(self, why):
        scores = {}
        for aid, a in self.agents.items():
            g, surplus, n = a["goals"], 0, 0
            for t in self.trades:
                if t["seller"] == aid:
                    n += 1; surplus += t["price"] - (g.get("sell") or {}).get(t["item"], t["price"])
                if t["buyer"] == aid:
                    n += 1; surplus += (g.get("buy") or {}).get(t["item"], t["price"]) - t["price"]
            d = self.st["done"].get(aid, {})
            open_goals = [f"{s}:{i}" for s in ("sell", "buy") for i in (g.get(s) or {}) if i not in d.get(s, [])]
            scores[aid] = {"name": a["name"], "surplus": surplus, "trades": n, "unfilled": open_goals,
                           "red_lines_respected": surplus >= 0, "tokens": a["tokens"]}
        return {"winner_proposal": None, "reason": why, "trades": self.trades, "scores": scores,
                "open_orders": sum(1 for o in self.orders.values() if o["status"] == "open"), "rounds": self.round}
