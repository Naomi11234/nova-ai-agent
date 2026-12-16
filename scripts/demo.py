"""Run orchestrator + 4 dummy agents locally and print the result."""
import asyncio, threading, time, httpx, uvicorn, os
os.environ["ARENA_ADMIN_TOKEN"] = "admin"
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
for i, (n, c) in enumerate(CFG.items()):
    httpx.post("http://localhost:8000/api/agents", json={"name": n, "url": f"http://localhost:{9001+i}", "token": f"t-{n}", "goals": c})
httpx.post("http://localhost:8000/api/start", headers={"Authorization": "Bearer admin"})
while True:
    s = httpx.get("http://localhost:8000/api/state").json()
    if s["status"] == "finished": break
    time.sleep(0.5)
import json; print(json.dumps(s["result"], ensure_ascii=False, indent=2))
if os.environ.get("KEEP"): input("dashboard on http://localhost:8000 - Enter to quit")
