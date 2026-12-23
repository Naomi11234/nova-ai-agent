import json, os, pathlib, time
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
import ipaddress, urllib.parse
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse
from .engine import Arena, new_room
from .store import make_store
from .validation import build_scenario, public_goals, validate_goals, template_value

ROOT = pathlib.Path(__file__).parent
MARKET = json.loads((ROOT.parent / "scenarios" / "market.json").read_text())      # the only scenario of this arena
app = FastAPI(title="A2A Agent Arena")
store = make_store()

def master(auth):
    tok = os.environ.get("ARENA_ADMIN_TOKEN")
    if not tok or auth != f"Bearer {tok}":
        raise HTTPException(401, "lecturer token required")

async def load(code):
    st = await store.get(code.upper())
    if not st: raise HTTPException(404, "room not found")
    return st

def room_admin(st, auth):
    if auth != f"Bearer {st['admin_key']}": raise HTTPException(401, "room admin key required")

def current(st):
    """Rooms created before the arena became market-only stay readable but cannot be played."""
    if st["scenario"].get("id") != MARKET["id"]:
        raise HTTPException(409, "הזירה הזו נוצרה בגרסה קודמת. צרי זירה חדשה.")
    return st

def public_view(st):
    A = st["agents"]
    return {"code": st["code"], "group": st.get("group", ""), "title": st["scenario"]["title"], "scenario": st["scenario"], "status": st["status"], "round": st["round"],
            "orders": st.get("orders", {}), "trades": st.get("trades", []),
            "agents": {k: {"name": a["name"], "status": a["status"], "tokens": a["tokens"],
                           "item": (a.get("goals") or {}).get("sell_item", ""), "description": (a.get("goals") or {}).get("sell_description", "")}
                       for k, a in A.items()},
            "public": st["public"], "dm_count": len(st["dms"]),
            "result": st["result"], "events": st["events"][-200:]}

@app.get("/", response_class=HTMLResponse)
def home(): return (ROOT / "home.html").read_text()

@app.get("/room/{code}", response_class=HTMLResponse)
def room_page(code: str): return (ROOT / "dashboard.html").read_text()

# ---- lecturer: create / list rooms ----
@app.post("/api/rooms")
async def create_room(body: dict | None = None, authorization: str = Header("")):
    master(authorization)
    body = body or {}
    if "scenario" in body or body.get("scenario_id", "market") != "market":
        raise HTTPException(400, "this arena runs the market scenario only")
    scenario = build_scenario(MARKET, body.get("params"))
    st = new_room(scenario, str(body.get("group", ""))[:60])
    await store.save(st["code"], st)
    return {"code": st["code"], "admin_key": st["admin_key"], "join_url": f"/room/{st['code']}"}

@app.get("/api/market")
def market_defaults():
    return {"title": MARKET["title"], "description": MARKET["description"], "defaults": MARKET["limits"]}

@app.get("/api/rooms")
async def list_rooms(authorization: str = Header("")):
    master(authorization); return await store.list()

# ---- students: join with the room code ----
@app.get("/api/rooms/{code}")
async def get_room(code: str): return public_view(await load(code))

@app.post("/api/rooms/{code}/agents")
async def register(code: str, body: dict):
    st = current(await load(code))
    if st["status"] != "lobby": raise HTTPException(409, "discussion already started")
    lim = st["scenario"]["limits"]
    if len(st["agents"]) >= lim.get("max_agents", 30): raise HTTPException(409, "room full")
    name, url = str(body.get("name", "")).strip()[:40], str(body.get("url", "")).strip()
    if not name: raise HTTPException(400, "name is required")
    if not url.startswith("https://") and not os.environ.get("ARENA_ALLOW_HTTP"):
        raise HTTPException(400, "agent url must be https")
    goals = public_goals(st["scenario"], body.get("goals"))
    errs = validate_goals(st["scenario"], goals, [a["goals"]["sell_item"] for a in st["agents"].values()])
    if errs: raise HTTPException(400, "; ".join(errs))
    await check_agent(url)
    aid = Arena(st).register(name, url, body.get("token", ""), goals)
    await store.save(st["code"], st)
    return {"agent_id": aid}

# ---- lecturer: run the room ----
@app.post("/api/rooms/{code}/start")
async def start(code: str, authorization: str = Header("")):
    st = current(await load(code)); room_admin(st, authorization)
    if st["status"] != "lobby": raise HTTPException(409, "already started")
    need = st["scenario"]["limits"].get("min_agents", 2)
    if len(st["agents"]) < need: raise HTTPException(400, f"need at least {need} agents")
    st["status"] = "running"; Arena(st).log("start")
    await store.save(st["code"], st); return {"ok": True}

