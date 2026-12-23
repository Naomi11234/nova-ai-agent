"""Room storage: in-memory for local dev, Supabase (PostgREST) for production.

Several requests may change one room at the same time (agents report while a turn is running), so every change goes
through ``mutate``: read, change, and write only if nobody else wrote in between; otherwise read again and retry."""
import asyncio, copy, os, random, time
import httpx


class BaseStore:
    async def mutate(self, code, fn):
        """Apply ``fn(state)`` atomically. ``fn`` may run more than once, so it must only touch the state it gets.
        Returns (new state, fn's result), or (None, None) if the room does not exist."""
        for i in range(12):
            st = await self.get(code)
            if st is None: return None, None
            rev = st.get("rev"); out = fn(st); st["rev"] = (rev or 0) + 1
            if await self.replace(code, st, rev): return st, out
            await asyncio.sleep(random.uniform(0.02, 0.08) * (i + 1))
        raise RuntimeError("room is busy")


def summary(st): return {"code": st["code"], "title": st["scenario"]["title"], "status": st["status"], "agents": len(st["agents"])}


class MemoryStore(BaseStore):
    def __init__(self): self.rooms = {}
    async def get(self, code): return copy.deepcopy(self.rooms.get(code))
    async def create(self, code, state): self.rooms[code] = copy.deepcopy(state)
    async def replace(self, code, state, rev):
        if self.rooms[code].get("rev") != rev: return False
        self.rooms[code] = copy.deepcopy(state); return True
    async def list(self): return [summary(s) for s in self.rooms.values()]


class SupabaseStore(BaseStore):
    def __init__(self, url, key):
        self.base = url.rstrip("/") + "/rest/v1/rooms"
        self.h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    async def _call(self, method, **kw):
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.request(method, self.base, headers={**self.h, **kw.pop("headers", {})}, **kw)
            r.raise_for_status(); return r

    @staticmethod
    def _row(code, state): return {"code": code, "state": state, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

    async def get(self, code):
        rows = (await self._call("GET", params={"code": f"eq.{code}", "select": "state"})).json()
        return rows[0]["state"] if rows else None

    async def create(self, code, state): await self._call("POST", json=self._row(code, state))

    async def replace(self, code, state, rev):
        r = await self._call("PATCH", params={"code": f"eq.{code}", "state->>rev": "is.null" if rev is None else f"eq.{rev}", "select": "code"},
                             headers={"Prefer": "return=representation"}, json=self._row(code, state))
        return bool(r.json())

    async def list(self):
        rows = (await self._call("GET", params={"select": "code,state", "order": "updated_at.desc"})).json()
        return [summary({**x["state"], "code": x["code"]}) for x in rows]


def make_store():
    if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"):
        return SupabaseStore(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    return MemoryStore()
