"""Local demo: create a room for a scenario, register dummy agents, drive the room like the dashboard does.
Usage: PYTHONPATH=. python scripts/demo.py [budget|market|exam-time]"""
import sys, threading, time, httpx, uvicorn, os, json
os.environ.update(ARENA_ADMIN_TOKEN="admin", ARENA_ALLOW_HTTP="1")
from orchestrator.app import app as orch
from agent.agent import build_agent

CATS = ["labs", "scholarships", "library", "enrichment", "infrastructure"]
DEMOS = {
 "budget": {
  "Dana":  {"priorities": dict(zip(CATS, [5,1,1,1,2])), "minimums": {"labs": 250000}, "flexibility": 0.5},
  "Noa":   {"priorities": dict(zip(CATS, [1,5,1,2,1])), "minimums": {"scholarships": 300000}, "flexibility": 0.4},
  "Shira": {"priorities": dict(zip(CATS, [1,1,5,1,2])), "minimums": {"library": 100000}, "flexibility": 0.7},
  "Maya":  {"priorities": dict(zip(CATS, [2,2,1,2,5])), "minimums": {"infrastructure": 150000}, "flexibility": 0.6}},
 "market": {
  "Dana":  {"sell": {"laptop": 2000, "bike": 500}, "buy": {"guitar": 900}, "flexibility": 0.5},
  "Noa":   {"sell": {"guitar": 700}, "buy": {"laptop": 2400, "headphones": 300}, "flexibility": 0.4},
  "Shira": {"sell": {"headphones": 200}, "buy": {"bike": 650}, "flexibility": 0.7},
  "Maya":  {"sell": {"textbooks": 100}, "buy": {"guitar": 800, "bike": 450}, "flexibility": 0.6}},
 "exam-time": {
  "Dana":  {"preferences": {"08:00": 2, "09:00": 8, "10:00": 10, "11:00": 6, "12:00": 3, "14:00": 1}, "blocked": ["08:00"], "flexibility": 0.5},
  "Noa":   {"preferences": {"08:00": 0, "09:00": 3, "10:00": 6, "11:00": 10, "12:00": 8, "14:00": 4}, "blocked": ["08:00", "09:00"], "flexibility": 0.4},
  "Shira": {"preferences": {"08:00": 9, "09:00": 10, "10:00": 7, "11:00": 4, "12:00": 2, "14:00": 0}, "blocked": ["14:00"], "flexibility": 0.7}}}
name = sys.argv[1] if len(sys.argv) > 1 else "budget"
CFG = DEMOS[name]
def serve(app, port): threading.Thread(target=uvicorn.Server(uvicorn.Config(app, port=port, log_level="error")).run, daemon=True).start()
serve(orch, 8000)
for i, (n, c) in enumerate(CFG.items()): serve(build_agent({**c, "offline": True}, n, token=f"t-{n}"), 9001 + i)
time.sleep(1.5)
B = "http://localhost:8000"
room = httpx.post(f"{B}/api/rooms", json={"scenario_id": name, "group": "demo"}, headers={"Authorization": "Bearer admin"}).json()
code, H = room["code"], {"Authorization": f"Bearer {room['admin_key']}"}
print("room code:", code)
for i, (n, c) in enumerate(CFG.items()):
    r = httpx.post(f"{B}/api/rooms/{code}/agents", json={"name": n, "url": f"http://localhost:{9001+i}", "token": f"t-{n}", "goals": c})
    r.raise_for_status()
httpx.post(f"{B}/api/rooms/{code}/start", headers=H)
while True:
    s = httpx.post(f"{B}/api/rooms/{code}/step", headers=H, timeout=60).json()
    if s["status"] == "finished": break
print(json.dumps(s["result"], ensure_ascii=False, indent=2))
if os.environ.get("KEEP"): input(f"dashboard: {B}/room/{code} - Enter to quit")
