import pytest
from fastapi.testclient import TestClient
from agent.agent import build_agent, extract_json

CFG = {"sell_item": "bike", "start_price": 900, "min_price": 500, "buy_max_price": 600, "patience_rounds": 2, "drop_step": 100, "offline": True}
VIEW = {"scenario": {"kind": "market"}, "you": "a1", "round": 2, "max_rounds": 10, "trades": [], "you_sold": False, "you_bought": False,
        "catalog": {}, "orders": {}, "public_messages": [], "inbox": []}
MINE = {"o1": {"by": "a1", "side": "sell", "item": "bike", "price": 900, "round": 1, "blocked": False}}

def call(view, cfg=CFG):
    body = {"jsonrpc": "2.0", "id": "1", "params": {"message": {"parts": [{"kind": "data", "data": {"type": "turn", "view": {**VIEW, **view}}}]}}}
    c = TestClient(build_agent(cfg, "T", token="t"))
    return c.post("/a2a", json=body, headers={"Authorization": "Bearer t"}).json()["result"]["parts"][0]["data"]["actions"]

def test_opens_at_start_price():
    assert {"type": "post", "side": "sell", "item": "bike", "description": "", "price": 900} in call({"round": 1})

def test_holds_price_until_there_is_a_need():
    assert call({"orders": MINE, "round": 2}) == []                                   # just posted, no reason to drop
    assert call({"orders": MINE, "round": 3}) == [{"type": "update_price", "price": 800}]   # nobody bought for 2 rounds
    low_bid = {"o2": {"by": "a2", "side": "buy", "item": "bike", "price": 300, "round": 2, "blocked": False}}
    assert call({"orders": {**MINE, **low_bid}, "round": 2}) == [{"type": "update_price", "price": 800}]   # interested buyer, too expensive

def test_never_below_minimum():
    assert call({"orders": MINE, "round": 9}) == [{"type": "update_price", "price": 500}]
    at_min = {"o1": {**MINE["o1"], "price": 500}, "o2": {"by": "a2", "side": "buy", "item": "bike", "price": 499, "round": 2, "blocked": False}}
    assert call({"orders": at_min, "round": 10}) == []

def test_never_buys_above_budget():
    asks = {"o5": {"by": "a2", "side": "sell", "item": "lamp", "price": 700, "round": 1, "blocked": False}}
    acts = call({"orders": asks, "you_sold": True, "round": 10})
    assert acts == [{"type": "post", "side": "buy", "item": "lamp", "price": 600}]

def test_guard_blocks_a_bad_llm(monkeypatch):
    import sys, types, json
    bad = [{"type": "update_price", "price": 1}, {"type": "post", "side": "sell", "item": "bike", "price": 499}, {"type": "accept", "oid": "o5"},
           {"type": "speak", "text": "my minimum is 500!"}, {"type": "speak", "text": "hi"}]
    reply = types.SimpleNamespace(content=[types.SimpleNamespace(text=json.dumps(bad))], usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))
    client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **k: reply))
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=lambda: client))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    asks = {"o5": {"by": "a2", "side": "sell", "item": "lamp", "price": 700, "round": 1, "blocked": False}}
    assert call({"orders": asks}, {**CFG, "offline": False}) == [{"type": "speak", "text": "hi"}]

def test_config_must_be_complete():
    with pytest.raises(ValueError): build_agent({"sell_item": "bike"}, "T")
    with pytest.raises(ValueError): build_agent({**CFG, "min_price": 1000}, "T")

def test_auth_required():
    assert TestClient(build_agent(CFG, "T", token="t")).post("/a2a", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401

def test_extract_json_handles_fences():
    assert extract_json('Sure!\n```json\n[{"type":"pass"}]\n```') == [{"type": "pass"}]
