"""Local demo: create a room, register 4 dummy agents, drive the room like the dashboard does."""
import threading, time, httpx, uvicorn, os, json
os.environ.update(ARENA_ADMIN_TOKEN="admin", ARENA_ALLOW_HTTP="1")
from orchestrator.app import app as orch
from agent.agent import build_agent

CATS = ["labs", "scholarships", "library", "enrichment", "infrastructure"]
CFG = {
 "Dana":  {"priorities": dict(zip(CATS, [5,1,1,1,2])), "minimums": {"labs": 250000}, "flexibility": 0.5},
 "Noa":   {"priorities": dict(zip(CATS, [1,5,1,2,1])), "minimums": {"scholarships": 300000}, "flexibility": 0.4},
 "Shira": {"priorities": dict(zip(CATS, [1,1,5,1,2])), "minimums": {"library": 100000}, "flexibility": 0.7},
 "Maya":  {"priorities": dict(zip(CATS, [2,2,1,2,5])), "minimums": {"infrastructure": 150000}, "flexibility": 0.6},
}
def serve(app, port): threading.Thread(target=uvicorn.Server(uvicorn.Config(app, port=port, log_level="error")).run, daemon=True).start()
serve(orch, 8000)
for i, (n, c) in enumerate(CFG.items()): serve(build_agent({**c, "offline": True}, n, token=f"t-{n}"), 9001 + i)
time.sleep(1.5)
B = "http://localhost:8000"
room = httpx.post(f"{B}/api/rooms", headers={"Authorization": "Bearer admin"}).json()
code, H = room["code"], {"Authorization": f"Bearer {room['admin_key']}"}
print("room code:", code)
for i, (n, c) in enumerate(CFG.items()):
    httpx.post(f"{B}/api/rooms/{code}/agents", json={"name": n, "url": f"http://localhost:{9001+i}", "token": f"t-{n}", "goals": c})
httpx.post(f"{B}/api/rooms/{code}/start", headers=H)
while True:
    s = httpx.post(f"{B}/api/rooms/{code}/step", headers=H, timeout=60).json()
    if s["status"] == "finished": break
print(json.dumps(s["result"], ensure_ascii=False, indent=2))
if os.environ.get("KEEP"): input(f"dashboard: {B}/room/{code} - Enter to quit")
