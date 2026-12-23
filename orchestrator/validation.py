"""Market parameters (lecturer) and agent goals (student) validation."""
import copy
from fastapi import HTTPException

LIMIT_BOUNDS = {"max_rounds": (1, 50), "turn_timeout_sec": (3, 60), "max_messages_per_turn": (1, 10),
                "max_failures": (0, 10), "min_agents": (2, 30), "max_agents": (2, 60)}
TEXT_KEYS = ("title", "description", "goal")


def _bad(msg): raise HTTPException(400, msg)


def is_int(v): return isinstance(v, int) and not isinstance(v, bool)


def build_scenario(base, params):
    """Copy the market template and apply the lecturer's parameters (whitelisted + range-checked)."""
    s, params = copy.deepcopy(base), params or {}
    for k, v in params.items():
        if k in LIMIT_BOUNDS:
            lo, hi = LIMIT_BOUNDS[k]
            if not is_int(v) or not lo <= v <= hi: _bad(f"{k} must be an integer {lo}-{hi}")
            s["limits"][k] = v
        elif k in TEXT_KEYS:
            if not isinstance(v, str) or not v.strip() or len(v) > 400: _bad(f"{k} must be non-empty text up to 400 chars")
            s[k] = v.strip()
        elif k == "idle_rounds":
            if not is_int(v) or not 1 <= v <= 5: _bad("idle_rounds must be 1-5")
            s["end_conditions"]["idle_rounds"] = v
        else:
            _bad(f"unknown parameter: {k}")
    if s["limits"]["min_agents"] > s["limits"]["max_agents"]: _bad("min_agents cannot exceed max_agents")
    return s


def item_key(name): return " ".join(str(name).split()).casefold()


def public_goals(s, goals):
    """Keep only what the arena may know (the product). Price limits and strategy belong to the agent and are never stored."""
    goals = goals if isinstance(goals, dict) else {}
    keys = [f["key"] for f in s["agent_config_schema"] if f["scope"] == "arena"]
    return {k: " ".join(v.split()) if isinstance(v, str) else v for k in keys if (v := goals.get(k)) not in (None, "")}


def validate_goals(s, goals, taken=()):
    """Return a list of human readable problems (empty = OK). ``taken`` = products already offered in the room."""
    errs = []
    for f in s["agent_config_schema"]:
        if f["scope"] != "arena": continue
        v = goals.get(f["key"])
        if not v:
            if f.get("required"): errs.append(f"{f['key']}: שדה חובה ({f['label']})")
        elif not isinstance(v, str): errs.append(f"{f['key']}: צריך טקסט")
        elif len(v) > f["max"]: errs.append(f"{f['key']}: עד {f['max']} תווים")
    if not errs and item_key(goals["sell_item"]) in {item_key(t) for t in taken}:
        errs.append(f"sell_item: '{goals['sell_item']}' כבר מוצע בזירה, בחרי שם אחר או מפורט יותר")
    return errs


def template_value(f): return "" if f["type"] == "text" else None
