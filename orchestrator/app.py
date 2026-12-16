import asyncio, json, pathlib, secrets
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse, JSONResponse
from .engine import Arena

ROOT = pathlib.Path(__file__).parent
ADMIN_TOKEN = secrets.token_hex(8)
app = FastAPI(title="A2A Agent Arena - Orchestrator")
arena = Arena(json.loads((ROOT.parent / "scenarios/budget.json").read_text()))

def admin(auth):
    import os
    if auth != f"Bearer {os.environ.get('ARENA_ADMIN_TOKEN', 'admin')}":
        raise HTTPException(401, "admin only")

@app.get("/", response_class=HTMLResponse)
def dashboard(): return (ROOT / "dashboard.html").read_text()

@app.get("/api/scenario")
def get_scenario(): return arena.s

@app.put("/api/scenario")
def set_scenario(s: dict, authorization: str = Header("")):
    global arena
    admin(authorization)
    arena = Arena(s); return {"ok": True}

@app.post("/api/agents")
def register(body: dict):
    if arena.status != "lobby": raise HTTPException(409, "discussion already started")
    return {"agent_id": arena.register(body["name"], body["url"], body.get("token", ""), body.get("goals"))}

@app.post("/api/start")
async def start(authorization: str = Header("")):
    admin(authorization)
    if arena.status != "lobby": raise HTTPException(409, "already started")
    asyncio.create_task(arena.run()); return {"ok": True}

@app.get("/api/state")
def state():
    return {"status": arena.status, "round": arena.round, "agents": arena.agents and
            {k: {"name": a["name"], "status": a["status"], "tokens": a["tokens"]} for k, a in arena.agents.items()},
            "public": arena.public, "dm_count": len(arena.dms),
            "proposals": arena.proposals, "result": arena.result, "events": arena.events[-200:]}
