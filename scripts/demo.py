"""Local demo: create a market room, connect dummy agents, drive the room like the dashboard does.
Usage: PYTHONPATH=. python scripts/demo.py"""
import threading, time, httpx, uvicorn, os, json
os.environ.update(ARENA_ADMIN_TOKEN="admin", ARENA_ALLOW_HTTP="1")
from orchestrator.app import app as orch
from agent.agent import build_agent

CFG = {
  "Dana":  {"sell_item": "אופניים", "sell_description": "21 הילוכים", "start_price": 800, "min_price": 500, "buy_max_price": 900},
  "Noa":   {"sell_item": "גיטרה", "sell_description": "אקוסטית", "start_price": 950, "min_price": 700, "buy_max_price": 700, "patience_rounds": 3},
  "Shira": {"sell_item": "אוזניות", "sell_description": "אלחוטיות", "start_price": 350, "min_price": 200, "buy_max_price": 850, "drop_step": 25},
  "Maya":  {"sell_item": "ספרי לימוד", "sell_description": "סט מלא", "start_price": 400, "min_price": 250, "buy_max_price": 600, "patience_rounds": 1}}
def serve(app, port): threading.Thread(target=uvicorn.Server(uvicorn.Config(app, port=port, log_level="error")).run, daemon=True).start()
serve(orch, 8000)
for i, (n, c) in enumerate(CFG.items()): serve(build_agent({**c, "offline": True}, n, token=f"t-{n}"), 9001 + i)
time.sleep(1.5)
B = "http://localhost:8000"
room = httpx.post(f"{B}/api/rooms", json={"group": "demo"}, headers={"Authorization": "Bearer admin"}).json()
code, H = room["code"], {"Authorization": f"Bearer {room['admin_key']}"}
print("room code:", code)
for i, (n, c) in enumerate(CFG.items()):
    r = httpx.post(f"{B}/api/rooms/{code}/agents", json={"name": n, "url": f"http://localhost:{9001+i}", "token": f"t-{n}",
                   "goals": {"sell_item": c["sell_item"], "sell_description": c["sell_description"]}})
    r.raise_for_status()
httpx.post(f"{B}/api/rooms/{code}/start", headers=H)
while True:
    s = httpx.post(f"{B}/api/rooms/{code}/step", headers=H, timeout=60).json()
    if s["status"] == "finished": break
for e in s["events"]:
    if e["kind"] in ("post", "price_update", "trade", "rejected", "agent_error"): print({k: v for k, v in e.items() if k != "t"})
print(json.dumps(s["result"], ensure_ascii=False, indent=2))
if os.environ.get("KEEP"): input(f"dashboard: {B}/room/{code} - Enter to quit")
