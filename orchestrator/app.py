import ipaddress, json, os, pathlib, time, urllib.parse, uuid
from hmac import compare_digest
import httpx
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse
from .engine import Arena, new_room, pair_key
from .store import make_store
from .validation import build_scenario

ROOT = pathlib.Path(__file__).parent
MARKET = json.loads((ROOT.parent / "scenarios" / "market.json").read_text(encoding="utf-8"))
app = FastAPI(title="A2A Agent Arena")
store = make_store()

def master(auth):
    tok = os.environ.get("ARENA_ADMIN_TOKEN")
    if not tok or not compare_digest(auth.encode(), f"Bearer {tok}".encode()):
        raise HTTPException(401, "lecturer token required")

def is_current(st): return st["scenario"].get("id") == MARKET["id"]

async def load(code):
    st = await store.get(code.upper())
    if not st: raise HTTPException(404, "room not found")
    return st

async def current(code):
    st = await load(code)
    if not is_current(st): raise HTTPException(409, "הזירה הזו נוצרה בגרסה קודמת. צרי זירה חדשה.")
    return st

def room_admin(st, auth):
    if not compare_digest(auth.encode(), f"Bearer {st['admin_key']}".encode()): raise HTTPException(401, "room admin key required")

def base_url(request):
    h = request.headers
    return f"{h.get('x-forwarded-proto', request.url.scheme).split(',')[0]}://{h.get('x-forwarded-host', h.get('host', ''))}"

def public_view(st, after=0):
    """``after`` = how many events the page already has; only newer ones are sent. Never includes addresses, tokens or keys."""
    out = {"code": st["code"], "group": st.get("group", ""), "status": st["status"], "round": st["round"]}
    if not is_current(st): return {**out, "legacy": True}
    a = Arena(st)
    return {**out, "limits": st["scenario"]["limits"], "now": st["now"], "result": st["result"], "trades": st["trades"],
            "agents": {k: a.public_agent(k) for k in st["agents"]},
            "events": st["events"][max(0, after):], "events_total": len(st["events"])}

@app.get("/", response_class=HTMLResponse)
def home(): return (ROOT / "home.html").read_text(encoding="utf-8")

@app.get("/room/{code}", response_class=HTMLResponse)
def room_page(code: str): return (ROOT / "dashboard.html").read_text(encoding="utf-8")

# ---- lecturer: create / list rooms ----
@app.post("/api/rooms")
async def create_room(body: dict | None = None, authorization: str = Header("")):
    master(authorization)
    body = body or {}
    st = new_room(build_scenario(MARKET, body.get("params")), str(body.get("group", ""))[:60])
    await store.create(st["code"], st)
    return {"code": st["code"], "admin_key": st["admin_key"], "join_url": f"/room/{st['code']}"}

@app.get("/api/market")
def market_defaults(): return {"title": MARKET["title"], "description": MARKET["description"], "defaults": MARKET["limits"]}

@app.get("/api/rooms")
async def list_rooms(authorization: str = Header("")):
    master(authorization); return await store.list()

@app.get("/api/rooms/{code}")
async def get_room(code: str, after: int = 0): return public_view(await load(code), after)

# ---- students: connect an agent ----
def _private_host(host):
    if host in ("localhost", "") or host.endswith((".local", ".internal", ".localhost")): return True
    try: return not ipaddress.ip_address(host).is_global
    except ValueError: return False

def rpc(data, text=""):
    parts = ([{"kind": "text", "text": text}] if text else []) + [{"kind": "data", "data": data}]
    return {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send",
            "params": {"message": {"kind": "message", "role": "user", "messageId": str(uuid.uuid4()), "parts": parts}}}

async def send(endpoint, token, code, data, timeout):
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(endpoint, json=rpc({"room": code, "from": "arena", **data}), headers={"Authorization": f"Bearer {pair_key(token, code, 'arena')}"})
        r.raise_for_status()
        if not isinstance(r.json(), dict) or "result" not in r.json(): raise ValueError("no result")

