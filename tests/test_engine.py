import json, os, pathlib
os.environ.update(ARENA_ADMIN_TOKEN="admin", ARENA_SKIP_AGENT_CHECK="1")
from fastapi.testclient import TestClient
from orchestrator.engine import Arena, new_room
from orchestrator.app import app, SCENARIOS
from orchestrator.validation import build_scenario

def arena(sid, goals_by_name, **params):
    a = Arena(new_room(build_scenario(SCENARIOS[sid], params)))
    ids = {n: a.register(n, "https://x", "", g) for n, g in goals_by_name.items()}
    a.status = "running"; a.round = 1
    return a, ids

def test_market_trade_and_red_lines():
    a, i = arena("market", {"S": {"sell": {"bike": 500}}, "B": {"buy": {"bike": 600}}})
    inbox = {}
    a.apply(i["S"], {"type": "post", "side": "sell", "item": "bike", "price": 400}, inbox)       # below minimum
    assert not a.orders and a.events[-1]["kind"] == "rejected"
    a.apply(i["S"], {"type": "post", "side": "sell", "item": "bike", "price": 550}, inbox)
    a.apply(i["B"], {"type": "post", "side": "buy", "item": "bike", "price": 700}, inbox)        # above maximum
    assert len(a.orders) == 1
    a.apply(i["B"], {"type": "accept", "oid": "o1"}, inbox)
    assert a.trades[0]["price"] == 550 and a.trades[0]["buyer"] == i["B"]
    assert a.check_end()[1] == "all_goals_done"
    res = a.finish(*a.check_end())
    assert res["scores"][i["S"]]["surplus"] == 50 and res["scores"][i["B"]]["surplus"] == 50

def test_market_crossing_orders_trade_at_resting_price():
    a, i = arena("market", {"S": {"sell": {"bike": 500}}, "B": {"buy": {"bike": 600}}})
    a.apply(i["B"], {"type": "post", "side": "buy", "item": "bike", "price": 520}, {})
    a.apply(i["S"], {"type": "post", "side": "sell", "item": "bike", "price": 510}, {})
    assert a.trades and a.trades[0]["price"] == 520

def test_choice_blocked_option_and_vote_guard():
    a, i = arena("exam-time", {"A": {"preferences": {"09:00": 9}, "blocked": ["08:00"]}, "B": {"preferences": {"08:00": 9}}})
    a.apply(i["A"], {"type": "propose", "option": "08:00"}, {})
    assert not a.proposals
    a.apply(i["B"], {"type": "propose", "option": "08:00"}, {})
    a.apply(i["A"], {"type": "vote", "pid": "p1", "approve": True}, {})
    assert a.proposals["p1"]["votes"][i["A"]] is False                  # forced reject
    a.apply(i["B"], {"type": "propose", "option": "99:99"}, {})
    assert len(a.proposals) == 1

def test_params_are_applied_and_validated():
    c = TestClient(app); H = {"Authorization": "Bearer admin"}
    r = c.post("/api/rooms", headers=H, json={"scenario_id": "exam-time", "group": "g1",
               "params": {"max_rounds": 4, "min_agents": 3, "max_agents": 3, "options": ["09:00", "10:00"]}})
    d = r.json(); room = c.get(f"/api/rooms/{d['code']}").json()
    assert room["scenario"]["limits"]["max_rounds"] == 4 and room["scenario"]["options"] == ["09:00", "10:00"] and room["group"] == "g1"
    assert c.post("/api/rooms", headers=H, json={"scenario_id": "exam-time", "params": {"max_rounds": 0}}).status_code == 400
    assert c.post("/api/rooms", headers=H, json={"scenario_id": "market", "params": {"options": ["a", "b"]}}).status_code == 400
    assert c.post("/api/rooms", headers=H, json={"scenario_id": "nope"}).status_code == 400

def test_config_file_and_registration_validation():
    c = TestClient(app); H = {"Authorization": "Bearer admin"}
    d = c.post("/api/rooms", headers=H, json={"scenario_id": "market", "params": {"items": ["pen", "cup"], "max_agents": 2}}).json()
    cfg = c.get(f"/api/rooms/{d['code']}/agent-config.json").json()
    assert cfg["agent_config"]["sell"] == {"pen": None, "cup": None} and cfg["protocol"]["scenario_actions"]
    reg = f"/api/rooms/{d['code']}/agents"; url = "https://agent.example"
    assert c.post(reg, json={"name": "A", "url": url, "goals": cfg["agent_config"]}).status_code == 400   # nothing filled in
    assert c.post(reg, json={"name": "A", "url": url, "goals": {"sell": {"laptop": 10}}}).status_code == 400  # item not in this room
    assert c.post(reg, json={"name": "A", "url": url, "goals": {"sell": {"pen": 10}, "buy": {"cup": None}}}).status_code == 200
    assert c.post(reg, json={"name": "B", "url": url, "goals": {"buy": {"pen": 20}}}).status_code == 200
    assert c.post(reg, json={"name": "C", "url": url, "goals": {"buy": {"pen": 20}}}).status_code == 409  # room full (max_agents=2)

def test_goals_never_public():
    c = TestClient(app); H = {"Authorization": "Bearer admin"}
    d = c.post("/api/rooms", headers=H, json={"scenario_id": "market"}).json()
    c.post(f"/api/rooms/{d['code']}/agents", json={"name": "A", "url": "https://a.example", "goals": {"sell": {"bike": 123456}}})
    assert "123456" not in c.get(f"/api/rooms/{d['code']}").text
