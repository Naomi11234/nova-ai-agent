"""Scenario parameters (lecturer) and agent goals (student) validation."""
import copy
from fastapi import HTTPException

LIMIT_BOUNDS = {"max_rounds": (1, 50), "turn_timeout_sec": (3, 60), "max_messages_per_turn": (1, 10),
                "max_failures": (0, 10), "min_agents": (2, 30), "max_agents": (2, 60)}
TEXT_KEYS = ("title", "description", "goal")
LIST_KEYS = {"categories": (2, 12, "allocation"), "items": (1, 20, "market"), "options": (2, 20, "choice")}


def _bad(msg): raise HTTPException(400, msg)


def build_scenario(base, params):
    """Copy a scenario template and apply the lecturer's parameters (whitelisted + range-checked)."""
    s, params = copy.deepcopy(base), params or {}
    kind = s.get("kind", "allocation")
    for k, v in params.items():
        if k in LIMIT_BOUNDS:
            lo, hi = LIMIT_BOUNDS[k]
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi: _bad(f"{k} must be an integer {lo}-{hi}")
            s["limits"][k] = v
        elif k in TEXT_KEYS:
            if not isinstance(v, str) or not v.strip() or len(v) > 400: _bad(f"{k} must be non-empty text up to 400 chars")
            s[k] = v.strip()
        elif k in LIST_KEYS:
            lo, hi, need = LIST_KEYS[k]
            if kind != need: _bad(f"{k} does not apply to scenario kind {kind}")
            if not isinstance(v, list) or not lo <= len(v) <= hi or not all(isinstance(x, str) and x.strip() for x in v) or len(set(v)) != len(v):
                _bad(f"{k} must be a list of {lo}-{hi} unique non-empty strings")
            s[k] = [x.strip() for x in v]
        elif k == "total_budget":
            if kind != "allocation": _bad("total_budget does not apply to this scenario")
            if isinstance(v, bool) or not isinstance(v, int) or v <= 0: _bad("total_budget must be a positive integer")
            s[k] = v
        elif k == "threshold":
            if kind == "market": _bad("threshold does not apply to a market")
            if not isinstance(v, (int, float)) or not 0.5 <= v <= 1: _bad("threshold must be 0.5-1")
            s["end_conditions"]["threshold"] = v
        elif k == "idle_rounds":
            if kind != "market": _bad("idle_rounds applies only to a market")
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 5: _bad("idle_rounds must be 1-5")
            s["end_conditions"]["idle_rounds"] = v
        else:
            _bad(f"unknown parameter: {k}")
    if s["limits"]["min_agents"] > s["limits"]["max_agents"]: _bad("min_agents cannot exceed max_agents")
    return s


def clean_goals(goals):
    """Drop null / empty placeholders left in the template file."""
    if not isinstance(goals, dict): return {}
    out = {}
    for k, v in goals.items():
        if k.startswith("_") or v is None or v == "" or v == [] or v == {}: continue
        if isinstance(v, dict): v = {a: b for a, b in v.items() if b is not None}
        if v != {}: out[k] = v
    return out


def validate_goals(s, goals):
    """Return a list of human readable problems (empty = OK)."""
    errs, kind = [], s.get("kind", "allocation")
    if not isinstance(goals, dict): return ["goals must be a JSON object"]
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    for f in s.get("agent_config_schema", []):
        key, typ, v = f["key"], f["type"], goals.get(f["key"])
        if v is None: continue
        over = s.get(f["over"]) if f.get("over") else None
        if typ in ("weights", "amounts", "price_map", "scores"):
            if not isinstance(v, dict): errs.append(f"{key}: must be an object"); continue
            for k, x in v.items():
                if over is not None and k not in over: errs.append(f"{key}: unknown key '{k}' (allowed: {', '.join(map(str, over))})")
                elif not num(x) or x < 0 or (typ == "scores" and x > 10) or (typ == "price_map" and x == 0):
                    errs.append(f"{key}.{k}: bad value {x!r}")
        elif typ == "subset":
            if not isinstance(v, list): errs.append(f"{key}: must be a list"); continue
            errs += [f"{key}: unknown value '{x}'" for x in v if over is not None and x not in over]
        elif typ == "number":
            if not num(v) or not f.get("min", float("-inf")) <= v <= f.get("max", float("inf")): errs.append(f"{key}: out of range")
        elif typ == "text":
            if not isinstance(v, str): errs.append(f"{key}: must be text")
    need = {"allocation": ("priorities",), "choice": ("preferences",)}.get(kind, ())
    errs += [f"{k}: required" for k in need if not goals.get(k)]
    if kind == "market" and not (goals.get("sell") or goals.get("buy")): errs.append("sell / buy: fill at least one item")
    return errs


def template_value(f, s):
    over = s.get(f["over"]) if f.get("over") else None
    if f["type"] in ("weights", "amounts", "price_map", "scores") and over: return {k: None for k in over}
    if f["type"] == "subset": return []
    if f["type"] == "number": return None
    return ""