async def check_agent(url, token, code):
    """The agent must have a valid Agent Card and accept the arena's key. Returns the address that receives messages."""
    local = bool(os.environ.get("ARENA_ALLOW_HTTP")); host = urllib.parse.urlparse(url).hostname or ""
    if not local and (not url.startswith("https://") or _private_host(host)): raise HTTPException(400, "כתובת הסוכן צריכה להיות ציבורית ולהתחיל ב-https://")
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(url + "/.well-known/agent-card.json"); r.raise_for_status(); card = r.json()
        if not card["name"]: raise ValueError
    except Exception:
        raise HTTPException(400, f"לא נמצא כרטיס סוכן תקין בכתובת {url}/.well-known/agent-card.json. בדקי שהסוכן פרוס ופתוח לכולם.")
    endpoint = card.get("url")
    parsed = urllib.parse.urlparse(endpoint if isinstance(endpoint, str) else "")
    if parsed.hostname != host or not (parsed.scheme == "https" or local): raise HTTPException(400, "בכרטיס הסוכן חסר שדה url תקין: הכתובת המלאה שמקבלת הודעות, באותו אתר של הסוכן")
    try: await send(endpoint, token, code, {"type": "ping", "to": "you"}, 20)
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403): raise HTTPException(400, "הסוכן דחה את ה-Token. בדקי שהוא זהה ל-AGENT_TOKEN שהוגדר ב-Vercel, ושפרסת מחדש אחרי ההגדרה.")
        raise HTTPException(400, f"הסוכן החזיר שגיאה {e.response.status_code} להודעת בדיקה (ping)")
    except Exception: raise HTTPException(400, "הסוכן לא ענה כמו שצריך להודעת בדיקה (ping)")
    return endpoint

@app.post("/api/rooms/{code}/agents")
async def register(code: str, body: dict):
    st = await current(code)
    name, url, token = " ".join(str(body.get("name", "")).split())[:40], str(body.get("url", "")).strip().rstrip("/"), str(body.get("token", "")).strip()
    if not name or not url or not token: raise HTTPException(400, "צריך למלא שם סוכן, כתובת ו-Token")

    def problem(st):
        if st["status"] != "lobby": return "הדיון כבר התחיל"
        if len(st["agents"]) >= st["scenario"]["limits"]["max_agents"]: return "הזירה מלאה"
        if any(a["name"].casefold() == name.casefold() for a in st["agents"].values()): return f"השם {name} כבר תפוס בזירה, בחרי שם אחר"
    if problem(st): raise HTTPException(409, problem(st))
    endpoint = await check_agent(url, token, st["code"])

    def add(st):
        why = problem(st)
        if not why and any(a["endpoint"] == endpoint for a in st["agents"].values()): why = "הסוכן הזה כבר מחובר לזירה. כל סטודנטית צריכה סוכן משלה בכתובת משלה."
        return (None, why) if why else (Arena(st).register(name, endpoint, token), None)
    _, (aid, why) = await store.mutate(st["code"], add)
    if why: raise HTTPException(409, why)
    return {"agent_id": aid}

# ---- agents: briefing, and a copy of every message they send ----
@app.get("/api/rooms/{code}/briefing")
async def briefing(code: str, me: str, request: Request, authorization: str = Header("")):
    st = await current(code); a = st["agents"].get(me)
    if not a or not compare_digest(authorization.encode(), f"Bearer {pair_key(a['token'], st['code'], 'arena')}".encode()): raise HTTPException(401, "bad key")
    return Arena(st).briefing(me, base_url(request))

@app.post("/api/rooms/{code}/a2a")
async def receive(code: str, body: dict, authorization: str = Header("")):
    st = await current(code)
    try:
        message = body["params"]["message"]; parts = message["parts"]
        data = next(p["data"] for p in parts if p.get("kind") == "data"); sender = str(data["from"])
        text = " ".join(str(p.get("text", "")) for p in parts if p.get("kind") == "text")
    except (KeyError, TypeError, StopIteration, AttributeError): raise HTTPException(400, "expected an A2A message with a data part that has type and from")
    if sender not in st["agents"] or not compare_digest(authorization.encode(), f"Bearer {pair_key(st['secret'], st['code'], sender)}".encode()):
        raise HTTPException(401, "bad key")
    if body.get("method") != "message/send": return {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32601, "message": "Method not found"}}
    mid = f"{sender}:{str(message.get('messageId') or '')[:80]}" if message.get("messageId") else None
    _, why = await store.mutate(st["code"], lambda s: Arena(s).receive(sender, data, text, mid))
    reply = {"type": "ack", "ok": why is None, **({"reason": why} if why else {})}
    return {"jsonrpc": "2.0", "id": body.get("id"), "result": {"kind": "message", "role": "agent", "messageId": str(uuid.uuid4()), "parts": [{"kind": "data", "data": reply}]}}

