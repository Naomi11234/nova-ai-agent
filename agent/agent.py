"""Reference student agent: A2A server + policy guard + (optional) LLM brain.
Without ANTHROPIC_API_KEY it uses a deterministic heuristic brain so tests are free."""
import json, os
from fastapi import FastAPI, Header, HTTPException

def build_agent(config: dict, name: str, token: str = ""):
    app = FastAPI(title=name)
    cats_cache = {}

    card = {"name": name, "description": "Student negotiation agent", "version": "1.0",
            "protocolVersion": "0.3.0", "capabilities": {"streaming": False},
            "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
            "skills": [{"id": "negotiate", "name": "Negotiate allocation", "tags": ["negotiation"]}],
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}}}

    @app.get("/.well-known/agent-card.json")
    def agent_card(): return card

    # ---------- policy guard: code enforces red lines, whatever the brain says ----------
    def guard(actions, view):
        mins, total = config.get("minimums", {}), view["scenario"]["total_budget"]
        out = []
        for a in actions:
            if a["type"] == "propose":
                al = a["allocation"]
                if any(al.get(c, 0) < m for c, m in mins.items()): continue      # red line
            if a["type"] == "vote" and a.get("approve"):
                p = view["proposals"].get(a["pid"])
                if p and any(p["allocation"].get(c, 0) < m for c, m in mins.items()):
                    a = {**a, "approve": False}                                  # forced reject
            if a["type"] in ("speak", "dm"):
                secret = config.get("secret_goal")
                if secret and secret in a.get("text", ""): continue              # leak guard
            out.append(a)
        return out

    # ---------- brain ----------
    def heuristic_brain(view):
        cats, total, me = view["scenario"]["categories"], view["scenario"]["total_budget"], view["you"]
        w, mins = config["priorities"], config.get("minimums", {})
        flex = config.get("flexibility", 0.5)
        acts = []
        def utility(al): 
            s = sum(w.values()) or 1
            return sum(w.get(c, 0) / s * al[c] / total for c in cats)
        def acceptable(al): return all(al[c] >= m for c, m in mins.items())
        best_u = max(utility(p["allocation"]) for p in view["proposals"].values()) if view["proposals"] else 0
        # my ideal: minimums first, rest by weights; blended toward equal share by flexibility
        rest = total - sum(mins.get(c, 0) for c in cats)
        s = sum(w.values()) or 1
        mine = {c: mins.get(c, 0) + rest * w.get(c, 0) / s for c in cats}
        eq = {c: total / len(cats) for c in cats}
        al = {c: int((1 - flex) * mine[c] + flex * eq[c]) for c in cats}
        # keep min, fix rounding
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

    def llm_brain(view):
        import anthropic
        client = anthropic.Anthropic()
        sys_prompt = ("You are a negotiation agent for a student. Config (private): "
                      + json.dumps(config, ensure_ascii=False) +
                      "\nReturn ONLY a JSON list of actions: {type:speak|dm|propose|vote|pass, ...}. "
                      "propose needs allocation over categories summing to total_budget; vote needs pid, approve.")
        r = client.messages.create(model=os.environ.get("AGENT_MODEL", "claude-haiku-5-5"), max_tokens=800,
                                   system=sys_prompt, messages=[{"role": "user", "content": json.dumps(view, ensure_ascii=False)}])
        return json.loads(r.content[0].text), r.usage.input_tokens + r.usage.output_tokens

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
        except Exception:
            acts = heuristic_brain(view)       # graceful fallback on LLM failure
        acts = guard(acts, view)
        return {"jsonrpc": "2.0", "id": body.get("id"),
                "result": {"kind": "message", "role": "agent", "messageId": "m",
                           "parts": [{"kind": "data", "data": {"actions": acts, "tokens": used}}]}}
    return app
