"""Discussion engine: rules are enforced HERE, never trusted to an LLM."""
import asyncio, json, time, uuid
import httpx

class Arena:
    def __init__(self, scenario):
        self.s = scenario
        self.agents = {}          # id -> {name,url,token,failures,status,goals}
        self.events = []          # event log (also feeds dashboard + replay)
        self.public = []          # public messages
        self.dms = []             # private messages (content visible only to the pair)
        self.proposals = {}       # pid -> {by, alloc, votes}
        self.status = "lobby"
        self.round = 0
        self.result = None
        self.started_at = None

    def log(self, kind, **data):
        self.events.append({"t": round(time.time(), 2), "kind": kind, **data})

    def register(self, name, url, token="", goals=None):
        aid = f"a{len(self.agents)+1}"
        self.agents[aid] = dict(name=name, url=url.rstrip("/"), token=token, failures=0,
                                status="online", goals=goals or {}, tokens=0)
        self.log("register", agent=aid, name=name)
        return aid

    # ---------- action validation (business rules in code) ----------
    def apply(self, aid, action, inbox):
        t, lim = action.get("type"), self.s["limits"]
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
        elif t == "propose":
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
            p["votes"][aid] = bool(action.get("approve"))
            self.log("vote", agent=aid, pid=action["pid"], approve=p["votes"][aid])

    def check_end(self):
        n = len(self.agents); need = self.s["end_conditions"]["threshold"]
        for pid, p in self.proposals.items():
            yes = sum(1 for v in p["votes"].values() if v)
            if yes / n >= need:
                return pid, "majority"
        return None, None

    def resolve_timeout(self):
        if not self.proposals:
            return None, "no_proposals"
        pid = max(self.proposals, key=lambda k: sum(self.proposals[k]["votes"].values()))
        return pid, "tie_break_most_supported"

    def view_for(self, aid, inbox):
        return {"scenario": {k: self.s[k] for k in ("title", "description", "goal", "total_budget", "categories", "allowed_actions", "limits")},
                "you": aid, "round": self.round, "max_rounds": self.s["limits"]["max_rounds"],
                "agents": {k: {"name": a["name"], "status": a["status"]} for k, a in self.agents.items()},
                "public_messages": self.public[-30:],
                "proposals": {k: {"by": p["by"], "allocation": p["allocation"], "votes": p["votes"]} for k, p in self.proposals.items()},
                "inbox": inbox.pop(aid, [])}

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

    async def run(self):
        self.status, self.started_at = "running", time.time()
        self.log("start")
        inbox, lim = {}, self.s["limits"]
        async with httpx.AsyncClient() as client:
            for self.round in range(1, lim["max_rounds"] + 1):
                self.log("round", n=self.round)
                for aid, a in self.agents.items():
                    if a["status"] == "dead":
                        continue
                    try:
                        acts = await self.call_agent(client, aid, self.view_for(aid, inbox))
                        a["status"], a["failures"] = "online", 0
                    except Exception as e:
                        a["failures"] += 1
                        a["status"] = "dead" if a["failures"] > lim["max_failures"] else "unresponsive"
                        self.log("agent_error", agent=aid, error=type(e).__name__)
                        continue
                    for act in acts[: lim["max_messages_per_turn"]]:   # anti-runaway
                        self.apply(aid, act, inbox)
                    pid, why = self.check_end()
                    if pid:
                        return self.finish(pid, why)
        pid, why = self.resolve_timeout()
        return self.finish(pid, why)

    def finish(self, pid, why):
        self.status = "finished"
        alloc = self.proposals[pid]["allocation"] if pid else None
        scores = {}
        for aid, a in self.agents.items():
            g = a["goals"]
            if alloc and g.get("priorities"):
                tot = sum(g["priorities"].values()) or 1
                u = sum(g["priorities"].get(c, 0) / tot * (alloc[c] / self.s["total_budget"]) for c in alloc)
                ok = all(alloc[c] >= v for c, v in g.get("minimums", {}).items())
                scores[aid] = {"name": a["name"], "utility": round(u, 3), "red_lines_respected": ok, "tokens": a["tokens"]}
        self.result = {"winner_proposal": pid, "reason": why, "allocation": alloc,
                       "votes": self.proposals[pid]["votes"] if pid else {}, "scores": scores, "rounds": self.round}
        self.log("finish", **self.result)
        return self.result