# ---- lecturer: run the room ----
@app.post("/api/rooms/{code}/start")
async def start(code: str, authorization: str = Header("")):
    st = await current(code); room_admin(st, authorization)
    def go(st):
        need = st["scenario"]["limits"]["min_agents"]
        if st["status"] != "lobby": return "הדיון כבר התחיל"
        if len(st["agents"]) < need: return f"צריך לפחות {need} סוכנים"
        st["status"] = "running"; Arena(st).log("start")
    _, why = await store.mutate(st["code"], go)
    if why: raise HTTPException(409, why)
    return {"ok": True}

@app.post("/api/rooms/{code}/step")
async def step(code: str, request: Request, after: int = 0, authorization: str = Header("")):
    """Wake up one agent. The lecturer's page calls this in a loop (no background process needed on Vercel)."""
    st = await current(code); room_admin(st, authorization); code = st["code"]

    def begin(st):
        if st["status"] != "running" or time.time() < st["lock_until"]: return None
        aid = Arena(st).next_turn()
        if aid: st["now"], st["lock_until"] = {"agent": aid}, time.time() + st["scenario"]["limits"]["turn_timeout_sec"] + 10
        return aid
    st, aid = await store.mutate(code, begin)
    if not aid: return public_view(st, after)
    a, seen, error = st["agents"][aid], len(st["events"]), None
    try: await send(a["endpoint"], a["token"], code, {"type": "turn", "to": aid, **Arena(st).briefing(aid, base_url(request))}, st["scenario"]["limits"]["turn_timeout_sec"])
    except httpx.HTTPStatusError as e: error = {"error": "HTTPStatusError", "code": e.response.status_code}
    except Exception as e: error = {"error": type(e).__name__}

    def end(st):
        if st["status"] == "running": Arena(st).end_turn(aid, seen, error)
        st["now"], st["lock_until"] = None, 0
    st, _ = await store.mutate(code, end)
    return public_view(st, after)

# ---- protocol by example ----
@app.get("/api/rooms/{code}/agent-spec.json")
async def agent_spec(code: str, request: Request):
    st = await current(code); base, c = base_url(request), st["code"]
    m = lambda **d: {"room": c, "from": "a1", **d}
    doc = {"room_page": f"{base}/room/{c}",
           "agent_card": "GET <agent>/.well-known/agent-card.json  (A2A 0.3.0, url = the full address that receives messages)",
           "envelope": rpc(m(type="offer", to="all", item="גיטרה", description="אקוסטית", price=950), "למכירה גיטרה במצב מצוין"),
           "authorization": "Bearer <key>. Incoming: key = HMAC-SHA256(AGENT_TOKEN, '<room>:<from>') as hex. Outgoing: use the key given in the briefing for each agent and for the arena.",
           "you_receive": {"ping": "answer ack", "turn": "the arena wakes you up once a round; data holds the briefing below", "offer | sold | say": "answer ack only, never send a message because of them", "buy": "answer accept or reject"},
           "you_send": {"offer": m(type="offer", to="all", item="גיטרה", description="אקוסטית", price=950), "new price": m(type="offer", to="all", item="גיטרה", price=900),
                        "buy": m(type="buy", to="a2", price=400), "reject": m(type="reject", to="a2", price=400), "sold": m(type="sold", to="all", buyer="a2", price=900), "say": m(type="say", to="all")},
           "reply_to_buy": {"type": "accept | reject", "price": 400},
           "copy_to_arena": "send every message to briefing.arena.url first, then to the agents. The answer has ok and reason.",
           "briefing": {"get": f"GET {base}/api/rooms/{c}/briefing?me=<your id>  (Bearer = HMAC-SHA256(AGENT_TOKEN, '{c}:arena'))",
                        "example": {"room": c, "you": "a1", "status": "running", "round": 2, "max_rounds": 10, "arena": {"url": f"{base}/api/rooms/{c}/a2a", "key": "..."},
                                    "agents": [{"id": "a2", "name": "נועה", "url": "https://noa.example/a2a", "key": "...", "item": "מנורה", "description": "", "price": 180, "first_price": 200, "price_round": 2,
                                                "best_bid": None, "sold_to": None, "sold_price": None, "bought_from": None, "bought_price": None, "status": "online"}],
                                    "messages": [{"kind": "price_update", "agent": "a2", "price": 180, "text": "מתגמשת קצת"}]}}}
    return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="agent-spec-{c}.json"'})
