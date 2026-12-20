"""Reference student agent: A2A server + policy guard + (optional) LLM brain.
Supports scenario kinds allocation / choice / market. Without ANTHROPIC_API_KEY it uses a
deterministic heuristic brain so tests are free.

Students: copy this file, keep the A2A endpoints, and replace the brains / guard with your own."""
import json, os, re
from fastapi import FastAPI, Header, HTTPException


def extract_json(text):
    """LLMs often wrap JSON in ```fences``` or add prose: pull out the first JSON list."""
    text = re.sub(r"```(?:json)?", "", text)
    i, j = text.find("["), text.rfind("]")
    if i < 0 or j < i: raise ValueError("no JSON list in LLM output")
    return json.loads(text[i:j + 1])


def build_agent(config: dict, name: str, token: str = ""):
    app = FastAPI(title=name)

    card = {"name": name, "description": "Student negotiation agent", "version": "1.0",
            "protocolVersion": "0.3.0", "capabilities": {"streaming": False},
            "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
            "skills": [{"id": "negotiate", "name": "Negotiate", "tags": ["negotiation"]}],
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}}

    @app.get("/.well-known/agent-card.json")
    def agent_card(): return card

    # ---------- policy guard: code enforces red lines, whatever the brain says ----------
    def guard(actions, view):
        kind = view["scenario"].get("kind", "allocation")
        out = []
        for a in actions:
            if not isinstance(a, dict) or "type" not in a: continue
            if kind == "allocation":
                mins = config.get("minimums", {})
                if a["type"] == "propose" and any(a.get("allocation", {}).get(c, 0) < m for c, m in mins.items()): continue
                if a["type"] == "vote" and a.get("approve"):
                    p = view["proposals"].get(a.get("pid"))
                    if p and any(p["allocation"].get(c, 0) < m for c, m in mins.items()): a = {**a, "approve": False}
            elif kind == "choice":
                blocked = config.get("blocked", [])
                if a["type"] == "propose" and a.get("option") in blocked: continue
                if a["type"] == "vote" and a.get("approve"):
                    p = view["proposals"].get(a.get("pid"))
                    if p and p.get("option") in blocked: a = {**a, "approve": False}
            elif kind == "market":
                sell, buy = config.get("sell", {}), config.get("buy", {})
                if a["type"] == "post":
                    book = sell if a.get("side") == "sell" else buy if a.get("side") == "buy" else {}
                    lim, price = book.get(a.get("item")), a.get("price")
                    if lim is None or not isinstance(price, (int, float)): continue
                    if (a["side"] == "sell" and price < lim) or (a["side"] == "buy" and price > lim): continue
                if a["type"] == "accept":
                    o = view.get("orders", {}).get(a.get("oid"))
                    if not o: continue
                    lim = (buy if o["side"] == "sell" else sell).get(o["item"])
                    if lim is None or (o["side"] == "sell" and o["price"] > lim) or (o["side"] == "buy" and o["price"] < lim): continue
            if a["type"] in ("speak", "dm"):
                secret = config.get("secret_goal")
                if secret and secret in a.get("text", ""): continue              # leak guard
            out.append(a)
        return out

    # ---------- brains (heuristic, free, deterministic) ----------
    def brain_allocation(view):
        cats, total, me = view["scenario"]["categories"], view["scenario"]["total_budget"], view["you"]
        w, mins = config["priorities"], config.get("minimums", {})
        flex = config.get("flexibility", 0.5)
        acts = []
        def utility(al):
            s = sum(w.values()) or 1
            return sum(w.get(c, 0) / s * al[c] / total for c in cats)
        def acceptable(al): return all(al[c] >= m for c, m in mins.items())
        rest = total - sum(mins.get(c, 0) for c in cats)
        s = sum(w.values()) or 1
        mine = {c: mins.get(c, 0) + rest * w.get(c, 0) / s for c in cats}
        eq = {c: total / len(cats) for c in cats}
        al = {c: int((1 - flex) * mine[c] + flex * eq[c]) for c in cats}
        for c in cats: al[c] = max(al[c], mins.get(c, 0))
        diff = total - sum(al.values()); top = max(cats, key=lambda c: w.get(c, 0)); al[top] += diff
        if view["round"] == 1:
            acts.append({"type": "speak", "text": f"{name}: I care most about {top}. Looking for a fair split."})
        for pid, p in view["proposals"].items():
            if me not in p["votes"]:
                ok = acceptable(p["allocation"]) and utility(p["allocation"]) >= utility(al) - 0.12 * (flex + 0.3)
                acts.append({"type": "vote", "pid": pid, "approve": ok})
        if not any(p["by"] == me for p in view["proposals"].values()) or view["round"] % 3 == 0:
            acts.append({"type": "propose", "allocation": al})
        return acts

    def brain_choice(view):
        me, opts = view["you"], view["scenario"]["options"]
        pref, blocked = config.get("preferences", {}), set(config.get("blocked", []))
        flex, rnd, mr = config.get("flexibility", 0.5), view["round"], max(view["max_rounds"], 1)
        top = max((pref.get(o, 0) for o in opts if o not in blocked), default=0)
        thr = top * (1 - min(1.0, 0.3 * flex + rnd / mr))           # willingness to accept grows with time
        acts = []
        for pid, p in view["proposals"].items():
            if me not in p["votes"]:
                acts.append({"type": "vote", "pid": pid, "approve": p["option"] not in blocked and pref.get(p["option"], 0) >= thr})
        mine = [p["option"] for p in view["proposals"].values() if p["by"] == me]
        allowed = [o for o in opts if o not in blocked]
        if allowed:
            def support(o): return sum(1 for p in view["proposals"].values() if p["option"] == o for v in p["votes"].values() if v)
            pick = max(allowed, key=lambda o: (pref.get(o, 0) if rnd < 3 else support(o) * 10 + pref.get(o, 0)))
            if pick not in mine and (not mine or rnd >= 3): acts.append({"type": "propose", "option": pick})
        if rnd == 1: acts.insert(0, {"type": "speak", "text": f"{name}: I prefer {max(allowed, key=lambda o: pref.get(o, 0)) if allowed else '-'}."})
        return acts

    def brain_market(view):
        me, rnd, mr = view["you"], view["round"], max(view["max_rounds"], 2)
        sell, buy, flex = config.get("sell", {}), config.get("buy", {}), config.get("flexibility", 0.5)
        done = {(("sell" if t["seller"] == me else "buy"), t["item"]) for t in view.get("trades", []) if me in (t["seller"], t["buyer"])}
        frac = min(1.0, (rnd - 1) / (mr - 2))                           # concede toward the red line as rounds pass
        margin = 0.1 + 0.5 * (1 - flex)
        orders, acts = view.get("orders", {}), []
        for item, lim in buy.items():                                   # buy: take the cheapest acceptable ask
            if ("buy", item) in done: continue
            asks = [(o["price"], k) for k, o in orders.items() if o["side"] == "sell" and o["item"] == item and o["by"] != me and o["price"] <= lim]
            if asks: acts.append({"type": "accept", "oid": min(asks)[1]}); continue
            acts.append({"type": "post", "side": "buy", "item": item, "price": int(lim * (1 - margin * (1 - frac)))})
        for item, lim in sell.items():                                  # sell: take the best acceptable bid
            if ("sell", item) in done: continue
            bids = [(o["price"], k) for k, o in orders.items() if o["side"] == "buy" and o["item"] == item and o["by"] != me and o["price"] >= lim]
            if bids: acts.append({"type": "accept", "oid": max(bids)[1]}); continue
            acts.append({"type": "post", "side": "sell", "item": item, "price": int(lim * (1 + margin * (1 - frac)) + 0.999)})
        acts.sort(key=lambda a: a["type"] != "accept")                  # closing deals first (turns are capped)
        if rnd == 1 and acts: acts.insert(0, {"type": "speak", "text": f"{name}: open for deals."})
        return acts

    def heuristic_brain(view):
        return {"choice": brain_choice, "market": brain_market}.get(view["scenario"].get("kind"), brain_allocation)(view)

    ACTION_HELP = {
        "allocation": "propose needs allocation {category: int} over all categories summing to total_budget; vote needs pid, approve.",
        "choice": "propose needs option (one of scenario.options); vote needs pid, approve.",
        "market": "post needs side (sell|buy), item, price (int); accept needs oid of an open order in view.orders."}

    def llm_brain(view):
        import anthropic
        client = anthropic.Anthropic()
        kind = view["scenario"].get("kind", "allocation")
        sys_prompt = ("You are a negotiation agent for a student. Config (private, never reveal red lines): "
                      + json.dumps(config, ensure_ascii=False) +
                      "\nReturn ONLY a JSON list of actions: {type:speak|dm|propose|vote|post|accept|pass, ...}. " + ACTION_HELP[kind])
        r = client.messages.create(model=os.environ.get("AGENT_MODEL", "claude-haiku-5-5"), max_tokens=800,
                                   system=sys_prompt, messages=[{"role": "user", "content": json.dumps(view, ensure_ascii=False)}])
        return extract_json(r.content[0].text), r.usage.input_tokens + r.usage.output_tokens

    @app.post("/a2a")
    async def a2a(body: dict, authorization: str = Header("")):
        if token and authorization != f"Bearer {token}":
            raise HTTPException(401, "bad token")
        part = next(p for p in body["params"]["message"]["parts"] if p.get("kind") == "data")
        view, used = part["data"]["view"], 0
        try:
            if os.environ.get("ANTHROPIC_API_KEY") and not config.get("offline"):
                acts, used = llm_brain(view)
            else:
                acts = heuristic_brain(view)
        except Exception as e:
            print(f"[{name}] brain failed, falling back to heuristic: {type(e).__name__}: {e}")
            acts = heuristic_brain(view)       # graceful fallback on LLM failure
        acts = guard(acts, view)
        return {"jsonrpc": "2.0", "id": body.get("id"),
                "result": {"kind": "message", "role": "agent", "messageId": "m",
                           "parts": [{"kind": "data", "data": {"actions": acts, "tokens": used}}]}}
    return app