@app.post("/api/rooms/{code}/step")
async def step(code: str, authorization: str = Header("")):
    """One agent turn per call. The lecturer's dashboard calls this in a loop (no background process needed on Vercel)."""
    st = current(await load(code)); room_admin(st, authorization)
    if st["status"] != "running": return public_view(st)
    if time.time() < st["lock_until"]: return public_view(st)        # another step in flight
    st["lock_until"] = time.time() + 30; await store.save(st["code"], st)
    await Arena(st).step()
    st["lock_until"] = 0; await store.save(st["code"], st)
    return public_view(st)


# ---- student: config file + agent connectivity ----
def _private_host(url):
    host = urllib.parse.urlparse(url).hostname or ""
    if host in ("localhost", "") or host.endswith(".local") or host.endswith(".internal"): return True
    try:
        ip = ipaddress.ip_address(host); return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return False

async def check_agent(url):
    """Registration is refused unless the agent answers with a valid Agent Card."""
    if os.environ.get("ARENA_SKIP_AGENT_CHECK"): return
    if _private_host(url) and not os.environ.get("ARENA_ALLOW_HTTP"):
        raise HTTPException(400, "agent url must be a public address")
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=False) as c:
            r = await c.get(url.rstrip("/") + "/.well-known/agent-card.json"); r.raise_for_status(); card = r.json()
    except Exception as e:
        raise HTTPException(400, f"could not read the agent card at {url}/.well-known/agent-card.json ({type(e).__name__}). Is the agent deployed and public?")
    if not isinstance(card, dict) or not card.get("name"):
        raise HTTPException(400, "agent card must be a JSON object with a name")

EXAMPLE_REPLY = {"jsonrpc": "2.0", "id": "<same id>", "result": {"kind": "message", "role": "agent", "messageId": "m1",
                 "parts": [{"kind": "data", "data": {"actions": [{"type": "speak", "text": "..."}], "tokens": 0}}]}}
ACTIONS = [
    {"type": "post", "side": "sell|buy", "item": "<a product from view.catalog>", "price": 100,
     "rule": "offer your product, or bid on another; sell only your own product, buy only others'; a new order replaces your previous one on the same item+side; a crossing order trades immediately at the resting price"},
    {"type": "update_price", "price": 90, "rule": "change the price of your own product; can be used in any turn until it is sold"},
    {"type": "accept", "oid": "o1", "rule": "take another agent's open order at its price; skip orders with blocked=true"},
    {"type": "speak", "text": "..."}, {"type": "dm", "to": "a2", "text": "..."}, {"type": "pass"}]

@app.get("/api/rooms/{code}/agent-config.json")
async def agent_config(code: str, request: Request):
    st = current(await load(code)); s = st["scenario"]
    base = str(request.base_url).rstrip("/")
    cfg = {f["key"]: template_value(f) for f in s["agent_config_schema"]}
    doc = {
        "_readme": "מלאי את agent_config ושמרי אותו בסוכן שלך: מה הוא מוכר, מחיר הפתיחה, עד כמה מותר לרדת ומתי, ועד כמה לשלם על מוצר של אחרת. הזירה מקבלת רק את שדות scope=arena; כל השאר נשאר בסוכן. בני סוכן A2A שפועל לפיו, פרסי אותו ב-HTTPS, ואז הדביקי את ה-URL בדף הזירה (או שלחי POST ל-register).",
        "arena": {"code": st["code"], "group": st.get("group", ""), "room_page": f"{base}/room/{st['code']}",
                  "register": {"method": "POST", "url": f"{base}/api/rooms/{st['code']}/agents",
                               "body": {"name": "<שם הסוכן>", "url": "https://<agent>", "token": "<bearer token של הסוכן>", "goals": {"sell_item": "<שם המוצר>", "sell_description": "<תיאור>"}}}},
        "scenario": {k: s[k] for k in ("title", "description", "goal", "kind", "forbidden", "limits", "end_conditions") if k in s},
        "agent_config_fields": s.get("agent_config_schema", []),
        "agent_config": cfg,
        "protocol": {"agent_card": "GET /.well-known/agent-card.json", "turn": "POST /a2a (JSON-RPC message/send, Authorization: Bearer <token>)",
                     "turn_input": "params.message.parts[kind=data].data = {type:'turn', view:{scenario, you, round, max_rounds, agents, catalog, you_sold, you_bought, orders, trades, public_messages, inbox}}",
                     "reply": EXAMPLE_REPLY, "actions": ACTIONS},
    }
    return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="agent-config-{st["code"]}.json"'})
