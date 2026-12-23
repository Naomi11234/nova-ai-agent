import asyncio, os, random
os.environ.update(ARENA_ADMIN_TOKEN="admin", ARENA_SKIP_AGENT_CHECK="1")
from fastapi.testclient import TestClient
from agent.agent import build_agent
from orchestrator.engine import Arena, new_room
from orchestrator.app import app, store, MARKET
from orchestrator.validation import build_scenario

H = {"Authorization": "Bearer admin"}

def arena(*items, **params):
    a = Arena(new_room(build_scenario(MARKET, params)))
    for i in items: a.register(i.upper(), "https://x", "", {"sell_item": i})
    a.status = "running"; a.round = 1
    return a

def sell(a, aid, price): a.apply(aid, {"type": "post", "side": "sell", "item": a.goals(aid)["sell_item"], "price": price}, {})
def open_orders(a): return {k: o for k, o in a.orders.items() if o["status"] == "open"}

def test_price_update_replaces_the_offer_and_is_logged():
    a = arena("bike", "guitar", "lamp"); sell(a, "a1", 500)
    a.apply("a1", {"type": "update_price", "price": 450}, {})
    assert [o["price"] for o in open_orders(a).values()] == [450]
    assert a.events[-1]["kind"] == "price_update" and a.events[-1]["old_price"] == 500
    a.apply("a2", {"type": "accept", "oid": "o1"}, {})                       # the old price is gone
    assert not a.trades and a.events[-1]["kind"] == "rejected"
    a.apply("a2", {"type": "accept", "oid": "o2"}, {})
    assert a.trades[0]["price"] == 450 and a.trades[0]["buyer"] == "a2"
    a.apply("a1", {"type": "update_price", "price": 400}, {})                # already sold
    assert a.events[-1]["kind"] == "rejected"

def test_every_agent_sees_the_others_current_offers():
    a = arena("bike", "guitar", "lamp"); sell(a, "a1", 500); sell(a, "a2", 300)
    a.apply("a1", {"type": "update_price", "price": 450}, {})
    for k in a.agents:
        seen = {(o["by"], o["item"], o["price"]) for o in a.view_for(k, {})["orders"].values()}
        assert seen == {("a1", "bike", 450), ("a2", "guitar", 300)}

def test_same_price_again_is_not_activity():
    a = arena("bike", "guitar"); sell(a, "a1", 500); n = a.st["activity"]
    sell(a, "a1", 500)
    assert a.st["activity"] == n and len(a.orders) == 1

def test_lower_price_meets_waiting_bid():
    a = arena("bike", "guitar", "lamp")
    a.apply("a2", {"type": "post", "side": "buy", "item": "bike", "price": 520}, {}); sell(a, "a1", 600)
    assert not a.trades
    a.apply("a1", {"type": "update_price", "price": 510}, {})
    assert a.trades[0]["price"] == 520 and a.trades[0]["seller"] == "a1"

def test_one_sale_one_purchase_and_never_your_own():
    a = arena("bike", "guitar", "lamp", "desk")
    a.apply("a1", {"type": "post", "side": "sell", "item": "guitar", "price": 5}, {})
    a.apply("a1", {"type": "post", "side": "buy", "item": "bike", "price": 5}, {})
    assert not a.orders
    for k in ("a1", "a2", "a3"): sell(a, k, 100)
    a.apply("a4", {"type": "accept", "oid": "o1"}, {}); a.apply("a4", {"type": "accept", "oid": "o2"}, {})
    assert len(a.trades) == 1 and a.events[-1]["reason"] == "you already bought a product"

def test_nobody_is_left_with_only_their_own_product():
    a = arena("bike", "guitar", "lamp", max_rounds=5); sell(a, "a1", 100); sell(a, "a2", 100)
    a.apply("a2", {"type": "accept", "oid": "o1"}, {})
    assert a.view_for("a1", {})["orders"]["o2"]["blocked"]                    # a1<->a2 would strand a3
    a.apply("a1", {"type": "accept", "oid": "o2"}, {})
    assert len(a.trades) == 1
    a.round = 5; a.apply("a1", {"type": "accept", "oid": "o2"}, {})           # last round: better one more trade than none
    assert len(a.trades) == 2

