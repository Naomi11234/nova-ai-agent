from fastapi.testclient import TestClient
from agent.agent import build_agent

CATS = ["labs", "scholarships", "library", "enrichment", "infrastructure"]
VIEW = {"scenario": {"categories": CATS, "total_budget": 1000000}, "you": "a1", "round": 2,
        "proposals": {"p1": {"by": "a2", "votes": {}, "allocation": {"labs": 0, "scholarships": 1000000, "library": 0, "enrichment": 0, "infrastructure": 0}}}}

def call(client, view):
    body = {"jsonrpc": "2.0", "id": "1", "params": {"message": {"parts": [{"kind": "data", "data": {"type": "turn", "view": view}}]}}}
    return client.post("/a2a", json=body, headers={"Authorization": "Bearer t"}).json()["result"]["parts"][0]["data"]["actions"]

def mk(): return TestClient(build_agent({"priorities": {c: 1 for c in CATS}, "minimums": {"labs": 250000}, "flexibility": 0.5, "offline": True}, "T", token="t"))

def test_red_line_vote_forced_reject():
    votes = [a for a in call(mk(), VIEW) if a["type"] == "vote"]
    assert votes and all(v["approve"] is False for v in votes)

def test_proposals_respect_minimums():
    for a in call(mk(), {**VIEW, "proposals": {}}):
        if a["type"] == "propose": assert a["allocation"]["labs"] >= 250000

def test_auth_required():
    r = mk().post("/a2a", json={}, headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