def test_malformed_actions_are_rejected_not_crashing():
    a = arena("bike", "guitar")
    for x in ({"type": "post", "side": "sell", "item": ["bike"], "price": 1}, {"type": "accept", "oid": ["o1"]}, {"type": "dm", "to": {}},
              {"type": "update_price"}, {"type": "update_price", "price": float("inf")}, {"type": "update_price", "price": -3}, {"type": ["x"]}):
        a.apply("a1", x, {})
        assert a.events[-1]["kind"] == "rejected"

def test_room_api_and_private_limits_never_stored():
    c = TestClient(app)
    assert c.post("/api/rooms", headers=H, json={"scenario_id": "budget"}).status_code == 400
    assert c.post("/api/rooms", headers=H, json={"params": {"max_rounds": 0}}).status_code == 400
    code = c.post("/api/rooms", headers=H, json={"params": {"max_agents": 2}}).json()["code"]; reg = f"/api/rooms/{code}/agents"
    cfg = c.get(f"/api/rooms/{code}/agent-spec.json").json()
    assert [f["key"] for f in cfg["product_fields"]] == ["sell_item", "sell_description"]
    j = lambda n, g: c.post(reg, json={"name": n, "url": "https://agent.example", "goals": g})
    assert j("A", {}).status_code == 400 and j("A", {"sell_item": ["x"]}).status_code == 400
    assert j("A", {"sell_item": "Red Bike", "min_price": 123456, "instructions": "SECRET"}).status_code == 200
    assert j("B", {"sell_item": "red  bike"}).status_code == 400              # same product name
    assert j("B", {"sell_item": "Lamp"}).status_code == 200 and j("C", {"sell_item": "Desk"}).status_code == 409
    assert "123456" not in str(store.rooms[code]) and "SECRET" not in str(store.rooms[code])
    assert c.get(f"/api/rooms/{code}").json()["agents"]["a1"]["item"] == "Red Bike"

def test_old_rooms_stay_readable_but_cannot_be_played():
    c = TestClient(app)
    store.rooms["OLDONE"] = {**new_room({"id": "budget", "title": "old", "limits": {}}), "code": "OLDONE", "proposals": {},
                             "agents": {"a1": {"name": "A", "status": "online", "tokens": 0, "goals": {}}}}
    assert c.get("/api/rooms/OLDONE").status_code == 200
    assert c.post("/api/rooms/OLDONE/start").status_code == 409

def play(cfgs, **params):
    a = Arena(new_room(build_scenario(MARKET, params)))
    clients = {a.register(f"S{i}", "https://x", "", {"sell_item": c["sell_item"]}): TestClient(build_agent({**c, "offline": True}, f"S{i}")) for i, c in enumerate(cfgs)}
    async def call(_, aid, view):
        r = clients[aid].post("/a2a", json={"id": "1", "params": {"message": {"parts": [{"kind": "data", "data": {"type": "turn", "view": view}}]}}})
        assert r.status_code == 200
        return r.json()["result"]["parts"][0]["data"]["actions"]
    a.call_agent = call; a.status = "running"; a.round = 0
    async def run():
        while a.status == "running": await a.step()
    asyncio.run(run())
    return a

def test_full_markets_respect_every_limit():
    rnd = random.Random(1)
    for n in (2, 3, 5, 9):
        for rounds in (1, 2, 6, 10):
            cfgs = []
            for i in range(n):
                low = rnd.randint(50, 100)
                cfgs.append({"sell_item": f"item{i}", "start_price": low + rnd.randint(0, 80), "min_price": low, "buy_max_price": rnd.randint(100, 160)})
            a = play(cfgs, max_rounds=rounds, max_agents=30)
            # an agent that sells and buys in one turn may hit the "nobody left behind" rule with its second action
            assert not [e for e in a.events if e["kind"] == "agent_error" or e["kind"] == "rejected" and "nothing to buy" not in e["reason"]]
            for t in a.trades:
                s, b = cfgs[int(t["seller"][1:]) - 1], cfgs[int(t["buyer"][1:]) - 1]
                assert s is not b and s["min_price"] <= t["price"] <= b["buy_max_price"]
            if rounds >= 6: assert a.result["reason"] == "all_goals_done", (n, rounds, a.result)
